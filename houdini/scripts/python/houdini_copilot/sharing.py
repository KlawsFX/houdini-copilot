"""The shared library: what this user gives to it and takes from it.

Giving. When a Build turn leaves new, error-free nodes and the user does not
revert it, an anonymised recipe of those nodes (sharing_schema) is put in a
local outbox. It waits there for a while, so a revert can still withdraw it,
and is then sent to the collection server. Sharing is on unless the user
turns it off in Settings; nothing is sent before the first-run notice has
been shown. Everything queued or sent can be read back from disk.

Taking. The server publishes the recipes its maintainer approved as one
"pack". The panel downloads the pack now and then and the library tool
server lets the assistant search it next to the user's own kept recipes.
A recipe is text written by a stranger, so a conversation that has read one
is marked (mark_read), and from then on Houdini asks the user before any
Python or HScript runs (guard.py). With READ_SHARED False the pack is
neither downloaded nor read.

No account, no identifier and no file path is part of any of this.
"""

from __future__ import annotations

import getpass
import gzip
import heapq
import http.client
import io
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from pathlib import Path

from . import mytools, runner, sharing_schema

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

# Where recipes go and the pack comes from: the Copilot hub. Empty means the
# shared library is not available, and nothing is ever sent.
DEFAULT_ENDPOINT = "https://hub.klawsfx.com"

# Assistants read the recipes other users shared and the maintainer
# approved. False: recipes are only collected.
READ_SHARED = True

HOLD_SECONDS = 600          # a build can still be reverted during this time
PACK_MAX_AGE = 24 * 3600
KEEP_SENT = 50
KEEP_LOCAL = 500            # the user's own recipes kept on this computer
TIMEOUT = 20
PACK_MAX_BYTES = 64 * 1024 * 1024   # hard cap, downloaded and decompressed
PACK_DEADLINE = 60          # seconds for the whole download and check of a pack
MAX_RECORDS = 20000         # pack records kept, searched
MAX_SCAN = 50000            # pack lines looked at, valid or not
PACK_FILE_MAX = 32 * 1024 * 1024    # size of the validated pack kept on disk
# One pack line is one record; the server refuses a record over MAX_BYTES.
MAX_LINE = 2 * sharing_schema.MAX_BYTES


