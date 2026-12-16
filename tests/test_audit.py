import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from recorder.audit import verify


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.sim = Path(folder.name)

    def prepare(self, ticks, frame_ticks, hz=120):
        def write(name, rows):
            (self.sim / name).write_text("".join(json.dumps(row) + "\n" for row in rows))

        write("ticks.jsonl", ({"tick": n} for n in range(ticks + 1)))
        self.frames = []
        requests = []
        for i, tick in enumerate(frame_ticks):
            image = f"frame-{i}.png"
            data = f"pixels {i}".encode()
            (self.sim / image).write_bytes(data)
            self.frames.append(
                {
                    "frame": i,
                    "tick": tick,
                    # Wall time deliberately advances by minutes between observations.
                    "timestamp_ns": 1_700_000_000_000_000_000 + i * 123_000_000_000,
                    "request_id": i + 1,
                    "source": "public",
                    "cameras": {"head": image},
                    "sha256": {"head": sha256(data).hexdigest()},
                }
            )
            requests.append(
                {
                    "request_id": i + 1,
                    "action_id": 1 if ticks and i == len(frame_ticks) - 1 else None,
                    "frame": i,
                    "response": {"cameras": {"head": {}}},
                }
            )
        write("frames.jsonl", self.frames)
        write("requests.jsonl", requests)
        self.result = {"simulated_seconds": ticks / hz, "actions": int(ticks > 0)}
        self.recording = {"physics_hz": hz, "ticks": ticks, "frames": len(frame_ticks)}
        duration = round(ticks * 1_000_000 / hz) / 1_000_000
        self.videos = {
            "clock": "simulation",
            "physics_hz": hz,
            "ticks": ticks,
            "start": 0,
            "end": duration,
            "duration_seconds": duration,
            "cameras": ["head"],
            "file_count": 0,
            "segments": [],
        }

    def sample(self, frame, pts_us, duration_us):
        row = self.frames[frame]
        return {
            "frame": frame,
            "tick": row["tick"],
            "timestamp_ns": row["timestamp_ns"],
            "pts_us": pts_us,
            "duration_us": duration_us,
        }

    def clip(self, offset, duration, *samples):
        path = f"clip-{offset}.mp4"
        (self.sim / path).touch()
        clip = {
            "path": path,
            "offset_seconds": offset,
            "duration_seconds": duration,
            "camera": "head",
            "samples": list(samples),
            "ffprobe": {"verified": True, "duration_ts": round(duration * 1_000_000)},
        }
        self.videos["file_count"] += 1
        self.videos["segments"].append(clip)
        return clip

    def issues(self):
        return verify(self.sim, self.result, self.recording, self.videos)["issues"]

    def constant_clip(self, offset, duration, count, *samples):
        clip = self.clip(offset, duration, *samples)
        clip["frame_count"] = count
        clip["ffprobe"].update(
            time_base="1/30",
            r_frame_rate="30/1",
            avg_frame_rate="30/1",
            nb_frames=str(count),
            duration_ts=count,
            duration_seconds=count / 30,
        )
        return clip

    def test_constant_rate_checks_frame_starts_against_original_ticks(self):
        self.prepare(14, [0, 0, 1, 4, 8, 14])
        self.videos.update(fps=30, frame_count=4, encoded_duration_seconds=4 / 30)
        # The short exposure at tick 1 falls between two frame starts. Tick 8
        # lands exactly on frame 2 even though its rounded timestamp is 66667 us.
        clip = self.constant_clip(
            0, 0.116667, 4,
            dict(self.sample(1, 0, 8333), first_frame=0, frame_count=1),
            dict(self.sample(2, 8333, 25000), first_frame=1, frame_count=0),
            dict(self.sample(3, 33333, 33334), first_frame=1, frame_count=1),
            dict(self.sample(4, 66667, 50000), first_frame=2, frame_count=2),
        )
        self.assertFalse(self.issues())
        # A held frame is valid for sparse footage, but a native 30 Hz
        # recording should also have captured a fresh image at tick 12.
        self.recording["video_hz"] = 30
        self.assertEqual(self.issues(), {"missing scheduled camera exposure": 1})
        del self.recording["video_hz"]
        probe = clip["ffprobe"]
        for row, field, wrong in (
            (self.videos, "fps", 24),
            (self.videos, "frame_count", 3),
            (self.videos, "encoded_duration_seconds", 0.116667),
            (probe, "time_base", "1/120"),
            (probe, "r_frame_rate", "24/1"),
            (probe, "avg_frame_rate", "30000/1001"),
            (probe, "nb_frames", "5"),
            (probe, "duration_ts", 3),
            (probe, "duration_seconds", 0.116667),
            (clip, "frame_count", 3),
            (clip["samples"][1], "frame_count", 1),
            (clip["samples"][3], "first_frame", 3),
        ):
            with self.subTest(field=field):
                original = row[field]
                row[field] = wrong
                self.assertTrue(self.issues())
                row[field] = original

    def test_constant_rate_resets_frame_numbers_at_chunk_boundary(self):
        self.prepare(1201, [0, 1199, 1201], hz=4)
        self.videos.update(fps=30, frame_count=9008, encoded_duration_seconds=9008 / 30)
        self.constant_clip(
            0, 300, 9000,
            dict(self.sample(0, 0, 299750000), first_frame=0, frame_count=8993),
            dict(self.sample(1, 299750000, 250000), first_frame=8993, frame_count=7),
        )
        self.constant_clip(
            300, 0.25, 8, dict(self.sample(1, 0, 250000), first_frame=0, frame_count=8)
        )
        self.assertFalse(self.issues())

    def test_last_duplicate_wins_and_terminal_stays_a_still(self):
        self.prepare(2, [0, 0, 1, 1, 2])
        clip = self.clip(0, 0.016667, self.sample(1, 0, 8333), self.sample(3, 8333, 8334))
        self.assertFalse(self.issues())
        clip["samples"][1] = self.sample(2, 8333, 8334)
        self.assertIn("video samples differ from simulation", self.issues())
        clip["samples"][1] = self.sample(3, 8333, 8334)
        clip["samples"].append(self.sample(4, 16667, 1))
        self.assertIn("video samples differ from simulation", self.issues())
        clip["samples"].pop()
        (self.sim / "frame-4.png").write_bytes(b"changed terminal still")
        self.assertEqual(self.issues(), {"frame hash mismatch": 1})

    def test_duration_and_packet_timing_must_match_simulation(self):
        self.prepare(1, [0, 1])
        clip = self.clip(0, 0.008333, self.sample(0, 0, 8333))
        self.assertFalse(self.issues())
        for key, wrong in (
            ("clock", "wall"),
            ("end", 1),
            ("duration_seconds", 0.008334),
            ("ticks", 2),
            ("physics_hz", 60),
            ("start", 1),
        ):
            with self.subTest(key=key):
                original = self.videos[key]
                self.videos[key] = wrong
                self.assertIn("video clock differs from simulation", self.issues())
                self.videos[key] = original
        clip["ffprobe"]["duration_ts"] = 8334
        self.assertIn("encoded duration differs from simulation", self.issues())
        clip["samples"][0]["duration_us"] = 8332
        self.assertIn("video samples differ from simulation", self.issues())
        self.result["simulated_seconds"] = 10
        self.assertIn("tick count differs from simulation duration", self.issues())

    def test_clip_boundary_carries_latest_earlier_frame(self):
        self.prepare(603, [0, 599, 601, 603], hz=2)
        self.clip(0, 300, self.sample(0, 0, 299_500_000), self.sample(1, 299_500_000, 500_000))
        tail = self.clip(300, 1.5, self.sample(1, 0, 500_000), self.sample(2, 500_000, 1_000_000))
        self.assertFalse(self.issues())
        tail["samples"].pop(0)
        self.assertIn("video samples differ from simulation", self.issues())
        tail["offset_seconds"] = 299
        self.assertIn("timeline coverage", self.issues())
        self.videos["segments"].pop()
        self.assertIn("timeline coverage", self.issues())

    def test_exact_boundary_supersedes_previous_frame(self):
        self.prepare(301, [0, 300, 300, 301], hz=1)
        self.clip(0, 300, self.sample(0, 0, 300_000_000))
        tail = self.clip(300, 1, self.sample(2, 0, 1_000_000))
        self.assertFalse(self.issues())
        tail["samples"] = [self.sample(0, 0, 1_000_000)]
        self.assertIn("video samples differ from simulation", self.issues())

    def test_no_backfill_before_first_image(self):
        self.prepare(2, [1, 2])
        self.clip(0, 0.016667, self.sample(0, 0, 16667))
        self.assertIn("missing initial frame", self.issues())

    def test_zero_duration_has_no_segments(self):
        self.prepare(0, [0, 0])
        self.assertFalse(self.issues())
        self.clip(0, 0)
        self.assertIn("video count mismatch", self.issues())
        self.prepare(1, [0, 1])
        self.videos.update(duration_seconds=0, end=0)
        self.assertIn("timeline coverage", self.issues())

    def test_recovery_checks_png_hashes_without_granting_a_verdict(self):
        self.prepare(1, [0, 1])
        self.clip(0, 0.008333, self.sample(0, 0, 8333))
        self.result = {}
        self.recording["recovered"] = True
        self.assertEqual(
            self.issues(), {"partial recording after simulator exit": 1, "missing simulator verdict": 1}
        )
        (self.sim / "frame-0.png").write_bytes(b"damaged")
        self.assertIn("frame hash mismatch", self.issues())

    def test_solver_coverage_is_independent_of_video_clock(self):
        self.prepare(2, [0, 2])
        self.clip(0, 0.016667, self.sample(0, 0, 16667))
        self.recording.update(solver_hz=240, solver_steps=4, solver_rows=2)

        def sample(step):
            return dict(tick=step // 2, solver_step=step, solver_hz=240, simulated_seconds=step / 240)

        def write(name, rows):
            (self.sim / name).write_text("".join(json.dumps(r) + "\n" for r in rows))

        ticks = [sample(step) for step in (0, 2, 4)]
        write("ticks.jsonl", ticks)
        self.assertIn("missing intermediate solver log", self.issues())
        solver = [{**sample(step), "substep": 1} for step in (1, 3)]
        write("solver.jsonl", solver)
        audit = verify(self.sim, self.result, self.recording, self.videos)
        self.assertTrue(audit["complete"])
        self.assertEqual(
            (audit["physics_steps"], audit["solver_steps"], audit["solver_rows"]), (2, 4, 2)
        )
        write("solver.jsonl", solver[:1])
        self.assertIn("solver step count mismatch", self.issues())
        write("solver.jsonl", reversed(solver))
        self.assertIn("unexpected solver sample", self.issues())
        write("solver.jsonl", [solver[0], {**solver[1], "simulated_seconds": 3 / 120}])
        self.assertIn("unexpected solver sample", self.issues())
        write("solver.jsonl", solver)
        ticks[2]["solver_step"] = 3
        write("ticks.jsonl", ticks)
        self.assertIn("solver and episode clocks disagree", self.issues())
        self.recording["solver_hz"] = 121
        self.assertIn("invalid solver rate", self.issues())

    def test_single_step_and_legacy_runs_need_no_intermediate_log(self):
        self.prepare(0, [0])
        self.assertFalse(self.issues())
        self.recording.update(solver_hz=120, solver_steps=0, solver_rows=0)
        tick = dict(tick=0, solver_step=0, solver_hz=120, simulated_seconds=0)
        (self.sim / "ticks.jsonl").write_text(json.dumps(tick) + "\n")
        self.assertFalse(self.issues())
        self.recording["solver_steps"] = 1
        self.assertIn("solver step count mismatch", self.issues())
