"""GPU scheduling checks with synthetic NVIDIA telemetry. No hardware needed."""

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from recorder.gpu import reserve_gpu

FIRST = f"GPU-{uuid4()}"
SECOND = f"GPU-{uuid4()}"


def result(free, total=16384):
    return SimpleNamespace(stdout=f"0, {FIRST}, {free}, {total}\n")


class GpuTest(unittest.TestCase):
    def test_override_skips_probe_and_lock(self):
        with patch("recorder.gpu.subprocess.run") as run, patch("recorder.gpu.socket.socket") as lock:
            with reserve_gpu(min_free_mib=0) as choice:
                self.assertIsNone(choice)
            run.assert_not_called()
            lock.assert_not_called()

    def test_invalid_limits_fail_before_probing(self):
        for minimum, wait in [
            (-1, 0),
            (False, 1),
            (1.5, 1),
            (1, -1),
            (1, float("nan")),
            (1, float("inf")),
        ]:
            with self.subTest(minimum=minimum, wait=wait), self.assertRaises(ValueError):
                with reserve_gpu(minimum, wait):
                    self.fail()

    @patch.dict(os.environ, OPENAI_API_KEY="not-a-real-key", LHE_API_KEY="not-a-real-key")
    @patch("recorder.gpu.subprocess.run", return_value=result(4900))
    def test_threshold_and_probe_environment(self, run):
        with reserve_gpu(wait_seconds=0) as choice:
            self.assertEqual(choice["uuid"], FIRST)
            self.assertEqual(choice["index"], 0)
            self.assertEqual(choice["min_free_mib"], 4900)
            self.assertEqual(choice["free_mib"], 4900)
            self.assertEqual(choice["total_mib"], 16384)
        self.assertEqual(run.call_count, 1)
        args, kwargs = run.call_args
        self.assertEqual(args[0][0], "nvidia-smi")
        self.assertNotIn("not-a-real-key", str(kwargs))
        self.assertFalse(kwargs.get("shell"))
        self.assertTrue(kwargs["check"])
        self.assertGreater(kwargs["timeout"], 0)

    @patch("recorder.gpu.subprocess.run")
    def test_failed_probes_are_not_admissions(self, run):
        for error in (
            FileNotFoundError("nvidia-smi"),
            subprocess.CalledProcessError(1, "nvidia-smi"),
            subprocess.TimeoutExpired("nvidia-smi", 5),
        ):
            run.side_effect = error
            with self.subTest(error=error), self.assertRaisesRegex(RuntimeError, "nvidia-smi"):
                with reserve_gpu():
                    self.fail()

    @patch("recorder.gpu.subprocess.run")
    def test_inconsistent_or_unparseable_data_blocks_launch(self, run):
        valid = result(5000).stdout
        for text in (
            "",
            "No devices were found",
            result("[N/A]").stdout,
            result(-1).stdout,
            result("5_000").stdout,
            result(20000).stdout,
            result(0, 0).stdout,
            valid.replace(FIRST, "unknown"),
            valid + f"0, {SECOND}, 4900, 16384",
            valid + f"1, {FIRST.upper()}, 4900, 16384",
            valid + "malformed",
        ):
            run.return_value.stdout = text
            with self.subTest(text=text), self.assertRaisesRegex(RuntimeError, "nvidia-smi"):
                with reserve_gpu():
                    self.fail()

    @patch("recorder.gpu.subprocess.run", return_value=result(4899))
    def test_no_wait_reports_free_and_required_memory(self, run):
        with self.assertRaisesRegex(RuntimeError, "4900 MiB.*4899"):
            with reserve_gpu(wait_seconds=0):
                self.fail()
        self.assertEqual(run.call_count, 1)

    @patch("recorder.gpu.subprocess.run", return_value=result(1300, 2048))
    def test_impossible_request_fails_immediately(self, run):
        with self.assertRaisesRegex(RuntimeError, "capacity"):
            with reserve_gpu():
                self.fail()
        self.assertEqual(run.call_count, 1)

    @patch("recorder.gpu.subprocess.run", side_effect=[result(2000), result(5400)])
    @patch("recorder.gpu.time")
    def test_wait_rechecks_memory(self, clock, run):
        clock.monotonic.side_effect = [5, 5, 10, 10]
        output = io.StringIO()
        with redirect_stderr(output), reserve_gpu(wait_seconds=30) as choice:
            self.assertEqual(choice["waited_seconds"], 5)
            self.assertEqual(choice["free_mib"], 5400)
        self.assertIn("Waiting", output.getvalue())
        self.assertEqual(run.call_count, 2)
        clock.sleep.assert_called_once_with(5)

    @patch("recorder.gpu.subprocess.run", return_value=result(2000))
    @patch("recorder.gpu.time")
    def test_short_wait_honors_deadline(self, clock, run):
        clock.monotonic.side_effect = [0, 0, 1, 1.25, 2]
        with redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, "within 2 seconds"):
            with reserve_gpu(wait_seconds=2):
                self.fail()
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.kwargs["timeout"], 1)
        self.assertEqual(clock.sleep.call_args.args, (0.75,))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux abstract socket locks")
    @patch("recorder.gpu.subprocess.run")
    def test_prefers_free_memory_then_falls_back_when_busy(self, run):
        run.return_value.stdout = result(4900).stdout + f"1, {SECOND}, 9000, 16384"
        with reserve_gpu() as preferred:
            self.assertEqual(preferred["uuid"], SECOND)
            with reserve_gpu() as fallback:
                self.assertEqual(fallback["uuid"], FIRST)
                with self.assertRaisesRegex(RuntimeError, "reserved"):
                    with reserve_gpu(wait_seconds=0):
                        self.fail()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux abstract socket locks")
    def test_cross_process_lock_and_release_on_exception(self):
        gpu = dict(uuid=FIRST, index=0, free_mib=16384, total_mib=16384)
        child = f"""
from unittest.mock import patch
from recorder.gpu import reserve_gpu
with patch('recorder.gpu._probe', return_value=[{gpu!r}]):
    try:
        with reserve_gpu(wait_seconds=0):
            raise AssertionError('Duplicate admission')
    except RuntimeError as exc:
        assert 'reserved' in str(exc), exc
"""
        with patch("recorder.gpu._probe", return_value=[gpu]):
            with self.assertRaisesRegex(OSError, "trial interrupted"):
                with reserve_gpu():
                    subprocess.run([sys.executable, "-B", "-c", child], check=True, timeout=10)
                    raise OSError("trial interrupted")
            with reserve_gpu(wait_seconds=0) as next_trial:
                self.assertEqual(next_trial["uuid"], FIRST)