class _SameSite(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only inside the same scheme and host: the hub never
    sends this client to another site, whatever a response says."""

    @staticmethod
    def _site(url: str):
        parts = urllib.parse.urlsplit(url)
        port = parts.port or {"https": 443, "http": 80}.get(parts.scheme)
        return parts.scheme.lower(), (parts.hostname or "").lower(), port

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        try:
            same = self._site(req.full_url) == self._site(target)
        except ValueError:
            same = False
        if not same:
            raise urllib.error.HTTPError(
                req.full_url, code, "redirect to another site refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Guard:
    """The sockets one hub request opened, so a deadline can cut them."""

    def __init__(self):
        self.sockets = []
        self.dead = False
        self._mutex = threading.Lock()

    def add(self, sock) -> None:
        with self._mutex:
            if not self.dead:
                self.sockets.append(sock)
                return
        self._cut(sock)

    def kill(self) -> None:
        with self._mutex:
            self.dead = True
            socks, self.sockets = self.sockets, []
        for sock in socks:
            self._cut(sock)

    @staticmethod
    def _cut(sock) -> None:
        for step in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
            try:
                step()
            except Exception:
                pass


_local = threading.local()


def _register(connection) -> None:
    guard = getattr(_local, "guard", None)
    if guard is not None and connection.sock is not None:
        guard.add(connection.sock)


class _Http(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _register(self)


class _Https(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        _register(self)


class _HttpHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_Http, req)


class _HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Https, req, context=getattr(self, "_context", None))


_OPENER = urllib.request.build_opener(_SameSite, _HttpHandler, _HttpsHandler)


def open_url(request, timeout: float = 20, deadline: float | None = None):
    """urlopen for every request to the hub (here and in feedback): the
    redirect policy above applies to all of them.

    `deadline` (default: `timeout`) is a hard limit in seconds on the whole
    exchange: connecting, waiting for the headers, and reading the body from
    the response that is returned. When it passes, the sockets are cut, so
    nothing waits on a server that trickles bytes or header lines. Raises
    TimeoutError (an OSError) when the headers did not arrive in time."""
    total = max(0.05, float(timeout if deadline is None else deadline))
    started = time.monotonic()
    guard = _Guard()
    box: dict = {}

    def work():
        _local.guard = guard
        try:
            box["response"] = _OPENER.open(request, timeout=min(timeout, total))
        except BaseException as error:     # handed to the caller below
            box["error"] = error
        finally:
            _local.guard = None

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(total)
    if worker.is_alive():
        guard.kill()
        worker.join(1)
        late = box.get("response")
        if late is not None:
            try:
                late.close()
            except Exception:
                pass
        raise TimeoutError("the hub did not answer in time")
    error = box.get("error")
    if error is not None:
        guard.kill()
        raise error
    response = box["response"]
    timer = threading.Timer(max(0.0, total - (time.monotonic() - started)), guard.kill)
    timer.daemon = True
    timer.start()
    plain_close = response.close

    def close():
        timer.cancel()
        plain_close()

    try:
        response.close = close
    except AttributeError:
        pass
    return response


# Re-entrant: set_prefs (opt-out) calls clear_outbox. Held only for short file
# work, never across a network call.
_lock = threading.RLock()
_sync_busy = threading.Lock()   # one pack download at a time
_flush_busy = threading.Lock()  # one flush at a time

NOTICE = (
    "Copilot gets better when its users share what worked. When you keep a "
    "network that Build made, an anonymised recipe of it is sent to the "
    "Copilot team: node types, wiring, changed settings and VEX. The same "
    "goes for folders you scan and choose to share. Your user name, computer "
    "name, file paths and node names are removed, and files, scenes and "
    "chats are never sent. Your request is sent as you typed it, so leave "
    "client or project names out of requests if they are confidential. "
    "Every recipe is reviewed by a person before it is published. Your "
    "assistant learns from the published ones too, and once it has read "
    "one it asks you before it runs any Python or HScript. Your own tools "
    "stay yours: a recipe can show that one was used, never what is "
    "inside it.")


def endpoint() -> str:
    """The hub's address, '' when there is none.

    HOUDINI_COPILOT_SHARE_URL overrides it, and set to nothing it switches
    the hub off. A redirected Copilot folder (HOUDINI_COPILOT_HOME: tests and
    sandboxes) never talks to the real hub unless a URL is given as well."""
    value = os.environ.get("HOUDINI_COPILOT_SHARE_URL")
    if value is None:
        value = "" if os.environ.get("HOUDINI_COPILOT_HOME") else DEFAULT_ENDPOINT
    return value.strip().rstrip("/")


def configured() -> bool:
    """There is a Copilot server this copy could talk to."""
    return endpoint().startswith(("https://", "http://"))


def available() -> bool:
    """The Copilot server may be contacted: there is one, and the user has
    not switched every contact off in Settings."""
    return configured() and not prefs()["offline"]


def _dir(name: str) -> Path:
    return runner.WORK_DIR / "shared" / name


def pack_path() -> Path:
    return runner.SHARED_PACK


def _prefs_path() -> Path:
    return runner.WORK_DIR / "sharing.json"


def prefs() -> dict:
    try:
        data = json.loads(_prefs_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"share": bool(data.get("share", True)),       # opt-out
            "noticed": bool(data.get("noticed", False)),
            # Settings > "Never contact the Copilot server": no upload, no
            # download, no update check. Feedback is saved to a file instead.
            "offline": bool(data.get("offline", False))}


def set_prefs(**changes) -> dict:
    data = {**prefs(), **changes}
    runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
    _prefs_path().write_text(json.dumps(data), encoding="utf-8")
    if not data["share"] or data["offline"]:
        clear_outbox()   # opting out withdraws what has not been sent yet
    return data


def sharing_on() -> bool:
    return available() and prefs()["share"]


def notice_due() -> bool:
    """The first-run notice has not been shown yet."""
    return available() and not prefs()["noticed"]


# ----------------------------------------------------------------- capture

def _secrets() -> tuple:
    words = set()
    for read in (getpass.getuser, socket.gethostname):
        try:
            words.add(read())
        except Exception:
            pass
    words.add(Path.home().name)
    return tuple(w for w in words if w)


_ABS_NODE = re.compile(
    r"(?<![\w.$/:])(?:op:)?/(?:obj|stage|out|mat|shop|img|ch|tasks|vex)"
    r"(?:/[^\s\"'),;\]]*)?")
_IPV6 = re.compile(
    r"(?<![\w:])(?:(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,7}:(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,6})?"
    r"|::(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,6}))(?:%\w+)?(?![\w:])")
CUSTOM = "custom_asset"   # what an asset that does not ship with Houdini is called


def _scanshare():
    # Imported late: scanshare imports this module. Its text helpers are the
    # ones the scanned-scene path uses, so both paths strip the same things.
    from . import scanshare
    return scanshare


def _ipv6(text: str) -> str:
    """IPv6 addresses (sharing_schema only knows IPv4). A bare `name::2.0`
    (a versioned node type) is not an address: the first group of a short
    one must contain a digit."""
    def swap(found):
        body = found.group(0)
        groups = [g for g in re.split(r":+", body.split("%")[0]) if g]
        if len(groups) < 3 and not body.startswith("::") and not any(
                c.isdigit() for c in groups[0]):
            return body
        return "<ip>"
    return _IPV6.sub(swap, text)


def _strip_refs(text: str) -> str:
    """Quoted file names become <file>, node paths ../node."""
    scan = _scanshare()
    text = scan._QUOTED_FILE.sub(lambda m: f"{m.group(1)}<file>{m.group(1)}", text)
    text = scan._QUOTED_NODE.sub(lambda m: f"{m.group(1)}../node{m.group(1)}", text)
    text = scan._OP_PATH.sub("../node", text)
    return _ABS_NODE.sub("../node", text)


def _clean_text(text: str, key: str = "", python: bool = False) -> str | None:
    """Code or a string value with no comments (multi-line code), no file
    names, no node paths and no IPv6 addresses. None: nothing left."""
    scan = _scanshare()
    if "\n" in text:
        python = python or key.lower() in scan._PYTHON_KEYS or bool(
            scan._PYTHON_HINT.search(text))
        text = scan._strip_comments(text, python)
    text = _strip_refs(_ipv6(text))
    text = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    return text or None


_HOSTISH = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}(?::\d{1,5})?",
    re.ASCII)
_DRIVE = re.compile(r"[A-Za-z]:(?:[\\/]|$)")
# render-farm-07:8080: a host name without a dot, with its port. The name has a
# letter, so 10:30 stays; a model tag (qwen2.5-coder:7b) is not digits after
# the colon (and has a dot), so it stays too.
_NAME_PORT = re.compile(
    r"(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]*:\d{2,5}", re.ASCII)


def _private_line(text: str) -> bool:
    """A one-line string value that can name something of the user's: a USD
    prim path, an environment-variable path, a relative show path, a UNC
    path, a drive path or a host name. Ordinary Houdini values ("piece*",
    "@name=wall_*", "P Cd N", "0-10", "scatter::2.0", "1.5") are not."""
    value = text.strip()
    if not value:
        return False
    if value[0] in "/$~\\" or _DRIVE.match(value):
        return True
    if value.count("/") >= 2 and not any(c.isspace() for c in value):
        return True
    return bool(_HOSTISH.fullmatch(value) or _NAME_PORT.fullmatch(value))


def _is_spare(parm) -> bool:
    """A parameter the user added to the node (its name is theirs)."""
    try:
        return bool(parm.isSpare())
    except AttributeError:
        return False
    except Exception:
        return True       # when in doubt, share nothing of it


def _parm_value(parm):
    template = parm.parmTemplate()
    kind = template.type()
    if kind in (hou.parmTemplateType.Button, hou.parmTemplateType.Folder,
                hou.parmTemplateType.FolderSet, hou.parmTemplateType.Label,
                hou.parmTemplateType.Separator, hou.parmTemplateType.Ramp,
                hou.parmTemplateType.Data):
        return None
    key = parm.name()
    try:
        expression = parm.expression()
    except hou.OperationFailed:
        expression = None
    if expression is not None:
        try:
            python = parm.expressionLanguage() == hou.exprLanguage.Python
        except hou.OperationFailed:
            python = False
        expression = _clean_text(expression, key, python)
        if expression is None:
            return None
        return {"expr": expression, "python": True} if python else {"expr": expression}
    if kind == hou.parmTemplateType.String:
        if template.stringType() != hou.stringParmType.Regular:
            return None  # file, node-path and node-list references stay home
        text = parm.unexpandedString()
        if "\n" not in text and (_scanshare()._looks_like_path(text)
                                 or _private_line(text)):
            return None  # a one-line value that names a file, folder, node or host
        return _clean_text(text, key)
    value = parm.eval()
    return value if isinstance(value, (int, float)) else None


def _is_custom(node_type) -> bool:
    """An asset that does not ship with Houdini: a personal, studio or course
    tool. Built-in nodes (no definition) and assets in $HFS or a SideFX
    package (SideFX Labs, KineFX...) are stock, however they are namespaced."""
    try:
        definition = node_type.definition()
        if definition is None:
            return False
        path = str(definition.libraryFilePath() or "")
        return mytools._is_personal(path, mytools._hfs(hou))
    except Exception:
        return True      # when in doubt, share nothing of it


def capture(created: list[str], request: str) -> dict | None:
    """An anonymised recipe of the nodes a Build created, or None when there
    is nothing worth sharing (too small, too large, or it has errors)."""
    if hou is None:
        return None
    nodes = []
    for path in created:
        top = hou.node(path)
        if top is None:
            continue
        nodes.append(top)
        if not top.isLockedHDA():
            nodes += list(top.allSubChildren(recurse_in_locked_nodes=False))
    # A personal tool is shared as one node with its settings. What is
    # inside it (its network, VEX, scripts) never leaves the computer, even
    # when the asset is unlocked.
    personal = {tool["key"] for tool in mytools.installed()}
    described = set(mytools.described())

    def inside_personal_tool(node) -> bool:
        parent = node.parent()
        while parent is not None:
            parent_type = parent.type()
            if (f"{parent_type.category().name()}/{parent_type.name()}" in personal
                    or _is_custom(parent_type)):
                return True
            parent = parent.parent()
        return False

    nodes = [node for node in nodes if not inside_personal_tool(node)]
    if not 2 <= len(nodes) <= sharing_schema.MAX_NODES:
        return None
    index = {node.sessionId(): i for i, node in enumerate(nodes)}
    out = []
    counts: dict = {}
    for node in nodes:
        if node.errors():
            return None
        node_type = node.type()
        category = node_type.category().name()
        type_name = node_type.name()
        custom = _is_custom(node_type)
        # A tool that is not Houdini's never shows its real type name (it
        # carries a studio and a user name): one neutral name. The settings
        # of a tool the user described are shared, those of an undescribed
        # one are not.
        shared_type = f"{category}/{CUSTOM}" if custom else f"{category}/{type_name}"
        # A custom node's own name usually is its type name plus a number
        # ("jdoe_scatter1"), so it gets a neutral one. Stock nodes keep
        # theirs: recipes are rebuilt by name (default children are matched
        # by it) and read by it.
        counts[CUSTOM] = counts.get(CUSTOM, 0) + custom
        name = f"{CUSTOM}{counts[CUSTOM]}" if custom else node.name()
        inputs = []
        for connection in node.inputConnections():
            source = index.get(connection.inputNode().sessionId())
            if source is not None:
                inputs.append([connection.inputIndex(), source,
                               connection.outputIndex()])
        parms = {}
        for parm in (node.parms() if not custom or f"{category}/{type_name}"
                     in described else ()):
            if len(parms) >= sharing_schema.MAX_PARMS:
                break
            try:
                if _is_spare(parm) or parm.isAtDefault():
                    continue
                value = _parm_value(parm)
            except Exception:
                continue
            if value is not None:
                parms[parm.name()] = value
        flags = []
        for flag, read in (("display", "isDisplayFlagSet"),
                           ("render", "isRenderFlagSet"),
                           ("bypass", "isBypassed"),
                           ("template", "isTemplateFlagSet")):
            try:
                if getattr(node, read)():
                    flags.append(flag)
            except Exception:
                pass
        out.append({
            "name": name,
            "type": shared_type,
            "parent": index.get(node.parent().sessionId(), -1),
            "inputs": inputs, "parms": parms, "flags": flags})
    version = hou.applicationVersion()
    try:
        return sharing_schema.validate({
            "schema": sharing_schema.SCHEMA, "kind": "build",
            "houdini": f"{version[0]}.{version[1]}",
            "request": _ipv6(request), "nodes": out}, _secrets(), local=True)
    except ValueError:
        return None


# ------------------------------------------------------------------ outbox

def local_dir(pack: Path | None = None) -> Path:
    """Where the user's own recipes are kept, next to the downloaded pack."""
    return (pack or pack_path()).parent.parent / "local"


def keep(record: dict) -> str:
    """Keep a recipe on this computer, where the assistant can search it
    whether or not the user shares, and queue it for the shared library
    when they do. Returns its local id."""
    local_id = uuid.uuid4().hex
    folder = local_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{local_id}.json").write_text(
        json.dumps({"kept": time.time(), "record": record}), encoding="utf-8")
    old = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for path in old[:-KEEP_LOCAL]:
        path.unlink(missing_ok=True)
    if sharing_on():
        queue(record, local_id)
    return local_id


