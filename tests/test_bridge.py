"""Tests for houdini_copilot.bridge (no Houdini)."""

from __future__ import annotations

import io
import json
import os
import subprocess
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

sys.path.insert(0, str(ROOT / "tests"))
import fake_houdini  # noqa: E402
from houdini_copilot import bridge, local_access  # noqa: E402


class _Health(BaseHTTPRequestHandler):
    pid = 0
    locks = False
    proves = True        # False: a program that only poses as this Houdini

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        # Like hwebserver_app.health: without the key only the process id.
        known = self.headers.get(local_access.KEY_HEADER) == local_access._own_key()
        self.server.keys_seen.append(self.headers.get(local_access.KEY_HEADER))
        reply = {"status": "ok" if known or not self.locks else "locked", "pid": self.pid}
        if self.proves and not known:
            reply = {**(fake_houdini.locked(self) or reply), "pid": self.pid}
        body = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server:
    def __init__(self, pid, locks=False, proves=True, key=False):
        handler = type("H", (_Health,), {"pid": pid, "locks": locks, "proves": proves})
        self.httpd = HTTPServer(("127.0.0.1", 0), handler)
        self.httpd.keys_seen = []
        self.port = self.httpd.server_address[1]
        if key:
            fake_houdini.has_key(self.port)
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
        web.run.assert_called_once_with(
            number, debug=False, settings=local_access.SETTINGS)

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
        server = Server(os.getpid(), locks=True, key=True)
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

    def test_a_server_started_by_something_else_gets_the_key(self):
        server = Server(os.getpid(), locks=True)
        self.addCleanup(local_access.forget, server.port)
        try:
            self.assertFalse(local_access.key_path(server.port).exists())
            self.assertIn("Bridge ready", self.run_report(server.port))
            self.assertIn(local_access.KEY_HEADER, local_access.client_headers(server.port))
        finally:
            server.close()

    def test_another_users_houdini_owns_the_port(self):
        server = Server(os.getpid() + 1, locks=True)
        try:
            self.assertIn("another Houdini", self.run_report(server.port, 0.6))
            self.assertFalse(local_access.key_path(server.port).exists())
        finally:
            server.close()

    def test_a_program_posing_as_this_houdini_gets_no_key(self):
        """It took the port first and says our process id, which anyone on the
        computer can look up. It must not get a key that is valid later."""
        for status, key in (("locked", False), ("locked", True), ("ok", True)):
            server = Server(os.getpid(), locks=status == "locked", proves=False, key=key)
            self.addCleanup(local_access.forget, server.port)
            try:
                self.assertNotIn("Bridge ready", self.run_report(server.port, 0.6))
                self.assertEqual(set(server.httpd.keys_seen), {None}, (status, key))
                self.assertEqual(bridge.health(server.port),
                                 {"status": "locked", "pid": os.getpid()})
            finally:
                server.close()

    def test_a_key_that_cannot_be_written_is_reported(self):
        server = Server(os.getpid(), locks=True)
        try:
            with mock.patch.object(local_access, "publish", side_effect=OSError("full")):
                self.assertIn("could not be written", self.run_report(server.port, 0.6))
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


class _Request:
    """What hwebserver.Request offers that local_access reads."""

    def __init__(self, peer="127.0.0.1", **headers):
        self.peer = peer
        self.values = {"Host": "127.0.0.1:8100", **local_access.CLIENT_HEADERS,
                       local_access.KEY_HEADER: local_access._own_key()}
        for key, value in headers.items():
            name = key.replace("_", "-")
            self.values.pop(name, None)
            if value is not None:
                self.values[name] = value

    def clientAddress(self):
        return (self.peer, 50000)

    def headers(self):
        return dict(self.values)


