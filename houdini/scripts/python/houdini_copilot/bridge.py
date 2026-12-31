"""Starts the bridge: Houdini's web server plus the commands the AI's tools
call (houdini_copilot_bridge).

In the GUI the web server answers from the main thread, so a check made from
that thread can never succeed. The bridge is started here and verified from
a background thread.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.parse
import urllib.request

from . import local_access

TAG = "[houdini-copilot]"


class BridgeError(RuntimeError):
    pass


def port() -> int:
    value = os.environ.get("HOUDINI_COPILOT_PORT", "")
    return int(value) if value.isdigit() else 8100


def listening(number: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", number), timeout=0.3):
            return True
    except OSError:
        return False


def health(number: int, timeout: float = 0.5):
    """The bridge's health reply, None when it does not answer.
    Never call this from Houdini's main thread: it cannot answer itself."""
    body = urllib.parse.urlencode(
        {"json": json.dumps(["copilot.health", [], {}])}).encode("utf-8")
    headers = local_access.client_headers(number, timeout)
    request = urllib.request.Request(
        f"http://127.0.0.1:{number}/api", data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            data = json.loads(reply.read().decode("utf-8"))
    except Exception:
        return None
    return local_access.believed(data, headers) if isinstance(data, dict) else None


def ensure() -> int:
    """Start the bridge when nothing listens yet. Returns its port."""
    number = port()
    try:
        # Registers the commands. Always, even when Houdini's web server is
        # already up for something else: the commands are what we need.
        from houdini_copilot_bridge import handlers, hwebserver_app  # noqa: F401
    except ImportError as exc:
        raise BridgeError(
            "Copilot's Houdini bridge could not be loaded "
            f"({exc}). Run the installer again and restart Houdini.")
    if listening(number):
        return number
    try:
        import hwebserver
        local_access.run(hwebserver, number)
    except Exception as exc:
        raise BridgeError(f"Could not start the Houdini bridge: {exc}")
    return number


def _report(number: int, wait: float) -> None:
    deadline = time.time() + wait
    seen = None
    while time.time() < deadline:
        seen = health(number)
        if local_access.claim(number, seen):
            seen = health(number)
        if seen is not None and seen.get("pid") == os.getpid() \
                and seen.get("status") != "locked":
            print(f"{TAG} Bridge ready on port {number}")
            return
        time.sleep(0.25)
    if seen is None:
        print(f"{TAG} The bridge did not answer on port {number}.")
    elif seen.get("pid") == os.getpid():
        print(f"{TAG} The bridge's key could not be written to "
              f"{local_access.key_path(number)}, or another program holds "
              f"port {number}.")
    else:
        print(f"{TAG} Port {number} belongs to another Houdini "
              f"(pid {seen.get('pid')}). Close it, or set HOUDINI_COPILOT_PORT.")


def start_at_launch(wait: float = 30.0) -> None:
    """Called once when Houdini's UI is ready. Never raises."""
    try:
        number = ensure()
    except Exception as exc:
        print(f"{TAG} {exc}")
        return
    threading.Thread(target=_report, args=(number, wait),
                     name="copilot-bridge-check", daemon=True).start()