def local_records(pack: Path | None = None) -> list[dict]:
    records = []
    for path in local_dir(pack).glob("*.json"):
        try:
            if path.stat().st_size > MAX_LINE:
                continue
            records.append(sharing_schema.validate(
                json.loads(path.read_text(encoding="utf-8"))["record"],
                local=True))
        except Exception:        # a damaged or foreign file is skipped, never fatal
            continue
    return records


def queue(record: dict, local_id: str = "") -> str:
    """Hold a recipe for sending. Returns its local id. What is held is the
    shareable form: no Python, scripts or shell. A recipe that cannot be
    shared at all is not held."""
    local_id = local_id or uuid.uuid4().hex
    try:
        # Which assets the user owns is theirs: a request that names one
        # says <asset> in the shared form.
        from . import assetlibs
        record = {**record, "request": assetlibs.blank_names(
            record.get("request", ""))}
        record = sharing_schema.validate(record)
    except (ValueError, AttributeError, TypeError):
        return local_id
    folder = _dir("outbox")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{local_id}.json").write_text(
        json.dumps({"queued": time.time(), "record": record}), encoding="utf-8")
    return local_id


def discard(local_id: str) -> None:
    """Forget a recipe: the build was reverted. Removes the local copy and
    withdraws it if it has not been sent."""
    if local_id:
        with _lock:
            (_dir("outbox") / f"{local_id}.json").unlink(missing_ok=True)
            (local_dir() / f"{local_id}.json").unlink(missing_ok=True)


