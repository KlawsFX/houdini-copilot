"""Who may talk to the bridge: Copilot's own processes on this computer.

The bridge runs Python in Houdini, so whoever reaches it controls the
computer. Houdini's web server listens on every network address by default,
a web page open in a browser can post a form to localhost, and everyone signed
in to this computer shares 127.0.0.1. Five checks, all of which must hold,
keep them out:

- the connection comes from this computer;
- the Host header names this computer (a web site cannot point its own name
  at 127.0.0.1 and be let in: DNS rebinding);
- there is no Origin header (browsers send one, Copilot's processes do not);
- Copilot's own header is there. A web page cannot add it: the browser asks
  the server first, and this server never agrees;
- the key of this Houdini is there. It is new at every start, and lies in the
  user's own Copilot folder (<port>.key), which other users cannot read. A
  program that runs as the same user can read it, like all the user's files.

It works the other way round too: another user's program could sit on the port
before Houdini starts and pose as the bridge. So a client sends the key, and
with it any command, only to a server that has proved it knows the key already
(proof): the client sends a random number, the server signs it with the key.

SETTINGS also makes the web server listen on 127.0.0.1 only, where the
Houdini version knows those settings. The checks do not depend on it.

Standard library only: Houdini, the panel and the MCP server all import this.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import jobs, runner

HEADER = "X-Houdini-Copilot"
KEY_HEADER = "X-Houdini-Copilot-Key"
NONCE_HEADER = "X-Houdini-Copilot-Nonce"
CLIENT_HEADERS = {HEADER: "1"}      # client_headers() adds the key
NO_KEY = ("The Houdini bridge only answers Copilot. If this is Copilot, "
          "restart Houdini and start a new chat.")
NOT_OURS = ("The program on port {port} did not show that it is this Copilot's "
            "Houdini, so nothing was sent to it. It belongs to another user of "
            "this computer, or uses another HOUDINI_COPILOT_HOME.")
PROOF_SECONDS = 60       # a proof is asked for again after this long

HOSTS = ("127.0.0.1", "localhost")
# With an empty CORS list (the default) Houdini tells every web page that it may
# read the answers. A list with one name nobody can use shuts them all out.
SETTINGS = {"ADDRESS": "127.0.0.1", "ALLOWED_HOSTS": list(HOSTS),
            "CORS_ORIGIN_WHITELIST": ["https://nobody.invalid"]}


_own: dict = {}      # this Houdini's key, made when it is first needed, and its port
_proven: dict = {}   # port -> (key its server knows, when it showed that)


def _own_key() -> str:
    return _own.setdefault("key", secrets.token_hex(32))


def key_path(port: int) -> Path:
    return runner.WORK_DIR / "bridge" / f"{int(port)}.key"


def publish(port: int) -> None:
    """Put this Houdini's key where the user's own Copilot finds it. Raises
    OSError: a bridge whose key cannot be kept is no use to anyone."""
    path = key_path(port)
    path.parent.parent.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    temp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
              "w", encoding="ascii") as file:
        file.write(_own_key())
    try:
        jobs._retry(lambda: os.replace(temp, path))
    except OSError:
        temp.unlink(missing_ok=True)
        raise


def forget(port: int) -> None:
    """The Houdini on this port is gone: so is the use of its key."""
    try:
        key_path(port).unlink()
    except OSError:
        pass


def _signed(key: str, port: int, nonce: str) -> str:
    # With the port in it, a program on another port cannot pass our answer on
    # as its own.
    return hmac.new(key.encode(), f"{int(port)} {nonce}".encode(), "sha256").hexdigest()


def proof(request) -> str:
    """The server's half: shows that this Houdini knows the key without telling
    it. Empty when the client did not ask for it."""
    try:
        headers = {str(k).lower(): str(v) for k, v in request.headers().items()}
        nonce = headers.get(NONCE_HEADER.lower(), "")
        if re.fullmatch(r"[0-9a-f]{32}", nonce):
            return _signed(_own_key(), _own.get("port") or request.port(), nonce)
    except Exception:
        pass
    return ""


def _knows(port: int, key: str, timeout: float | None) -> bool:
    """The client's half: True when the server on this port has this key."""
    nonce = secrets.token_hex(16)
    body = urllib.parse.urlencode(
        {"json": json.dumps(["copilot.health", [], {}])}).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(port)}/api", data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 **CLIENT_HEADERS, NONCE_HEADER: nonce})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as reply:
            answer = json.loads(reply.read(65536).decode("utf-8"))
        return hmac.compare_digest(str(answer["proof"]).encode(),
                                   _signed(key, port, nonce).encode())
    except Exception:
        return False


def client_headers(port: int, timeout: float | None = 8.0) -> dict[str, str]:
    """What every client of the bridge sends. Ask again for each call: the key
    changes when Houdini starts again. Without KEY_HEADER in it the server did
    not prove who it is (or does not answer): send it no command, and do not
    believe it (believed). Never call this from Houdini's main thread."""
    headers = dict(CLIENT_HEADERS)
    try:
        key = jobs._retry(lambda: key_path(port).read_text(encoding="ascii"),
                          tries=10).strip()
    except (OSError, ValueError):
        key = ""
    known, when = _proven.get(port, ("", 0.0))
    if key and (known == key and time.monotonic() - when < PROOF_SECONDS
                or _knows(port, key, timeout)):
        if known != key or time.monotonic() - when >= PROOF_SECONDS:
            _proven[port] = (key, time.monotonic())
        headers[KEY_HEADER] = key
    return headers


def believed(health, headers: dict):
    """A health answer as far as it can be trusted: from a server that did not
    prove who it is, only the process it says it is."""
    if KEY_HEADER in headers or not isinstance(health, dict):
        return health
    return {"status": "locked", "pid": health.get("pid")}


def claim(port: int, health) -> bool:
    """True when `health` came from this very process but without the key: its
    web server was started by something else, or a second Houdini wrote over
    the key. The key is put back, and the caller asks again."""
    if not (isinstance(health, dict) and health.get("status") == "locked"
            and health.get("pid") == os.getpid()
            and _knows(port, _own_key(), 8.0)):      # anyone can say our pid
        return False
    try:
        publish(port)
    except OSError:
        return False
    return True


def _is_this_computer(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def refusal(request) -> str | None:
    """Why this hwebserver.Request is not served, or None when it may be.
    Anything that cannot be read counts as a reason."""
    try:
        if not _is_this_computer(request.clientAddress()[0]):
            return "The Houdini bridge only answers this computer."
        headers = {str(k).lower(): str(v) for k, v in request.headers().items()}
        host = headers.get("host", "").strip().lower()
        if host.rsplit(":", 1)[0] not in HOSTS:
            return "The Houdini bridge does not serve this host name."
        if "origin" in headers:
            return "The Houdini bridge does not answer web pages."
        if headers.get(HEADER.lower()) != CLIENT_HEADERS[HEADER]:
            return "The Houdini bridge only answers Copilot."
        if not hmac.compare_digest(headers.get(KEY_HEADER.lower(), "").encode(),
                                   _own_key().encode()):
            return NO_KEY
    except Exception:
        return "The Houdini bridge could not check this request."
    return None


def run(hwebserver, port: int) -> None:
    """Start Houdini's web server on this computer's own address. A Houdini
    that does not know the settings starts it as before; refusal() still
    guards every call there."""
    _own.clear()             # a new key for every start
    _own["port"] = port
    publish(port)
    try:
        hwebserver.run(port, debug=False, settings=dict(SETTINGS))
    except (TypeError, AttributeError, ImportError):
        hwebserver.run(port, debug=False)
