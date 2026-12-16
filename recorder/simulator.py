"""Observe the stock workshop HTTP server and episode inside the simulator.

Invoke with isaaclab.sh -p /opt/record/simulator.py serve ... from the stock
Harbor sidecar. The recorder writes only into LHE_OUTPUT. No agent or verifier
mount needs access to this directory.
"""

import base64
import hashlib
import io
import json
import os
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

CAMERAS = {"head", "overhead", "oblique", "left_wrist", "right_wrist"}
DEFAULT_VIDEO_HZ = 30


class BodyReader:
    """Tee only the bytes actually read by the native payload parser."""

    def __init__(self, stream):
        self.stream = stream
        self.body = bytearray()

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def read(self, *args):
        data = self.stream.read(*args)
        self.body.extend(data)
        return data


class ErrorWriter:
    """Keep responses from stdlib HTTP errors which bypass native send_bytes."""

    def __init__(self, stream):
        self.stream = stream
        self.sent = bytearray()

    def write(self, data):
        self.sent.extend(data)
        return self.stream.write(data)


class Recorder:
    def __init__(self, root, episode, video_hz=DEFAULT_VIDEO_HZ):
        self.root = Path(root)
        self.episode = episode
        self.hz = episode.spec.physics_hz
        self.substeps = getattr(episode.backend, "substeps", 1)
        self.solver_hz = self.hz * self.substeps
        self.solver_steps = self.solver_rows = 0
        if video_hz < 0 or (video_hz and self.hz % video_hz):
            raise ValueError("LHE_VIDEO_HZ must be zero or a divisor of the physics rate")
        self.period = self.hz // video_hz if video_hz else 0
        self.owner = (int(os.getenv("LHE_UID", os.getuid())), int(os.getenv("LHE_GID", os.getgid())))
        self.root.mkdir(parents=True, exist_ok=True)
        self._directory(self.root / "frames")
        self.logs = {}
        logs = ["ticks", "requests", "frames", "errors"]
        if self.substeps > 1:
            logs.append("solver")
        for name in logs:
            path = self.root / (name + ".jsonl")
            self.logs[name] = path.open("x", encoding="utf-8", buffering=1)
            self._own(path)
        self.lock = Lock()
        self.requests = self.frames = self.public_frames = self.errors = 0
        self.tick_rows = 0
        self.last_poses = {}
        self.last_files = {}
        self.encoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workshop-video")
        self.pending = deque()
        self.start_tick = episode.tick
        self.started_ns = time.time_ns()
        self.guarded(self.tick)

    def _own(self, path):
        if os.geteuid() == 0:
            os.chown(path, *self.owner)

    def _directory(self, path):
        path.mkdir()
        self._own(path)

    def _write(self, path, data):
        with path.open("xb") as stream:
            stream.write(data)
        self._own(path)

    def log(self, name, row):
        self.logs[name].write(json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n")

    def guarded(self, function, *args):
        # A capture failure must not turn an otherwise valid motion into an
        # HTTP error, change the reward or trigger a duplicate action.
        try:
            function(*args)
        except Exception as exc:
            with self.lock:
                self.errors += 1
                error = {
                    "timestamp_ns": time.time_ns(),
                    "operation": function.__name__,
                    "error": repr(exc),
                }
                try:
                    self.log("errors", error)
                except Exception:
                    print("Recording failure", error, file=sys.stderr)

    def enqueue(self, function, *args):
        # Preserve capture order, with bounded memory if disk IO falls behind.
        if len(self.pending) >= 6:
            self.pending.popleft().result()
        self.pending.append(self.encoder.submit(self.guarded, function, *args))

    def moment(self):
        ep = self.episode
        return {
            "tick": ep.tick,
            "simulated_seconds": ep.tick / self.hz,
            "timestamp_ns": time.time_ns(),
            "request_id": self.requests or None,
            "action_id": ep.actions or None,
        }

    def _sample(self):
        ep = self.episode
        row = {
            **self.moment(),
            "solver_step": self.solver_steps,
            "solver_hz": self.solver_hz,
            "base_position": getattr(ep.backend, "previous_base", None),
        }
        # Sample after the solver, including motion between public observations.
        # Read live transforms without advancing the scene or invoking IK again.
        arms = getattr(ep.backend, "arms", None)
        if arms and hasattr(ep.backend, "drive"):
            from pxr import UsdGeom

            chassis = ep.backend.drive.base_pose()
            row["base_position"] = chassis.position
            row["base_quaternion_wxyz"] = chassis.quaternion
            cache = UsdGeom.XformCache()
            row["arms"] = {}
            for name, arm in arms.items():
                wrist = arm.measured_pose()
                elbow = cache.GetLocalToWorldTransform(arm.frames[2][1]).ExtractTranslation()
                row["arms"][name] = {
                    "wrist_position": wrist.position,
                    "wrist_quaternion_wxyz": wrist.quaternion,
                    "elbow_position": tuple(elbow),
                    "elbow_height_in_base_m": chassis.inverse_transform(elbow)[2],
                    "wrist_position_in_base_m": chassis.inverse_transform(wrist.position),
                }
        # Reuse the part measurements already taken by the solver.
        mechanics = getattr(ep.backend, "mechanics", None)
        poses = {
            name: (pose.position, pose.quaternion)
            for name, pose in getattr(mechanics, "poses", {}).items()
        }
        # Both streams use the preceding episode tick as their baseline. Reading
        # only ticks.jsonl must still reconstruct every evaluated scene correctly.
        row["poses"] = {k: v for k, v in poses.items() if self.last_poses.get(k) != v}
        return row, poses

    def tick(self):
        if self.substeps == 1:
            self.solver_steps = self.episode.tick
        row, poses = self._sample()
        state = self.episode.assessment
        row["status"] = self.episode.status
        row["matched_components"] = state.metrics.get("matched_components")
        row["completed_components"] = (
            len(state.progress_units)
            if state.progress_units is not None
            else sum(state.unit_valid.values())
        )
        self.log("ticks", row)
        self.last_poses = poses
        self.tick_rows += 1

    def solver_sample(self):
        row, _ = self._sample()
        row["substep"] = self.solver_steps % self.substeps
        row["simulated_seconds"] = self.solver_steps / self.solver_hz
        self.log("solver", row)
        self.solver_rows += 1

    def wrap_solver(self, solve):
        def measured_step(*args, **kwargs):
            result = solve(*args, **kwargs)
            self.solver_steps += 1
            # The last solver state is sampled by tick() after evaluation.
            if self.solver_steps % self.substeps:
                self.guarded(self.solver_sample)
            return result

        return measured_step

    def intermediate(self):
        ep = self.episode
        render = getattr(ep.backend, "render_frames", None)
        if render:
            images = render()
        else:
            images = ep.backend.cameras.observe()
        self.enqueue(self.frame, {**self.moment(), "path": "/v1/act"}, images, "internal")

    def step(self, native_step):
        previous = self.episode.tick
        # If a motion ends exactly at a sample point, its public reply already
        # supplies those pixels. Render only if another step is about to run.
        if self.period and previous > self.start_tick and previous % self.period == 0:
            self.guarded(self.intermediate)
        try:
            return native_step()
        finally:
            if self.episode.tick != previous:
                self.guarded(self.tick)

    def frame(self, moment, images, source):
        if set(images) != CAMERAS:
            raise ValueError(f"Unexpected camera set {list(images)}")
        index = self.frames
        directory = self.root / "frames" / f"{index:08d}"
        encoded = {}
        for name, image in images.items():
            if isinstance(image, dict):
                data = base64.b64decode(image["data_base64"], validate=True)
            else:
                body = io.BytesIO()
                image.save(body, format="PNG", compress_level=1)
                data = body.getvalue()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"Invalid {name} PNG")
            encoded[name] = data
        self._directory(directory)
        paths, hashes = {}, {}
        for name, data in encoded.items():
            digest = hashlib.sha256(data).hexdigest()
            target = directory / (name + ".png")
            prior = self.last_files.get(name)
            if prior and prior[0] == digest:
                try:
                    os.link(prior[1], target)
                except OSError:
                    self._write(target, data)
            else:
                self._write(target, data)
            self.last_files[name] = (digest, target)
            paths[name], hashes[name] = str(target.relative_to(self.root)), digest
        self.log(
            "frames", {**moment, "frame": index, "source": source, "cameras": paths, "sha256": hashes}
        )
        self.frames += 1
        self.public_frames += int(source == "public")
        return index, paths, hashes

    def exchange(self, row, body, response):
        row["request_base64"] = base64.b64encode(body).decode("ascii")
        row["request"] = None
        if body:
            try:
                value = json.loads(body)
                json.dumps(value, allow_nan=False)
                row["request"] = value
            except (ValueError, RecursionError):
                # Malformed and non-finite requests retain the exact bytes.
                pass
        row["response_sha256"] = hashlib.sha256(response).hexdigest()
        row["response"] = None
        if row["content_type"] == "application/json":
            value = json.loads(response)
            row["response"] = value
            if isinstance(value, dict) and isinstance(value.get("cameras"), dict):
                moment = {
                    key: row[key]
                    for key in ("request_id", "action_id", "path", "tick", "simulated_seconds")
                }
                moment["timestamp_ns"] = row["response_ns"]
                try:
                    result = self.frame(moment, value["cameras"], "public")
                except Exception:
                    # A malformed image still belongs to the HTTP trace.
                    self.log("requests", row)
                    raise
                row["frame"], paths, hashes = result
                for name, camera in value["cameras"].items():
                    # Keep key order so restoring the original data_base64
                    # field reconstructs the exact JSON bytes and their hash.
                    value["cameras"][name] = {
                        ("png_path" if k == "data_base64" else k): (
                            paths[name] if k == "data_base64" else v
                        )
                        for k, v in camera.items()
                    }
                    value["cameras"][name]["sha256"] = hashes[name]
        elif response:
            path = self.root / f"response-{row['request_id']:08d}.bin"
            self._write(path, response)
            row["response_path"] = path.name
        self.log("requests", row)

    def handler(self, native_handler):
        recorder = self

        class Handler(native_handler):
            def handle_one_request(self):
                reader = BodyReader(self.rfile)
                self.rfile = reader
                ep = recorder.episode
                recorder.requests += 1
                recorder.start_tick = ep.tick
                actions = ep.actions
                self.capture = {
                    "timestamp_ns": time.time_ns(),
                    "start_tick": ep.tick,
                    "status": None,
                    "content_type": None,
                }
                self.response_body = b""
                try:
                    return super().handle_one_request()
                finally:
                    self.rfile = reader.stream
                    moment = recorder.moment()
                    if actions == ep.actions:
                        moment["action_id"] = None
                    row = {
                        **moment,
                        **self.capture,
                        "end_ns": time.time_ns(),
                        "method": getattr(self, "command", None),
                        "path": getattr(self, "path", None),
                        "peer": self.client_address[0],
                        "content_length": getattr(self, "headers", {}).get("Content-Length"),
                    }
                    recorder.guarded(
                        recorder.enqueue, recorder.exchange, row, bytes(reader.body), self.response_body
                    )

            def send_bytes(self, status, content_type, payload):
                self.capture.update(status=status, content_type=content_type, response_ns=time.time_ns())
                self.response_body = payload
                return super().send_bytes(status, content_type, payload)

            def send_error(self, code, message=None, explain=None):
                self.capture.update(
                    status=int(code),
                    error=message,
                    content_type=self.error_content_type,
                    response_ns=time.time_ns(),
                )
                writer = ErrorWriter(self.wfile)
                self.wfile = writer
                try:
                    return super().send_error(code, message, explain)
                finally:
                    self.wfile = writer.stream
                    sent = bytes(writer.sent)
                    self.response_body = (
                        sent.partition(b"\r\n\r\n")[2] if sent.startswith(b"HTTP/") else sent
                    )

        return Handler

    def close(self):
        self.encoder.shutdown(wait=True)
        for log in self.logs.values():
            log.close()
        ep = self.episode
        summary = {
            "started_ns": self.started_ns,
            "end_ns": time.time_ns(),
            "ticks": ep.tick,
            "tick_rows": self.tick_rows,
            "requests": self.requests,
            "frames": self.frames,
            "public_frames": self.public_frames,
            "internal_frames": self.frames - self.public_frames,
            "errors": self.errors,
            "physics_hz": self.hz,
            "solver_hz": self.solver_hz,
            "solver_steps": self.solver_steps,
            "solver_rows": self.solver_rows,
            "video_hz": self.hz // self.period if self.period else 0,
            "complete": (
                not self.errors
                and ep.done
                and self.tick_rows == ep.tick + 1
                and self.solver_steps == ep.tick * self.substeps
                and self.solver_rows == self.solver_steps - ep.tick
            ),
        }
        self._write(self.root / "recording.json", (json.dumps(summary, indent=2) + "\n").encode())