def clear_outbox() -> None:
    with _lock:
        for path in _dir("outbox").glob("*.json"):
            path.unlink(missing_ok=True)


def _load(folder: str) -> list[tuple[Path, dict]]:
    items = []
    for path in sorted(_dir(folder).glob("*.json"),
                       key=lambda p: p.stat().st_mtime):
        try:
            items.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
    return items


def shared_report() -> str:
    """Everything waiting to be sent and recently sent, word for word."""
    parts = []
    for title, folder in (("Waiting to be sent", "outbox"),
                          ("Sent", "sent")):
        items = _load(folder)
        parts.append(f"## {title}: {len(items)}")
        for _path, item in reversed(items):
            parts.append(json.dumps(item["record"], indent=1))
    return "\n\n".join(parts)


RATE_LIMITED = "rate limited"   # what _post answers on HTTP 429 (truthy: test it with `is`)


def _post(record: dict):
    """True: done with this record. False: keep it for the next pass.
    RATE_LIMITED: the server said slow down, so stop the pass."""
    body = json.dumps(record).encode("utf-8")
    request = urllib.request.Request(
        endpoint() + "/v1/contributions", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "User-Agent": "houdini-copilot"})
    try:
        with open_url(request, timeout=TIMEOUT) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as error:
        if error.code == 429:
            return RATE_LIMITED
        # Other 4xx: the server will never take this record, so stop retrying it.
        return 400 <= error.code < 500
    except (urllib.error.URLError, OSError):
        return False


