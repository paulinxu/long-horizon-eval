import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from recorder.archive import video_archive


class VideoExportTest(unittest.TestCase):
    def test_only_approved_simulation_segments_export(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            videos = folder / "simulator/videos"
            (videos / "head").mkdir(parents=True)
            dest = folder / "clips.zip"
            clip = videos / "head/0001.mp4"
            clip.write_bytes(b"sim")
            (videos / "head/0002.mp4").write_bytes(b"old")
            index = {
                "clock": "simulation",
                "complete": True,
                "file_count": 1,
                "segments": [{"path": "videos/head/0001.mp4", "ffprobe": {"verified": True}}],
            }
            (videos / "index.json").write_text(json.dumps(index))
            video_archive(folder, dest)
            with ZipFile(dest) as z:
                self.assertEqual(z.namelist(), ["head/0001.mp4"])
                self.assertEqual(z.read("head/0001.mp4"), b"sim")
            del index["clock"]
            (videos / "index.json").write_text(json.dumps(index))
            with self.assertRaisesRegex(ValueError, "Rebuild"):
                video_archive(folder, dest)
