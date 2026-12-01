"""Send feedback, and learn that a new version exists.

A report holds what a maintainer needs to reproduce a problem and nothing
that points at a person: versions, coarse hardware, the engine and mode, the
user's own note, the last few error texts, and the last tool calls as a name,
a state and an error text. It never holds a tool's arguments, a message the
user or the assistant wrote, a scene, a path or a name. Every string is
scrubbed (sharing_schema.scrub) and capped, and the user sees the exact text
before anything is sent (`preview`).

The hub is the same optional endpoint the shared library uses
(sharing.endpoint). Without one, `save_local` writes the report to a file the
user can email. The update check asks the same hub for the latest version at
most once a day. Nothing here raises to the caller.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import runner, sharing, sharing_schema

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

SCHEMA = 1
MAX_REPORT_BYTES = 48 * 1024
MAX_NOTE = 4000
MAX_ERROR = 600
MAX_ERRORS = 5
MAX_TOOLS = 25
MAX_TOOL_NAME = 80
MAX_TOOL_ERROR = 300
MAX_SHORT = 120                 # versions, names of engines, models, GPUs
CHECK_EVERY = 24 * 3600
TIMEOUT = 20                    # overall deadline of the version check


_NODE_ROOTS = "obj|stage|out|mat|shop|ch|img|tasks"
# /obj/a/b, /stage/x, op:/obj/a: only the root stays.
_NODE_PATH = re.compile(
    r"(?<![\w.])(?P<op>op:)?/(?P<root>" + _NODE_ROOTS + r")"
    r"(?P<rest>/[^\s'\"`<>,;()\[\]{}|]+)?(?!\w)")
# op:geo1/box1, op:./x, any other op: reference.
_OP_OTHER = re.compile(r"\bop:(?!/(?:" + _NODE_ROOTS + r")(?!\w))[^\s'\"`<>,;()\[\]{}|]+")
_FENCE = re.compile(r"```|~~~")


def _node_marker(match) -> str:
    text = f"/{match.group('root')}"
    if match.group("rest"):
        text += "/<node>"
    return (match.group("op") or "") + text


def _strip_nodes(text: str) -> str:
    """Houdini node paths reduced to their root: /obj/ClientX/box1 becomes
    /obj/<node>. The scrubber leaves such paths alone on purpose."""
    text = _NODE_PATH.sub(_node_marker, text)
    return _OP_OTHER.sub("op:<node>", text)


# name.domain[:port]: a LAN or public host that is not written as a URL. All
# are blanked (the report never needs one); version numbers have no letters
# in their last part, so they stay.
_HOST = re.compile(
    r"(?<![\w@.\-])[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}"
    r"(?::\d{1,5})?(?![\w\-])", re.ASCII)
# name:port without a dot (render-farm-07:8080). The name has a letter, so a
# time (10:30) stays; a model tag (qwen2.5-coder:7b) is not all digits after
# the colon, so it stays too.
_HOST_PORT = re.compile(
    r"(?<![\w@.\-/:])(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]*"
    r":\d{2,5}(?![\w\-:.])", re.ASCII)


# A dotted name is a host only when its last label is a known TLD, or when a
# port follows: hou.OperationFailed, os.path and numpy.ndarray stay.
_TLDS = frozenset("com net org io dev local lan internal corp intranet home "
                  "edu gov ai app cloud tech".split())


def _host_marker(match) -> str:
    text = match.group(0)
    if ":" in text or text.rsplit(".", 1)[-1].lower() in _TLDS:
        return "<host>"
    return text


# A quoted file name or path with a typical extension: 'C:/x/shot_010.hip'.
_QUOTED_FILE = re.compile(
    r"""(["'])[^"'\r\n]{0,400}?\.(?:hip|hipnc|hiplc|bgeo|sc|abc|usd|usda|"""
    r"""usdc|exr|png|jpg|vdb|obj|fbx|py|json|csv|txt)\1""", re.IGNORECASE)


def _clean(value, limit: int, secrets=(), hosts: bool = False) -> str:
    """A string scrubbed, stripped of node paths (and host names, with
    `hosts`) and capped; anything else becomes empty text."""
    if not isinstance(value, str):
        return ""
    # Cut first: the scrubber's patterns are slow on very long words.
    text = sharing_schema.scrub(value[:limit], secrets)
    if hosts:
        text = _HOST_PORT.sub("<host>", _HOST.sub(_host_marker, text))
    return _QUOTED_FILE.sub("<file>", _strip_nodes(text))[:limit]


def _error_text(value, secrets=()) -> str:
    """An error item's text before its first fenced block (a stderr tail or a
    provider's error body, which can echo the prompt), cleaned and capped."""
    if not isinstance(value, str):
        return ""
    head = _FENCE.split(value[:MAX_ERROR * 10], 1)[0].strip()
    return _clean(head, MAX_ERROR, secrets, hosts=True)


def _qt_binding() -> str:
    for name in ("PySide6", "PySide2"):
        module = sys.modules.get(name)
        if module is not None:
            return f"{name} {getattr(module, '__version__', '')}".strip()
    return ""


def _houdini_version() -> str:
    if hou is None:
        return ""
    try:
        return ".".join(str(part) for part in hou.applicationVersion()[:3])
    except Exception:
        return ""


def _hardware() -> dict:
    from . import hardware
    info = hardware.detect()
    out = {}
    total = info.get("ram_total_gb")
    if isinstance(total, (int, float)):
        out["ram_gb"] = int(round(total))
    if info.get("cores"):
        out["cores"] = int(info["cores"])
    gpus = [g.get("name") for g in info.get("gpus") or [] if g.get("name")]
    if gpus:
        out["gpu"] = gpus[0]
    return out


def _licence() -> str:
    from . import license as licence
    return str(licence.detect().get("category") or "Unknown")


def _version() -> str:
    from . import __version__
    return __version__


def build_report(note: str, state: dict) -> dict:
    """The report for `note` and the panel `state`
    ({"mode", "engine_id", "model", "items"}). Bounded to MAX_REPORT_BYTES."""
    secrets = sharing._secrets()
    state = state if isinstance(state, dict) else {}
    items = [i for i in state.get("items") or [] if isinstance(i, dict)]

    errors = [_error_text(i.get("text"), secrets)
              for i in items if i.get("kind") == "error"][-MAX_ERRORS:]
    tools = []
    for item in items:
        if item.get("kind") != "tool":
            continue
        entry = {"name": _clean(item.get("name"), MAX_TOOL_NAME, secrets),
                 "state": _clean(item.get("state"), 20, secrets)}
        if item.get("error"):
            entry["error"] = _clean(item.get("error"), MAX_TOOL_ERROR, secrets,
                                    hosts=True)
        tools.append(entry)
    tools = tools[-MAX_TOOLS:]

    try:
        system = f"{platform.system()} {platform.release()}".strip()
        system_version = platform.version()
    except Exception:
        system, system_version = "", ""
    report = {
        "schema": SCHEMA,
        "copilot": _clean(_version(), MAX_SHORT),
        "houdini": _clean(_houdini_version(), MAX_SHORT),
        "os": _clean(system, MAX_SHORT),
        "os_version": _clean(system_version, MAX_SHORT),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}"
                  f".{sys.version_info.micro}",
        "qt": _clean(_qt_binding(), MAX_SHORT),
        "engine": _clean(state.get("engine_id"), MAX_SHORT, secrets),
        "model": _clean(state.get("model"), MAX_SHORT, secrets),
        "mode": _clean(state.get("mode"), MAX_SHORT, secrets),
        "hardware": {k: (_clean(v, MAX_SHORT, secrets) if isinstance(v, str) else v)
                     for k, v in _hardware().items()},
        "licence": _clean(_licence(), MAX_SHORT),
        "note": _clean(note, MAX_NOTE, secrets, hosts=True),
        "errors": errors,
        "tools": tools,
    }
    # Over the cap: drop the oldest tool calls, then errors, then shorten the note.
    while _size(report) > MAX_REPORT_BYTES and report["tools"]:
        del report["tools"][0]
    while _size(report) > MAX_REPORT_BYTES and report["errors"]:
        del report["errors"][0]
    while _size(report) > MAX_REPORT_BYTES and report["note"]:
        report["note"] = report["note"][:len(report["note"]) // 2]
    return report


def _wire(report: dict) -> bytes:
    """The bytes that are posted; the size cap is measured on these."""
    return json.dumps(report, ensure_ascii=False).encode("utf-8")


def _size(report: dict) -> int:
    return len(_wire(report))


def preview(report: dict) -> str:
    """Exactly what will be sent, as readable JSON."""
    return json.dumps(report, indent=2, ensure_ascii=False)


def send(report: dict) -> bool:
    """POST the report to the hub. False without a hub or when it fails."""
    try:
        if not sharing.available():
            return False
        request = urllib.request.Request(
            sharing.endpoint() + "/v1/feedback",
            data=_wire(report), method="POST",
            headers={"Content-Type": "application/json; charset=utf-8",
                     "User-Agent": "houdini-copilot"})
        with sharing.open_url(request, timeout=sharing.TIMEOUT) as response:
            return 200 <= response.status < 300
    except Exception:
        return False


def save_local(report: dict) -> Path:
    """Write the report to a timestamped file the user can email."""
    folder = runner.WORK_DIR / "feedback"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = folder / f"feedback-{stamp}.json"
    number = 1
    while path.exists():
        number += 1
        path = folder / f"feedback-{stamp}-{number}.json"
    path.write_text(preview(report), encoding="utf-8")
    return path


# ----------------------------------------------------------- update check

def _cache_path() -> Path:
    return runner.WORK_DIR / "version.json"


def _read_cache() -> dict:
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# The hub names a version, nothing else: the link is built here, so it can
# only ever be the release page of that version (tag "v<version>") in the
# official releases repository. The URL the hub sends is not read.
DOWNLOAD_PAGE = "https://github.com/KlawsFX/houdini-copilot/"
_VERSION_TEXT = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}", re.ASCII)
_RELEASE_TAG = re.compile(r"releases/tag/v([0-9]{1,4}(?:\.[0-9]{1,4}){1,3})", re.ASCII)