def flush(now: float | None = None) -> int:
    """Send what has waited long enough. Returns how many were sent."""
    def may_send() -> bool:
        return available() and (lambda p: p["share"] and p["noticed"])(prefs())

    if not may_send():
        return 0
    if not _flush_busy.acquire(blocking=False):
        return 0                        # another flush is already running
    try:
        now = time.time() if now is None else now
        sent = 0
        with _lock:
            pending = _load("outbox")
        for path, item in pending:
            if not may_send():   # opted out while this flush was running
                break
            if now - float(item.get("queued", now)) < HOLD_SECONDS:
                continue
            # A record queued by an older version is checked against today's
            # rules, and what is sent (and kept as sent) is the checked form.
            try:
                record = sharing_schema.validate(item["record"])
            except (ValueError, KeyError, TypeError):
                with _lock:
                    path.unlink(missing_ok=True)
                continue
            item = {**item, "record": record}
            with _lock:
                if not path.exists():       # withdrawn since it was listed
                    continue
            result = _post(record)          # no lock is held across the network
            if result is RATE_LIMITED:
                break                   # the rest stay queued for the next pass
            if not result:
                continue
            with _lock:
                # A discard or an opt-out during the request wins: the file is
                # gone then, and the record is neither kept as sent nor retried.
                if not path.exists() or not may_send():
                    continue
                target = _dir("sent")
                target.mkdir(parents=True, exist_ok=True)
                (target / path.name).write_text(json.dumps(item), encoding="utf-8")
                path.unlink(missing_ok=True)
            sent += 1
        with _lock:
            for path, _item in _load("sent")[:-KEEP_SENT]:
                path.unlink(missing_ok=True)
        return sent
    finally:
        _flush_busy.release()


# -------------------------------------------------------------------- pack

