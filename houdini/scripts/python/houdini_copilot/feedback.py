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
user can email. The update check asks GitHub's releases (the hub as the
fallback) for the latest version at most once an hour, and a copy the Setup
installed can download and run the new Setup itself. Nothing here raises to
the caller except the download and install steps, which raise UpdateError.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import time
import urllib.error
import urllib.parse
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
CHECK_EVERY = 3600              # GitHub allows 60 anonymous calls an hour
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
#
# The newest release is asked of GitHub, where the releases are public, with
# the hub's /v1/version as the fallback when GitHub cannot be reached. The
# request carries nothing about the user. Three things are read from GitHub's
# answer: the version, and the size and SHA-256 of that version's Setup.
# Every link is built here from the version, never taken from an answer.

RELEASES_API = "https://api.github.com/repos/KlawsFX/houdini-copilot/releases/latest"
DOWNLOAD_PAGE = "https://github.com/KlawsFX/houdini-copilot/"
SETUP_NAME = "HoudiniCopilot-Setup-{}.exe"
MAX_API_BYTES = 2 * 1024 * 1024     # GitHub's answer, release notes included
MAX_SETUP_BYTES = 300 * 1024 * 1024
DOWNLOAD_DEADLINE = 20 * 60         # seconds for the whole Setup download
DOWNLOAD_TIMEOUT = 30               # one connect or one read
# Where a release download may go: GitHub sends it on to its file servers.
RELEASE_HOSTS = ("github.com", "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com")
SETUP_FLAGS = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
_VERSION_TEXT = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}", re.ASCII)
_RELEASE_TAG = re.compile(r"releases/tag/v([0-9]{1,4}(?:\.[0-9]{1,4}){1,3})", re.ASCII)
_SHA256 = re.compile(r"(?:sha256:)?([0-9a-f]{64})", re.ASCII)


class UpdateError(Exception):
    """A download or install that did not happen; the text is for the user."""


def releases_api() -> str:
    """GitHub's latest-release address, '' when it must not be asked.

    HOUDINI_COPILOT_RELEASES_URL overrides it, and set to nothing switches
    it off. A redirected Copilot folder (HOUDINI_COPILOT_HOME: tests and
    sandboxes) never asks GitHub unless an address is given as well."""
    value = os.environ.get("HOUDINI_COPILOT_RELEASES_URL")
    if value is None:
        value = "" if os.environ.get("HOUDINI_COPILOT_HOME") else RELEASES_API
    return value.strip()


def _cache_path() -> Path:
    return runner.WORK_DIR / "version.json"


def _read_cache() -> dict:
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def release_url(version: str) -> str:
    return DOWNLOAD_PAGE + "releases/tag/v" + version


def setup_url(version: str) -> str:
    """The Setup of `version` in the official releases."""
    return (DOWNLOAD_PAGE + "releases/download/v" + version + "/"
            + SETUP_NAME.format(version))


def safe_download_url(url) -> str:
    """`url` when it is exactly a link release_url builds, else ''."""
    if not isinstance(url, str) or not url.startswith(DOWNLOAD_PAGE):
        return ""
    found = _RELEASE_TAG.fullmatch(url[len(DOWNLOAD_PAGE):])
    return url if found else ""


def _digest(value) -> str:
    """The hex of 'sha256:<64 hex>' (or of the bare hex), else ''."""
    if not isinstance(value, str):
        return ""
    found = _SHA256.fullmatch(value.strip().lower())
    return found.group(1) if found else ""


def _asset_size(value) -> int:
    return value if type(value) is int and 0 < value <= MAX_SETUP_BYTES else 0


def _info(version, url=None, size=None, sha256=None) -> dict | None:
    """{"version", "url"} for a plain dotted version ('v' allowed in front,
    which is dropped), plus "size" and "sha256" of its Setup when both are
    sound. The link is built; `url` is ignored."""
    if not isinstance(version, str):
        return None
    text = version.strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    if not _VERSION_TEXT.fullmatch(text):
        return None
    info = {"version": text, "url": release_url(text)}
    size, sha256 = _asset_size(size), _digest(sha256)
    if size and sha256:
        info.update(size=size, sha256=sha256)
    return info


def _from_github(body) -> dict | None:
    """The release in GitHub's latest-release answer, or None."""
    if not isinstance(body, dict) or body.get("draft") or body.get("prerelease"):
        return None
    tag = body.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        return None
    info = _info(tag)
    if info is None:
        return None
    wanted = SETUP_NAME.format(info["version"])
    assets = body.get("assets")
    for asset in assets if isinstance(assets, list) else []:
        if isinstance(asset, dict) and asset.get("name") == wanted:
            return _info(info["version"], size=asset.get("size"),
                         sha256=asset.get("digest"))
    return info


