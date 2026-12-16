"""Check original sensor files against the recorder and verify video coverage."""

import hashlib
import json
from collections import Counter
from pathlib import Path

from recorder.video import FPS

US = 1_000_000
CHUNK_US = 300 * US
CHUNK_FRAMES = CHUNK_US * FPS // US
SAMPLE_FIELDS = ("tick", "frame", "timestamp_ns", "pts_us", "duration_us")


def _frames_before(tick, hz):
    """Count frame starts strictly before a tick, without rounding to microseconds."""
    return (tick * FPS + hz - 1) // hz


def _expected_samples(frames, ticks, hz, constant_rate):
    """Intersect each held image's simulated lifetime with the clip boundaries."""
    duration = round(ticks * US / hz)
    clips = [[] for _ in range(0, duration, CHUNK_US)]
    # The final tick has no lifetime. Its original still remains in frames.jsonl.
    starts = sorted(t for t in frames if t < ticks)
    for tick, next_tick in zip(starts, starts[1:] + [ticks]):
        frame, timestamp = frames[tick]
        begin, end = round(tick * US / hz), round(next_tick * US / hz)
        while begin < end:
            clip, pts = divmod(begin, CHUNK_US)
            stop = min(end, (clip + 1) * CHUNK_US)
            sample = (tick, frame, timestamp, pts, stop - begin)
            if constant_rate:
                base = clip * CHUNK_FRAMES
                first = max(0, _frames_before(tick, hz) - base)
                end_frame = min(CHUNK_FRAMES, _frames_before(next_tick, hz) - base)
                sample += (first, end_frame - first)
            clips[clip].append(sample)
            begin = stop
    return clips


def _check_videos(sim, videos, frames, ticks, hz, problems):
    duration = round(ticks * US / hz)
    if (
        videos.get("clock") != "simulation"
        or videos.get("physics_hz") != hz
        or videos.get("ticks") != ticks
        or videos.get("start") != 0
        or videos.get("end") != duration / US
        or videos.get("duration_seconds") != duration / US
    ):
        problems["video clock differs from simulation"] += 1
    if ticks > 0 and 0 not in frames:
        problems["missing initial frame"] += 1
    # Legacy variable-rate clips used one packet per native exposure.
    constant_rate = "fps" in videos or "encoded_duration_seconds" in videos
    expected = _expected_samples(frames, ticks, hz, constant_rate)
    fields = SAMPLE_FIELDS
    if constant_rate:
        fields += ("first_frame", "frame_count")
        per_camera = _frames_before(ticks, hz)
        if videos.get("fps") != FPS:
            problems["video frame rate mismatch"] += 1
        if videos.get("encoded_duration_seconds") != per_camera / FPS:
            problems["encoded duration differs from simulation"] += 1
    else:
        per_camera = sum(map(len, expected))
    cameras = videos["cameras"]
    segments = videos["segments"]
    if not cameras or len(set(cameras)) != len(cameras):
        problems["invalid camera list"] += 1
    if len(segments) != len(expected) * len(cameras) or videos["file_count"] != len(segments):
        problems["video count mismatch"] += 1
    total_frames = per_camera * len(cameras)
    if videos.get("frame_count", None if constant_rate else total_frames) != total_frames:
        problems["video frame count mismatch"] += 1
    for camera in cameras:
        clips = [c for c in segments if c["camera"] == camera]
        if len(clips) != len(expected):
            problems["timeline coverage"] += 1
        for i, (clip, samples) in enumerate(zip(clips, expected)):
            offset = i * CHUNK_US
            length = min(duration - offset, CHUNK_US)
            if clip.get("offset_seconds") != offset / US or clip.get("duration_seconds") != length / US:
                problems["timeline coverage"] += 1
            probe = clip.get("ffprobe", {})
            path = (sim / clip["path"]).resolve() if clip.get("path") else None
            if (
                not probe.get("verified")
                or not path
                or not path.is_relative_to(sim)
                or not path.is_file()
            ):
                problems["missing or unverified video"] += 1
            count = len(samples)
            if constant_rate:
                count = min(CHUNK_FRAMES, per_camera - i * CHUNK_FRAMES)
                if (
                    probe.get("time_base") != f"1/{FPS}"
                    or probe.get("r_frame_rate") != f"{FPS}/1"
                    or probe.get("avg_frame_rate") != f"{FPS}/1"
                ):
                    problems["video frame rate mismatch"] += 1
                if probe.get("duration_ts") != count or probe.get("duration_seconds") != count / FPS:
                    problems["encoded duration differs from simulation"] += 1
            elif (
                probe.get("duration_ts", length) != length
                or probe.get("duration_seconds", length / US) != length / US
            ):
                problems["encoded duration differs from simulation"] += 1
            actual = [tuple(s.get(key) for key in fields) for s in clip["samples"]]
            default_count = None if constant_rate else len(actual)
            if (
                actual != samples
                or clip.get("frame_count", default_count) != count
                or str(probe.get("nb_frames", default_count)) != str(count)
            ):
                problems["video samples differ from simulation"] += 1


