"""Anonymised recipes from the user's own scanned scenes, for the shared library.

The library scan (tools/library/scan.py) dumps scenes to JSON on this
computer. For folders the user chose to share (their own work and the
courses they bought), and only while they share, the networks in those dumps
are turned into the same kind of recipe a kept Build produces and put in the
sharing outbox (sharing.py), where they wait, can be read word for word, and
are withdrawn by opting out. The knowledge is shared; the files, the videos
and the lesson text never are.

What a recipe from a scan holds: node types, wiring, changed parameters and
code. What it never holds: node names (they are replaced by the type name),
comments and sticky notes (in code too), the file name or any folder name,
file and node paths, and anything about an asset that does not ship with
Houdini (a personal or studio tool is one `custom_asset` node: not its name,
not its settings). Asset files and subtitles are never shared.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
import threading
from pathlib import Path

from . import runner, sharing, sharing_schema

MAX_PER_RUN = 200            # recipes queued by one pass
MIN_NODES = 3
DUMP_VERSION = 3             # dumps that mark non-stock assets and file/node reference parms
CUSTOM = "custom_asset"      # what any non-stock asset is called in a recipe
ROOTS = ("/obj", "/stage", "/mat", "/out", "/tasks", "/img", "/ch", "/shop", "/vex")
SCENES = (".hip", ".hiplc", ".hipnc")
FLAGS = {"d": "display", "r": "render", "b": "bypass", "t": "template"}
PLUMBING = {"null", "output", "merge", "switch", "subnet", "geo", "object_merge"}
_NUMBER = re.compile(r"^-?\d+(\.\d+)?([eE]-?\d+)?$")
_VERSION = re.compile(r"^[\d.]+$")
# Folder names too ordinary to identify anyone; blanking them would only
# damage the code and parameter values in a recipe.
_ORDINARY = frozenset((
    "houdini", "scene", "scenes", "project", "projects", "work", "files",
    "file", "test", "tests", "final", "shot", "shots", "render", "renders",
    "cache", "caches", "data", "assets", "asset", "setup", "setups", "main",
    "version", "backup", "hips", "untitled", "desktop", "documents",
    # Course folders are named after Houdini topics, which code also uses.
    "pyro", "vellum", "volume", "volumes", "liquid", "liquids", "fluid",
    "fluids", "flip", "particle", "particles", "smoke", "fire", "destruction",
    "terrain", "solaris", "karma", "lighting", "modeling", "animation",
    "lesson", "lessons", "chapter", "part", "week", "class", "course",
    "courses", "tutorial", "tutorials", "intro", "start", "finish", "exercise",
    "exercises", "example", "examples", "point", "points", "cloud", "clouds",
    "noise", "color", "colour", "attribute", "attributes", "geometry"))
_lock = threading.Lock()


def _library() -> Path:
    return runner.LIBRARY_DB.parent


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def roots() -> list[dict]:
    """The folders the user scanned: [{"path": ..., "own": bool}], where
    `own` means the user chose to share what is learned from it."""
    data = _read(_library() / "roots.json", [])
    return [{"path": str(r["path"]), "own": bool(r.get("own"))}
            for r in data if isinstance(r, dict) and r.get("path")]


def add_root(path: str, own: bool) -> None:
    """Remember a scanned folder, and whether to share what is learned."""
    key = str(Path(path)).lower()
    kept = [r for r in roots() if str(Path(r["path"])).lower() != key]
    kept.append({"path": str(Path(path)), "own": bool(own)})
    _library().mkdir(parents=True, exist_ok=True)
    (_library() / "roots.json").write_text(json.dumps(kept, indent=1), encoding="utf-8")


def _inside(path: str, folders: list[Path]) -> bool:
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    return any(folder == resolved or folder in resolved.parents for folder in folders)


# ------------------------------------------------------------------ recipes

def _base_name(node_type: str) -> str:
    """`Sop/studio::scatter_plus::2.0` -> `scatter_plus`."""
    parts = [p for p in node_type.split("/", 1)[-1].split("::") if not _VERSION.match(p)]
    name = re.sub(r"[^A-Za-z0-9_]", "_", parts[-1] if parts else "node")
    if not name or not (name[0].isalpha() or name[0] == "_"):
        name = "n" + name
    return name[:48]


_EXTENSIONS = (
    "bgeo|geo|sc|abc|usd|usda|usdc|usdz|vdb|exr|png|jpe?g|tiff?|tga|bmp|hdr|rat|pic|"
    "hip|hiplc|hipnc|hda|otl|hdalc|hdanc|obj|fbx|ply|stl|gltf|glb|mtlx|ocio|cube|"
    "mp4|mov|avi|wav|mp3|py|vfl|vex|txt|json|csv|xml|sim|ass|rs|mdd|bclip|clip|lut")
_PATHISH = re.compile("|".join((
    r"/(?:obj|stage|out|mat|shop|img|ch|tasks)(?![A-Za-z])",
    r"(?<![A-Za-z0-9_])op:",
    r"\.\./",
    r"\$\{",
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]",
    r"\\",
    rf"\.(?:{_EXTENSIONS})(?![A-Za-z0-9])",
)), re.I)
_FILE_WITH_SLASH = re.compile(r"[^\s/]\.[A-Za-z][A-Za-z0-9]{0,5}(?![A-Za-z0-9])")
_QUOTED_FILE = re.compile(
    rf"""(["'])[^"'\n]*?\.(?:{_EXTENSIONS})(?![A-Za-z0-9])[^"'\n]*\1""", re.I)
_QUOTED_NODE = re.compile(
    r"""(["'])(?:op:)?(?:/[A-Za-z_][^"'\n]*|\.{1,2}/[^"'\n]*"""
    r"""|[A-Za-z_][\w.\-]*(?:/[\w.\-]+)+)\1""")
_OP_PATH = re.compile(r"""(?<![\w])op:/[^\s"')\],;]+""")
_DIRECTIVE = re.compile(
    r"#\s*(?:include|pragma|define|undef|ifdef|ifndef|if|elif|else|endif|line|error"
    r"|warning)\b")
_INCLUDE = re.compile(r'(#\s*include\s*)(?:"[^"]*"|<([^>]*)>)')
_PYTHON_HINT = re.compile(
    r"^\s*(?:import\s+\w|from\s+[\w.]+\s+import\s|def\s+\w+\s*\(|class\s+\w+)"
    r"|\bhou\.\w|\bkwargs\[", re.M)
_PYTHON_KEYS = frozenset(("python", "pythoncode", "pycode", "pythonscript"))


def _looks_like_path(text: str) -> bool:
    """A one-line value that names a node, a file or a folder."""
    return bool(_PATHISH.search(text) or ("/" in text and _FILE_WITH_SLASH.search(text)))


def _directive(line: str) -> str:
    """A VEX preprocessor line without its comment or the file it includes."""
    for mark in ("//", "/*"):
        line = line.split(mark, 1)[0]

    def include(found):
        target = found.group(2)
        if target is not None and not re.search(r"[\\/]", target):
            return found.group(0)               # <math.h>, a stock header
        return f'{found.group(1)}"<file>"'
    return _INCLUDE.sub(include, line).rstrip()


def _strip_comments(code: str, python: bool) -> str:
    """Remove comments, leaving strings alone. VEX: // and /* */ ; a # line is
    a preprocessor line and stays (an #include loses its file name), unless it
    is not one. Python: # to the end of the line, and docstrings."""
    out, i, n, bol = [], 0, len(code), True
    while i < n:
        c = code[i]
        if c == "\n":
            out.append(c)
            i += 1
            bol = True
            continue
        if c in " \t\r":
            out.append(c)
            i += 1
            continue
        first, bol = bol, False
        if c == "#" and (python or first):
            end = code.find("\n", i)
            end = n if end < 0 else end
            line = code[i:end]
            if not python and _DIRECTIVE.match(line):
                out.append(_directive(line))
            i = end
            continue
        if not python and c == "/" and code[i + 1:i + 2] == "/":
            end = code.find("\n", i)
            i = n if end < 0 else end
            continue
        if not python and c == "/" and code[i + 1:i + 2] == "*":
            end = code.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            bol = first
            continue
        if c in "\"'":
            if python and code.startswith(c * 3, i):
                end = code.find(c * 3, i + 3)
                end = n if end < 0 else end + 3
                stop = code.find("\n", end)
                rest = code[end:n if stop < 0 else stop]
                if not (first and not rest.strip()):     # a docstring is a comment
                    out.append(code[i:end])
                i = end
                continue
            j = i + 1
            while j < n and code[j] != "\n":
                if code[j] == "\\":
                    j += 2
                    continue
                if code[j] == c:
                    j += 1
                    break
                j += 1
            j = min(j, n)
            out.append(code[i:j])
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _code(text: str, key: str, words) -> str | None:
    """Code with no comments, no node or file names, and no folder words."""
    python = key.lower() in _PYTHON_KEYS or bool(_PYTHON_HINT.search(text))
    text = _strip_comments(text, python)
    text = _QUOTED_FILE.sub(lambda m: f"{m.group(1)}<file>{m.group(1)}", text)
    text = _QUOTED_NODE.sub(lambda m: f"{m.group(1)}../node{m.group(1)}", text)
    text = _OP_PATH.sub("../node", text)
    text = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    return _blank(text, words) if text else None


def _number(text: str):
    if not _NUMBER.match(text):
        return None
    value = float(text)
    return int(value) if value.is_integer() and "." not in text and "e" not in text.lower() \
        else value


def _blank(text: str, words) -> str:
    """Blank folder and file names where they stand as a word of their own,
    so a scene called copy_boxes does not damage `copytopoints`."""
    for word in sorted(words, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])",
                      "<name>", text, flags=re.I)
    return text