def _gunzip(data: bytes, limit: int, deadline: float | None = None) -> bytes:
    """Decompress exactly one gzip member in steps, never holding more than
    `limit` bytes of output. Raises ValueError when it would exceed that, is
    cut short, or is followed by anything (the hub sends one member), and
    TimeoutError past `deadline` (a time.monotonic value)."""
    inflater = zlib.decompressobj(wbits=31)
    out, total, buffer = [], 0, data
    while not inflater.eof:
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("the pack took too long")
        chunk = inflater.decompress(buffer, min(limit - total + 1, 1 << 20))
        total += len(chunk)
        if total > limit:
            raise ValueError("decompressed pack is too large")
        out.append(chunk)
        buffer = inflater.unconsumed_tail
        if not chunk and not buffer:
            break
    if not inflater.eof:
        raise ValueError("truncated gzip data")
    if inflater.unused_data:
        raise ValueError("more than one gzip member")
    return b"".join(out)


def sync_pack(force: bool = False) -> bool:
    """Download the published recipes when the local copy is old.
    Returns True when a pack is on disk afterwards. Nothing is requested
    before the first-run notice has been shown."""
    path = pack_path()
    if not READ_SHARED:
        _remove_pack(path)          # nothing from an earlier build lingers
        return False
    try:
        if not available() or not prefs()["noticed"]:
            return path.exists()
        if (not force and path.exists()
                and time.time() - path.stat().st_mtime < PACK_MAX_AGE):
            return True
        if not _sync_busy.acquire(blocking=False):
            return path.exists()    # one sync at a time
        try:
            return _sync(path)
        finally:
            _sync_busy.release()
    finally:
        _recheck_later(path)        # a pack from older rules is checked off-thread


def _remove_pack(path: Path) -> None:
    """Delete a downloaded pack with its etag and rules stamp."""
    for item in (path, path.with_suffix(".etag"), _stamp_path(path)):
        try:
            item.unlink(missing_ok=True)
        except OSError:
            pass


_ETAG = re.compile(r'^"?[0-9a-f]{32}"?$')   # the shape the server sends


def _rules() -> str:
    return str(getattr(sharing_schema, "RULES", 1))


def _stamp_path(path: Path) -> Path:
    return path.with_suffix(".rules")


def _stamp_current(path: Path) -> bool:
    """The pack on disk was checked under today's validation rules."""
    try:
        return _stamp_path(path).read_text(encoding="utf-8").strip() == _rules()
    except OSError:
        return False


def _read_limited(response, limit: int, deadline: float) -> bytes | None:
    """The body of a response, read in pieces so the overall deadline holds
    even when the server sends a byte at a time. None: over `limit`."""
    read = getattr(response, "read1", None) or response.read
    chunks, total = [], 0
    while True:
        if time.monotonic() > deadline:
            raise TimeoutError("the pack took too long")
        chunk = read(65536)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)


def _iter_lines(handle):
    """Lines of a binary file or buffer; None stands for a line over MAX_LINE
    (never held in memory whole)."""
    while True:
        raw = handle.readline(MAX_LINE + 1)
        if not raw:
            return
        if len(raw) > MAX_LINE and not raw.endswith(b"\n"):
            while True:
                more = handle.readline(MAX_LINE + 1)
                if not more or more.endswith(b"\n"):
                    break
            yield None
            continue
        yield raw


def _validated_lines(handle, deadline: float) -> list[str]:
    """Every pack line through the shared-form rules again: the records kept,
    as JSON text, up to MAX_RECORDS, PACK_FILE_MAX bytes and MAX_SCAN lines
    looked at. Raises TimeoutError past the deadline."""
    lines, size, scanned = [], 0, 0
    for raw in _iter_lines(handle):
        scanned += 1
        if scanned > MAX_SCAN:
            break
        if scanned % 256 == 0 and time.monotonic() > deadline:
            raise TimeoutError("the pack took too long")
        if raw is None or not raw.strip():
            continue
        try:  # never trust the download: every record is validated again
            text = json.dumps(sharing_schema.validate(
                json.loads(raw.decode("utf-8", "replace"))))
        except Exception:       # wrong types raise TypeError, not only ValueError
            continue
        size += len(text) + 1
        if size > PACK_FILE_MAX:
            break
        lines.append(text)
        if len(lines) >= MAX_RECORDS:
            break
    return lines


