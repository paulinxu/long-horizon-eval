"""Exercise the trajectory explorer with only temporary local evidence."""

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from recorder.trajectory import Trajectory, runs, server


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) + "\n")


def stamp(second):
    return f"2026-03-01T00:00:{second:02d}Z"


class TestTrajectory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "outputs/runs"
        self.run = self.root / "trial"
        self.provider = self.run / "inference/provider"
        self.provider.mkdir(parents=True)
        save(self.run / "run.json", {"task": "lamp", "model": "example"})

    def record(self, name, second, items, output=(), **metadata):
        path = self.provider / name
        meta = dict(request_id=name, response_id="resp_" + name, started_at=stamp(second))
        save(path / "metadata.json", {**meta, **metadata})
        save(path / "request.json", {"input": items, "tools": [{"name": "view_image"}]})
        save(path / "response.json", {"output": output})
        return path

    def test_discover_only_direct_run_folders(self):
        (self.root / "archived/trial/inference/provider").mkdir(parents=True)
        (self.root / "alias").symlink_to(self.run)
        save(self.root / "public/summary.json", {"task": "chair"})
        (self.root.parent.parent / "results/trial/inference/provider").mkdir(parents=True)
        self.assertEqual([r["name"] for r in runs(self.root)], ["trial"])
        self.assertEqual(list(runs(self.root / "absent")), [])

    def test_time_order_and_exact_input_changes(self):
        save(self.run / "summary.json", {"started_at": stamp(1)})
        prompt = [{"role": "developer", "content": "Read"}, {"role": "user", "content": "Task"}]
        call = dict(type="function_call", name="view_image", call_id="a", arguments='{"path":"x"}')
        image = {"type": "input_image", "image_url": {"$media": "media/data.png"}}
        result = dict(type="function_call_output", call_id="a", output=[image])
        save(self.run / "tools.jsonl", dict(result, output={"media_in": "session"}))
        self.record("z", 3, prompt, [call])
        self.record("a", 5, prompt + [call, result])
        self.record("b", 7, [prompt[0], {"role": "user", "content": "Handoff"}])
        timeline = [
            {"kind": "robot", "time": stamp(2)},
            {"kind": "robot", "time": stamp(4)},
            {"kind": "model", "time": stamp(5), "tick": 120, "sim_seconds": 1},
        ]
        (self.run / "timeline.jsonl").write_text("\n".join(map(json.dumps, timeline)))
        trace = Trajectory(self.run)
        self.assertEqual(trace.changes, {"images": [2], "resets": [3]})
        self.assertEqual([s["seconds"] for s in trace.steps], [2, 4, 6])
        self.assertEqual([s["exchanges"] for s in trace.steps], [1, 0, 0])
        self.assertEqual(trace.steps[1]["tick"], 120)
        first, second, reset = map(trace.step, range(3))
        self.assertEqual(first["request"]["input"], prompt)
        self.assertEqual(first["results"], {"a": {"item": result, "next_step": True}})
        self.assertEqual((second["common"], second["previous"]), (2, 2))
        self.assertEqual(second["request"]["input"][second["common"]:], [call, result])
        self.assertEqual((reset["common"], reset["previous"]), (1, 4))

    def test_terminal_call_and_missing_result(self):
        call = dict(type="function_call", name="exec_command", call_id="found")
        self.record("last", 1, [], [call, dict(call, call_id="missing")])
        result = dict(type="function_call_output", call_id="found", output="done")
        save(self.run / "tools.jsonl", result)
        step = Trajectory(self.run).step(0)
        self.assertEqual(step["results"], {"found": {"item": result, "next_step": False}})

    def test_image_filter_ignores_replayed_images_and_marks_tool_error(self):
        call = dict(type="function_call", name="exec_command", call_id="x")
        image = dict(role="user", content=[{"type": "input_image"}])
        result = dict(type="function_call_output", call_id="x", output="Process exited with code 1")
        self.record("first", 1, [image], [call])
        self.record("second", 2, [image, call, result])
        save(self.run / "tools.jsonl", result)
        trace = Trajectory(self.run)
        self.assertEqual(trace.changes, {"images": [1], "resets": []})
        self.assertEqual([s["tool_error"] for s in trace.steps], [True, False])

    def test_usage_matches_response_ids_and_preserves_unknowns(self):
        usage = dict(input_tokens=25, output_tokens=7, input_tokens_details={"cached_tokens": 20},
                     output_tokens_details={"reasoning_tokens": 3})
        self.record("one", 1, [], usage=usage)
        self.record("two", 2, [], state="failed")
        self.record("three", 3, [])
        native = dict(input_tokens=30, output_tokens=10, cached_input_tokens=0, reasoning_output_tokens=4)
        save(self.run / "usage.jsonl", {"response_id": "resp_three", "last_token_usage": native})
        with (self.run / "usage.jsonl").open("a") as log:
            log.write('{"response_id":')
        trace = Trajectory(self.run)
        self.assertEqual(trace.steps[0]["usage"], dict(input=25, output=7, cached=20, reasoning=3, total=32))
        self.assertTrue(all(value is None for value in trace.steps[1]["usage"].values()))
        self.assertEqual(trace.steps[2]["usage"], dict(input=30, output=10, cached=0, reasoning=4, total=40))
        self.assertEqual(trace.step(2)["native"]["last_token_usage"], native)

    def serve(self):
        httpd = server(0, self.root)
        threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.port = httpd.server_port

    def get(self, path, status=200, host="localhost"):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path, headers={"Host": host})
            response = conn.getresponse()
            self.assertEqual(response.status, status, path)
            return response.read()
        finally:
            conn.close()

    def test_http_steps_and_search_do_not_repeat_tool_results(self):
        call = dict(type="function_call", name="exec_command", call_id="a")
        result = dict(type="function_call_output", call_id="a", output="New finding")
        save(self.run / "tools.jsonl", result)
        self.record("first", 1, [], [call])
        self.record("second", 2, [call, result])
        self.serve()
        self.assertEqual(json.loads(self.get("/api/runs"))[0]["task"], "lamp")
        self.assertEqual(json.loads(self.get("/api/trial/search?new%20FINDING")), [1])
        step = json.loads(self.get("/api/trial/step/2"))
        self.assertEqual(step["request"]["input"], [call, result])
        for n in ("0", "-1", "3"):
            self.get("/api/trial/step/" + n, 404)

    def test_http_files_confined_to_recorded_references_and_media(self):
        workspace = self.run / "harbor/job/trial/artifacts/workspace"
        media = self.provider / "media"
        docs = ["robot-manual.md", "assembly-manual.pdf", "client.py", "instruction.md",
                "robot-media/drive-base.mp4"]
        for name in docs + ["other.py"]:
            path = workspace / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        (self.run / "input").mkdir()
        (self.run / "input/instruction.md").write_text("Task")
        media.mkdir()
        (media / "data.png").write_bytes(b"image")
        (self.provider / "data.png").write_bytes(b"private")
        frame = self.run / "simulator/frames/000001/head.png"
        frame.parent.mkdir(parents=True)
        frame.write_bytes(b"unlisted")
        outside = self.root.parent / "private"
        outside.write_text("private")
        (workspace / "external-manual.md").symlink_to(outside)
        (media / "external.png").symlink_to(outside)
        (self.root / "alias").symlink_to(self.run)
        self.serve()
        index = json.loads(self.get("/api/trial/index"))
        self.assertCountEqual(index["docs"], docs + ["input/instruction.md"])
        for name in docs:
            self.assertEqual(self.get("/api/trial/file/" + name), name.encode())
        self.assertEqual(self.get("/api/trial/file/media/data.png"), b"image")
        for name in ("external-manual.md", "media/external.png", "other.py", "run.json",
                     "media/%2e%2e%2fdata.png", "simulator/frames/000001/head.png"):
            self.get("/api/trial/file/" + name, 404)
        self.get("/api/alias/index", 404)
        self.get("/api/%2e%2e/index", 404)
        self.get("/api/runs", 403, host="example.com")

    def test_symlinked_evidence_and_provider_are_not_served(self):
        directory = self.record("first", 1, [])
        secret = self.root.parent / "private"
        save(secret, {"input": "secret", "output": [{"type": "message"}]})
        for name in ("request.json", "response.json"):
            (directory / name).unlink()
            (directory / name).symlink_to(secret)
        self.serve()
        item = json.loads(self.get("/api/trial/step/1"))
        self.assertEqual(item["request"], {})
        self.assertEqual(item["response"]["output"], [])
        (self.root / "alias").mkdir()
        (self.root / "alias/inference").symlink_to(self.provider.parent)
        self.get("/api/alias/index", 404)
        self.assertEqual(len(json.loads(self.get("/api/runs"))), 1)