class LocalAccess(unittest.TestCase):
    """The bridge runs Python: only Copilot on this computer may call it."""

    def test_copilots_own_calls_are_served(self):
        for request in (_Request(), _Request(Host="localhost:8100"),
                        _Request(peer="::ffff:127.0.0.1")):
            self.assertIsNone(local_access.refusal(request))

    def test_other_computers_are_refused(self):
        for peer in ("192.168.1.20", "10.0.0.5", "8.8.8.8", "::ffff:192.168.1.20", "", "x"):
            self.assertIn("this computer", local_access.refusal(_Request(peer=peer)), peer)

    def test_web_pages_are_refused(self):
        for origin in ("https://evil.example", "null", "http://localhost:8100", ""):
            self.assertIn("web pages", local_access.refusal(_Request(Origin=origin)), origin)

    def test_a_name_pointed_at_this_computer_is_refused(self):
        for host in ("evil.example", "evil.example:8100", "127.0.0.1.evil.example:8100", None):
            self.assertIn("host name", local_access.refusal(_Request(Host=host)), host)

    def test_a_request_without_copilots_header_is_refused(self):
        for value in (None, "", "0"):
            request = _Request()
            request.values.pop(local_access.HEADER)
            if value is not None:
                request.values[local_access.HEADER] = value
            self.assertIn("only answers Copilot", local_access.refusal(request))

    def test_a_request_without_this_houdinis_key_is_refused(self):
        right = local_access._own_key()
        for value in (None, "", "1", right[:-1], right + "0", right.upper() + "x", "\u00e9"):
            request = _Request()
            request.values.pop(local_access.KEY_HEADER)
            if value is not None:
                request.values[local_access.KEY_HEADER] = value
            self.assertEqual(local_access.refusal(request), local_access.NO_KEY, value)

    def test_the_key_does_not_open_the_other_checks(self):
        for request in (_Request(peer="192.168.1.20"), _Request(Origin="null"),
                        _Request(Host="evil.example")):
            self.assertIn(local_access.KEY_HEADER, request.values)
            self.assertNotIn(local_access.refusal(request), (None, local_access.NO_KEY))

    def test_what_cannot_be_read_is_refused(self):
        self.assertIsNotNone(local_access.refusal(object()))

    def test_every_bridge_function_checks_first(self):
        source = (ROOT / "houdini/scripts/python/houdini_copilot_bridge/hwebserver_app.py"
                  ).read_text(encoding="utf-8")
        functions = source.split("@hwebserver.apiFunction")[1:]
        self.assertEqual(len(functions), 3)
        for body in functions:
            self.assertIn("_check(request)", body)

    def test_a_houdini_without_the_settings_still_starts(self):
        calls = []

        def run(port, debug=False, **more):
            calls.append(more)
            if more:
                raise TypeError("unexpected keyword argument 'settings'")

        local_access.run(types.SimpleNamespace(run=run), 8100)
        self.assertEqual(calls, [{"settings": local_access.SETTINGS}, {}])


