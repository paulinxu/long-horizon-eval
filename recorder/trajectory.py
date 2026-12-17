"""Local, read-only trajectory explorer for recordings in outputs/runs."""

import argparse
import json
import mimetypes
import re
import shutil
import subprocess
from bisect import bisect_right
from datetime import datetime
from functools import cached_property, lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from recorder.layout import RUNS
from recorder.trajectory_response import response
from recorder.trajectory_sim import Simulator

UI = Path(__file__).with_name("trajectory_ui")
PORT = 8787


def read(path):
    if path.is_symlink():
        return {}
    try:
        value = json.loads(path.read_bytes())
        if isinstance(value, dict):
            return value
    except (OSError, ValueError):
        pass
    return {}


def rows(path):
    if path.is_file() and not path.is_symlink():
        with path.open("rb") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield row
                except ValueError:
                    continue  # A run may have stopped mid-record.


def timestamp(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0


def runs(root):
    """Only direct children of the runner's output directory are selectable."""
    if not root.is_dir():
        return
    for path in sorted(root.iterdir(), reverse=True):
        provider = path / "inference/provider"
        if (path.is_symlink() or not provider.is_dir() or provider.is_symlink()
                or provider.parent.is_symlink()):
            continue
        info = read(path / "run.json") or read(path / "summary.json")
        yield dict(name=path.name, task=info.get("task"), model=info.get("model"),
                   launched_at=info.get("launched_at", info.get("started_at")))


def references(run):
    docs = {"input/instruction.md": run / "input/instruction.md"}
    workspace = next(run.glob("harbor/*/*/artifacts/workspace"), None)
    if workspace:
        for path in workspace.iterdir():
            if path.name in {"client.py", "instruction.md"} or (
                "manual" in path.stem.lower() and path.suffix.lower() in {".pdf", ".md", ".txt"}
            ):
                docs[path.name] = path
        for path in (workspace / "robot-media").glob("*"):
            if path.suffix.lower() in (".mp4", ".jpg", ".png"):
                docs["robot-media/" + path.name] = path
    return {name: path for name, path in docs.items()
            if path.is_file() and path.resolve().is_relative_to(run)}


def tokens(usage):
    """Map the provider and native Codex spellings without double-counting subsets."""
    result = {
        "input": usage.get("input_tokens"),
        "cached": (usage.get("input_tokens_details") or {}).get("cached_tokens", usage.get("cached_input_tokens")),
        "output": usage.get("output_tokens"),
        "reasoning": (usage.get("output_tokens_details") or {}).get("reasoning_tokens", usage.get("reasoning_output_tokens")),
        "total": usage.get("total_tokens"),
    }
    if result["total"] is None and result["input"] is not None and result["output"] is not None:
        result["total"] = result["input"] + result["output"]
    return result


def inputs(request):
    items = request.get("input", [])
    return items if isinstance(items, list) else [items]


def prefix(previous, current):
    for i, (before, after) in enumerate(zip(previous, current)):
        if before != after:
            return i
    return min(len(previous), len(current))


def has_image(item):
    if isinstance(item, list):
        return any(map(has_image, item))
    if isinstance(item, dict):
        return item.get("type") == "input_image" or any(map(has_image, item.values()))
    return False


def preview(item):
    args = item.get("arguments", item.get("input"))
    if args:
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                return args
        if isinstance(args, dict):
            return args.get("cmd") or args.get("path") or str(args)
        return str(args)
    return " ".join(str(part.get("text", "")) for part in item.get("content") or []
                    if isinstance(part, dict))


class Trajectory:
    """Keep small step summaries in memory. Requests repeat up to hundreds of MB of history."""

    def __init__(self, path):
        self.path = path.resolve()
        self.summary = read(path / "summary.json")
        self.settings = read(path / "run.json")
        self.docs = references(self.path)
        self.provider = path / "inference/provider"
        records = [(read(meta), meta.parent) for meta in self.provider.glob("*/metadata.json")
                   if not meta.is_symlink() and not meta.parent.is_symlink()]
        records.sort(key=lambda pair: (timestamp(pair[0].get("started_at")), pair[1].name))
        self.records = records
        self.starts = [m.get("started_at") for m, _ in records]
        times = list(map(timestamp, self.starts))
        start = timestamp(self.summary.get("started_at")) or (times[0] if times else 0)
        self.native = {u["response_id"]: u for u in rows(path / "usage.jsonl") if u.get("response_id")}
        self.results = {t["call_id"]: t for t in rows(path / "tools.jsonl")
                        if t.get("call_id") and "output" in t}
        self.steps = []
        self.search = []
        for i, (meta, directory) in enumerate(records):
            reply = response(directory, meta)
            native = self.native.get(meta.get("response_id"), {})
            usage = meta.get("usage") or reply.get("usage") or native.get("last_token_usage") or {}
            outputs = reply["output"]
            calls = [o for o in outputs if o.get("type", "").endswith("_call")]
            messages = [o for o in outputs if o.get("type") == "message"]
            first = (calls or messages or outputs or [{}])[0]
            labels = [c.get("name") or c["type"] for c in calls]
            state = meta.get("response_status") or reply.get("status") or meta.get("state")
            if meta.get("state") == "failed" or reply.get("error"):
                state = "failed"
            step = dict(
                state=state, seconds=round(times[i] - start, 3), started_at=self.starts[i],
                elapsed_ms=meta.get("elapsed_ms"), first_byte_ms=meta.get("first_byte_ms"),
                usage=tokens(usage), tools=labels, message=bool(messages), exchanges=0,
                preview=preview(first)[:200] or meta.get("error") or meta.get("path", ""),
            )
            step["tool_error"] = any(
                re.search(r"(?m)^Process exited with code (?!0\b)-?\d+",
                          str(self.results.get(c.get("call_id"), {}).get("output", "")))
                or c.get("call_id") in (self.summary.get("unreturned_tool_calls") or [])
                for c in calls
            )
            self.steps.append(step)
            # Search the turn that produced a tool result, once, not all later replays.
            text = [meta.get("request_id"), meta.get("response_id"), outputs, reply.get("error")]
            text.extend(self.results.get(c.get("call_id")) for c in calls)
            if i == 0:
                text.append(self.request(i).get("input"))
            self.search.append(json.dumps(text, ensure_ascii=False).casefold())

        for row in rows(path / "timeline.jsonl"):
            i = bisect_right(times, timestamp(row.get("time"))) - 1
            if i >= 0:
                if row.get("kind") == "model":
                    self.steps[i].update(tick=row.get("tick"), sim_seconds=row.get("sim_seconds"))
                elif row.get("kind") == "robot":
                    self.steps[i]["exchanges"] += 1

    @cached_property
    def simulator(self):
        return Simulator(self.path, self.starts)

    @cached_property
    def manual_pages(self):
        """Optional Poppler preview for browsers without an inline PDF viewer."""
        if "assembly-manual.pdf" not in self.docs or not shutil.which("pdftoppm"):
            return 0
        try:
            info = subprocess.check_output(
                ["pdfinfo", self.file("assembly-manual.pdf")], stderr=subprocess.DEVNULL, timeout=5
            )
        except (OSError, subprocess.SubprocessError):
            return 0
        pages = re.search(rb"^Pages:\s+(\d+)", info, re.M)
        return int(pages[1]) if pages else 0

    def manual_page(self, page):
        if not 1 <= page <= self.manual_pages:
            raise FileNotFoundError
        try:
            return subprocess.check_output(
                ["pdftoppm", "-f", str(page), "-singlefile", "-scale-to", "1800", "-png",
                 self.file("assembly-manual.pdf")], stderr=subprocess.DEVNULL, timeout=10
            )
        except subprocess.SubprocessError as exc:
            raise FileNotFoundError from exc

    def request(self, index):
        return read(self.records[index][1] / "request.json")

    @cached_property
    def changes(self):
        """Only scan every prompt when filtering for newly supplied images or resets."""
        previous = []
        changes = {"images": [], "resets": []}
        for i in range(len(self.records)):
            current = inputs(self.request(i))
            common = prefix(previous, current)
            if common < len(previous):
                changes["resets"].append(i + 1)
            if has_image(current[common:]):
                changes["images"].append(i + 1)
            previous = current
        return changes

    def step(self, index):
        meta, directory = self.records[index]
        req = self.request(index)
        current = inputs(req)
        previous = inputs(self.request(index - 1)) if index else []
        common = prefix(previous, current)
        reply = response(directory, meta)
        # A tool can return after a response. Never insert that return into this prompt.
        ids = {c["call_id"] for c in reply["output"] if c.get("call_id")}
        results = {}
        if ids and index + 1 < len(self.records):
            for item in inputs(self.request(index + 1)):
                if isinstance(item, dict) and "output" in item and item.get("call_id") in ids:
                    results[item["call_id"]] = dict(item=item, next_step=True)
        for key in ids - results.keys():
            if key in self.results:
                results[key] = dict(item=self.results[key], next_step=False)
        return dict(request=req, response=reply, metadata=meta, results=results,
                    common=common, previous=len(previous), native=self.native.get(meta.get("response_id")),
                    events=(directory / "events.jsonl").is_file())

    def file(self, name):
        if name in self.docs:
            path = self.docs[name]
        elif re.fullmatch(r"media/[\w.-]+\.(?:png|jpe?g|webp|gif|pdf|mp[34]|wav)", name, re.I):
            path = self.provider / name
        elif name.startswith("simulator/") and name in self.simulator.images:
            path = self.path / name
        else:
            raise FileNotFoundError
        if not path.resolve().is_relative_to(self.path):
            raise FileNotFoundError
        return path


@lru_cache(maxsize=2)
def recording(path, modified):
    return Trajectory(path)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Don't log search terms or private file names.

    def send(self, body, mime="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, IndexError, ValueError, KeyError):
            self.send({"error": "Recording or file unavailable"}, status=404)

    def route(self):
        if self.headers.get("Host", "").split(":")[0] not in {"127.0.0.1", "localhost"}:
            return self.send({"error": "Local access only"}, status=403)
        url = urlsplit(self.path)
        if url.path in ("/", "/app.js", "/style.css"):
            path = UI / (url.path[1:] or "index.html")
            return self.send(path.read_bytes(), mimetypes.guess_type(path)[0])
        root = self.server.root
        if url.path == "/api/runs":
            return self.send(list(runs(root)))
        match = re.fullmatch(r"/api/([^/]+)/([a-z]+)(?:/(.+))?", unquote(url.path))
        if not match:
            raise FileNotFoundError
        name, action, arg = match.groups()
        path = root / name
        if path.resolve().parent != root or path.is_symlink():
            raise FileNotFoundError
        provider = path / "inference/provider"
        if provider.parent.is_symlink() or provider.is_symlink() or not provider.is_dir():
            raise FileNotFoundError
        run = recording(path, (provider.stat().st_mtime_ns, path.stat().st_mtime_ns))
        if action == "index":
            return self.send(dict(steps=run.steps, summary=run.summary, settings=run.settings,
                                  docs=list(run.docs), manual_pages=run.manual_pages))
        if action == "manual" and arg and arg.isdecimal():
            return self.send(run.manual_page(int(arg)), "image/png")
        if action == "search":
            query = unquote(url.query).casefold()
            return self.send([i + 1 for i, text in enumerate(run.search) if query in text])
        if action == "changes":
            return self.send(run.changes)
        if action == "file" and arg:
            file = run.file(arg)
            mime = mimetypes.guess_type(file)[0] or "text/plain"
            return self.send(file.read_bytes(), mime)
        if arg and arg.isdecimal() and 1 <= int(arg) <= len(run.steps):
            index = int(arg) - 1
            if action == "step":
                return self.send(run.step(index))
            if action == "sim":
                return self.send(run.simulator.step(index))
            if action == "events":
                events = run.records[index][1] / "events.jsonl"
                if events.resolve().is_relative_to(run.path):
                    return self.send(events.read_bytes(), "text/plain; charset=utf-8")
        raise FileNotFoundError


def server(port=PORT, root=RUNS):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.root = root.resolve()
    return httpd


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    with server(parser.parse_args().port) as httpd:
        print(f"Trajectory explorer at http://127.0.0.1:{httpd.server_port}/", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