def install(server):
    """Wrap the native serve function, retaining its private Handler and dispatcher."""
    serve, http_server = server.serve, server.HTTPServer

    def recorded_serve(episode, *args, **kwargs):
        hz = int(os.environ.get("LHE_VIDEO_HZ", DEFAULT_VIDEO_HZ))
        recorder = Recorder(os.environ["LHE_OUTPUT"], episode, hz)
        step = episode._step
        solve = getattr(episode.backend, "_step_solver", None) if recorder.substeps > 1 else None
        if solve is not None:
            episode.backend._step_solver = recorder.wrap_solver(solve)
        episode._step = lambda: recorder.step(step)
        server.HTTPServer = lambda address, handler: http_server(address, recorder.handler(handler))
        try:
            return serve(episode, *args, **kwargs)
        finally:
            server.HTTPServer = http_server
            episode._step = step
            if solve is not None:
                episode.backend._step_solver = solve
            try:
                recorder.close()
            except OSError as exc:
                # Shutdown or disk failure must not alter simulator exit status.
                print("Could not finalize recording:", exc, file=sys.stderr)

    server.serve = recorded_serve


if __name__ == "__main__":
    from long_horizon_benchmark import cli
    from long_horizon_benchmark.runtime import server

    install(server)
    raise SystemExit(cli.main())
