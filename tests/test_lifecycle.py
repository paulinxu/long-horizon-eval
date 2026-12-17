"""Test cancellation with disposable subprocesses and mocked Docker discovery."""

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from recorder import lifecycle, report

OWNER = "1" * 32
CID = "a" * 64


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.out = Path(root.name)
        (self.out / "simulator").mkdir()

    def test_cleanup_uses_only_exact_owner_token(self):
        with (
            patch("subprocess.check_output", side_effect=[CID + "\n", ""]) as query,
            patch("subprocess.run") as stop,
        ):
            self.assertEqual(lifecycle.stop_leftovers(OWNER), [CID])
            self.assertEqual(query.call_count, 2)
            self.assertIn("label=lhe.owner=" + OWNER, query.call_args.args[0])
            self.assertEqual(stop.call_args.args[0], ["docker", "stop", "--time", "10", CID])

    def test_unsafe_or_unresolved_cleanup_never_falls_back_to_a_broader_filter(self):
        with (
            patch("subprocess.check_output", return_value="other-container"),
            patch("subprocess.run") as stop,
        ):
            for token in ("", "abc", OWNER):
                with self.assertRaises(ValueError):
                    lifecycle.stop_leftovers(token)
            stop.assert_not_called()
        with patch("subprocess.check_output", return_value=CID), patch("subprocess.run"):
            with self.assertRaisesRegex(RuntimeError, "Could not stop"):
                lifecycle.stop_leftovers(OWNER)

    def test_host_signal_is_forwarded_and_the_child_is_reaped(self):
        # The test runner must not receive the signal sent to the launcher.
        fake = self.out / "harbor"
        fake.write_text(
            f"#!{sys.executable}\n"
            "import pathlib,signal,sys\n"
            "def stop(*args):\n"
            "    pathlib.Path('collected').touch()\n"
            "    sys.exit(130)\n"
            "signal.signal(signal.SIGINT,stop)\n"
            "pathlib.Path('ready').touch()\n"
            "signal.pause()\n"
        )
        fake.chmod(0o700)
        code = """import os,sys
from pathlib import Path
from recorder.lifecycle import supervise
supervise(Path(sys.argv[1]), dict(os.environ), None)
"""
        env = dict(os.environ, PATH=str(self.out) + os.pathsep + os.environ["PATH"])
        with subprocess.Popen([sys.executable, "-c", code, str(self.out)], env=env) as proc:
            try:
                deadline = time.monotonic() + 5
                while not (self.out / "ready").exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue((self.out / "ready").exists())
                proc.send_signal(signal.SIGTERM)
                self.assertEqual(proc.wait(timeout=6), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
        result = json.loads((self.out / "exit.json").read_text())
        self.assertEqual(result["interrupted_by"], "SIGTERM")
        self.assertEqual(result["harbor_exit"], 130)
        self.assertTrue((self.out / "collected").exists())

    def test_simulator_failure_cancels_harbor_and_preserves_reason(self):
        (self.out / "simulator/failure.json").write_text('{"reason":"rendering_failed"}')
        with patch("subprocess.Popen") as popen, patch("recorder.lifecycle.stop_leftovers") as cleanup:
            proc = popen.return_value
            proc.poll.side_effect = [None, None, 130]
            cleanup.return_value = []
            state = lifecycle.supervise(self.out, {}, OWNER)
            proc.send_signal.assert_called_once_with(signal.SIGINT)
            cleanup.assert_called_once_with(OWNER)
            self.assertTrue(state["simulator_failure"])
            self.assertEqual(report.execution_failure(self.out, state), "rendering_failed")

    def test_setup_failure_produces_an_unscored_report_without_agent_data(self):
        (self.out / "run.json").write_text(
            json.dumps(dict(name="trial", task="chair", model="test", agent_seconds=600))
        )
        (self.out / "exit.json").write_text('{"simulator_failure":true,"harbor_exit":1}')
        (self.out / "simulator/failure.json").write_text('{"reason":"insufficient_gpu_memory"}')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(report.finish(self.out), 1)
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertIsNone(summary["reward"])
        self.assertFalse(summary["score_eligible"])
        self.assertEqual(summary["reason"], "insufficient_gpu_memory")
        self.assertTrue((self.out / "index.html").is_file())

    def test_legacy_camera_incident_overrides_collected_zero_but_normal_timeout_counts(self):
        (self.out / "run.json").write_text(
            json.dumps(
                dict(
                    name="trial",
                    task="lamp",
                    model="test",
                    effort="high",
                    seed=0,
                    agent_seconds=60,
                    workshop=True,
                    version="1",
                    cameras=["head"],
                )
            )
        )
        job = self.out / "harbor/trial/lamp"
        (job / "artifacts/simulator").mkdir(parents=True)
        (job / "agent").mkdir()
        (job / "agent/trajectory.json").write_text("{}")
        (job / "artifacts/simulator/reward.json").write_text('{"reward":0}')
        (job / "artifacts/simulator/result.json").write_text(
            '{"status":"failed","valid_run":true,"actions":0}'
        )
        (self.out / "simulator/recording.json").write_text('{"requests":0,"complete":true}')
        (self.out / "simulator/ticks.jsonl").touch()
        (job / "result.json").write_text(
            json.dumps(
                dict(
                    agent_execution=dict(
                        started_at="2026-01-01T00:00:00Z", finished_at="2026-01-01T00:01:01Z"
                    ),
                    verifier_result=dict(rewards={"reward": 0}),
                    exception_info=dict(exception_type="AgentTimeoutError"),
                )
            )
        )
        request = dict(path="/v1/responses", status=200, response_status="completed", model="test")
        with (
            patch.object(report, "model_evidence", return_value=([request], 0)),
            patch.object(report, "agent_evidence", return_value=(0, 0, {"input_tokens": 1}, [])),
            patch.object(report, "encode", return_value={"complete": True}),
            patch.object(report, "verify", return_value={"complete": True}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(report.finish(self.out), 0)
            scored = report.load(self.out / "summary.json")
            self.assertTrue(scored["score_eligible"])
            self.assertEqual(scored["reward"], 0)
            (self.out / "simulator.log").write_text(
                "[Error] [omni.rtx] VkResult: ERROR_OUT_OF_DEVICE_MEMORY\n"
            )
            self.assertEqual(report.finish(self.out), 1)
            invalid = report.load(self.out / "summary.json")
            self.assertFalse(invalid["score_eligible"])
            self.assertIsNone(invalid["reward"])
            self.assertEqual(invalid["harbor_reward"], 0)
            self.assertEqual(invalid["reason"], "gpu_memory_exhausted")
