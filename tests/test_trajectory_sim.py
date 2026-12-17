import json
import tempfile
import unittest
from pathlib import Path

from recorder.trajectory_sim import Simulator

STARTS = ["1970-01-01T00:00:01+00:00", "1970-01-01T08:00:02+08:00"]


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.run = Path(temp.name)
        self.sim = self.run / "simulator"
        self.sim.mkdir()

    def record(self, name, rows):
        (self.sim / name).write_text("\n".join(map(json.dumps, rows)) + "\n{partial")

    def test_exchanges_grouped_by_start_in_chronological_order(self):
        rows = [
            dict(timestamp_ns=t, request_id=i, response={"text": "Success ✓"})
            for i, t in enumerate([999_999_999, 1_000_000_000, 1_999_999_999, 2_000_000_000])
        ]
        # Include a readiness probe before the first request and overlapping
        # exchanges written in completion order instead of start order.
        self.record("requests.jsonl", [rows[0], rows[2], rows[3], rows[1]])
        sim = Simulator(self.run, STARTS)
        self.assertEqual(sim.step(1)["exchanges"], [rows[3]])
        self.assertEqual(sim.step(0)["exchanges"], rows[1:3])
        self.assertIsNone(sim.step(0)["frame"])

    def test_last_public_view_without_future_or_internal_frames(self):
        frames = []
        for i, source in enumerate(["public", "internal", "public", "public"]):
            path = f"frames/{i:08d}/head.png"
            (self.sim / path).parent.mkdir(parents=True)
            (self.sim / path).touch()
            frames.append(dict(
                frame=i, timestamp_ns=(i + 1) * 500_000_000, tick=i, source=source,
                cameras={"head": path, "missing": "frames/00000001/left.png", "outside": "../test.png"},
            ))
        (self.run / "test.png").touch()
        self.record("frames.jsonl", frames)
        sim = Simulator(self.run, STARTS)
        self.assertEqual(sim.step(0)["frame"]["cameras"], {"head": "simulator/frames/00000000/head.png"})
        self.assertEqual(sim.step(1)["frame"]["frame"], 3)
        self.assertNotIn("simulator/frames/00000001/head.png", sim.images)
        self.assertEqual(len(sim.images), 3)

    def test_no_simulator_or_missing_start(self):
        missing = Simulator(self.run, STARTS)
        self.assertEqual(missing.step(0), {"frame": None, "source": None, "exchanges": []})
        self.record("requests.jsonl", [dict(timestamp_ns=1_000_000_000, request_id=1)])
        sim = Simulator(self.run, [None, *STARTS])
        self.assertEqual(sim.step(0)["exchanges"], [])
        self.assertEqual(sim.step(1)["exchanges"][0]["request_id"], 1)
