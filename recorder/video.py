"""Encode synchronized constant 30 fps MP4s on the simulator's physics clock."""

import argparse
import json
import re
import subprocess
import tempfile
from bisect import bisect_right
from pathlib import Path

CAMERAS = ["overhead", "oblique", "head", "left_wrist", "right_wrist"]
FPS = 30
US = 1_000_000
CHUNK_SECONDS = 300


def _run(*command):
    proc = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if proc.returncode or proc.stderr.strip():
        raise ValueError(f"{command[0]}: {proc.stderr.strip()[-1000:] or proc.returncode}")
    return proc.stdout


def _frames_before(tick, hz):
    """Count frame starts strictly before this tick, including a partial final frame."""
    return (tick * FPS + hz - 1) // hz


def _write_clip(dest, sources, samples):
    """Hold each exposure for its output frames and verify every MP4 packet."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        listing = Path(td) / "images.ffconcat"
        temp = Path(td) / "clip.mp4"
        count = sum(s["frame_count"] for s in samples)
        if count <= 0:
            raise ValueError("No output frames for clip")
        with listing.open("w", encoding="utf-8") as stream:
            stream.write("ffconcat version 1.0\n")
            for path, sample in zip(sources, samples, strict=True):
                if not sample["frame_count"]:
                    continue
                escaped = str(path).replace("'", "'\\''")
                image = f"file '{escaped}'\noption framerate {FPS}\n"
                stream.write(image)
                # Round boundaries, not individual durations, so the concat
                # demuxer's microsecond clock never accumulates rounding error.
                first = sample["first_frame"]
                end = first + sample["frame_count"]
                us = round(end * US / FPS) - round(first * US / FPS)
                stream.write(f"duration {us / US:.6f}\n")
            # Concat places the next image at the end of the previous hold.
            # Supply that endpoint for the fps filter, then trim it off.
            stream.write(image)
        _run(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-f",
            "concat",
            "-safe",
            "0",
            "-protocol_whitelist",
            "file",
            "-i",
            str(listing),
            "-vf",
            f"fps={FPS}",
            "-fps_mode",
            "cfr",
            "-frames:v",
            str(count),
            "-c:v",
            "libx264",
            "-bf",
            "0",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-video_track_timescale",
            str(FPS),
            "-movie_timescale",
            str(FPS),
            str(temp),
        )
        report = json.loads(
            _run(
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,width,height,time_base,duration_ts,nb_frames,"
                "r_frame_rate,avg_frame_rate:packet=pts,duration",
                "-of",
                "json",
                str(temp),
            )
        )
        video = report["streams"][0]
        packets = [(p["pts"], p["duration"]) for p in report["packets"]]
        if (
            video["codec_name"] != "h264"
            or video["time_base"] != f"1/{FPS}"
            or video["r_frame_rate"] != f"{FPS}/1"
            or video["avg_frame_rate"] != f"{FPS}/1"
            or int(video["nb_frames"]) != count
            or packets != [(n, 1) for n in range(count)]
            or video["duration_ts"] != count
        ):
            raise ValueError(f"ffprobe did not find {count} consecutive frames at {FPS} fps")
        temp.replace(dest)
        return {**video, "verified": True, "duration_seconds": count / FPS}


def _observations(root, cameras, ticks, errors):
    # Observations during planning share a tick. Retain all raw files but show
    # only the last exposure at each tick, up to the next distinct sample.
    exposures = {}
    manifest = root / "frames.jsonl"
    if not manifest.is_file():
        errors.append("Missing frame manifest")
        return []
    with manifest.open() as rows:
        for number, line in enumerate(rows, 1):
            try:
                row = json.loads(line)
                tick = int(row["tick"])
                if not 0 <= tick <= ticks:
                    raise ValueError("frame outside simulation")
                paths = {}
                for camera in cameras:
                    path = (root / row["cameras"][camera]).resolve()
                    if (
                        not path.is_relative_to(root)
                        or path.suffix.lower() != ".png"
                        or "\n" in str(path)
                        or "\r" in str(path)
                    ):
                        raise ValueError("invalid PNG path")
                    with path.open("rb") as f:
                        if f.read(8) != b"\x89PNG\r\n\x1a\n":
                            raise ValueError("invalid PNG signature")
                    paths[camera] = path
                exposures[tick] = (tick, int(row["frame"]), int(row["timestamp_ns"]), paths)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                errors.append(f"frames.jsonl line {number}: {exc}")
    if 0 not in exposures:
        errors.append("Missing initial exposure")
    # A frame at the endpoint has no duration. It remains a still in the report.
    return [exposures[t] for t in sorted(exposures) if t < ticks]


def encode(output_dir: Path, cameras: list[str], *, recovered_clock=None) -> dict:
    """Write [0, terminal tick) at 1x, irrespective of rendering or inference latency."""
    root = Path(output_dir).resolve()
    if (
        not cameras
        or len(set(cameras)) != len(cameras)
        or any(not re.fullmatch("[A-Za-z0-9_-]+", c) for c in cameras)
    ):
        raise ValueError("expected distinct camera names")
    errors = []
    ticks, hz = 0, 0
    try:
        rec = recovered_clock or json.loads((root / "recording.json").read_text())
        ticks, hz = int(rec["ticks"]), int(rec["physics_hz"])
        if ticks < 0 or hz <= 0:
            raise ValueError("invalid physics clock")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(f"recording.json: {exc}")
    duration = 0 if errors else round(ticks * US / hz)
    index = {
        "clock": "simulation",
        "ticks": ticks,
        "physics_hz": hz,
        "start": 0,
        "end": duration / US,
        "duration_seconds": duration / US,
        "fps": FPS,
        "encoded_duration_seconds": 0 if errors else _frames_before(ticks, hz) / FPS,
        "chunk_seconds": CHUNK_SECONDS,
        "cameras": cameras,
        "segments": [],
        "errors": errors,
    }
    if recovered_clock:
        index["partial_recording"] = True
    entries = [] if errors else _observations(root, cameras, ticks, errors)
    stamps = [item[0] for item in entries]
    folder = root / "videos"
    # Stage a complete replacement so a shorter rebuild cannot leave extra
    # chunks, and a failed encoding cannot overwrite good clips.
    with tempfile.TemporaryDirectory(dir=root, prefix=".video-") as tmp:
        staging = Path(tmp) / "videos"
        staging.mkdir()
        chunk_ticks = CHUNK_SECONDS * hz
        starts = range(0, ticks, chunk_ticks) if not errors else ()
        for number, begin in enumerate(starts, 1):
            stop = min(begin + chunk_ticks, ticks)
            lo = bisect_right(stamps, begin) - 1
            hi = bisect_right(stamps, stop - 1)
            if lo < 0:
                errors.append(f"Missing exposure at {begin / hz:g} s")
                break
            selected = entries[lo:hi]
            samples = []
            for i, (tick, frame, stamp, _) in enumerate(selected):
                start = max(tick, begin) - begin
                end = (selected[i + 1][0] if i + 1 < len(selected) else stop) - begin
                pts = round(start * US / hz)
                first = _frames_before(start, hz)
                samples.append(
                    {
                        "tick": tick,
                        "frame": frame,
                        "timestamp_ns": stamp,
                        "pts_us": pts,
                        "duration_us": round(end * US / hz) - pts,
                        "first_frame": first,
                        "frame_count": _frames_before(end, hz) - first,
                    }
                )
            for camera in cameras:
                dest = staging / camera / f"{number:04d}.mp4"
                segment = {
                    "camera": camera,
                    "number": number,
                    "offset_seconds": begin / hz,
                    "duration_seconds": round((stop - begin) * US / hz) / US,
                    "samples": samples,
                    "frame_count": 0,
                    "path": None,
                    "ffprobe": {"verified": False},
                }
                index["segments"].append(segment)
                try:
                    sources = [item[-1][camera] for item in selected]
                    segment["ffprobe"] = _write_clip(dest, sources, samples)
                    segment["frame_count"] = int(segment["ffprobe"]["nb_frames"])
                    segment["path"] = dest.relative_to(tmp).as_posix()
                except (OSError, ValueError, KeyError, IndexError) as exc:
                    errors.append(f"{camera} {number}: {exc}")
        index["complete"] = not errors
        index["file_count"] = sum(s["path"] is not None for s in index["segments"])
        index["frame_count"] = sum(s["frame_count"] for s in index["segments"])
        (staging / "index.json").write_text(json.dumps(index, indent=2) + "\n")
        old = Path(tmp) / "previous"
        if folder.exists():
            if errors:
                return index
            folder.rename(old)
        try:
            staging.rename(folder)
        except OSError:
            if old.exists():
                old.rename(folder)
            raise
    return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--cameras", nargs="+", default=CAMERAS)
    args = parser.parse_args()
    result = encode(args.output_dir, args.cameras)
    print(json.dumps({k: v for k, v in result.items() if k != "segments"}))
    raise SystemExit(0 if result["complete"] else 1)