def release_url(version: str) -> str:
    return DOWNLOAD_PAGE + "releases/tag/v" + version


def safe_download_url(url) -> str:
    """`url` when it is exactly a link release_url builds, else ''."""
    if not isinstance(url, str) or not url.startswith(DOWNLOAD_PAGE):
        return ""
    found = _RELEASE_TAG.fullmatch(url[len(DOWNLOAD_PAGE):])
    return url if found else ""


def _info(version, url=None) -> dict | None:
    """{"version", "url"} for a plain dotted version ('v' allowed in front,
    which is dropped); the link is built, `url` is ignored."""
    if not isinstance(version, str):
        return None
    text = version.strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    if not _VERSION_TEXT.fullmatch(text):
        return None
    return {"version": text, "url": release_url(text)}


def latest(force: bool = False) -> dict | None:
    """{"version", "url"} of the newest release, asked of the hub at most
    once a day. None without a hub, or when nothing is known."""
    try:
        # A second guard behind the panel's: no request before the notice.
        if not sharing.available() or not sharing.prefs()["noticed"]:
            return None
        where = sharing.endpoint()
        cache = _read_cache()
        if cache.get("endpoint") != where:
            cache = {}
        checked = cache.get("checked")
        if (not force and isinstance(checked, (int, float))
                and 0 <= time.time() - checked < CHECK_EVERY):
            return _info(cache.get("version"), cache.get("url"))
        found = None
        try:
            request = urllib.request.Request(
                where + "/v1/version", headers={"User-Agent": "houdini-copilot"})
            with sharing.open_url(request, timeout=TIMEOUT) as response:
                body = json.loads(response.read(64 * 1024).decode("utf-8"))
            if isinstance(body, dict):
                found = _info(body.get("version"), body.get("url")) or {
                    "version": "", "url": ""}
        except Exception:
            found = None
        # A failed check is remembered too, so it is not retried all day.
        kept = found if found is not None else {
            "version": cache.get("version", ""), "url": cache.get("url", "")}
        runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path().write_text(json.dumps(
            {"endpoint": where, "checked": time.time(), **kept}), encoding="utf-8")
        return _info(kept["version"], kept["url"])
    except Exception:
        return None


def parse_version(text) -> tuple | None:
    """'0.10.0-dev3' -> (0, 10, 0). None when it is not a dotted number."""
    if not isinstance(text, str):
        return None
    core = text.strip().lstrip("vV")
    for i, char in enumerate(core):
        if not (char.isdigit() or char == "."):
            core = core[:i]
            break
    try:
        parts = [int(p) for p in core.split(".") if p != ""]
    except ValueError:
        return None
    if not parts:
        return None
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(candidate, current) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


def update_available(current: str | None = None) -> dict | None:
    """The latest release when it is newer than `current` (default: this
    version), else None. Never raises."""
    try:
        info = latest()
        if info is None:
            return None
        return info if is_newer(info["version"], current or _version()) else None
    except Exception:
        return None