def _check_solver(sim, recording, ticks, substeps, problems):
    """Public tick rows already supply the final solver state of each interval."""
    hz = recording["solver_hz"]
    count = 0
    if substeps > 1:
        path = sim / "solver.jsonl"
        if not path.is_file():
            problems["missing intermediate solver log"] += 1
        else:
            with path.open() as f:
                for count, line in enumerate(f, 1):
                    tick, offset = divmod(count - 1, substeps - 1)
                    step = tick * substeps + offset + 1
                    try:
                        row = json.loads(line)
                    except ValueError:
                        problems["invalid solver sample"] += 1
                        continue
                    if (
                        not isinstance(row, dict)
                        or row.get("solver_step") != step
                        or row.get("solver_hz") != hz
                        or row.get("tick") != tick
                        or row.get("substep") != offset + 1
                        or row.get("simulated_seconds") != step / hz
                    ):
                        problems["unexpected solver sample"] += 1
    if (
        count != ticks * (substeps - 1)
        or recording.get("solver_rows", count) != count
        or recording.get("solver_steps") != count + ticks
    ):
        problems["solver step count mismatch"] += 1
    return {"solver_hz": hz, "solver_steps": count + ticks, "solver_rows": count}


def verify(sim: Path, result: dict, recording: dict, videos: dict):
    problems = Counter()
    if not recording:
        return {"complete": False, "issues": {"missing final recording or result": 1}}
    if recording.get("recovered"):
        problems["partial recording after simulator exit"] += 1
    if not result:
        problems["missing simulator verdict"] += 1
    sim = sim.resolve()
    hz = recording.get("physics_hz")
    if type(hz) is not int or hz <= 0:
        return {"complete": False, "issues": {"invalid physics rate": 1}}
    # Earlier recordings only stored episode ticks and do not have a solver log.
    substeps = None
    if any(key in recording for key in ("solver_hz", "solver_steps", "solver_rows")):
        solver_hz = recording.get("solver_hz")
        if type(solver_hz) is not int or solver_hz < hz or solver_hz % hz:
            problems["invalid solver rate"] += 1
        else:
            substeps = solver_hz // hz
    ticks = -1
    with (sim / "ticks.jsonl").open() as f:
        for ticks, line in enumerate(f):
            row = json.loads(line)
            if row["tick"] != ticks:
                problems["unexpected physics tick"] += 1
            if substeps and (
                row.get("solver_step") != ticks * substeps
                or row.get("solver_hz") != solver_hz
                or row.get("simulated_seconds") != ticks / hz
            ):
                problems["solver and episode clocks disagree"] += 1
    if (
        ticks < 0
        or recording.get("ticks", ticks) != ticks
        or (result and round(result["simulated_seconds"] * US) != round(ticks * US / hz))
    ):
        problems["tick count differs from simulation duration"] += 1
    solver = _check_solver(sim, recording, ticks, substeps, problems) if substeps else {}
    public_frames = {}
    last_at_tick = {}
    frame_count = 0
    previous_tick = -1
    with (sim / "frames.jsonl").open() as f:
        for number, line in enumerate(f):
            row = json.loads(line)
            tick = row.get("tick")
            if (
                row["frame"] != number
                or type(tick) is not int
                or not 0 <= tick <= ticks
                or tick < previous_tick
            ):
                problems["out of order frame"] += 1
            else:
                # Several observations may be returned while physics is paused.
                last_at_tick[tick] = (number, row["timestamp_ns"])
                previous_tick = tick
            frame_count += 1
            if row["source"] == "public":
                public_frames[row["request_id"]] = number
            if set(row["cameras"]) != set(videos["cameras"]):
                problems["missing camera"] += 1
            for name, path in row["cameras"].items():
                png = (sim / path).resolve()
                if not png.is_relative_to(sim) or not png.is_file():
                    problems["missing frame file"] += 1
                elif hashlib.sha256(png.read_bytes()).hexdigest() != row["sha256"].get(name):
                    problems["frame hash mismatch"] += 1
    if frame_count != recording["frames"]:
        problems["frame count mismatch"] += 1
    if recording.get("video_hz") == FPS and hz % FPS == 0:
        missing = sum(t not in last_at_tick for t in range(0, ticks, hz // FPS))
        if missing:
            problems["missing scheduled camera exposure"] += missing
    received = 0
    with (sim / "requests.jsonl").open() as f:
        for n, line in enumerate(f, 1):
            row = json.loads(line)
            if row["request_id"] != n:
                problems["out of order HTTP request"] += 1
            if (row.get("response") or {}).get("cameras") and (
                n not in public_frames or row.get("frame") != public_frames[n]
            ):
                problems["reply lacks a camera record"] += 1
            if row.get("action_id"):
                received += 1
                if row["action_id"] != received:
                    problems["out of order action"] += 1
    if result and received != result["actions"]:
        problems["action count mismatch"] += 1
    _check_videos(sim, videos, last_at_tick, ticks, hz, problems)
    return {
        "complete": not problems,
        "issues": dict(problems),
        "frames": frame_count,
        "physics_steps": ticks,
        **solver,
        "image_files": frame_count * len(videos["cameras"]),
        "actions": received,
        "videos": videos["file_count"],
    }