def _parm(value, words=(), key=""):
    """A dumped value (raw strings) as a recipe value. A one-line value that
    names a node, a file or a folder is dropped; a multi-line one is code."""
    if isinstance(value, str):
        number = _number(value.strip())
        if number is not None:
            return number
        if "\n" in value:
            return _code(value, key, words)
        return None if _looks_like_path(value) else _blank(value, words)
    if isinstance(value, list):
        numbers = [_number(v.strip()) if isinstance(v, str) else None for v in value]
        return numbers if all(n is not None for n in numbers) else None
    return None


def _node_parms(node: dict, words) -> dict:
    """What a node was changed to, minus every file and node reference."""
    skip = {k for field in ("files", "refs") for k in (node.get(field) or [])
            if isinstance(k, str)}
    parms = {}
    for key, value in (node.get("parms") or {}).items():
        if key not in skip:
            clean = _parm(value, words, key)
            if clean is not None:
                parms[key] = clean
    for key, value in (node.get("code") or {}).items():
        if key not in skip and isinstance(value, str):
            clean = _code(value, key, words)
            if clean is not None:
                parms[key] = clean
    return parms


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] or "/"


def _groups(nodes: list[dict]) -> list[list[dict]]:
    """Split a scene into networks small enough to be one recipe each."""
    children = collections.defaultdict(list)
    for node in nodes:
        children[_parent(node["p"])].append(node)

    def subtree(tops):
        out, stack = [], list(reversed(tops))
        while stack:
            node = stack.pop()
            out.append(node)
            if not node.get("own"):      # what is inside an asset stays private
                stack.extend(reversed(children.get(node["p"], ())))
        return out

    found = []

    def take(tops):
        group = subtree(tops)
        if len(group) <= sharing_schema.MAX_NODES:
            if len(group) >= MIN_NODES:
                found.append(group)
            return
        for top in tops:                 # too large: try each inner network
            inner = [] if top.get("own") else children.get(top["p"], [])
            if inner:
                take(inner)

    for root in ROOTS:
        tops = children.get(root, [])
        if root == "/obj":
            for top in tops:             # one recipe per object
                take([top])
        elif tops:
            take(tops)
    return found