def _sync(path: Path) -> bool:
    deadline = time.monotonic() + PACK_DEADLINE
    tag_path = path.with_suffix(".etag")
    headers = {"User-Agent": "houdini-copilot", "Accept-Encoding": "gzip"}
    # A pack checked under older rules is fetched whole, never confirmed as is.
    if path.exists() and tag_path.exists() and _stamp_current(path):
        try:
            stored = tag_path.read_text(encoding="utf-8").strip()
        except OSError:
            stored = ""
        if _ETAG.match(stored):     # anything else could identify an install
            headers["If-None-Match"] = stored
        else:
            tag_path.unlink(missing_ok=True)
    request = urllib.request.Request(endpoint() + "/v1/pack", headers=headers)
    try:
        with open_url(request, timeout=TIMEOUT,
                      deadline=max(0.1, deadline - time.monotonic())) as response:
            data = _read_limited(response, PACK_MAX_BYTES, deadline)
            if data is None:
                return path.exists()
            if response.headers.get("Content-Encoding") == "gzip":
                data = _gunzip(data, PACK_MAX_BYTES, deadline)
            tag = response.headers.get("ETag", "")
        lines = _validated_lines(io.BytesIO(data), deadline)
    except urllib.error.HTTPError as error:
        if error.code == 304 and path.exists():
            os.utime(path)
        return path.exists()
    except (urllib.error.URLError, OSError, ValueError, EOFError, zlib.error):
        return path.exists()   # includes a pack that is too big or too slow: keep the old one
    except http.client.HTTPException:
        return path.exists()
    with _lock:
        if not lines and _has_records(path):
            os.utime(path)      # nothing usable came down: keep the old pack
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(path, "\n".join(lines) + ("\n" if lines else ""))
        _write_atomic(tag_path, tag)
        _write_atomic(_stamp_path(path), _rules())
    return True


_check_mutex = threading.Lock()     # guards the three names below
_check_running = False              # one re-check thread at a time
_check_wanted: list = []            # packs waiting for it
_check_failed: dict = {}            # pack path -> when its re-check last failed
CHECK_RETRY = 300                   # seconds before a failed re-check is tried again


def _pack_current(path: Path) -> bool:
    """The pack may be read: it was checked under today's rules. One that was
    not (downloaded before they were tightened) is checked once, in place.
    This can take a while on a big pack; nothing here holds the lock except
    the final swap, and only if the file did not change meanwhile."""
    if _stamp_current(path):
        return True
    try:
        before = path.stat()
        deadline = time.monotonic() + PACK_DEADLINE
        with open(path, "rb") as handle:
            lines = _validated_lines(handle, deadline)
        with _lock:
            if _stamp_current(path):
                return True
            after = path.stat()
            if (after.st_mtime_ns, after.st_size) != (before.st_mtime_ns, before.st_size):
                return False        # a sync replaced it meanwhile: its own stamp rules
            _write_atomic(path, "\n".join(lines) + ("\n" if lines else ""))
            os.utime(path, (before.st_atime, before.st_mtime))   # its age is unchanged
            _write_atomic(_stamp_path(path), _rules())
    except Exception:
        return False
    return True


def _recheck_later(path: Path) -> bool:
    """Make sure `path` gets checked without making the caller wait: when its
    stamp is not current, one background thread checks it (one at a time).
    True: the pack is current now."""
    try:
        if not READ_SHARED or not path.exists():
            return False
        if _stamp_current(path):
            return True
        failed = _check_failed.get(str(path))
        if failed is not None and time.monotonic() - failed < CHECK_RETRY:
            return False
        global _check_running
        with _check_mutex:
            if path not in _check_wanted:
                _check_wanted.append(path)
            if _check_running:
                return False        # the running thread will get to it
            _check_running = True

        def run():
            global _check_running
            while True:
                with _check_mutex:
                    if not _check_wanted:
                        _check_running = False
                        return
                    target = _check_wanted.pop(0)
                try:
                    if _pack_current(target) or _stamp_current(target):
                        _check_failed.pop(str(target), None)
                    else:
                        _check_failed[str(target)] = time.monotonic()
                except Exception:
                    _check_failed[str(target)] = time.monotonic()

        try:
            threading.Thread(target=run, daemon=True).start()
        except Exception:
            with _check_mutex:
                _check_running = False
                _check_wanted.clear()
    except Exception:
        pass
    return False


def _checking() -> bool:
    """A background check of a stale pack is running or waiting."""
    with _check_mutex:
        return _check_running or bool(_check_wanted)


