"""Exercise the offline viewer using disposable local records."""

import json
import tempfile
import unittest
from pathlib import Path

from recorder.viewer import build


class ViewerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def generate(self, summary):
        path = build(self.root, summary)
        self.assertEqual(path, self.root / "index.html")
        page = path.read_text()
        self.assertNotIn("https://", page)
        self.assertNotIn("fetch(", page)
        data = page.split('id="payload">', 1)[1].split("</script>", 1)[0]
        return page, json.loads(data)

    def test_timeline_and_links(self):
        trace = self.root / "events 1.json"
        trace.write_text("{}")
        rows = [
            {"seconds": 5, "kind": "reasoning", "title": "private thoughts", "path": trace.name},
            {"seconds": -1, "kind": "message", "title": "</script><script>unsafe()", "path": "../file"},
        ]
        (self.root / "timeline.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n{broken")
        page, data = self.generate(
            {
                "task": "generic",
                "links": {"Events": trace.name, "Bad": "javascript:bad", "Missing": "does-not-exist"},
            }
        )
        self.assertNotIn("private thoughts", page)
        self.assertNotIn("<script>unsafe()", page)
        self.assertEqual([r[0] for r in data["events"]], [-1, 5])
        self.assertEqual(data["events"][1][2:5], ["Reasoning trace", "events%201.json", None])
        self.assertIsNone(data["events"][0][3])
        self.assertIn("Events", data["links"])
        self.assertNotIn("Missing", data["links"])
        self.assertNotIn("Bad", data["links"])
        self.assertEqual(len(data["warnings"]), 1)
        self.assertEqual(data["chunks"], [])

    def test_camera_index_and_missing_angle(self):
        root = self.root / "simulator/videos"
        (root / "head").mkdir(parents=True)
        (root / "head/0001.mp4").touch()
        parts = [
            dict(
                number=1,
                camera=cam,
                offset_seconds=0,
                duration_seconds=24.1,
                path=f"videos/{cam}/0001.mp4",
                samples=[{"private": "unused data"}],
            )
            for cam in ["head", "oblique"]
        ]
        (root / "index.json").write_text(json.dumps({"segments": parts}))
        page, data = self.generate({"task": "chair", "reward": 0})
        self.assertNotIn("unused data", page)
        self.assertEqual(data["summary"]["reward"], 0)
        self.assertEqual(data["clock"], "agent")
        self.assertEqual(len(data["chunks"]), 1)
        self.assertEqual(data["chunks"][0]["clips"]["head"], ["simulator/videos/head/0001.mp4", 0])
        self.assertEqual(data["chunks"][0]["clips"]["oblique"], [None, 0])
        self.assertTrue(any("oblique" in w for w in data["warnings"]))

    def test_generic_job(self):
        _, data = self.generate({"task": "simple", "status": "failed", "reward": None})
        self.assertFalse(data["chunks"])
        self.assertFalse(data["events"])
        self.assertFalse(data["warnings"])

    def test_shared_simulation_times_stay_in_agent_order(self):
        root = self.root / "simulator/videos"
        root.mkdir(parents=True)
        (root / "head.mp4").touch()
        clip = dict(number=1, camera="head", offset_seconds=0, duration_seconds=7.5,
                    path="videos/head.mp4")
        (root / "index.json").write_text(json.dumps(
            dict(clock="simulation", duration_seconds=7.5, segments=[clip])))
        rows = [
            dict(seconds=110.523, sim_seconds=4.05, kind="usage", title="third"),
            dict(seconds=100, sim_seconds=4.05, kind="model", title="first"),
            dict(seconds=100, sim_seconds=4.05, kind="message", title="second"),
            dict(seconds=140.8, sim_seconds=6.25, kind="robot", title="fourth"),
        ]
        (self.root / "timeline.jsonl").write_text("\n".join(map(json.dumps, rows)))
        _, data = self.generate({"task": "chair", "agent_seconds": 180, "sim_seconds": 7.5})
        self.assertEqual(data["clock"], "simulation")
        self.assertEqual(data["duration_seconds"], 7.5)
        self.assertEqual([e[2] for e in data["events"]], ["first", "second", "third", "fourth"])
        self.assertEqual([e[0] for e in data["events"]], [100, 100, 110.523, 140.8])
        self.assertEqual([e[5] for e in data["events"]], [4.05, 4.05, 4.05, 6.25])

    def test_no_motion_keeps_timeline(self):
        root = self.root / "simulator/videos"
        root.mkdir(parents=True)
        (root / "index.json").write_text(json.dumps(
            dict(clock="simulation", duration_seconds=0, segments=[])))
        (self.root / "timeline.jsonl").write_text(json.dumps(
            dict(seconds=11.567, sim_seconds=0, kind="message", title="No movement")))
        _, data = self.generate({"sim_seconds": 0})
        self.assertEqual(data["clock"], "simulation")
        self.assertEqual(data["duration_seconds"], 0)
        self.assertFalse(data["chunks"])
        self.assertEqual(data["events"][0][5], 0)
        self.assertFalse(data["warnings"])
