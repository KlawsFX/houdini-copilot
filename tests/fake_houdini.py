"""A stand-in for Houdini's hwebserver bridge, for tests without Houdini.

Speaks the same RPC shape as houdini_copilot_bridge: POST /api with a form field
json=["mcp.<function>", [], {kwargs}]. Every command succeeds and echoes back
what it was asked to do.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        function, _args, kwargs = json.loads(form["json"][0])
        if function == "copilot.health":
            payload = {"status": "ok", "houdini_version": "22.0.368",
                       "hip_file": "untitled.hip", "pid": 1}
        else:
            Handler.calls.append(kwargs.get("command"))
            payload = {
                "status": "success",
                "request_id": kwargs.get("request_id", ""),
                "timing_ms": 1.0,
                "data": {"echo_command": kwargs.get("command"),
                         "echo_params": kwargs.get("params")},
            }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def start() -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]
