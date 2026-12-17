import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import run
from recorder.report import model_evidence, simulation_evidence


class RunnerTest(unittest.TestCase):
    def test_gpu_policy_defaults_and_opt_out(self):
        args = run.parse_args(["lamp"])
        self.assertEqual((args.min_free_gpu_mib, args.gpu_wait_seconds), (4900, 300))
        args = run.parse_args(["lamp", "--min-free-gpu-mib", "0", "--gpu-wait-seconds", "0"])
        self.assertEqual((args.min_free_gpu_mib, args.gpu_wait_seconds), (0, 0))

    @patch("run.subprocess.run")
    def test_workshop_reserves_one_gpu_and_labels_only_its_services(self, docker):
        gpu = {"uuid": "GPU-33333333-4444-5555-6666-777777777777", "min_free_mib": 4900}
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            task, _, _ = run.stage(run.package_path("chair"), out, 600, 30, gpu=gpu, owner="1" * 32)
            services = yaml.safe_load((task / "environment/docker-compose.yaml").read_text())["services"]
            for service in ("main", "simulator", "inference"):
                self.assertEqual(services[service]["labels"]["lhe.owner"], "1" * 32)
            sim = services["simulator"]
            self.assertNotIn("gpus", sim)
            self.assertEqual(
                sim["deploy"]["resources"]["reservations"]["devices"],
                [{"driver": "nvidia", "device_ids": [gpu["uuid"]], "capabilities": ["gpu"]}],
            )
            self.assertEqual(sim["environment"]["NVIDIA_VISIBLE_DEVICES"], gpu["uuid"])
            self.assertEqual(sim["environment"]["LHB_MIN_FREE_GPU_MIB"], "4900")
            self.assertEqual(sim["environment"]["LHB_FAILURE_DIR"], "/recordings")
            self.assertNotIn("LHB_FAILURE_DIR", services["main"]["environment"])

    def test_video_capture_rate_defaults_to_30_and_allows_overrides(self):
        self.assertEqual(run.parse_args(["chair"]).video_hz, 30)
        for hz in (0, 5, 30):
            with self.subTest(hz=hz):
                self.assertEqual(run.parse_args(["lamp", "--video-hz", str(hz)]).video_hz, hz)

    @patch("run.subprocess.run")
    def test_long_budget_reaches_each_workshop_simulator(self, docker):
        docker.return_value.returncode = 0
        for name in ("chair", "lamp", "desktop_pc"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                out = Path(temp)
                package = run.package_path(name)
                task, _, _ = run.stage(package, out, 14400, run.parse_args([name]).video_hz)
                services = yaml.safe_load((task / "environment/docker-compose.yaml").read_text())[
                    "services"
                ]
                command = services["simulator"]["command"]
                self.assertEqual(int(command[command.index("--wall-timeout") + 1]), 15300)
                self.assertEqual(services["simulator"]["environment"]["LHE_VIDEO_HZ"], "30")
                self.assertEqual(run.hashes(out / "input"), run.hashes(package))
                self.assertEqual(
                    run.job_config(task, out, 14400, "deepseek-flash", "high")["agents"][0][
                        "override_timeout_sec"
                    ],
                    14400,
                )

    @patch("run.subprocess.run")
    def test_stage_preserves_export_and_excludes_credential(self, docker):
        docker.return_value.returncode = 0
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            package = run.package_path("chair")
            original = run.hashes(package)
            task, workshop, bundled = run.stage(package, out, 600, 5)
            self.assertTrue(workshop and bundled)
            self.assertEqual(original, run.hashes(out / "input"))
            self.assertEqual(original, run.hashes(package))
            config = run.job_config(task, out, 600, "deepseek-flash", "high")
            self.assertEqual(config["agents"][0]["override_timeout_sec"], 600)
            devices = yaml.safe_load((task / "environment/docker-compose.yaml").read_text())["services"]
            self.assertNotIn("LHE_API_KEY", json.dumps(devices["main"]))
            self.assertIn("inference", devices["main"]["environment"]["NO_PROXY"])
            self.assertIn("LHE_API_KEY", devices["inference"]["environment"])
            self.assertNotIn("LHE_API_KEY", json.dumps(config))
            self.assertNotIn("LHE_API_KEY", json.dumps(devices["simulator"]))
            self.assertEqual(
                tomllib.loads((package / "task.toml").read_text())["verifier"],
                tomllib.loads((task / "task.toml").read_text())["verifier"],
            )
            self.assertEqual(run.hashes(package / "tests"), run.hashes(task / "tests"))

    @patch("run.subprocess.run")
    def test_ordinary_docker_task_from_elsewhere(self, docker):
        docker.return_value.returncode = 1
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "example"
            (package / "environment").mkdir(parents=True)
            (package / "environment/Dockerfile").write_text("FROM python:3.11\n")
            (package / "instruction.md").write_text("List files")
            (package / "task.toml").write_text("[agent]\ntimeout_sec=123")
            out = Path(temp) / "isolated"
            task, workshop, bundled = run.stage(run.package_path(str(package)), out, 123, 0)
            self.assertFalse(workshop or bundled)
            self.assertFalse((out / "simulator").exists())
            self.assertEqual((task / "instruction.md").read_text(), "List files")

    def test_unfinished_provider_call_and_reasoning(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            folder = out / "inference/provider/run"
            folder.mkdir(parents=True)
            stamp = "2026-01-01T00:00:00+00:00"
            (folder / "metadata.json").write_text(
                json.dumps(
                    dict(
                        request_id="run",
                        method="POST",
                        path="/v1/responses",
                        state="in_progress",
                        started_at=stamp,
                    )
                )
            )
            (folder / "events.jsonl").write_text(
                json.dumps(
                    dict(
                        ts=stamp,
                        data=dict(
                            type="response.reasoning_summary_text.done", text="Inspect the frame."
                        ),
                    )
                )
                + "\n"
            )
            entries, count = model_evidence(out, lambda *args: None)
            self.assertEqual(count, 1)
            self.assertEqual(entries[0]["state"], "in_progress")
            self.assertEqual(
                json.loads((out / "reasoning.jsonl").read_text())["text"], "Inspect the frame."
            )

    def test_robot_events_keep_rejections_separate(self):
        with tempfile.TemporaryDirectory() as temp:
            sim = Path(temp) / "simulator"
            sim.mkdir()
            row = dict(
                method="POST",
                path="/v1/act",
                tick=120,
                request_id=2,
                action_id=1,
                status=200,
                start_tick=0,
                timestamp_ns=1000,
                end_ns=1200,
                simulated_seconds=1,
            )
            rows = [{**row, "request_id": 1, "action_id": None, "status": 400}, row]
            (sim / "requests.jsonl").write_text("".join(json.dumps(v) + "\n" for v in rows))
            self.assertEqual(simulation_evidence(sim, lambda *args: None), (2, 1))
            import csv

            with (sim.parent / "actions.csv").open() as f:
                self.assertEqual(next(csv.DictReader(f))["left_arm_reference_frame"], "world")
            row["request"] = {"left_arm": {"reference_frame": "world"}, "right_arm": {}}
            (sim / "requests.jsonl").write_text(json.dumps(row) + "\n")
            simulation_evidence(sim, lambda *args: None, "base")
            with (sim.parent / "actions.csv").open() as f:
                result = next(csv.DictReader(f))
                self.assertEqual(result["left_arm_reference_frame"], "world")
                self.assertEqual(result["right_arm_reference_frame"], "base")


class UsageTest(unittest.TestCase):
    def test_timeout_keeps_last_response_usage_and_unanswered_tool(self):
        from recorder.report import agent_evidence

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            sessions = out / "agent/sessions"
            sessions.mkdir(parents=True)
            records = [
                ("token_usage_record", {"response_id": "r1", "usage": {"input_tokens": 1}}),
                (
                    "event_msg",
                    {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 1}}},
                ),
                ("response_item", {"type": "function_call", "call_id": "unfinished", "arguments": "{}"}),
                ("token_usage_record", {"response_id": "r2", "usage": {"input_tokens": 2}}),
            ]
            (sessions / "run.jsonl").write_text(
                "".join(
                    json.dumps({"timestamp": "2026-01-01T00:00:00Z", "type": t, "payload": p}) + "\n"
                    for t, p in records
                )
            )
            count, _, usage, missing = agent_evidence(out, out, lambda *args: None)
            self.assertEqual((count, usage["input_tokens"], missing), (1, 3, ["unfinished"]))


class SimulationTimelineTest(unittest.TestCase):
    def test_event_time_stays_fixed_while_physics_is_paused(self):
        from recorder.report import iso, map_simulation_time

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steps = [
                {"timestamp_ns": second * 10**9, "tick": tick}
                for tick, second in enumerate([1, 25, 26, 550])
            ]
            (root / "ticks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in steps))
            events = [{"time": iso(second)} for second in (0, 2, 25, 26, 100, 540, 550, 610)]
            map_simulation_time(events, root, 120)
            self.assertEqual([e["tick"] for e in events], [0, 0, 1, 2, 2, 2, 3, 3])
            self.assertEqual(events[-1]["sim_seconds"], 0.025)
