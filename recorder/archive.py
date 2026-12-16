"""Export a local recording with a SHA-256 manifest, excluding credentials."""

import argparse
import json
import os
import zipfile
from hashlib import sha256
from pathlib import Path

from dotenv import dotenv_values

from recorder.layout import archive_path, update_index


def video_archive(folder, destination):
    """Package only segments from the current simulation-time manifest."""
    sim = folder / "simulator"
    manifest = sim / "videos/index.json"
    if not manifest.exists():
        return
    index = json.loads(manifest.read_text())
    if not index.get("complete") or index.get("clock") != "simulation":
        raise ValueError("Rebuild the run with python3 -m recorder.report before exporting videos")
    if not index["segments"]:
        return
    temp = destination.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_STORED) as z:
            for clip in index["segments"]:
                path = (sim / clip["path"]).resolve()
                name = path.relative_to(sim / "videos")
                if path.suffix != ".mp4" or not clip["ffprobe"]["verified"]:
                    raise ValueError(f"Unverified clip: {name}")
                z.write(path, name)
        with zipfile.ZipFile(temp) as z:
            if z.testzip() or len(z.namelist()) != index["file_count"]:
                raise ValueError("Video ZIP verification failed")
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def archive(folder):
    folder = Path(folder).resolve()
    if not (folder / "summary.json").exists():
        raise ValueError("Build a run report before archiving it.")
    dest = archive_path(folder)
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    temporary = dest.with_suffix(".zip.tmp")
    local = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    secrets = [s.encode() for s in [local.get("OPENAI_API_KEY"), os.getenv("OPENAI_API_KEY")] if s]
    hashes = []
    os.umask(0o077)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for p in sorted(folder.rglob("*")):
                relative = p.relative_to(folder)
                if (
                    p.is_symlink()
                    or not p.is_file()
                    or any(x.startswith(".safety-") for x in relative.parts)
                    or "__pycache__" in relative.parts
                    or p.name in (".env", "auth.json", "SHA256SUMS")
                ):
                    continue
                name = relative.as_posix()
                digest = sha256()
                prev = b""
                with p.open("rb") as src:
                    for chunk in iter(lambda: src.read(1024 * 1024), b""):
                        if any(key in prev + chunk for key in secrets):
                            raise ValueError(f"Credential found in {name}")
                        digest.update(chunk)
                        prev = chunk[-max(map(len, secrets), default=1) :]
                hashes.append(digest.hexdigest() + "  " + name + "\n")
                compression = (
                    zipfile.ZIP_STORED
                    if p.suffix in (".mp4", ".png", ".jpg", ".pdf")
                    else zipfile.ZIP_DEFLATED
                )
                z.write(p, name, compress_type=compression)
            z.writestr("SHA256SUMS", "".join(hashes))
        with zipfile.ZipFile(temporary) as z:
            for item in hashes:
                expected, name = item.rstrip("\n").split("  ", 1)
                digest = sha256()
                with z.open(name) as src:
                    for chunk in iter(lambda: src.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != expected:
                    raise ValueError("Archive verification failed for " + name)
        video_archive(folder, dest.with_name(folder.name + "-videos.zip"))
        temporary.replace(dest)
    finally:
        temporary.unlink(missing_ok=True)
    update_index(folder)
    print(f"{dest} · {len(hashes)} verified files · {dest.stat().st_size:,} bytes")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    archive(parser.parse_args().folder)
