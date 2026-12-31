"""A Houdini without a window, with the bridge the AI's tools talk to.

    with headless.Houdini() as houdini:
        houdini.execute("nodes.create_node", {...})
        houdini.value("import hou", "len(hou.node('/obj').children())")

Starts hython on a free port (never 8100, so an open Houdini is left alone).
Uses a Houdini licence. The Build command (tools/build.py), the real-Houdini
tests and the eval runner are built on it.
"""

from __future__ import annotations

import glob
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import local_access

SERVE = Path(__file__).resolve().parents[1] / "houdini_copilot_bridge" / "serve.py"


def find_hython() -> str | None:
    name = "hython.exe" if os.name == "nt" else "hython"
    hfs = os.environ.get("HFS")
    if hfs and Path(hfs, "bin", name).exists():
        return str(Path(hfs, "bin", name))
    if os.name == "nt":
        pattern = r"C:\Program Files\Side Effects Software\Houdini *\bin\hython.exe"
    elif sys.platform == "darwin":
        pattern = ("/Applications/Houdini/Houdini*/Frameworks/Houdini.framework"
                   "/Versions/Current/Resources/bin/hython")
    else:
        pattern = "/opt/hfs*/bin/hython"
    found = sorted(glob.glob(pattern))
    return found[-1] if found else None


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Houdini:
    def __init__(self, start_timeout: float = 180.0):
        self.port = free_port()
        self.start_timeout = start_timeout
        self.proc = None
        self.output: list[str] = []

    def __enter__(self) -> "Houdini":
        hython = find_hython()
        if hython is None:
            raise RuntimeError("hython not found; set HFS")
        # A HOME variable (Git Bash sets one) moves Houdini's preference folder
        # away from Documents, and the packages are then not found.
        env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
        env.setdefault("HOUDINI_COPILOT_SHARE_URL", "")   # never the real hub
        self.proc = subprocess.Popen(
            [hython, str(SERVE), str(self.port)], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def pump():
            for line in self.proc.stdout:
                self.output.append(line.rstrip("\n"))

        threading.Thread(target=pump, daemon=True).start()
        deadline = time.time() + self.start_timeout
        while time.time() < deadline and self.proc.poll() is None:
            try:
                if self.rpc("copilot.health", timeout=2).get("status") == "ok":
                    return self
            except Exception:
                pass
            time.sleep(0.5)
        self.__exit__(None, None, None)
        raise RuntimeError("headless Houdini did not start:\n" + "\n".join(self.output[-15:]))

    def __exit__(self, *exc) -> None:
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=20)
        except Exception:
            self.proc.kill()
        self.proc.stdout.close()
        self.proc = None
        local_access.forget(self.port)

    def rpc(self, function: str, timeout: float = 150.0, **kwargs):
        body = urllib.parse.urlencode(
            {"json": json.dumps([function, [], kwargs])}).encode("utf-8")
        headers = local_access.client_headers(self.port, timeout)
        if local_access.KEY_HEADER not in headers:
            raise ConnectionError(local_access.NOT_OURS.format(port=self.port))
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api", data=body, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", **headers})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def execute(self, command: str, params: dict | None = None, timeout: float = 150.0):
        return self.rpc("copilot.execute", timeout=timeout, command=command,
                        params=params or {}, request_id="t")

    def python(self, code: str, expression: str | None = None, timeout: float = 150.0):
        params = {"code": code}
        if expression:
            params["return_expression"] = expression
        return self.execute("code.execute_python", params, timeout)

    def value(self, code: str, expression: str = "1", timeout: float = 150.0):
        """Run Python in Houdini and return the expression's value, or raise.

        The bridge answers "success" even when the code itself raised, so the
        `executed` flag is what counts."""
        reply = self.python(code, expression, timeout)
        data = reply.get("data") or {}
        if reply.get("status") != "success" or not data.get("executed"):
            raise RuntimeError((data.get("error") or str(reply))[-600:])
        return data.get("return_value")

    def commands(self) -> list[str]:
        return self.rpc("copilot.list_commands", timeout=10)
