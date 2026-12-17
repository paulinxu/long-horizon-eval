"""Run a local Harbor package with isolated inference and full evidence capture."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import dotenv_values

from recorder.gpu import DEFAULT_MIN_FREE_MIB, DEFAULT_WAIT_SECONDS, reserve_gpu
from recorder.layout import RUNS, create_run, update_index
from recorder.lifecycle import supervise
from recorder.video import FPS

ROOT = Path(__file__).resolve().parent
CODEX = "0.164.0"
CODEX_IMAGE = "robotworld-local/codex:0.164.0-repro"
PROXY_IMAGE = "python:3.11-slim-bookworm"
PROVIDER = "http://inference:8081/v1"


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def hashes(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def package_path(name):
    local = Path(name).expanduser()
    package = (local if local.is_dir() else ROOT / "tasks" / name).resolve()
    for part in ("task.toml", "instruction.md", "environment/Dockerfile"):
        if not (package / part).is_file():
            raise ValueError(
                f"Missing {package / part}. Provide an exported Harbor Docker task directory."
            )
    return package


def stage(package, out, seconds, hz, *, gpu=None, owner=None):
    """Keep the package frozen. Only the copy passed to Harbor gets recording services."""
    original = out / "input"
    shutil.copytree(package, original)
    task = out / "stage" / package.name
    shutil.copytree(original, task)
    env = task / "environment"
    config = tomllib.loads((task / "task.toml").read_text())
    meta = config.get("metadata", {})
    compose_file = env / "docker-compose.yaml"
    compose = yaml.safe_load(compose_file.read_text()) if compose_file.exists() else {}
    services = compose.setdefault("services", {})
    main = services.setdefault("main", {})
    if "inference" in services:
        raise ValueError("This task already uses the reserved Compose service name inference")
    if meta.get("simulator_image") and "simulator" not in services:
        raise ValueError("The workshop package is missing its simulator service")
    workshop = bool(meta.get("simulator_image") and "simulator" in services)
    hooks = out / "hooks"
    hooks.mkdir()
    for filename in ["codex.sh", "provider.py"] + (
        ["simulator.py", "entrypoint.sh"] if workshop else []
    ):
        shutil.copy2(ROOT / "recorder" / filename, hooks / filename)
    # Keep the credential out of Harbor's job, the agent container and every build context.
    (out / "inference").mkdir()
    services["inference"] = {
        "image": PROXY_IMAGE,
        "user": f"{os.getuid()}:{os.getgid()}",
        "entrypoint": ["python", "-u", "/opt/record/provider.py"],
        "environment": {
            "LHE_API_KEY": "${LHE_API_KEY:?Provide a model credential}",
            "LHE_UPSTREAM": "${LHE_UPSTREAM:?Provide the inference gateway}",
        },
        "volumes": [f"{hooks}/provider.py:/opt/record/provider.py:ro", f"{out}/inference:/recordings"],
        "healthcheck": {
            "test": [
                "CMD",
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/healthz',timeout=2)",
            ],
            "interval": "2s",
            "timeout": "4s",
            "retries": 10,
        },
    }
    dependencies = main.get("depends_on", {})
    if isinstance(dependencies, list):
        dependencies = {k: {"condition": "service_started"} for k in dependencies}
    main["depends_on"] = {**dependencies, "inference": {"condition": "service_healthy"}}
    if "networks" in main and "default" not in main["networks"]:
        if isinstance(main["networks"], dict):
            main["networks"]["default"] = {}
        else:
            main["networks"].append("default")
    dockerfile = env / "Dockerfile"
    # The local bundle is an optimization. On other hosts Harbor installs the requested CLI.
    bundled = (
        subprocess.run(
            ["docker", "image", "inspect", CODEX_IMAGE],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )
    if bundled:
        original_dockerfile = dockerfile.read_text()
        dockerfile.write_text(
            f"FROM {CODEX_IMAGE} AS lhe_codex\n"
            + original_dockerfile
            + """
