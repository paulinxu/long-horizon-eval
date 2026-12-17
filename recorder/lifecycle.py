"""Run one Harbor job, with bounded cancellation and trial-specific Docker cleanup."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone


def _ids(owner, service=None):
    if not re.fullmatch(r"[0-9a-f]{32}", owner):
        raise ValueError("Missing or malformed evaluation ownership token")
    command = ["docker", "ps", "--no-trunc", "-q", "--filter", "label=lhe.owner=" + owner]
    if service:
        command.extend(["--filter", "label=com.docker.compose.service=" + service])
    output = subprocess.check_output(command, text=True, timeout=10)
    ids = output.split()
    if not all(re.fullmatch(r"[0-9a-f]{64}", item) for item in ids):
        raise ValueError("Unexpected docker ps output")
    return ids


def stop_leftovers(owner):
    """Harbor normally deletes the project. Only stop surviving containers from this invocation."""
    ids = _ids(owner)
    if ids:
        subprocess.run(["docker", "stop", "--time", "10", *ids], timeout=30, capture_output=True)
        remaining = _ids(owner)
        if remaining:
            raise RuntimeError(f"Could not stop trial containers {remaining}")
    return ids


@contextmanager
def _interrupts():
    pending = []

    def request_stop(signum, _frame):
        pending.append(signum)

    handlers = {
        sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    }
    try:
        yield pending
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def _reap(process, grace):
    if process is None or process.poll() is not None:
        return
    # Let Harbor collect artifacts and stop Compose first. A wedged child
    # group must not hold a GPU or a Docker log stream indefinitely.
    for sig, seconds in ((signal.SIGINT, grace), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
        try:
            if sig == signal.SIGINT:
                process.send_signal(sig)
            else:
                os.killpg(process.pid, sig)
            process.wait(timeout=seconds)
            return
        except ProcessLookupError:
            process.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            continue
    raise RuntimeError(f"Could not terminate child process {process.pid}")


def supervise(out, env, owner):
    """Watch a trusted sidecar failure marker and preserve the reason across cancellation."""
    result = {"harbor_exit": None, "stopped_containers": [], "cleanup_errors": []}
    failure = out / "simulator/failure.json"
    harbor = logs = None
    with _interrupts() as pending, (out / "harbor.log").open("x") as log:
        try:
            harbor = subprocess.Popen(
                ["harbor", "run", "-c", str(out / "job.json"), "--yes"],
                env=env,
                cwd=out,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            while harbor.poll() is None:
                if pending or failure.exists():
                    break
                if logs is None and owner:
                    ids = _ids(owner, "simulator")
                    if ids:
                        with (out / "simulator.log").open("xb") as stream:
                            logs = subprocess.Popen(
                                ["docker", "logs", "--timestamps", "--follow", ids[0]],
                                stdout=stream,
                                stderr=subprocess.STDOUT,
                                start_new_session=True,
                            )
                time.sleep(1)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result["launch_error"] = str(exc)
        finally:
            if pending:
                result["interrupted_by"] = signal.Signals(pending[0]).name
            if failure.exists():
                result["simulator_failure"] = True
            for operation, args in (
                (_reap, (harbor, 60)),
                (stop_leftovers, (owner,)),
                (_reap, (logs, 3)),
            ):
                if operation is stop_leftovers and not owner:
                    continue
                try:
                    stopped = operation(*args)
                    if stopped:
                        result["stopped_containers"] = stopped
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    result["cleanup_errors"].append(str(exc))
                    print(f"Trial cleanup failed: {exc}", file=sys.stderr)
            if harbor is not None:
                result["harbor_exit"] = harbor.poll()
            result["finished_at"] = datetime.now(timezone.utc).isoformat()
            (out / "exit.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
