"""A local stand-in for the four 3D generator APIs (Meshy, Tripo, Rodin,
Hunyuan3D), for tests. No network, no keys, no money. Each job reports
running on its first poll and done on the second, and its GLB is the small
box from make_glb. `start()` returns (server, port, requests); every request
is appended to `requests` as (method, path, headers, body).
"""

from __future__ import annotations

import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import make_glb

POLLS: dict[str, int] = {}


def glb_bytes(**kwargs) -> bytes:
    path = Path(tempfile.mkdtemp()) / "fake.glb"
    make_glb.make(path, **kwargs)
    return path.read_bytes()


def make_handler(requests: list, glb: bytes, fail: set):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload=None, raw: bytes | None = None) -> None:
            body = raw if raw is not None else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> bytes:
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def _poll(self, key: str) -> bool:
            POLLS[key] = POLLS.get(key, 0) + 1
            return POLLS[key] >= 2

        def do_GET(self):
            requests.append(("GET", self.path, dict(self.headers), b""))
            base = f"http://127.0.0.1:{self.server.server_port}"
            if self.path == "/files/model.glb":
                return self._send(200, raw=glb)
            if self.headers.get("Authorization", "") != "Bearer test-key":
                return self._send(401, {"message": "bad key"})
            if self.path.startswith(("/openapi/v2/text-to-3d/", "/openapi/v1/image-to-3d/")):
                task = self.path.rsplit("/", 1)[1]
                if task in fail:
                    return self._send(200, {"status": "FAILED", "task_error": {"message": "moderation"}})
                if not self._poll(task):
                    return self._send(200, {"status": "IN_PROGRESS", "progress": 40})
                return self._send(200, {"status": "SUCCEEDED", "progress": 100,
                                        "model_urls": {"glb": base + "/files/model.glb"}})
            if self.path.startswith("/v3/tasks/"):
                task = self.path.rsplit("/", 1)[1]
                if not self._poll(task):
                    return self._send(200, {"code": 0, "data": {"status": "running", "progress": 30}})
                return self._send(200, {"code": 0, "data": {"status": "success", "progress": 100,
                                  "output": {"model_url": base + "/files/model.glb"}}})
            self._send(404, {})

        def do_POST(self):
            body = self._body()
            requests.append(("POST", self.path, dict(self.headers), body))
            base = f"http://127.0.0.1:{self.server.server_port}"
            action = self.headers.get("X-TC-Action")
            if action:
                if not self.headers.get("Authorization", "").startswith("TC3-HMAC-SHA256 Credential=id/"):
                    return self._send(200, {"Response": {"Error": {"Code": "AuthFailure", "Message": "x"}}})
                if action == "SubmitHunyuanTo3DProJob":
                    return self._send(200, {"Response": {"JobId": "h1"}})
                if not self._poll("h1"):
                    return self._send(200, {"Response": {"Status": "RUN"}})
                return self._send(200, {"Response": {"Status": "DONE", "ResultFile3Ds": [
                    {"Type": "GLB", "Url": base + "/files/model.glb"}]}})
            if self.headers.get("Authorization", "") != "Bearer test-key":
                return self._send(401, {"message": "bad key"})
            if self.path in ("/openapi/v2/text-to-3d", "/openapi/v1/image-to-3d"):
                return self._send(202, {"result": "m1" if "v2" in self.path else "m2"})
            if self.path == "/v3/files":
                return self._send(200, {"code": 0, "data": {"file_token": "file_abc"}})
            if self.path.startswith("/v3/generation/"):
                return self._send(200, {"code": 0, "data": {"task_id": "t1"}})
            if self.path == "/api/v2/rodin":
                return self._send(201, {"uuid": "r1", "jobs": {"subscription_key": "sk", "uuids": ["j"]}})
            if self.path == "/api/v2/status":
                return self._send(200, {"jobs": [{"uuid": "j", "status":
                                  "Done" if self._poll("r1") else "Generating"}]})
            if self.path == "/api/v2/download":
                return self._send(200, {"list": [{"name": "preview.webp", "url": base + "/x.webp"},
                                                 {"name": "base.glb", "url": base + "/files/model.glb"}]})
            self._send(404, {})

        def log_message(self, *_args):
            pass

    return Handler


def start(glb: bytes | None = None, fail: set | None = None):
    POLLS.clear()
    requests: list = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(requests, glb or glb_bytes(), fail or set()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_port, requests