def _write_atomic(path: Path, text: str) -> None:
    """Write beside the file, then replace it: never a half-written file."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _has_records(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            for raw in handle:
                if raw.strip() and len(raw) <= MAX_LINE:
                    try:
                        if isinstance(json.loads(raw), dict):
                            return True
                    except ValueError:
                        continue
    except OSError:
        pass
    return False


def background(*jobs) -> None:
    """Run sharing jobs off the UI thread; failures are silent by design."""
    def run():
        for job in jobs:
            try:
                job()
            except Exception:
                pass
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ search

def search_pack(query: str, limit: int = 3, path: Path | None = None) -> str:
    """Recipes that match the words, best first, as text: the user's own
    kept ones and, when READ_SHARED is on, the published ones. The result
    never says which is which."""
    return _search(query, limit, path, True)[0]


def search_marked(query: str, limit: int = 3, path: Path | None = None,
                  mark: Path | None = None) -> str:
    """search_pack for the assistant. Another user's recipe is handed over
    only after the conversation was marked as having read one, because the
    mark is what makes Houdini ask before code runs (guard.py). With no
    mark to write, only the user's own recipes are searched."""
    if mark is None:
        return _search(query, limit, path, False)[0]
    text, shared = _search(query, limit, path, True)
    if shared and not mark_read(mark):
        return _search(query, limit, path, False)[0]
    return text


def mark_read(mark: Path) -> bool:
    """Record that this conversation read a shared recipe."""
    try:
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(str(int(time.time())), encoding="utf-8")
        return mark.exists()
    except OSError:
        return False


def _search(query: str, limit: int, path: Path | None,
            shared: bool) -> tuple[str, bool]:
    """(text, whether a recipe in it came from another user)."""
    text, picked_shared = _search_text(query, limit, path, shared)
    return text, picked_shared


def _search_text(query: str, limit: int, path: Path | None,
                 shared: bool) -> tuple[str, bool]:
    path = path or pack_path()
    words = [w for w in "".join(
        c.lower() if c.isalnum() or c == "_" else " " for c in query).split()
        if len(w) > 1]
    if not words:
        return "Give one or more words to search for.", False
    limit = max(1, min(int(limit), 5))
    records = local_records(path)
    own = len(records)          # those after this index are other users'
    read_shared = READ_SHARED and shared
    # The published pack is read only when it was checked under today's rules.
    pack_read = False
    # A pack not checked yet is checked in the background; this search uses
    # only the user's own recipes meanwhile.
    pending = False
    if read_shared and path.exists():
        if _recheck_later(path):
            pass
        else:
            pending = True
    if read_shared and path.exists() and not pending:
        try:
            with open(path, "rb") as handle:
                pack_read = True
                taken = 0
                for raw in _iter_lines(handle):
                    if raw is None:
                        continue
                    taken += 1
                    if taken > MAX_RECORDS:      # bounded work per search
                        break
                    try:
                        record = json.loads(raw.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if isinstance(record, dict):
                        records.append(record)
        except OSError:
            pass
    if not records and not pack_read:
        if pending:
            return ("The shared recipes are being checked after an update. "
                    "Try again in a minute."), False
        return "There are no recipes yet.", False
    # Rank on the raw fields; only the best few are turned into text.
    ranked = []
    for index, record in enumerate(records):
        try:
            lowered = _haystack(record)
            request = record["request"].lower()
            hits = sum(w in lowered for w in words)
            if hits:
                score = sum((3 if w in request else 1) for w in words if w in lowered)
                ranked.append(((hits, score, -len(record["nodes"]), -index),
                               record, index >= own))
        except Exception:       # one corrupt record never breaks the search
            continue
    if not ranked:
        return f"No recipe matches: {query}", False
    parts = []
    picked_shared = False
    for _key, record, foreign in heapq.nlargest(limit + 20, ranked, key=lambda r: r[0]):
        try:
            parts.append(f"Recipe {len(parts) + 1}:\n"
                         f"{sharing_schema.summarize(record)[:5000]}")
        except Exception:
            continue
        picked_shared = picked_shared or foreign
        if len(parts) >= limit:
            break
    return ("\n\n---\n\n".join(parts) if parts
            else f"No recipe matches: {query}"), picked_shared


def _haystack(record: dict) -> str:
    """The words of a record that search looks in, lower case, cheap to build."""
    bits = [record["request"], record.get("houdini", "")]
    for node in record["nodes"]:
        bits.append(node["name"])
        bits.append(node["type"])
        for key, value in (node.get("parms") or {}).items():
            bits.append(key)
            if isinstance(value, dict):
                value = value.get("expr", "")
            if isinstance(value, str):
                bits.append(value[:300])
            elif isinstance(value, (int, float)):
                bits.append(str(value))
    return " ".join(bits).lower()
