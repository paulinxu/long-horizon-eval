"""Record Codex Responses traffic. Only this service receives the upstream key."""

import json
import os
import re
import threading
import time
import uuid
import zlib
from base64 import b64decode
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

MAX_BODY = 256 * 1024 * 1024
ROUTES = {
    "POST": re.compile(r"/v1/responses(?:/compact|/input_tokens|/resp_[\w-]+/cancel)?"),
    "GET": re.compile(r"/v1/(?:models(?:/\w[\w.-]*)?|responses/resp_[\w-]+(?:/input_items)?)"),
}
FORWARD_HEADERS = {
    "accept",
    "content-type",
    "user-agent",
    "openai-beta",
    "session_id",
    "x-client-request-id",
    "x-codex-turn-metadata",
    "x-codex-turn-state",
    "x-codex-beta-features",
    "x-codex-installation-id",
    "originator",
}
SECRET_FIELD = re.compile(
    r"(?:authorization|cookie|api[_-]?key|password|secret|access_token|refresh_token)$", re.I
)
CREDENTIAL = re.compile(r"(?i)\b(?:Bearer\s+[\w./+=-]+|sk-[\w-]{16,})")
MEDIA = re.compile(r"data:((?:image|audio|video)/[\w.+-]+|application/pdf);base64,", re.I)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def parse(data):
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        return data.decode("utf-8", "replace")


def decoder(encoding):
    if encoding in ("", "identity"):
        return None
    if encoding in ("gzip", "deflate"):
        return zlib.decompressobj(31 if encoding == "gzip" else 15)
    raise ValueError("unsupported content encoding")


def safe_chunks(response, inflater, key):
    """A provider error can echo the upstream credential, even across HTTP chunks."""
    suffix = b""
    while raw := response.read1(65536):
        chunk = suffix + (inflater.decompress(raw) if inflater else raw)
        chunk = chunk.replace(key, b"[redacted]")
        # Retain only a possible partial key, so SSE events pass through immediately.
        start = max(0, len(chunk) - len(key) + 1)
        while (offset := chunk.find(key[:1], start)) >= 0:
            if key.startswith(chunk[offset:]):
                break
            start = offset + 1
        else:
            offset = len(chunk)
        suffix = chunk[offset:]
        if offset:
            yield chunk[:offset]
    if response.length or (inflater and not inflater.eof):
        raise EOFError("Truncated upstream response")
    if suffix:
        yield suffix