def _record(group: list[dict], version: str, secrets, words=()) -> dict | None:
    index = {node["p"]: i for i, node in enumerate(group)}
    counts = collections.Counter()
    out, wires, changed = [], 0, 0
    bases = []
    for node in group:
        own = bool(node.get("own"))      # not a stock asset: nothing of it is shared
        base = CUSTOM if own else _base_name(node["t"])
        bases.append(base)
        counts[base] += 1
        node_type = (f"{str(node['t']).split('/', 1)[0]}/{CUSTOM}" if own
                     else node["t"])
        inputs = [[int(i), index[source], 0] for i, source in node.get("in", [])
                  if source in index and 0 <= int(i) < 64]
        parms = {} if own else _node_parms(node, words)
        wires += len(inputs)
        changed += len(parms)
        out.append({
            "name": f"{base}{counts[base]}", "type": node_type,
            "parent": index.get(_parent(node["p"]), -1),
            "inputs": inputs, "parms": parms,
            "flags": [FLAGS[f] for f in node.get("f", "") if f in FLAGS]})
    if not wires or not changed:
        return None                      # nothing to learn from
    common = collections.Counter(b for b in bases if b not in PLUMBING)
    if not common:
        return None
    request = ("Network from a user's library: "
               + ", ".join(name for name, _count in common.most_common(8)))
    try:
        return sharing_schema.validate({
            "schema": sharing_schema.SCHEMA, "kind": "scan", "houdini": version,
            "request": request, "nodes": out}, secrets)
    except ValueError:
        return None


