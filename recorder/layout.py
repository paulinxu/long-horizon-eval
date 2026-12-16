"""Chronological run folders and their matching archives."""

import re
from datetime import datetime
from itertools import count
from pathlib import Path
from zoneinfo import ZoneInfo

OUTPUTS = Path(__file__).resolve().parents[1] / "outputs"
RUNS = OUTPUTS / "runs"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def run_name(launched_at: datetime, task: str, model: str) -> str:
    stamp = launched_at.astimezone(SHANGHAI).strftime("%Y-%m-%d_%H-%M-%S")
    labels = re.sub(r"[^a-zA-Z0-9._-]+", "-", f"{task}_{model}")
    return f"{stamp}_{labels}"


def create_run(parent: Path, launched_at: datetime, task: str, model: str) -> Path:
    name = run_name(launched_at, task, model)
    # Reserve the name atomically, even for concurrent starts in the same second.
    for number in count(1):
        folder = parent / (name if number == 1 else f"{name}_{number:02d}")
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            continue


def archive_path(folder: Path) -> Path:
    # Keep custom output directories self-contained.
    parent = OUTPUTS / "archives" if folder.parent == RUNS else folder.parent
    return parent / f"{folder.name}.zip"


def update_index(folder: Path):
    """Link existing reports in launch order without editing the original run records."""
    if folder.parent != RUNS:
        return
    lines = [
        "# Evaluation runs",
        "",
        "Oldest first, using Shanghai launch time (UTC+8).",
        "",
        "| Run | Report | Downloads |",
        "| --- | --- | --- |",
    ]
    for run in sorted(RUNS.iterdir()):
        if not run.is_dir() or not re.fullmatch(r"\d{4}-\d\d-\d\d_[\w.-]+", run.name):
            continue
        reports = [
            f"[{label}](runs/{run.name}/{file})"
            for label, file in (
                ("Replay", "index.html"),
                ("Report", "README.md"),
                ("PDF", "Chair-run.pdf"),
                ("Summary", "summary.json"),
            )
            if (run / file).is_file()
        ]
        downloads = [
            f"[{label}](archives/{run.name}{suffix})"
            for label, suffix in (("Full ZIP", ".zip"), ("Videos", "-videos.zip"))
            if (OUTPUTS / "archives" / (run.name + suffix)).is_file()
        ]
        lines.append(
            f"| [{run.name}](runs/{run.name}/) | {' · '.join(reports)} | {' · '.join(downloads)} |"
        )
    (OUTPUTS / "index.md").write_text("\n".join(lines) + "\n")