class Key(unittest.TestCase):
    PORT = 65001

    def setUp(self):
        self.addCleanup(local_access.forget, self.PORT)

    def other_houdini(self, code):
        """Run code in another process that shares the Copilot folder."""
        text = ("import sys; sys.path.insert(0, sys.argv[1])\n"
                "from houdini_copilot import local_access as a\n" + code)
        env = {**os.environ, "HOUDINI_COPILOT_HOME": str(local_access.runner.WORK_DIR)}
        return subprocess.run(
            [sys.executable, "-c", text, str(ROOT / "houdini" / "scripts" / "python")],
            env=env, capture_output=True, text=True, check=True).stdout.strip()

    def test_a_client_in_another_process_finds_it(self):
        server = Server(os.getpid(), locks=True, key=True)
        self.addCleanup(local_access.forget, server.port)
        self.addCleanup(server.close)
        sent = json.loads(self.other_houdini(
            f"import json; print(json.dumps(a.client_headers({server.port})))"))
        self.assertIsNone(local_access.refusal(_Request(**{
            name.replace("-", "_"): value for name, value in sent.items()})))

    def test_every_start_has_its_own(self):
        keys = {self.other_houdini("print(a._own_key())") for _ in range(2)}
        keys.add(local_access._own_key())
        self.assertEqual(len(keys), 3)
        self.assertTrue(all(len(key) == 64 for key in keys), keys)

    def test_the_key_of_an_earlier_start_is_refused(self):
        self.other_houdini(f"a.publish({self.PORT})")
        kept = lambda: local_access.key_path(self.PORT).read_text(encoding="ascii")
        self.assertEqual(local_access.refusal(
            _Request(X_Houdini_Copilot_Key=kept())), local_access.NO_KEY)
        # The owner of the port puts its own back.
        with mock.patch.object(local_access, "_knows", return_value=True):
            self.assertTrue(local_access.claim(
                self.PORT, {"status": "locked", "pid": os.getpid()}))
        self.assertIsNone(local_access.refusal(_Request(X_Houdini_Copilot_Key=kept())))

    def test_only_the_owner_claims_the_port(self):
        for health in (None, {}, "locked", {"status": "ok", "pid": os.getpid()},
                       {"status": "locked", "pid": os.getpid() + 1}, {"status": "locked"}):
            self.assertFalse(local_access.claim(self.PORT, health), health)
        self.assertFalse(local_access.key_path(self.PORT).exists())

    def test_it_is_in_place_before_the_server_answers(self):
        seen = []
        web = types.SimpleNamespace(run=lambda port, **more: seen.append(
            local_access.key_path(port).read_text(encoding="ascii")))
        local_access.run(web, self.PORT)
        self.assertEqual(seen, [local_access._own_key()])
        local_access.run(web, self.PORT)
        self.assertNotEqual(seen[0], seen[1])        # a new one for every start
        self.assertEqual(seen[1], local_access._own_key())
        self.assertEqual([p.name for p in local_access.key_path(self.PORT).parent.glob("*.tmp")], [])

    def test_the_proof_is_for_one_port_and_one_question(self):
        ask = lambda nonce, port: local_access.proof(types.SimpleNamespace(
            headers=lambda: {local_access.NONCE_HEADER: nonce}, port=lambda: port))
        with mock.patch.dict(local_access._own, clear=True):
            a, b = "a" * 32, "b" * 32
            self.assertEqual(ask(a, 8100), ask(a, 8100))
            self.assertEqual(len({ask(a, 8100), ask(b, 8100), ask(a, 8101)}), 3)
            self.assertNotIn(local_access._own_key(), ask(a, 8100))
            for nonce in ("", "a" * 31, "a" * 33, "A" * 32, "a" * 32 + "\n", "../"):
                self.assertEqual(ask(nonce, 8100), "", nonce)
            local_access._own["port"] = 8100         # it was started here: 8101 is a lie
            self.assertEqual(ask(a, 8101), ask(a, 8100))
        self.assertEqual(local_access.proof(object()), "")

    def test_a_proof_is_kept_for_a_minute_and_belongs_to_its_key(self):
        asked = []
        knows = lambda port, key, timeout: asked.append(key) or True
        with mock.patch.object(local_access, "_knows", knows), \
                mock.patch.dict(local_access._proven, clear=True):
            local_access.publish(self.PORT)
            for _ in range(3):
                self.assertIn(local_access.KEY_HEADER, local_access.client_headers(self.PORT))
            self.assertEqual(len(asked), 1)
            local_access._own.clear()                # Houdini started again
            local_access.publish(self.PORT)
            local_access.client_headers(self.PORT)
            self.assertEqual(len(set(asked)), 2)
            with mock.patch.object(local_access, "PROOF_SECONDS", 0):
                local_access.client_headers(self.PORT)
            self.assertEqual(len(asked), 3)

    def test_nothing_is_sent_to_a_program_that_cannot_prove_it(self):
        from houdini_copilot import headless
        server = Server(os.getpid(), proves=False, key=True)
        self.addCleanup(local_access.forget, server.port)
        self.addCleanup(server.close)
        houdini = headless.Houdini.__new__(headless.Houdini)
        houdini.port = server.port
        with self.assertRaisesRegex(ConnectionError, "nothing was sent"):
            houdini.python("import os")
        self.assertEqual(server.httpd.keys_seen, [None])       # the question only

    def test_no_key_file_means_no_key_header(self):
        self.assertEqual(local_access.client_headers(self.PORT), local_access.CLIENT_HEADERS)
        local_access.forget(self.PORT)       # nothing there: no error

    def test_other_users_cannot_read_it(self):
        local_access.publish(self.PORT)
        path = local_access.key_path(self.PORT)
        if os.name == "nt":
            shown = "".join(subprocess.run(["icacls", str(p)], capture_output=True,
                                           text=True, check=True).stdout
                            for p in (path.parent, path))
            for everyone in ("Everyone", "BUILTIN\\Users", "Authenticated Users"):
                self.assertNotIn(everyone, shown)
        else:
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(path.parent.stat().st_mode & 0o077, 0)

    def test_every_client_sends_it(self):
        for name in ("houdini/scripts/python/houdini_copilot/bridge.py",
                     "houdini/scripts/python/houdini_copilot/headless.py",
                     "houdini/scripts/python/houdini_copilot/panel.py",
                     "tools/mcp/houdini_copilot_mcp/bridge.py", "tests/houdini_rpc.py"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("local_access.client_headers", text, name)
            self.assertNotIn("CLIENT_HEADERS", text, name)


if __name__ == "__main__":
    unittest.main()
