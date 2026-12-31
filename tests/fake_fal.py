"""A stand-in for fal.ai's queue, storage and CDN, for tests without a key.

POST /<owner>/<app>/<path>                    submit; answers request_id and the three URLs
GET  /<owner>/<app>/requests/<id>/status      IN_QUEUE once, then COMPLETED
GET  /<owner>/<app>/requests/<id>             the result (images[] or video)
POST /storage/upload/initiate                 upload_url + file_url
PUT  /upload/<name>                           stores the bytes
GET  /files/<name>                            the generated file (no key needed)

Requests must carry "Authorization: Key test-key" except /files and /upload.
Everything received is kept in Server.calls as (method, path, headers, body).
A submit with prompt "fail" completes with an error; "pay" answers HTTP 403
with an exhausted balance message.
"""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "test-key"


def png_bytes(size=(64, 36)) -> bytes:
    """A flat PNG, written by hand (the test venv has no Pillow)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))
    width, height = size
    rows = b"".join(b"\x00" + bytes((120, 80, 60)) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class Handler(BaseHTTPRequestHandler):
    server: "Server"

    def log_message(self, *_args):
        pass

    def _send(self, status, payload=None, raw=None, kind="application/json"):
        body = raw if raw is not None else json.dumps(payload or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", "0")))

    def _authorised(self) -> bool:
        if self.headers.get("Authorization") == "Key " + KEY:
            return True
        self._send(401, {"detail": "bad key"})
        return False

    def _record(self, body):
        self.server.calls.append((self.command, self.path, dict(self.headers), body))

    def do_GET(self):
        self._record(b"")
        if self.path.startswith("/files/"):
            return self._send(200, raw=self.server.files.get(self.path, b"?"),
                              kind="application/octet-stream")
        if not self._authorised():
            return
        if self.path.endswith("/status"):
            self.server.polls += 1
            done = self.server.polls > self.server.slow
            state = {"status": "COMPLETED" if done else "IN_QUEUE"}
            if done and self.server.fail:
                state["error"] = "model crashed"
            return self._send(200, state)
        if "/requests/" in self.path:
            return self._send(200, self.server.result)
        self._send(404, {})

    def do_PUT(self):
        body = self._body()
        self._record(body)
        if self.path.startswith("/upload/"):
            self.server.files[self.path] = body
            return self._send(200, {})
        if not self._authorised():
            return
        self._send(200, {"status": "OK"})

    def do_POST(self):
        body = self._body()
        self._record(body)
        if not self._authorised():
            return
        if self.path.startswith("/storage/upload/initiate"):
            name = json.loads(body)["file_name"]
            base = self.server.base
            return self._send(200, {"upload_url": f"{base}/upload/{name}",
                                    "file_url": f"{base}/upload/{name}"})
        payload = json.loads(body)
        if payload.get("prompt") == "pay":
            return self._send(403, {"detail": "User is locked. Reason: Exhausted balance."})
        self.server.fail = payload.get("prompt") == "fail"
        app = "/".join(self.path.strip("/").split("/")[:2])
        rid = "req-%d" % len(self.server.calls)
        base = self.server.base
        video = "minimax" in self.path
        self.server.files["/files/out"] = b"MP4DATA" if video else png_bytes()
        out = ({"video": {"url": base + "/files/out", "content_type": "video/mp4"}}
               if video else
               {"images": [{"url": base + "/files/out", "content_type": "image/png"}],
                "description": "a picture"})
        self.server.result = out
        self.server.polls = 0
        self._send(200, {"request_id": rid,
                         "status_url": f"{base}/{app}/requests/{rid}/status",
                         "response_url": f"{base}/{app}/requests/{rid}",
                         "cancel_url": f"{base}/{app}/requests/{rid}/cancel"})


class Server(ThreadingHTTPServer):
    def __init__(self, slow: int = 1):
        super().__init__(("127.0.0.1", 0), Handler)
        self.calls, self.files, self.polls, self.slow = [], {}, 0, slow
        self.fail, self.result = False, {}
        self.base = "http://127.0.0.1:%d" % self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()