def recipes(dump: dict, secrets=(), words=()) -> list[dict]:
    """The anonymised recipes in one scene dump. `secrets` are blanked
    anywhere they appear (login, computer name), `words` where they stand
    alone (folder and file names)."""
    if (dump.get("kind") != "scene" or dump.get("v", 1) < DUMP_VERSION
            or not isinstance(dump.get("nodes"), list)):
        return []
    saved = str(dump.get("saved") or "").split(".")
    version = ".".join(saved[:2]) if len(saved) >= 2 and all(
        p.isdigit() for p in saved[:2]) else "0.0"
    found = (_record(group, version, secrets, words)
             for group in _groups(dump["nodes"]))
    return [record for record in found if record]


def _fingerprint(record: dict) -> str:
    body = [[n["type"], n["parent"], n["inputs"], n["parms"]] for n in record["nodes"]]
    return hashlib.sha1(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def _root_of(entry: dict, folders: list[Path]):
    """The shared folder a scanned file belongs to, or None. A file inside
    an archive is found through the archive's place in the folder."""
    src = str(entry.get("src", ""))
    if "!" in src:
        # The scan stores where the archive really is. Older manifests do not,
        # and what cannot be placed is not shared.
        archive = entry.get("zip")
        if not isinstance(archive, str) or not archive:
            return None
        return next((f for f in folders if _inside(archive, [f])), None)
    path = str(entry.get("path", ""))
    return next((f for f in folders if _inside(path, [f])), None)


def _path_words(src: str, root: Path) -> set[str]:
    """Folder, archive and file names under the scanned folder: project,
    client, course and author names live there, so they are blanked
    wherever they appear."""
    parts = [p for p in re.split(r"[\\/!]+", src) if p]
    parts = [re.sub(r"\.[A-Za-z0-9]{2,6}$", "", p) for p in parts]
    words = set()
    for part in (root.name, *parts):
        words.add(part)
        words.update(w for w in re.split(r"[^A-Za-z0-9]+", part) if len(w) >= 4)
    return {w for w in words if len(w) >= 4 and not w.isdigit()
            and w.lower() not in _ORDINARY}


def queue_scanned(limit: int = MAX_PER_RUN) -> int:
    """Queue recipes from the scanned folders the user chose to share.
    Does nothing unless the user shares. Returns how many were queued."""
    if not sharing.sharing_on() or not _lock.acquire(blocking=False):
        return 0
    try:
        own = []
        for root in roots():
            if root["own"]:
                try:
                    own.append(Path(root["path"]).resolve())
                except OSError:
                    pass
        files = _read(_library() / "manifest.json", {}).get("files", {})
        if not own or not files:
            return 0
        seen_path = _library() / "shared_scans.json"
        seen = set(_read(seen_path, []))
        secrets = tuple(sharing._secrets())
        queued = 0
        for sha, entry in files.items():
            if queued >= limit:
                break
            if (entry.get("kind") != "scene" or entry.get("ext") not in SCENES
                    or f"scene:{sha}" in seen):
                continue
            root = _root_of(entry, own)
            if root is None:
                continue
            dump = _read(_library() / "dumps" / f"{sha}.json", None)
            if not isinstance(dump, dict):
                continue
            version = dump.get("v", 1)
            if not isinstance(version, int) or version < DUMP_VERSION:
                continue                 # not marked done: a re-dump can still be shared
            complete = True
            words = _path_words(str(entry.get("src", "")), root)
            for record in recipes(dump, secrets, words):
                mark = _fingerprint(record)
                if mark in seen:
                    continue
                if queued >= limit:
                    complete = False
                    break
                if not sharing.sharing_on():     # opted out meanwhile
                    return queued
                sharing.queue(record)
                seen.add(mark)
                queued += 1
            if complete:
                seen.add(f"scene:{sha}")
        seen_path.write_text(json.dumps(sorted(seen)), encoding="utf-8")
        return queued
    finally:
        _lock.release()
