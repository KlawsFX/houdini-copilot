"""Tests for houdini_copilot.bridge (no Houdini)."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import bridge  # noqa: E402


class _Health(BaseHTTPRequestHandler):
    pid = 0

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = json.dumps({"status": "ok", "pid": self.pid}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server:
    def __init__(self, pid):
        handler = type("H", (_Health,), {"pid": pid})
        self.httpd = HTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def free_port() -> int:
    server = HTTPServer(("127.0.0.1", 0), _Health)
    number = server.server_address[1]
    server.server_close()
    return number


class Port(unittest.TestCase):
    def test_default_and_overrides(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HOUDINI_COPILOT_PORT", None)
            self.assertEqual(bridge.port(), 8100)
            os.environ["HOUDINI_COPILOT_PORT"] = "8200"
            self.assertEqual(bridge.port(), 8200)
            os.environ["HOUDINI_COPILOT_PORT"] = "nope"
            self.assertEqual(bridge.port(), 8100)


class Ensure(unittest.TestCase):
    def test_running_web_server_is_reused(self):
        server = Server(os.getpid())
        package = types.ModuleType("houdini_copilot_bridge")
        package.handlers = types.ModuleType("houdini_copilot_bridge.handlers")
        package.hwebserver_app = types.ModuleType("houdini_copilot_bridge.hwebserver_app")
        web = mock.MagicMock()
        try:
            with mock.patch.object(bridge, "port", lambda: server.port),                     mock.patch.dict(sys.modules, {
                        "houdini_copilot_bridge": package, "hwebserver": web}):
                self.assertEqual(bridge.ensure(), server.port)
        finally:
            server.close()
        web.run.assert_not_called()      # commands registered, server reused

    def test_missing_plugin_says_so(self):
        number = free_port()
        with mock.patch.object(bridge, "port", lambda: number), \
                mock.patch.dict(sys.modules, {"houdini_copilot_bridge": None}):
            with self.assertRaises(bridge.BridgeError) as caught:
                bridge.ensure()
        self.assertIn("installer", str(caught.exception))

    def test_starts_the_web_server(self):
        number = free_port()
        package = types.ModuleType("houdini_copilot_bridge")
        package.handlers = types.ModuleType("houdini_copilot_bridge.handlers")
        package.hwebserver_app = types.ModuleType("houdini_copilot_bridge.hwebserver_app")
        web = mock.MagicMock()
        modules = {"houdini_copilot_bridge": package,
                   "houdini_copilot_bridge.handlers": package.handlers,
                   "houdini_copilot_bridge.hwebserver_app": package.hwebserver_app,
                   "hwebserver": web}
        with mock.patch.object(bridge, "port", lambda: number), \
                mock.patch.dict(sys.modules, modules):
            self.assertEqual(bridge.ensure(), number)
        web.run.assert_called_once_with(number, debug=False)

    def test_start_failure_is_a_bridge_error(self):
        number = free_port()
        package = types.ModuleType("houdini_copilot_bridge")
        package.handlers = types.ModuleType("h")
        package.hwebserver_app = types.ModuleType("a")
        web = mock.MagicMock()
        web.run.side_effect = RuntimeError("port in use")
        with mock.patch.object(bridge, "port", lambda: number), \
                mock.patch.dict(sys.modules, {"houdini_copilot_bridge": package,
                                              "hwebserver": web}):
            with self.assertRaises(bridge.BridgeError) as caught:
                bridge.ensure()
        self.assertIn("port in use", str(caught.exception))


class Report(unittest.TestCase):
    def run_report(self, number, wait=1.0):
        out = io.StringIO()
        with redirect_stdout(out):
            bridge._report(number, wait)
        return out.getvalue()

    def test_ready(self):
        server = Server(os.getpid())
        try:
            self.assertIn("Bridge ready", self.run_report(server.port))
        finally:
            server.close()

    def test_other_houdini_owns_the_port(self):
        server = Server(os.getpid() + 1)
        try:
            self.assertIn("another Houdini", self.run_report(server.port, 0.6))
        finally:
            server.close()

    def test_silent_port(self):
        self.assertIn("did not answer", self.run_report(free_port(), 0.6))

    def test_launch_never_raises(self):
        out = io.StringIO()
        with mock.patch.object(bridge, "ensure",
                               side_effect=bridge.BridgeError("no plugin")), \
                redirect_stdout(out):
            bridge.start_at_launch()
        self.assertIn("no plugin", out.getvalue())


class StartupScripts(unittest.TestCase):
    def test_one_per_python_version_and_identical(self):
        scripts = sorted((ROOT / "houdini").glob("python3.*libs/uiready.py"))
        self.assertGreaterEqual(len(scripts), 5)
        texts = {s.read_text(encoding="utf-8") for s in scripts}
        self.assertEqual(len(texts), 1)
        text = texts.pop()
        compile(text, "uiready.py", "exec")
        self.assertIn("bridge.start_at_launch()", text)


if __name__ == "__main__":
    unittest.main()
