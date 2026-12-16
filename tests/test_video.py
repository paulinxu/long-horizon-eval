"""Check tick-based segment boundaries and decoded camera contents."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from recorder.video import CAMERAS, encode


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class VideoTest(unittest.TestCase):
    start = 1_800_000_000

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="recording test '")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root / "frames.jsonl"
        for color in ("red", "blue"):
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={color}:s=64x48",
                    "-frames:v",
                    "1",
                    "-threads",
                    "1",
                    str(self.root / (color + ".png")),
                ],
                check=True,
            )

    def frame(self, number, tick, color="blue", cameras=CAMERAS, wall=None):
        folder = self.root / "frames" / f"{number:08d}"
        folder.mkdir(parents=True)
        paths = {}
        for camera in cameras:
            file = folder / f"{camera}.png"
            shutil.copyfile(self.root / (color + ".png"), file)
            paths[camera] = str(file.relative_to(self.root))
        row = {
            "frame": number,
            "tick": tick,
            "simulated_seconds": tick / 120,
            "request_id": number + 1,
            "cameras": paths,
            "timestamp_ns": (self.start + (number if wall is None else wall)) * 10**9,
        }
        with self.manifest.open("a") as f:
            print(json.dumps(row), file=f)

    def render(self, ticks, cameras=CAMERAS):
        (self.root / "recording.json").write_text(json.dumps({"ticks": ticks, "physics_hz": 120}))
        return encode(self.root, cameras)

    def assert_clip(self, clip, colors):
        """Read the published MP4 independently of the encoder's timing report."""
        path = self.root / clip["path"]
        probe = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=time_base,r_frame_rate,avg_frame_rate:packet=pts,duration",
                    "-of",
                    "json",
                    str(path),
                ]
            )
        )
        stream = probe["streams"][0]
        self.assertEqual(stream["time_base"], "1/30")
        self.assertEqual(stream["r_frame_rate"], "30/1")
        self.assertEqual(stream["avg_frame_rate"], "30/1")
        self.assertEqual(
            [(p["pts"], p["duration"]) for p in probe["packets"]],
            [(i, 1) for i in range(len(colors))],
        )
        pixels = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(path),
                "-vf",
                "scale=1:1",
                "-fps_mode",
                "passthrough",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        self.assertEqual(len(pixels), 3 * len(colors))
        for i, color in enumerate(colors):
            self.assertGreater(pixels[3 * i + {"red": 0, "blue": 2}[color]], 200, f"frame {i}")

    def test_planning_gaps_and_repeat_observations_do_not_add_time(self):
        self.frame(0, 0, wall=-3)
        self.frame(1, 0, "red", wall=100)
        self.frame(2, 24, wall=400)
        self.frame(3, 24, wall=401)
        self.frame(4, 120, wall=599)
        self.frame(5, 120, wall=630)
        result = self.render(120)
        self.assertTrue(result["complete"], result["errors"])
        self.assertEqual(result["clock"], "simulation")
        self.assertEqual(result["fps"], 30)
        self.assertEqual(result["frame_count"], 150)
        self.assertEqual(result["file_count"], 5)
        self.assertEqual(result["duration_seconds"], 1)
        self.assertEqual(result, json.loads((self.root / "videos/index.json").read_text()))
        for clip in result["segments"]:
            self.assertEqual(clip["frame_count"], 30)
            self.assertEqual([s["frame"] for s in clip["samples"]], [1, 3])
            self.assertEqual([s["duration_us"] for s in clip["samples"]], [200000, 800000])
            self.assertEqual(clip["ffprobe"]["duration_seconds"], 1)
        self.assert_clip(result["segments"][0], ["red"] * 6 + ["blue"] * 24)

    def test_latest_exposure_at_each_frame_start(self):
        # At 120 Hz, output frames start at ticks 0, 4, 8 and 12. Only the
        # first tick of the final frame belongs to the simulated interval.
        for i, tick in enumerate([0, 1, 2, 3, 8, 9, 13]):
            self.frame(i, tick, "blue" if i % 2 else "red", cameras=["head"])
        result = self.render(13, ["head"])
        self.assertTrue(result["complete"], result["errors"])
        self.assertEqual(result["encoded_duration_seconds"], 4 / 30)
        clip = result["segments"][0]
        self.assertEqual(
            [(s["first_frame"], s["frame_count"]) for s in clip["samples"]],
            [(0, 1), (1, 0), (1, 0), (1, 1), (2, 1), (3, 1)],
        )
        self.assert_clip(clip, ["red", "blue", "red", "blue"])

    def test_exact_boundary_partial_and_rebuild(self):
        self.frame(0, 0)
        self.frame(1, 36000, "red")
        self.frame(2, 39135)
        result = self.render(39135)
        self.assertTrue(result["complete"], result["errors"])
        self.assertEqual(result["file_count"], 10)
        for camera in CAMERAS:
            first, second = [s for s in result["segments"] if s["camera"] == camera]
            self.assertEqual(first["ffprobe"]["duration_seconds"], 300)
            self.assertEqual(first["frame_count"], 9000)
            self.assertEqual(second["duration_seconds"], 26.125)
            self.assertEqual(second["frame_count"], 784)
            self.assertEqual(second["ffprobe"]["duration_seconds"], 784 / 30)
            self.assertEqual(second["samples"][0]["tick"], 36000)
        # Replacing a longer video set must remove old chunks.
        self.manifest.write_text("\n".join(self.manifest.read_text().splitlines()[:2]) + "\n")
        result = self.render(36000)
        self.assertEqual(result["file_count"], 5)
        self.assertFalse(list((self.root / "videos").glob("*/0002.mp4")))

    def test_no_exposure_at_boundary_and_fractional_tick(self):
        self.frame(0, 0)
        self.frame(1, 35999, "red")
        self.frame(2, 36002)
        result = self.render(36002, ["head"])
        self.assertTrue(result["complete"], result["errors"])
        first, second = result["segments"]
        self.assertEqual(first["samples"][-1]["duration_us"], 8333)
        self.assertEqual(first["samples"][-1]["frame_count"], 0)
        self.assertEqual(second["samples"][0]["duration_us"], 16667)
        self.assertEqual(second["samples"][0]["frame"], 1)
        self.assertEqual(second["samples"][0]["first_frame"], 0)
        self.assert_clip(second, ["red"])

    def test_zero_motion_keeps_raw_stills(self):
        self.frame(0, 0)
        result = self.render(0)
        self.assertTrue(result["complete"])
        self.assertEqual(result["frame_count"], 0)
        self.assertEqual(result["encoded_duration_seconds"], 0)
        self.assertEqual(result["segments"], [])
        self.assertEqual(len(list((self.root / "frames").rglob("*.png"))), 5)

    def test_recover_prefix_after_crash_never_creates_terminal_record(self):
        from recorder.report import recover_recording

        self.frame(0, 0)
        image = json.loads(self.manifest.read_text())
        self.manifest.write_text(json.dumps({**image, "source": "public"}) + "\n")
        (self.root / "requests.jsonl").write_text('{"request_id":1}\n')
        ticks = self.root / "ticks.jsonl"
        ticks.write_text(
            "".join(json.dumps(dict(tick=t, simulated_seconds=t / 120)) + "\n" for t in range(61))
        )
        recovered = recover_recording(self.root, 120)
        self.assertFalse(recovered["complete"])
        self.assertEqual(recovered["ticks"], 60)
        self.assertEqual(recovered["public_frames"], 1)
        result = encode(self.root, ["head"], recovered_clock=recovered)
        self.assertTrue(result["partial_recording"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["duration_seconds"], 0.5)
        self.assertEqual(result["frame_count"], 15)
        self.assertFalse((self.root / "recording.json").exists())
        self.assertEqual(recover_recording(self.root, 240), {})
        ticks.write_text(ticks.read_text().split("\n", 1)[1])
        self.assertEqual(recover_recording(self.root, 120), {})

    def test_missing_view_does_not_replace_good_videos(self):
        self.frame(0, 0, cameras=["head"])
        self.assertTrue(self.render(1, ["head"])["complete"])
        saved = (self.root / "videos/index.json").read_bytes()
        self.assertFalse(self.render(1, ["head", "left_wrist"])["complete"])
        self.assertEqual((self.root / "videos/index.json").read_bytes(), saved)

    def test_corrupt_and_absent(self):
        self.manifest.write_text("{bad json\n")
        self.assertFalse(self.render(10)["complete"])
        (self.root / "recording.json").unlink()
        self.assertFalse(encode(self.root, CAMERAS)["complete"])
