"""A stand-in for Houdini's hwebserver bridge, for tests without Houdini.

Speaks the same RPC shape as houdini_copilot_bridge: POST /api with a form field
json=["mcp.<function>", [], {kwargs}]. Every command succeeds and echoes back
what it was asked to do.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "houdini" / "scripts" / "python"))
from houdini_copilot import local_access  # noqa: E402


def has_key(port: int) -> None:
    """Give the fake Houdini on this port a key, as local_access.run does."""
    local_access._own["port"] = port
    local_access.publish(port)


def locked(handler) -> dict | None:
    """What hwebserver_app.health answers a client that asks for the proof
    and has not sent the key. None for every other request."""
    if handler.headers.get(local_access.NONCE_HEADER) is None:
        return None
    port = handler.server.server_address[1]
    local_access._own["port"] = port
    return {"status": "locked", "pid": os.getpid(), "proof": local_access.proof(
        types.SimpleNamespace(headers=lambda: dict(handler.headers)))}


class Handler(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        function, _args, kwargs = json.loads(form["json"][0])
        if locked(self):
            payload = locked(self)
        elif function == "copilot.health":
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
    has_key(server.server_address[1])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]