COPY --from=lhe_codex /usr/local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/ /opt/codex/
ENV PATH=/opt/codex/codex-path:/opt/codex/bin:$PATH
"""
        )
        main.setdefault("volumes", []).append(f"{hooks}/codex.sh:/opt/codex/bin-launch/codex:ro")
        dockerfile.write_text(
            dockerfile.read_text()
            + "ENV PATH=/opt/codex/bin-launch:$PATH\n"
            + f"ENV LHE_SECONDS={seconds}\n"
        )
    if workshop:
        for key in ("NO_PROXY", "no_proxy"):
            main.setdefault("environment", {})[key] = "inference,simulator,localhost,127.0.0.1"
        sim = services["simulator"]
        owner = owner or uuid.uuid4().hex
        for service in (main, sim, services["inference"]):
            labels = service.setdefault("labels", {})
            if isinstance(labels, list):
                labels = service["labels"] = {
                    label.partition("=")[0]: label.partition("=")[2] for label in labels
                }
            labels["lhe.owner"] = owner
        sim["labels"]["lhe.run"] = out.name
        if gpu is not None:
            # A reservation must select the same physical GPU in Compose.
            sim.pop("gpus", None)
            resources = sim.setdefault("deploy", {}).setdefault("resources", {})
            resources.setdefault("reservations", {})["devices"] = [
                {"driver": "nvidia", "device_ids": [gpu["uuid"]], "capabilities": ["gpu"]}
            ]
            sim["environment"]["NVIDIA_VISIBLE_DEVICES"] = gpu["uuid"]
            sim["environment"]["LHB_MIN_FREE_GPU_MIB"] = str(gpu["min_free_mib"])
        if sim.get("image") != meta["simulator_image"]:
            raise ValueError("The package and simulator image references disagree")
        # The simulator's wall clock starts before Harbor sets up the agent.
        # Let Harbor own the chosen deadline, including when it exceeds the export's.
        command = sim.get("command", [])
        if isinstance(command, list) and "--wall-timeout" in command:
            index = command.index("--wall-timeout") + 1
            command[index] = str(max(int(command[index]), seconds + 900))
        (out / "simulator").mkdir()
        sim.setdefault("volumes", []).extend(
            [
                f"{hooks}/entrypoint.sh:/opt/benchmark/docker/entrypoint.sh:ro",
                f"{hooks}/simulator.py:/opt/record/simulator.py:ro",
                f"{out}/simulator:/recordings",
            ]
        )
        sim["environment"].update(
            LHE_OUTPUT="/recordings",
            LHB_FAILURE_DIR="/recordings",
            LHE_VIDEO_HZ=str(hz),
            LHE_UID=str(os.getuid()),
            LHE_GID=str(os.getgid()),
        )
        # Harbor copies these files while the main container is still available.
        with (task / "task.toml").open("a") as f:
            f.write(
                '\n[[artifacts]]\nsource = "/work"\ndestination = "workspace"\nexclude = ["__pycache__"]\n'
            )
    compose_file.write_text(yaml.safe_dump(compose, sort_keys=False))
    return task, workshop, bundled


def job_config(task, out, seconds, model, effort):
    config = {
        "model_provider": "recorded",
        "model_providers": {
            "recorded": {
                "name": "Recorded Responses API",
                "base_url": PROVIDER,
                "env_key": "OPENAI_API_KEY",
                "wire_api": "responses",
                "supports_websockets": False,
            }
        },
        "features": {"enable_request_compression": False},
        "developer_instructions": (
            "Give brief progress updates when changing strategy or completing a stage. "
            "In each update, state the relevant observation, what you plan to do next, and why."
        ),
    }
    agent = {
        "name": "codex",
        "model_name": "openai/" + model,
        "override_timeout_sec": seconds,
        "kwargs": {
            "version": CODEX,
            "reasoning_effort": effort,
            "reasoning_summary": "auto",
            "web_search": "disabled",
            "config": config,
        },
    }
    return {
        "job_name": out.name,
        "jobs_dir": str(out / "harbor"),
        "n_attempts": 1,
        "n_concurrent_trials": 1,
        "retry": {"max_retries": 0},
        "agents": [agent],
        "tasks": [{"path": str(task)}],
    }


def launch(args):
    os.umask(0o077)
    package = package_path(args.task)
    spec = tomllib.loads((package / "task.toml").read_text())
    meta = spec.get("metadata", {})
    seconds = round(args.minutes * 60) if args.minutes is not None else int(spec["agent"]["timeout_sec"])
    if seconds < 1:
        raise ValueError("Time limit must be positive")
    if not re.fullmatch("[A-Za-z0-9_.:-]+", args.model):
        raise ValueError("Use a single model id from the configured gateway")
    env = dict(os.environ)
    values = dotenv_values(ROOT / ".env")
    for key in ("CODEX_AUTH_JSON_PATH", "CODEX_FORCE_AUTH_JSON"):
        env.pop(key, None)
    for key, target in [("OPENAI_API_KEY", "LHE_API_KEY"), ("OPENAI_BASE_URL", "LHE_UPSTREAM")]:
        value = env.get(key) or values.get(key)
        if not value:
            raise ValueError("Missing " + key + " in environment or .env")
        env[target] = value
    env.update(OPENAI_API_KEY="local-gateway", OPENAI_BASE_URL=PROVIDER)
    version = subprocess.check_output(["harbor", "--version"], text=True).strip()
    if version != "0.24.0":
        raise ValueError(f"This runner uses Harbor 0.24.0, found {version}")
    if meta.get("simulator_image"):
        for exe in ("ffmpeg", "ffprobe"):
            if not shutil.which(exe):
                raise ValueError("Missing " + exe)
        subprocess.run(
            ["docker", "image", "inspect", meta["simulator_image"]],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            ["docker", "volume", "create", "docker_isaac-kit-cache"],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    reservation = (
        reserve_gpu(args.min_free_gpu_mib, args.gpu_wait_seconds)
        if meta.get("simulator_image")
        else nullcontext()
    )
    with reservation as gpu:
        out, exit_info = execute(args, package, spec, seconds, version, env, gpu)

    # No GPU is needed to encode the videos or verify the recordings.
    from recorder.report import finish

    report_status = finish(out)
    return exit_info["harbor_exit"] or report_status


def execute(args, package, spec, seconds, version, env, gpu):
    meta = spec.get("metadata", {})
    launched_at = datetime.now(timezone.utc)
    task_id = meta.get("task_id") or spec.get("task", {}).get("name") or package.name
    parent = args.output.resolve()
    if parent.is_relative_to(package):
        raise ValueError("Keep output outside the task directory")
    out = create_run(parent, launched_at, task_id, args.model)
    name = out.name
    update_index(out)
    print("Run directory", out, flush=True)
    owner = uuid.uuid4().hex if meta.get("simulator_image") else None
    task, workshop, bundled = stage(package, out, seconds, args.video_hz, gpu=gpu, owner=owner)
    save(out / "job.json", job_config(task, out, seconds, args.model, args.effort))
    run = {
        "name": name,
        "owner": owner,
        "gpu": gpu,
        "task": task_id,
        "version": spec.get("task", {}).get("version"),
        "model": args.model,
        "effort": args.effort,
        "agent_seconds": seconds,
        "simulated_seconds_limit": meta.get("simulated_seconds"),
        "episode_tick_hz": meta.get("episode_tick_hz"),
        "solver_hz": meta.get("solver_hz"),
        "solve_articulation_contact_last": meta.get("solve_articulation_contact_last"),
        "arm_reference_frame_default": meta.get("arm_reference_frame_default", "world")
        if workshop
        else None,
        "seed": meta.get("seed"),
        "harbor_version": version,
        "codex_version": CODEX,
        "local_codex_bundle": bundled,
        "workshop": workshop,
        "cameras": meta.get("cameras", []),
        "video_hz": args.video_hz,
        "video_fps": FPS if workshop else None,
        "video_clock": "simulation",
        "simulator_image": meta.get("simulator_image"),
        "input_sha256": hashes(out / "input"),
        "stage_sha256": hashes(task),
        "hooks_sha256": hashes(out / "hooks"),
        "launched_at": launched_at.isoformat(),
    }
    save(out / "run.json", run)
    return out, supervise(out, env, owner)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", help="Package name under tasks/ or a local Harbor task directory")
    parser.add_argument(
        "--minutes", type=float, help="Agent wall-clock limit in minutes (default from task)"
    )
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--effort", default="high")
    parser.add_argument(
        "--video-hz",
        type=int,
        choices=(0, 1, 2, 4, 5, 10, 20, FPS),
        default=FPS,
        help=f"Camera capture rate in simulated Hz (default {FPS}, 0 for public observations only). "
        f"MP4s always play at {FPS} fps.",
    )
    parser.add_argument(
        "--min-free-gpu-mib",
        type=int,
        default=DEFAULT_MIN_FREE_MIB,
        help="Free GPU memory required before workshop startup (default %(default)s MiB, 0 disables GPU checks and locking)",
    )
    parser.add_argument(
        "--gpu-wait-seconds",
        type=float,
        default=DEFAULT_WAIT_SECONDS,
        help="Maximum preflight wait for a suitable GPU (default %(default)s, 0 checks once)",
    )
    parser.add_argument("--output", type=Path, default=RUNS)
    return parser.parse_args(argv)


if __name__ == "__main__":
    try:
        sys.exit(launch(parse_args()))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