class Recording:
    def __init__(self, server, method, path):
        self.start = time.monotonic()
        self.server = server
        request_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ-") + uuid.uuid4().hex[:10]
        self.directory = server.root / request_id
        self.directory.mkdir()
        self.info = dict(
            request_id=request_id,
            started_at=utc(),
            method=method,
            path=path,
            state="in_progress",
            status=None,
            response_bytes=0,
            event_count=0,
        )
        self.summaries = []
        self.checkpoint()

    def ms(self):
        return round((time.monotonic() - self.start) * 1000, 2)

    def sanitize(self, value):
        if isinstance(value, dict):
            return {
                self.redact(k): ("[redacted]" if SECRET_FIELD.search(k) else self.sanitize(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.sanitize(item) for item in value]
        if not isinstance(value, str):
            return value
        match = MEDIA.match(value)
        if match:
            mime = match[1].lower()
            try:
                content = b64decode(value[match.end() :], validate=True)
            except ValueError:
                pass
            else:
                digest = sha256(content).hexdigest()
                name = f"media/{digest}.{mime.split('/')[-1]}"
                dest = self.server.root / name
                if not dest.exists():
                    temp = self.directory / (digest + ".tmp")
                    temp.write_bytes(content)
                    temp.replace(dest)
                return {"$media": name, "mime_type": mime, "bytes": len(content), "sha256": digest}
        return self.redact(value)

    def redact(self, text):
        return CREDENTIAL.sub("[redacted]", text.replace(self.server.key, "[redacted]"))

    def checkpoint(self):
        row = encode(self.sanitize(self.info)) + b"\n"
        temporary = self.directory / "metadata.tmp"
        temporary.write_bytes(row)
        temporary.replace(self.directory / "metadata.json")
        return row

    def save(self, filename, value):
        (self.directory / filename).write_bytes(encode(self.sanitize(value)) + b"\n")

    def observe(self, value):
        """Extract only usage, status and provider-published summary text."""
        if not isinstance(value, dict):
            return
        data = value.get("response") or value
        if not isinstance(data, dict):
            return
        if data.get("id"):
            self.info["response_id"] = data["id"]
        if data.get("usage"):
            self.info["usage"] = data["usage"]
        if data.get("status"):
            self.info["response_status"] = data["status"]
        if data.get("error") or value.get("type") == "error":
            self.info["provider_error"] = True
        if value.get("type") == "response.reasoning_summary_text.done":
            self.summaries.append(value.get("text"))
        for item in data.get("output") or []:
            if isinstance(item, dict) and item.get("type") == "reasoning":
                self.summaries.extend(
                    part.get("text")
                    for part in item.get("summary") or []
                    if isinstance(part, dict) and part.get("type") == "summary_text"
                )

    def event(self, stream, block):
        fields, lines = {}, []
        for line in block.splitlines():
            name, _, value = line.partition(b":")
            if value.startswith(b" "):
                value = value[1:]
            if name == b"data":
                lines.append(value)
            elif name in (b"event", b"id", b"retry"):
                fields[name.decode()] = value.decode("utf-8", "replace")
        if not lines:
            return
        data = parse(b"\n".join(lines))
        self.info["event_count"] += 1
        fields.update(ts=utc(), elapsed_ms=self.ms(), data=data)
        stream.write(encode(self.sanitize(fields)) + b"\n")
        stream.flush()
        self.observe(data)

    def finish(self):
        failed = (
            "error" in self.info or self.info.get("provider_error") or (self.info["status"] or 0) >= 400
        )
        self.info.update(ended_at=utc(), elapsed_ms=self.ms(), state="failed" if failed else "completed")
        if self.summaries:
            self.info["reasoning_summaries"] = list(
                dict.fromkeys(text for text in self.summaries if isinstance(text, str) and text)
            )
        row = self.checkpoint()
        with self.server.index_lock, (self.server.root / "index.jsonl").open("ab") as index:
            index.write(row)


def read_body(handler):
    def take(n):
        if not 0 <= n <= MAX_BODY:
            raise ValueError
        data = handler.rfile.read(n)
        if len(data) != n:
            raise ValueError
        return data

    transfer = handler.headers.get("Transfer-Encoding", "").lower()
    if not transfer:
        data = take(int(handler.headers.get("Content-Length", "0")))
    else:
        if transfer != "chunked" or "Content-Length" in handler.headers:
            raise ValueError
        data = bytearray()
        while True:
            size = int(handler.rfile.readline(1024).split(b";")[0], 16)
            if not size:
                # Each client connection serves one request. Ignore any trailers.
                break
            if len(data) + size > MAX_BODY:
                raise ValueError
            data.extend(take(size))
            if take(2) != b"\r\n":
                raise ValueError
    inflater = decoder(handler.headers.get("Content-Encoding", "").lower())
    if inflater:
        data = inflater.decompress(data, MAX_BODY + 1)
        if not inflater.eof or len(data) > MAX_BODY:
            raise ValueError
    return bytes(data)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # Never log header values, URLs or transport exception text.

    def reply(self, status, value):
        data = encode(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            self.reply(200, {"ready": True})
        else:
            self.forward()

    def do_POST(self):
        self.forward()

    def forward(self):
        self.close_connection = True
        path = self.path.partition("?")[0]
        if not ROUTES[self.command].fullmatch(path):
            self.reply(404, {"error": "Unknown route"})
            return
        rec = Recording(self.server, self.command, path)
        upstream = self.server.upstream
        connection = (HTTPSConnection if upstream.scheme == "https" else HTTPConnection)(
            upstream.hostname, upstream.port, timeout=1200
        )
        try:
            if self.headers.get("Content-Encoding", "").lower() not in (
                "",
                "identity",
                "deflate",
                "gzip",
            ):
                rec.info.update(status=415, error="UnsupportedContentEncoding")
                self.reply(415, {"error": "Use identity, gzip or deflate request encoding"})
                return
            try:
                body = read_body(self)
                payload = json.loads(body) if body else {}
                if not isinstance(payload, dict) or (self.command == "POST" and not body):
                    raise ValueError
            except (ValueError, zlib.error):
                rec.info.update(status=400, error="InvalidRequestBody")
                self.reply(400, {"error": "Expected a JSON object"})
                return
            rec.info.update(model=payload.get("model"), request_bytes=len(body))
            rec.save("request.json", payload)
            rec.checkpoint()
            headers = {k: v for k, v in self.headers.items() if k.lower() in FORWARD_HEADERS}
            headers["Authorization"] = "Bearer " + self.server.key
            headers["Accept-Encoding"] = "identity"
            target = upstream.path.rstrip("/") + self.path[len("/v1") :]
            connection.request(self.command, target, body=body or None, headers=headers)
            with connection.getresponse() as response:
                self.relay(response, rec)
        except Exception as exc:
            rec.info["error"] = type(exc).__name__
            if rec.info["status"] is None:
                rec.info["status"] = 502
                self.reply(502, {"error": {"message": "Upstream transport failed"}})
        finally:
            connection.close()
            rec.finish()

    def relay(self, response, rec):
        inflater = decoder(response.getheader("Content-Encoding", "").lower())
        sse = response.headers.get_content_type() == "text/event-stream"
        rec.info.update(status=response.status, headers_ms=rec.ms(), stream=sse)
        rec.checkpoint()
        self.send_response(response.status)
        for name, value in response.getheaders():
            if name.lower() in {
                "content-type",
                "x-request-id",
                "x-codex-turn-state",
                "retry-after",
                "openai-processing-ms",
                "cache-control",
            }:
                self.send_header(name, value.replace(self.server.key, "[redacted]"))
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()

        pending = bytearray()
        events = (rec.directory / "events.jsonl").open("wb") if sse else None
        try:
            for chunk in safe_chunks(response, inflater, self.server.key.encode()):
                rec.info.setdefault("first_byte_ms", rec.ms())
                rec.info["response_bytes"] += len(chunk)
                pending.extend(chunk)
                if events:
                    while match := re.search(rb"\r?\n\r?\n", pending):
                        rec.event(events, pending[: match.start()])
                        del pending[: match.end()]
                self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        finally:
            if events:
                with events:
                    if pending:
                        rec.event(events, pending)
            else:
                value = parse(pending)
                rec.save("response.json", value)
                rec.observe(value)


def create_server(upstream_url, key, output, host="0.0.0.0", port=8081):
    upstream = urlsplit(upstream_url)
    if (
        upstream.scheme not in ("http", "https")
        or not upstream.hostname
        or upstream.username
        or upstream.query
        or upstream.fragment
        or not key
    ):
        raise ValueError("Expected an upstream HTTP(S) base URL and API key")
    server = ThreadingHTTPServer((host, port), Handler)
    server.upstream, server.key = upstream, key
    server.root = Path(output) / "provider"
    (server.root / "media").mkdir(parents=True, exist_ok=True)
    server.index_lock = threading.Lock()
    return server


if __name__ == "__main__":
    os.umask(0o077)
    with create_server(
        os.environ["LHE_UPSTREAM"],
        os.environ["LHE_API_KEY"],
        os.environ.get("LHE_OUTPUT", "/recordings"),
    ) as proxy:
        proxy.serve_forever()
