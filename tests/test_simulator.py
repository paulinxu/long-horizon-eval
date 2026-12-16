"""CPU-only tests for the simulator recorder, without a benchmark checkout."""

import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from recorder.simulator import CAMERAS, Recorder, install

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC"


class Image:
    def save(self, stream, **options):
        assert options["format"] == "PNG"
        stream.write(base64.b64decode(PNG))


class Episode:
    def __init__(self):
        self.tick = self.actions = 0
        self.done = False
        self.status = "running"
        self.spec = SimpleNamespace(physics_hz=120)
        self.assessment = SimpleNamespace(metrics={"matched_components": 1}, progress_units=set())
        pose = SimpleNamespace(position=(1, 2, 3), quaternion=(1, 0, 0, 0))
        self.backend = SimpleNamespace(
            mechanics=SimpleNamespace(poses={"nut": pose}), render_frames=self.render
        )
        self.renders = []

    def render(self):
        self.renders.append(self.tick)
        return {camera: Image() for camera in CAMERAS}

    def _step(self):
        self.tick += 1
        if self.tick == 12:
            self.backend.mechanics.poses["nut"].position = (3, 2, 1)

    def observation(self):
        return {
            "robot_state": {"tick": self.tick},
            "execution_feedback": {"status": "applied"},
            "cameras": {
                c: {
                    "mime_type": "image/png",
                    "data_base64": PNG,
                    "calibration": {"projection": "pinhole"},
                }
                for c in CAMERAS
            },
        }


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.episode = Episode()

    def rows(self, name):
        return [json.loads(line) for line in (self.root / (name + ".jsonl")).read_text().splitlines()]

    def test_wrist_and_elbow_measurements_follow_live_base_each_tick(self):
        ep = self.episode
        ep.assessment.progress_units = None
        ep.assessment.unit_valid = {"part": True, "screw": False}
        chassis = SimpleNamespace(
            position=(1, 2, 3),
            quaternion=(1, 0, 0, 0),
            inverse_transform=lambda p: tuple(x - y for x, y in zip(p, chassis.position)),
        )
        ep.backend.drive = SimpleNamespace(base_pose=lambda: chassis)
        wrist = SimpleNamespace(position=(2, 3, 4), quaternion=chassis.quaternion)
        arm = SimpleNamespace(frames=[None, None, (None, "elbow")], measured_pose=lambda: wrist)
        ep.backend.arms = {"left_arm": arm}
        transform = SimpleNamespace(ExtractTranslation=lambda: (1, 2, 3.5))
        cache = SimpleNamespace(GetLocalToWorldTransform=lambda child: transform)
        pxr = SimpleNamespace(UsdGeom=SimpleNamespace(XformCache=lambda: cache))
        with patch.dict("sys.modules", {"pxr": pxr}):
            recorder = Recorder(self.root, ep)
            chassis.position = (2, 2, 3.25)
            recorder.step(ep._step)
            recorder.close()
        start, end = self.rows("ticks")
        self.assertEqual(start["arms"]["left_arm"]["wrist_position_in_base_m"], [1, 1, 1])
        self.assertEqual(end["arms"]["left_arm"]["wrist_position_in_base_m"], [0, 1, 0.75])
        self.assertEqual(end["arms"]["left_arm"]["elbow_height_in_base_m"], 0.25)
        self.assertEqual(end["completed_components"], 1)

    def test_intermediate_solver_state_preserves_episode_ticks_and_video_schedule(self):
        ep = self.episode
        backend = ep.backend
        backend.substeps = 2
        calls = []
        chassis = SimpleNamespace(
            position=(0, 0, 0),
            quaternion=(1, 0, 0, 0),
            inverse_transform=lambda p: tuple(x - y for x, y in zip(p, chassis.position)),
        )
        backend.drive = SimpleNamespace(base_pose=lambda: chassis)
        wrist = SimpleNamespace(position=(0, 0, 2), quaternion=chassis.quaternion)
        arm = SimpleNamespace(frames=[None, None, (None, "elbow")], measured_pose=lambda: wrist)
        backend.arms = {"left_arm": arm}
        transform = SimpleNamespace(ExtractTranslation=lambda: (0, 0, len(calls) + 1))
        cache = SimpleNamespace(GetLocalToWorldTransform=lambda child: transform)
        pxr = SimpleNamespace(UsdGeom=SimpleNamespace(XformCache=lambda: cache))

        def solve(dt):
            calls.append(dt)
            n = len(calls)
            chassis.position = (n, 0, 0)
            wrist.position = (n, 0, n + 2)
            # The nut moves on the first substep, then stays there. Both logs
            # must capture that move relative to the previous episode tick.
            backend.mechanics.poses["nut"].position = (4, 5, 6)
            return n

        def advance():
            self.assertEqual(backend._step_solver(1 / 240), ep.tick * 2 + 1)
            self.assertEqual(backend._step_solver(dt=1 / 240), ep.tick * 2 + 2)
            ep.tick += 1

        def serve(episode):
            episode.actions = 1
            for _ in range(25):
                episode._step()
            episode.done = True
            return 42

        backend._step_solver = solve
        ep._step = advance
        module = SimpleNamespace(serve=serve, HTTPServer=HTTPServer)
        install(module)
        with (
            patch.dict("sys.modules", {"pxr": pxr}),
            patch.dict(os.environ, LHE_OUTPUT=str(self.root), LHE_VIDEO_HZ="5"),
        ):
            self.assertEqual(module.serve(ep), 42)
        self.assertIs(backend._step_solver, solve)
        self.assertIs(ep._step, advance)
        self.assertEqual(calls, [1 / 240] * 50)
        self.assertEqual(ep.renders, [24])
        ticks = self.rows("ticks")
        interior = self.rows("solver")
        self.assertEqual([r["tick"] for r in ticks], list(range(26)))
        self.assertEqual([r["solver_step"] for r in ticks], list(range(0, 51, 2)))
        self.assertEqual([r["solver_step"] for r in interior], list(range(1, 51, 2)))
        self.assertEqual([r["tick"] for r in interior], list(range(25)))
        for r in interior:
            step = r["solver_step"]
            self.assertEqual(r["substep"], 1)
            self.assertEqual(r["action_id"], 1)
            self.assertEqual(r["simulated_seconds"], step / 240)
            self.assertEqual(r["base_position"], [step, 0, 0])
            self.assertEqual(r["arms"]["left_arm"]["wrist_position_in_base_m"], [0, 0, step + 2])
            self.assertEqual(r["arms"]["left_arm"]["elbow_height_in_base_m"], step + 1)
            self.assertNotIn("completed_components", r)
        self.assertEqual(ticks[1]["poses"]["nut"][0], [4, 5, 6])
        self.assertEqual(interior[0]["poses"], ticks[1]["poses"])
        self.assertEqual(interior[1]["poses"], {})
        self.assertEqual(ticks[2]["poses"], {})
        summary = json.loads((self.root / "recording.json").read_text())
        self.assertTrue(summary["complete"])
        self.assertEqual((summary["physics_hz"], summary["solver_hz"]), (120, 240))
        self.assertEqual(
            (summary["ticks"], summary["solver_steps"], summary["solver_rows"]), (25, 50, 25)
        )

    def test_solver_failure_does_not_invent_a_completed_episode_tick(self):
        ep = self.episode
        ep.backend.substeps = 2
        calls = []

        def solve(dt):
            calls.append(dt)
            if len(calls) == 2:
                raise RuntimeError("native failure")

        def advance():
            for _ in range(2):
                ep.backend._step_solver(1 / 240)
            ep.tick += 1

        ep._step = advance
        ep.backend._step_solver = solve
        module = SimpleNamespace(serve=lambda episode: episode._step(), HTTPServer=HTTPServer)
        install(module)
        with (
            patch.dict(os.environ, LHE_OUTPUT=str(self.root)),
            self.assertRaisesRegex(RuntimeError, "native failure"),
        ):
            module.serve(ep)
        self.assertIs(ep.backend._step_solver, solve)
        self.assertIs(ep._step, advance)
        self.assertEqual([r["tick"] for r in self.rows("ticks")], [0])
        self.assertEqual([r["solver_step"] for r in self.rows("solver")], [1])
        summary = json.loads((self.root / "recording.json").read_text())
        self.assertFalse(summary["complete"])
        self.assertEqual((summary["ticks"], summary["solver_steps"]), (0, 1))
        self.assertEqual(summary["errors"], 0)

    def test_native_dispatch_and_capture(self):
        ready = threading.Event()
        module = SimpleNamespace(HTTPServer=HTTPServer)
        episode = self.episode

        class Native(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_bytes(self, status, content_type, payload):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.end_headers()
                self.wfile.write(payload)

            def send_json(self, status, data):
                self.send_bytes(status, "application/json", json.dumps(data).encode())

            def do_GET(self):
                if self.path == "/healthz":
                    self.send_json(200, {"ready": True})
                elif self.path == "/v1/documents/file":
                    self.send_bytes(200, "text/markdown", b"# Manual")
                else:
                    self.send_json(200, episode.observation())

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/v1/finish":
                    episode.done = True
                    episode.status = "failed"
                else:
                    try:
                        motion = json.loads(body)
                        steps = motion["steps"]
                    except (ValueError, KeyError):
                        self.send_json(400, {"error": "bad motion"})
                        return
                    episode.actions += 1
                    for _ in range(steps):
                        episode._step()
                self.send_json(200, episode.observation())

        def serve(ep):
            with module.HTTPServer(("127.0.0.1", 0), Native) as http:
                self.port = http.server_port
                http.timeout = 1
                ready.set()
                while not ep.done:
                    http.handle_request()

        module.serve = serve
        install(module)
        calls = [
            ("GET", "/healthz", None),
            ("GET", "/v1/observation", None),
            ("GET", "/v1/documents/file", None),
            ("POST", "/v1/act", b"{broken"),
            ("POST", "/v1/act", b"{}"),
            ("POST", "/v1/act", b'{ "steps": 48 }'),
            ("POST", "/v1/act", b'{"steps": 6}'),
            ("DELETE", "/bad-route", None),
            ("POST", "/v1/finish", b"{}"),
        ]
        replies = []
        with patch.dict(os.environ, LHE_OUTPUT=str(self.root), LHE_VIDEO_HZ="5"):
            thread = threading.Thread(target=module.serve, args=(episode,), daemon=True)
            thread.start()
            self.assertTrue(ready.wait(3))
            for method, path, body in calls:
                client = HTTPConnection("127.0.0.1", self.port, timeout=3)
                try:
                    client.request(method, path, body)
                    response = client.getresponse()
                    replies.append((response.status, response.read()))
                finally:
                    client.close()
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertIs(module.HTTPServer, HTTPServer)
        self.assertEqual(episode._step, Episode._step.__get__(episode))
        self.assertEqual(episode.renders, [24])
        self.assertEqual(episode.actions, 2)
        ticks = self.rows("ticks")
        self.assertEqual([r["tick"] for r in ticks], list(range(55)))
        self.assertEqual(ticks[1]["poses"], {})
        self.assertEqual(ticks[12]["poses"]["nut"][0], [3, 2, 1])
        self.assertEqual(ticks[12]["completed_components"], 0)
        self.assertEqual(ticks[12]["matched_components"], 1)
        self.assertEqual(ticks[48]["request_id"], 6)
        self.assertEqual(ticks[49]["action_id"], 2)
        self.assertEqual(ticks[-1]["simulated_seconds"], 54 / 120)
        frames = self.rows("frames")
        self.assertEqual([r["tick"] for r in frames], [0, 24, 48, 54, 54])
        self.assertEqual([r["source"] for r in frames], ["public", "internal"] + ["public"] * 3)
        self.assertEqual([r["request_id"] for r in frames], [2, 6, 6, 7, 9])
        for frame in frames:
            self.assertEqual(set(frame["cameras"]), CAMERAS)
            for name, path in frame["cameras"].items():
                png = (self.root / path).read_bytes()
                self.assertEqual(png, base64.b64decode(PNG))
                self.assertEqual(hashlib.sha256(png).hexdigest(), frame["sha256"][name])
        exchanges = self.rows("requests")
        self.assertEqual(
            [row["status"] for row in exchanges], [200] * 3 + [400] * 2 + [200, 200, 501, 200]
        )
        self.assertEqual(exchanges[4]["response"], {"error": "bad motion"})
        for row, (method, path, body), (code, response) in zip(exchanges, calls, replies, strict=True):
            self.assertEqual((row["method"], row["path"], row["status"]), (method, path, code))
            self.assertEqual(base64.b64decode(row["request_base64"]), body or b"")
            self.assertEqual(row["response_sha256"], hashlib.sha256(response).hexdigest())
            if "response_path" in row:
                self.assertEqual((self.root / row["response_path"]).read_bytes(), response)
            elif "frame" in row:
                value = row["response"]
                for name, camera in value["cameras"].items():
                    value["cameras"][name] = {
                        ("data_base64" if k == "png_path" else k): (
                            base64.b64encode((self.root / v).read_bytes()).decode()
                            if k == "png_path"
                            else v
                        )
                        for k, v in camera.items()
                        if k != "sha256"
                    }
                self.assertEqual(json.dumps(value).encode(), response)
        summary = json.loads((self.root / "recording.json").read_text())
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["frames"], 5)
        self.assertEqual(summary["public_frames"], 4)
        self.assertEqual((summary["solver_hz"], summary["solver_steps"]), (120, 54))
        self.assertFalse((self.root / "solver.jsonl").exists())

    def test_default_captures_all_five_views_every_four_ticks(self):
        ep = self.episode
        recorder = Recorder(self.root, ep)
        recorder.frame(recorder.moment(), ep.render(), "public")
        for _ in range(120):
            recorder.step(ep._step)
        ep.done = True
        recorder.close()
        frames = self.rows("frames")
        self.assertEqual(ep.renders, list(range(0, 120, 4)))
        self.assertEqual([r["tick"] for r in frames], ep.renders)
        self.assertTrue(all(set(r["cameras"]) == CAMERAS for r in frames))
        summary = json.loads((self.root / "recording.json").read_text())
        self.assertEqual((summary["video_hz"], summary["frames"]), (30, 30))

    def test_disable_intermediate_video(self):
        recorder = Recorder(self.root, self.episode, 0)
        for _ in range(72):
            recorder.step(self.episode._step)
        recorder.close()
        self.assertEqual(self.episode.renders, [])
        self.assertEqual(len(self.rows("ticks")), 73)

    def test_malformed_image_preserves_reply_and_next_frame(self):
        recorder = Recorder(self.root, self.episode)
        value = self.episode.observation()
        value["cameras"]["head"]["data_base64"] = "broken"
        for number, reply in enumerate((value, self.episode.observation()), start=1):
            row = {
                **recorder.moment(),
                "request_id": number,
                "content_type": "application/json",
                "path": "/v1/observation",
                "response_ns": number,
            }
            recorder.enqueue(recorder.exchange, row, b"", json.dumps(reply).encode())
        recorder.close()
        self.assertEqual(self.rows("requests")[0]["response"], value)
        self.assertEqual(self.rows("frames")[0]["request_id"], 2)
        self.assertEqual(len(self.rows("errors")), 1)

    def test_render_error_does_not_interrupt_motion(self):
        def fail():
            raise ValueError("renderer offline")

        self.episode.backend.render_frames = fail
        recorder = Recorder(self.root, self.episode)
        for _ in range(30):
            recorder.step(self.episode._step)
        self.episode.done = True
        recorder.close()
        self.assertEqual(self.episode.tick, 30)
        self.assertIn("renderer offline", self.rows("errors")[0]["error"])
        self.assertFalse(json.loads((self.root / "recording.json").read_text())["complete"])