def _ask(url: str, headers: dict, limit: int):
    request = urllib.request.Request(
        url, headers={"User-Agent": "houdini-copilot", **headers})
    with sharing.open_url(request, timeout=TIMEOUT) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("the answer is too large")
    return json.loads(data.decode("utf-8"))


def _from_cache(data: dict) -> dict | None:
    return _info(data.get("version"), size=data.get("size"),
                 sha256=data.get("sha256"))


def latest(force: bool = False) -> dict | None:
    """{"version", "url"} of the newest release (with "size" and "sha256"
    of its Setup when GitHub gave them). A check that worked is reused for
    CHECK_EVERY; a failed one is not remembered, so the next launch asks
    again. None when contact is off, before the first-run notice, or when
    nothing is known."""
    try:
        prefs = sharing.prefs()
        # A second guard behind the panel's: no request before the notice.
        if prefs["offline"] or not prefs["noticed"]:
            return None
        releases = releases_api()
        hub = sharing.endpoint() if sharing.available() else ""
        if not releases and not hub:
            return None
        cache = _read_cache()
        if cache.get("endpoint") != hub or cache.get("releases", "") != releases:
            cache = {}
        checked = cache.get("checked")
        if (not force and isinstance(checked, (int, float))
                and 0 <= time.time() - checked < CHECK_EVERY):
            return _from_cache(cache)
        found = None
        if releases:
            try:
                body = _ask(releases, {"Accept": "application/vnd.github+json",
                                       "X-GitHub-Api-Version": "2022-11-28"},
                            MAX_API_BYTES)
                if isinstance(body, dict):
                    found = _from_github(body) or {"version": ""}
            except Exception:
                found = None
        if found is None and hub:
            try:
                body = _ask(hub + "/v1/version", {}, 64 * 1024)
                if isinstance(body, dict):
                    found = _info(body.get("version")) or {"version": ""}
            except Exception:
                found = None
        if found is None:
            return _from_cache(cache)     # the last answer, not renewed
        runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path().write_text(json.dumps({
            "endpoint": hub, "releases": releases, "checked": time.time(),
            "version": found.get("version", ""), "size": found.get("size", 0),
            "sha256": found.get("sha256", "")}), encoding="utf-8")
        return _from_cache(found)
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


# ------------------------------------------------------- one-click update
#
# Only a copy the Windows Setup installed updates itself: the Setup of the
# new version is downloaded from the official releases, checked against the
# size and SHA-256 GitHub published for it, and run silently over the same
# folder. Copilot's own server must name the same SHA-256 first, so whoever
# takes over the release page alone cannot install anything. A developer checkout, or macOS and Linux, opens the release page.

NO_DIGEST = ("This release has no checksum to check the download against, "
             "so it was not installed.")
BAD_DIGEST = ("The download did not match the release, so it was deleted "
              "and nothing was installed.")

UNCONFIRMED = ("Copilot's server has not confirmed this Setup, so it was not "
               "installed. Try again later.")


def confirmed(info: dict) -> bool:
    """Copilot's own server names this version and this SHA-256 as well."""
    try:
        if not sharing.available():
            return False
        body = _ask(sharing.endpoint() + "/v1/version", {}, 64 * 1024)
        named = _info(body.get("version"))
        digest = _digest(body.get("sha256"))
    except Exception:
        return False
    return bool(named and digest and named["version"] == info.get("version")
                and digest == info.get("sha256"))


def updates_dir() -> Path:
    return runner.WORK_DIR / "updates"


def install_kind(root=None, system: str | None = None) -> str:
    """'setup' for a copy the Windows Setup installed, 'dev' for a git
    checkout, 'other' for the rest (a zip copy, macOS, Linux)."""
    try:
        root = Path(root or runner.REPO_ROOT)
        if (root / ".git").exists():
            return "dev"
        if (system or platform.system()) == "Windows" \
                and (root / "unins000.exe").is_file():
            return "setup"
    except Exception:
        pass
    return "other"


def allowed_url(url, hosts=RELEASE_HOSTS, schemes=("https",)) -> bool:
    """`url` uses one of `schemes`, names one of `hosts` exactly, and has no
    user name, password or odd port."""
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    scheme = parts.scheme.lower()
    if scheme not in schemes or parts.username is not None or parts.password is not None:
        return False
    if (parts.hostname or "") not in hosts:
        return False
    return port is None or scheme != "https" or port == 443


