"""Correlate public simulator evidence with model requests by wall time.

A script can consume an HTTP reply without sending it to the model. These
records are deliberately separate from the model's actual input.
"""

import json
import re
from bisect import bisect_right
from datetime import datetime
from pathlib import Path


def _ns(stamp):
    try:
        return round(datetime.fromisoformat(stamp).timestamp() * 1_000_000) * 1000
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _records(path):
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        return
    with path.open("rb") as stream:
        offset = 0
        for line in stream:
            try:
                row = json.loads(line)
                if isinstance(row, dict) and isinstance(row.get("timestamp_ns"), int):
                    yield offset, row
            except ValueError:
                pass  # A recording may end mid-row.
            offset += len(line)


def _cameras(sim, row):
    paths = row.get("cameras")
    if not isinstance(paths, dict):
        return {}
    cameras = {}
    for name, path in paths.items():
        if not isinstance(path, str) or not re.fullmatch(r"frames/\d+/[\w-]+\.png", path):
            continue
        file = sim / path
        if file.is_file() and not file.is_symlink() and not file.parent.is_symlink():
            cameras[name] = "simulator/" + path
    return cameras


class Simulator:
    def __init__(self, run: Path, starts: list[str]):
        sim = run / "simulator"
        self._requests = sim / "requests.jsonl"
        self._steps = [[] for _ in starts]
        self._starts = [_ns(start) for start in starts]
        order = sorted((t, i) for i, t in enumerate(self._starts) if t is not None)
        times = [t for t, _ in order]

        # Keep only offsets for large HTTP bodies. A tool may make hundreds
        # of exchanges during one step, and several runs may be open at once.
        self.source = None
        for offset, row in _records(self._requests):
            self.source = "requests"
            stamp = row["timestamp_ns"]
            pos = bisect_right(times, stamp) - 1
            if pos >= 0:
                self._steps[order[pos][1]].append((stamp, offset))

        self.images = set()
        self._frames = []
        if (sim / "frames").is_symlink():
            return
        for _, row in _records(sim / "frames.jsonl"):
            if row.get("source") != "public":
                continue
            cameras = _cameras(sim, row)
            if cameras:
                self.images.update(cameras.values())
                frame = {k: row.get(k) for k in ("frame", "tick", "simulated_seconds")}
                self._frames.append((row["timestamp_ns"], dict(frame, cameras=cameras)))
        self._frames.sort(key=lambda item: item[0])

    def step(self, index: int) -> dict:
        """Return the last public view at start and exchanges begun before the next step."""
        stamp = self._starts[index]
        pos = 0 if stamp is None else bisect_right(self._frames, stamp, key=lambda item: item[0])
        frame = self._frames[pos - 1][1] if pos else None
        exchanges = []
        if self._steps[index]:
            with self._requests.open("rb") as stream:
                for _, offset in sorted(self._steps[index]):
                    stream.seek(offset)
                    exchanges.append(json.loads(stream.readline()))
        return dict(source=self.source, frame=frame, exchanges=exchanges)
