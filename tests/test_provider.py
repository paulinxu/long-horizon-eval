"""Exercise the recorder against an in-process loopback server."""

import gzip
import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock as Stub

from recorder.provider import create_server, safe_chunks

KEY = "fake-upstream-credential"
USAGE = {"input_tokens": 10, "output_tokens": 2}
SUMMARY = "The public plan."
RESULT = {
    "id": "resp_test",
    "status": "completed",
    "usage": USAGE,
    "output": [
        {
            "type": "reasoning",
            "encrypted_content": "opaque",
            "summary": [{"type": "summary_text", "text": SUMMARY}],
        },
        {"type": "message", "content": [{"type": "output_text", "text": "OK"}]},
    ],
}
FIRST = b'event: response.created\r\ndata: {"type":"response.created"}\r\n\r\n'
LAST = (
    b"data: "
    + json.dumps({"type": "response.completed", "response": RESULT}).encode()
    + b"\n\ndata: [DONE]\n\n"
)


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers, body))
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            def chunk(data):
                self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")

            chunk(FIRST[:-1])
            chunk(FIRST[-1:])
            self.server.proceed.wait(3)
            chunk(LAST)
            chunk(b"")
        else:
            failure = body.get("fail")
            payload = {"error": {"message": "Denied " + KEY}} if failure else RESULT
            data = gzip.compress(json.dumps(payload).encode())
            self.send_response(401 if failure else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)


class TestProvider(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "provider"
        self.mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        self.mock.calls = []
        self.mock.proceed = threading.Event()
        self.proxy = create_server(
            f"http://127.0.0.1:{self.mock.server_port}/base/v1", KEY, temp.name, "127.0.0.1", 0
        )
        for server in (self.mock, self.proxy):
            threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.addCleanup(self.mock.proceed.set)

    def connection(self):
        client = HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=2)
        self.addCleanup(client.close)
        return client

    def record(self, count=1):
        index = self.root / "index.jsonl"
        for _ in range(100):
            if index.exists() and len(index.read_text().splitlines()) >= count:
                break
            time.sleep(0.01)
        rows = [json.loads(row) for row in index.read_text().splitlines()]
        self.assertEqual(len(rows), count)
        row = rows[-1]
        directory = self.root / row["request_id"]
        self.assertEqual(row, json.loads((directory / "metadata.json").read_text()))
        return row, directory

    def test_sse_is_live_and_chunked_upload_is_decoded(self):
        conn = self.connection()
        body = b'{"stream":true,"model":"deepseek-flash"}'
        conn.request(
            "POST",
            "/v1/responses",
            iter([body[:9], body[9:]]),
            {"Authorization": "Bearer dummy", "Cookie": "do-not-pass"},
            encode_chunked=True,
        )
        response = conn.getresponse()
        self.assertEqual(response.read(len(FIRST)), FIRST)
        active = next(self.root.glob("*/metadata.json"))
        self.assertEqual(json.loads(active.read_text())["state"], "in_progress")
        self.assertEqual(json.loads(active.with_name("request.json").read_text()), json.loads(body))
        self.mock.proceed.set()
        self.assertEqual(response.read(), LAST)
        path, headers, payload = self.mock.calls[0]
        self.assertEqual(path, "/base/v1/responses")
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertNotIn("Cookie", headers)
        self.assertEqual(payload, json.loads(body))
        meta, folder = self.record()
        self.assertEqual(meta["state"], "completed")
        self.assertEqual(meta["usage"], USAGE)
        self.assertEqual(meta["reasoning_summaries"], [SUMMARY])
        self.assertNotIn("opaque", json.dumps(meta))
        self.assertEqual(meta["event_count"], 3)
        self.assertGreaterEqual(meta["elapsed_ms"], meta["first_byte_ms"])
        events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[0]["event"], "response.created")
        self.assertEqual(events[1]["data"]["response"], RESULT)
        self.assertEqual(events[2]["data"], "[DONE]")

    def test_media_redaction_and_json_errors(self):
        image = "data:image/png;base64,aGVsbG8="
        for count, fail in enumerate([False, True], 1):
            conn = self.connection()
            body = {
                "input": [{"image_url": image}, {"image_url": image}],
                "fail": fail,
                "api_key": "private-value",
                "text": "Bearer secret-value",
            }
            conn.request(
                "POST",
                "/v1/responses/compact",
                gzip.compress(json.dumps(body).encode()),
                {"Content-Encoding": "gzip", "Content-Type": "application/json"},
            )
            response = conn.getresponse()
            self.assertEqual(response.status, 401 if fail else 200)
            data = json.load(response)
            meta, folder = self.record(count)
            recorded = json.loads((folder / "request.json").read_text())
            self.assertEqual(
                (self.root / recorded["input"][0]["image_url"]["$media"]).read_bytes(), b"hello"
            )
            if fail:
                self.assertEqual(meta["state"], "failed")
                self.assertTrue(meta["provider_error"])
                self.assertNotIn(KEY, json.dumps(data))
            else:
                self.assertEqual(data, RESULT)
                self.assertEqual(json.loads((folder / "response.json").read_text()), RESULT)
        self.assertEqual(len(list((self.root / "media").iterdir())), 1)
        for file in self.root.rglob("*.json*"):
            for secret in (KEY, "private-value", "secret-value", image):
                self.assertNotIn(secret, file.read_text())

    def test_credential_split_across_chunks(self):
        response = Stub(length=0)
        response.read1.side_effect = [b"an error fake-up", b"stream-cre", b"dential.", b""]
        self.assertEqual(b"".join(safe_chunks(response, None, KEY.encode())), b"an error [redacted].")

    def test_unsupported_request_encoding(self):
        conn = self.connection()
        conn.request("POST", "/v1/responses", b"x", {"Content-Encoding": "zstd"})
        self.assertEqual(conn.getresponse().status, 415)
        meta, _ = self.record()
        self.assertEqual(meta["error"], "UnsupportedContentEncoding")
        self.assertFalse(self.mock.calls)

    def test_only_allowlisted_routes(self):
        for path, status in (("/healthz", 200), ("/v1/responses/../admin", 404), ("/v1/files", 404)):
            conn = self.connection()
            conn.request("GET", path)
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            response.read()
        self.assertFalse(self.mock.calls)
        self.assertFalse((self.root / "index.jsonl").exists())
