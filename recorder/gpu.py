"""Check local NVIDIA memory and serialize workshop launches per physical GPU."""

import errno
import math
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

DEFAULT_MIN_FREE_MIB = 4900
DEFAULT_WAIT_SECONDS = 300
_PROBE_TIMEOUT = 5
_POLL_SECONDS = 5
_GPU_UUID = re.compile(r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE | re.ASCII)


def _probe(timeout):
    # Keep credentials and any unrelated process environment out of the probe.
    env = {name: os.environ[name] for name in ("PATH", "LD_LIBRARY_PATH") if name in os.environ}
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,uuid,memory.free,memory.total",
                "--format=csv,noheader,nounits",
            ],
            env={**env, "LC_ALL": "C"},
            check=True,
            capture_output=True,
            text=True,
            encoding="ascii",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("nvidia-smi timed out while checking available GPU memory") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"Could not check local GPU memory with nvidia-smi ({exc})") from exc

    devices = []
    for number, line in enumerate(result.stdout.strip().splitlines(), 1):
        fields = [item.strip() for item in line.split(",")]
        if len(fields) != 4 or not _GPU_UUID.fullmatch(fields[1]):
            raise RuntimeError(f"Invalid nvidia-smi GPU data on line {number}")
        numbers = (fields[0], fields[2], fields[3])
        if not all(re.fullmatch("[0-9]{1,10}", field) for field in numbers):
            raise RuntimeError(f"Invalid nvidia-smi memory or index on line {number}")
        index, free, total = map(int, numbers)
        uuid = "GPU-" + fields[1][4:].lower()
        if total == 0 or free > total or any(d["uuid"] == uuid or d["index"] == index for d in devices):
            raise RuntimeError(f"Inconsistent nvidia-smi GPU data on line {number}")
        devices.append(dict(index=index, uuid=uuid, free_mib=free, total_mib=total))
    if not devices:
        raise RuntimeError("nvidia-smi reported no GPUs")
    return sorted(devices, key=lambda d: (-d["free_mib"], d["index"]))


@contextmanager
def reserve_gpu(min_free_mib=DEFAULT_MIN_FREE_MIB, wait_seconds=DEFAULT_WAIT_SECONDS):
    """Yield one GPU's metadata while holding its lock, or None for an explicit bypass.

    A zero wait allows a single probe. The lock coordinates local evaluation
    launchers. Other applications can still consume memory after the check.
    """
    if type(min_free_mib) is not int or min_free_mib < 0:
        raise ValueError("Minimum free GPU memory must be a nonnegative integer in MiB")
    if type(wait_seconds) not in (int, float) or not math.isfinite(wait_seconds) or wait_seconds < 0:
        raise ValueError("GPU wait must be a finite nonnegative number of seconds")
    if min_free_mib == 0:
        yield None
        return

    start = time.monotonic()
    deadline = start + wait_seconds
    remaining = wait_seconds
    while True:
        devices = _probe(min(_PROBE_TIMEOUT, remaining) if remaining else _PROBE_TIMEOUT)
        reasons = []
        for device in devices:
            index = device["index"]
            if device["free_mib"] < min_free_mib:
                reasons.append(f"GPU {index} has {device['free_mib']} of {device['total_mib']} MiB free")
                continue
            # Linux abstract sockets are host-local, require no shared lock
            # directory and disappear when the process holding them exits.
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
                try:
                    lock.bind("\0long-horizon-eval." + device["uuid"])
                except OSError as exc:
                    if exc.errno != errno.EADDRINUSE:
                        raise RuntimeError(f"Cannot reserve GPU {index} ({exc})") from exc
                    reasons.append(f"GPU {index} is reserved by another evaluation")
                    continue
                yield dict(
                    device, min_free_mib=min_free_mib, waited_seconds=round(time.monotonic() - start, 3)
                )
                return

        detail = f"Need {min_free_mib} MiB of free GPU memory. " + ". ".join(reasons)
        if all(d["total_mib"] < min_free_mib for d in devices):
            raise RuntimeError(detail + ". The minimum exceeds the capacity of every GPU")
        left = deadline - time.monotonic()
        if left <= 0:
            break
        if remaining == wait_seconds:
            print(
                f"Waiting up to {wait_seconds:g} seconds for a GPU. {detail}",
                file=sys.stderr,
                flush=True,
            )
        time.sleep(min(left, _POLL_SECONDS, wait_seconds / 2))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
    raise RuntimeError(f"No GPU available within {wait_seconds:g} seconds. {detail}")