class _ReleaseRedirect(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to the release hosts, over the same rules."""

    max_redirections = 5

    def __init__(self, hosts, schemes):
        super().__init__()
        self.hosts, self.schemes = tuple(hosts), tuple(schemes)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not allowed_url(target, self.hosts, self.schemes):
            raise urllib.error.HTTPError(
                req.full_url, code, "redirect to another site refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, target)


def clean_downloads(keep: str = "", folder=None) -> None:
    """Delete old Setups and half downloads; `keep` names a file to spare."""
    folder = Path(folder or updates_dir())
    try:
        entries = list(folder.iterdir())
    except OSError:
        return
    for path in entries:
        if keep and path.name == keep:
            continue
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass                    # a Setup that is still running


def download_setup(info, folder=None, progress=None, opener=None,
                   hosts=RELEASE_HOSTS, schemes=("https",), url: str | None = None,
                   cap: int = MAX_SETUP_BYTES,
                   deadline: float = DOWNLOAD_DEADLINE) -> Path:
    """Download the Setup of the release `info` (from latest()) and return
    its path. It is checked against the published size and SHA-256 before it
    is kept. Raises UpdateError with a sentence for the user; nothing is left
    on disk then. `opener`, `url`, `hosts` and `schemes` are for tests."""
    info = info if isinstance(info, dict) else {}
    checked = _info(info.get("version"), size=info.get("size"),
                    sha256=info.get("sha256"))
    if checked is None:
        raise UpdateError("The new version could not be read.")
    if not checked.get("sha256"):
        raise UpdateError(NO_DIGEST)
    size, version = checked["size"], checked["version"]
    if size > cap:
        raise UpdateError("The new Setup is larger than expected, so it was "
                          "not downloaded.")
    url = url or setup_url(version)
    if not allowed_url(url, hosts, schemes):
        raise UpdateError("The download address is not an official release.")
    if not confirmed(checked):
        raise UpdateError(UNCONFIRMED)
    folder = Path(folder or updates_dir())
    name = SETUP_NAME.format(version)
    final, part = folder / name, folder / (name + ".part")
    opener = opener or urllib.request.build_opener(_ReleaseRedirect(hosts, schemes))
    request = urllib.request.Request(url, headers={
        "User-Agent": "houdini-copilot", "Accept": "application/octet-stream"})
    started = time.monotonic()
    digest = hashlib.sha256()
    done = 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        clean_downloads(folder=folder)
        with opener.open(request, timeout=DOWNLOAD_TIMEOUT) as response:
            if not allowed_url(response.geturl(), hosts, schemes):
                raise UpdateError("The download was sent to another site, so it "
                                  "was stopped.")
            length = (response.headers.get("Content-Length") or "").strip()
            if length.isdigit() and int(length) != size:
                raise UpdateError(BAD_DIGEST)
            with open(part, "wb") as out:
                while True:
                    if time.monotonic() - started > deadline:
                        raise UpdateError("The download took too long. Try "
                                          "again later.")
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > size or done > cap:
                        raise UpdateError(BAD_DIGEST)
                    digest.update(chunk)
                    out.write(chunk)
                    if progress is not None:
                        progress(done, size)
        if done != size or digest.hexdigest() != checked["sha256"]:
            raise UpdateError(BAD_DIGEST)
        os.replace(part, final)
        return final
    except UpdateError:
        _remove(part)
        raise
    except Exception as exc:
        _remove(part)
        reason = getattr(exc, "reason", None) or exc
        raise UpdateError(f"The download failed ({str(reason)[:120]}).") from None


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def setup_command(path, root=None) -> list:
    """The command that installs the Setup at `path` silently over `root`
    (default: this copy's folder)."""
    return [str(path), *SETUP_FLAGS, f"/DIR={Path(root or runner.REPO_ROOT)}"]


def _spawn(command: list):
    """Start the Setup on its own, so it outlives Houdini closing."""
    import subprocess
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, close_fds=True,
                   cwd=str(Path(command[0]).parent))
    try:
        return subprocess.Popen(command, creationflags=flags | 0x01000000,
                                **options)      # CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        return subprocess.Popen(command, creationflags=flags, **options)


def launch_setup(path, root=None, launcher=None):
    """Run the downloaded Setup silently over this copy; returns what the
    launcher returns (a Popen by default). Raises UpdateError."""
    command = setup_command(path, root)
    try:
        return (launcher or _spawn)(command)
    except Exception as exc:
        raise UpdateError(f"The Setup could not be started ({str(exc)[:120]}).") from None
