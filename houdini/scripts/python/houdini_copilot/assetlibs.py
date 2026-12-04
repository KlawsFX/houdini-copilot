"""The user's asset libraries: folders of ready-made assets (buildings,
trees, rocks, cars) the assistant can find and bring into the scene.

A library is a folder the user points at (Settings > Asset libraries). It is
listed, never opened: the scan reads file names only, and the catalog it
writes stays on this computer. The assistant is told which libraries exist
and looks assets up with the `find_assets` tool, which answers with the file
path and how that kind of file is brought into Houdini.

How a library is brought in comes from three places, most specific first:
a workflow the user showed (nodes they selected, kept as a recipe), the
notes they wrote for the library, and the standard nodes for the format.

What is shared with the Copilot hub: the shown workflow only, as the same
anonymised recipe a kept Build produces (node types, wiring, settings; no
file path, no file name, no library name). The assets, the catalog, the
folder names and the notes never leave this computer.

Stored in WORK_DIR/assets.json as {"libraries": {"<id>": {...}}}, with one
catalog per library in WORK_DIR/assets/<id>.json. Pure Python apart from
capture_workflow, which reads the selected nodes. Nothing here raises to the
caller on I/O problems.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from . import runner

MAX_ASSETS = 20000          # per library; a scan stops listing there
MAX_LIBRARIES = 40
NOTES_CAP = 600             # characters of one library's notes in the prompt
SECTION_CAP = 6000          # characters of the whole prompt section
GROUPS_SHOWN = 8
WORKFLOW_CHARS = 1800       # characters of one shown workflow in a tool answer
DEFAULT_LIMIT = 8
MAX_LIMIT = 25

# Extension -> the name the format goes by here.
FORMATS = {
    ".usd": "usd", ".usda": "usd", ".usdc": "usd", ".usdz": "usd",
    ".fbx": "fbx", ".abc": "abc", ".obj": "obj",
    ".bgeo": "bgeo", ".bgeo.sc": "bgeo", ".bgeo.gz": "bgeo", ".geo": "bgeo",
    ".gltf": "gltf", ".glb": "gltf", ".vdb": "vdb", ".ply": "ply",
    ".stl": "stl", ".hda": "hda", ".hdalc": "hda", ".hdanc": "hda",
    ".otl": "hda",
}
# The standard way in, used when the user has shown or written nothing else.
IMPORT = {
    "usd": "in Solaris a `reference` LOP (File `filepath1`, its own Primitive "
           "Path `primpath` per asset), or `sublayer` for a whole layer; in "
           "SOPs a `usdimport` SOP",
    "fbx": "a `file` SOP for static geometry; `kinefx::fbxcharacterimport` for a "
           "rigged or animated character",
    "abc": "an `alembic` SOP (File `fileName`), or `alembicarchive` at "
           "object level when the hierarchy and transforms matter",
    "obj": "a `file` SOP",
    "bgeo": "a `file` SOP",
    "ply": "a `file` SOP",
    "stl": "a `file` SOP",
    "vdb": "a `file` SOP; it loads as volumes",
    "gltf": "a `gltf` SOP, or `gltf_hierarchy` at object level for a whole "
            "scene with materials",
    "hda": "a digital asset: it has to be installed in Houdini before its "
           "node exists. Ask the user to install it; never install it "
           "yourself",
}
_SKIP_DIRS = frozenset((
    "backup", "__pycache__", "textures", "texture", "tex", "maps",
    "thumbnails", "thumbs", "previews", ".git"))
_FRAME = re.compile(r"^(.*?)[._](\d{3,})$")
_TOKEN = re.compile(r"[A-Za-z]+|\d+")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_NAMEISH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{2,}")
_lock = threading.Lock()


def index_path() -> Path:
    return runner.WORK_DIR / "assets.json"


def _catalog_path(lib_id: str, index: Path | None = None) -> Path:
    return (index or index_path()).parent / "assets" / f"{lib_id}.json"


def _norm(path) -> str:
    return str(path).replace("\\", "/").rstrip("/")


def library_id(root) -> str:
    return hashlib.sha1(_norm(root).lower().encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- storage

def _write(path: Path, data) -> bool:
    """Write atomically. Never raises."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("%s.%d.%d.tmp" % (
            path.name, os.getpid(), threading.get_ident()))
        try:
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        return True
    except (OSError, TypeError, ValueError):
        return False


def load(index: Path | None = None) -> dict:
    """{id: library}. Missing or corrupt file: {}."""
    try:
        data = json.loads((index or index_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = data.get("libraries") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    out = {}
    for lib_id, entry in raw.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("root"), str):
            continue
        counts = {}
        for key in ("formats", "groups"):
            value = entry.get(key)
            counts[key] = ({str(k): int(v) for k, v in value.items()
                            if isinstance(v, int)}
                           if isinstance(value, dict) else {})
        workflows = entry.get("workflows")
        out[str(lib_id)] = {
            "name": str(entry.get("name") or ""),
            "root": _norm(entry["root"]),
            "notes": str(entry.get("notes") or ""),
            "scanned": float(entry.get("scanned") or 0),
            "count": int(entry.get("count") or 0),
            "clipped": bool(entry.get("clipped")),
            "formats": counts["formats"], "groups": counts["groups"],
            "workflows": workflows if isinstance(workflows, dict) else {},
        }
    return out


def save(libraries: dict, index: Path | None = None) -> None:
    _write(index or index_path(), {"libraries": libraries})


def ready(index: Path | None = None) -> bool:
    """There is at least one library with assets in it."""
    return any(lib["count"] for lib in load(index).values())


def catalog(lib_id: str, index: Path | None = None) -> list:
    """[[name, relative path, format, frames], ...] of one library."""
    try:
        data = json.loads(_catalog_path(lib_id, index).read_text(encoding="utf-8"))
        rows = data["assets"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [row for row in rows if isinstance(row, list) and len(row) == 4
            and all(isinstance(v, str) for v in row[:3])]


# ------------------------------------------------------------------- scan

def split_ext(filename: str) -> tuple[str, str]:
    """('oak_01', '.bgeo.sc'); the extension is '' for a file that is not an
    asset."""
    lower = filename.lower()
    for ext in (".bgeo.sc", ".bgeo.gz"):
        if lower.endswith(ext):
            return filename[:-len(ext)], ext
    stem, ext = os.path.splitext(filename)
    return (stem, ext.lower()) if ext.lower() in FORMATS else (filename, "")


def scan(root, stop=None) -> tuple[list, bool]:
    """List the assets under a folder by file name; nothing is opened.
    Returns (rows, clipped). A numbered run (smoke.0001.vdb ...) is one
    asset. A folder that holds a USD file of its own name is one asset: its
    other layers (payload, geometry, materials) are not listed."""
    root = _norm(root)
    found = {}                       # (folder, name, ext) -> [rel, frames]
    clipped = False
    for folder, dirs, files in os.walk(root):
        if stop is not None and stop():
            break
        dirs[:] = sorted(d for d in dirs
                         if not d.startswith(".") and d.lower() not in _SKIP_DIRS)
        rel_folder = _norm(os.path.relpath(folder, root))
        rel_folder = "" if rel_folder == "." else rel_folder
        own = os.path.basename(folder).lower()
        whole = None
        if rel_folder:
            for filename in files:
                stem, ext = split_ext(filename)
                if FORMATS.get(ext) == "usd" and stem.lower() == own:
                    whole = filename
                    break
        if whole is not None:
            files, dirs[:] = [whole], []
        for filename in sorted(files):
            stem, ext = split_ext(filename)
            if not ext or filename.startswith("."):
                continue
            frame = _FRAME.match(stem)
            name = frame.group(1) if frame and frame.group(1) else stem
            rel = (rel_folder + "/" if rel_folder else "") + filename
            key = (rel_folder, name if frame else stem, ext)
            if key in found:
                found[key][1] += 1
                continue
            if len(found) >= MAX_ASSETS:
                clipped = True
                break
            found[key] = [rel, 1]
        if clipped:
            break
    rows = [[key[1], rel, FORMATS[key[2]], frames]
            for key, (rel, frames) in found.items()]
    rows.sort(key=lambda row: row[1].lower())
    return rows, clipped


def _group(rel: str) -> str:
    return rel.split("/", 1)[0] if "/" in rel else ""


def add(root, name: str = "", notes: str = "", stop=None,
        index: Path | None = None) -> str:
    """Scan a folder and list it as a library (again: rescan it, keeping its
    name, notes and workflows). Returns its id, or "" when the folder cannot
    be read, the scan was stopped, or there are too many libraries."""
    root = _norm(root)
    if not root or not os.path.isdir(root):
        return ""
    rows, clipped = scan(root, stop)
    if stop is not None and stop():
        return ""
    lib_id = library_id(root)
    formats, groups = {}, {}
    for _name, rel, fmt, _frames in rows:
        formats[fmt] = formats.get(fmt, 0) + 1
        group = _group(rel)
        if group:
            groups[group] = groups.get(group, 0) + 1
    with _lock:
        libraries = load(index)
        old = libraries.get(lib_id)
        if old is None and len(libraries) >= MAX_LIBRARIES:
            return ""
        if not _write(_catalog_path(lib_id, index), {"assets": rows}):
            return ""
        libraries[lib_id] = {
            "name": (str(name).strip() or (old or {}).get("name")
                     or os.path.basename(root) or root),
            "root": root,
            "notes": str(notes).strip() or (old or {}).get("notes", ""),
            "scanned": time.time(), "count": len(rows), "clipped": clipped,
            "formats": formats, "groups": groups,
            "workflows": (old or {}).get("workflows", {}),
        }
        save(libraries, index)
    return lib_id


def update(lib_id: str, name: str | None = None, notes: str | None = None,
           index: Path | None = None) -> None:
    with _lock:
        libraries = load(index)
        entry = libraries.get(lib_id)
        if entry is None:
            return
        if name is not None and str(name).strip():
            entry["name"] = str(name).strip()
        if notes is not None:
            entry["notes"] = str(notes).strip()
        save(libraries, index)


def remove(lib_id: str, index: Path | None = None) -> None:
    """Forget a library. The folder and its files are not touched."""
    with _lock:
        libraries = load(index)
        if libraries.pop(lib_id, None) is not None:
            save(libraries, index)
        try:
            _catalog_path(lib_id, index).unlink()
        except OSError:
            pass


# ------------------------------------------------------------------ lookup

def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def tokens(text: str) -> set:
    """Lowercase words and numbers of a name or path: 'OakTree_03b' gives
    oak, tree, 03, b. Plurals are folded so 'trees' finds 'tree'."""
    return {_stem(t.lower()) for t in _TOKEN.findall(_CAMEL.sub(" ", str(text)))}


def _how(library: dict, fmt: str) -> str:
    workflow = library["workflows"].get(fmt)
    if isinstance(workflow, dict):
        lines = ["%s: the user showed how. Build this network for each asset "
                 "and verify the node types first:" % fmt]
        if workflow.get("summary"):
            lines.append(str(workflow["summary"])[:WORKFLOW_CHARS])
        if workflow.get("parms"):
            lines.append("The asset's file path goes in: "
                         + ", ".join(str(p) for p in workflow["parms"][:8]))
        return "\n".join(lines)
    return "%s: %s." % (fmt, IMPORT.get(fmt, "a `file` SOP"))


def find(query: str = "", library: str = "", format: str = "",
         limit: int = DEFAULT_LIMIT, index: Path | None = None) -> str:
    """Assets matching the words, as text for the assistant: name, format,
    full path, then how each format found is brought in."""
    libraries = load(index)
    if not libraries:
        return "The user has no asset libraries."
    try:
        limit = max(1, min(int(limit), MAX_LIMIT))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    wanted = tokens(query)
    fmt = FORMATS.get("." + str(format).strip().lower().lstrip("."), "")
    if str(format).strip() and not fmt:
        return "format must be one of: " + ", ".join(sorted(set(FORMATS.values())))
    pick = str(library).strip().lower()
    chosen = {lib_id: lib for lib_id, lib in libraries.items()
              if not pick or pick in lib["name"].lower() or pick == lib_id}
    if not chosen:
        return "No library is called that. Libraries: " + ", ".join(
            sorted(lib["name"] for lib in libraries.values()))

    if not wanted:                    # no words: say what there is to ask for
        lines = ["Give words to search for. What the libraries hold:"]
        for lib in sorted(chosen.values(), key=lambda l: l["name"].lower()):
            lines.append(_library_line(lib))
        return "\n".join(lines)

    hits = []
    for lib_id, lib in chosen.items():
        lib_words = tokens(lib["name"])
        for name, rel, row_fmt, frames in catalog(lib_id, index):
            if fmt and row_fmt != fmt:
                continue
            own = tokens(rel)
            in_name = len(wanted & tokens(name))
            score = len(wanted & (own | lib_words))
            if score:
                hits.append((-score, -in_name, len(rel), rel.lower(),
                             lib_id, name, rel, row_fmt, frames))
    if not hits:
        return ("No asset matches: %s. Try other words, or call find_assets "
                "with no query to see what the libraries hold." % query)
    hits.sort()
    best = -hits[0][0]
    full = [h for h in hits if -h[0] == best]
    shown = (full if len(full) >= limit or best == len(wanted) else hits)[:limit]

    lines = ["%d of %d matching assets%s:" % (
        len(shown), len(hits),
        "" if best == len(wanted) else " (no asset matches every word)")]
    used = {}
    for _s, _n, _l, _r, lib_id, name, rel, row_fmt, frames in shown:
        lib = libraries[lib_id]
        note = ", first of %d numbered files" % frames if frames > 1 else ""
        lines.append("- %s [%s%s] %s/%s  (library: %s)" % (
            name, row_fmt, note, lib["root"], rel, lib["name"]))
        used.setdefault(lib_id, []).append(row_fmt)
    lines.append("")
    lines.append("How to bring them in:")
    for lib_id, formats in used.items():
        lib = libraries[lib_id]
        if lib["notes"]:
            lines.append("%s, the user's notes: %s" % (lib["name"], lib["notes"]))
        for row_fmt in sorted(set(formats)):
            lines.append(_how(lib, row_fmt))
    return "\n".join(lines)


# --------------------------------------------------------------- the prompt

def _counts(counts: dict, shown: int) -> str:
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    text = ", ".join("%s %d" % kv for kv in top[:shown])
    return text + (", and %d more" % (len(top) - shown) if len(top) > shown else "")


def _library_line(lib: dict) -> str:
    line = "- %s: %d assets%s" % (
        lib["name"], lib["count"], " or more" if lib["clipped"] else "")
    if lib["formats"]:
        line += " (%s)" % _counts(lib["formats"], 6)
    if lib["groups"]:
        line += "; folders: " + _counts(lib["groups"], GROUPS_SHOWN)
    return line


def prompt_section(index: Path | None = None) -> str:
    libraries = [lib for lib in load(index).values() if lib["count"]]
    if not libraries:
        return ""
    parts = [
        "## The user's asset libraries",
        "",
        "The user keeps ready-made assets on disk. When a request needs a "
        "ready-made object (a building, tree, rock, car, prop), look for it "
        "with `mcp__library__find_assets` before you model one, and bring it "
        "in the way the tool's answer says.",
        "- Use only a path the tool returned, exactly as returned. Never "
        "guess a path or a file name. If nothing fits, say so and offer to "
        "model it.",
        "- Load the file from where it is. Never copy, move, rename, convert "
        "or write anything inside a library folder.",
        "- A workflow the user showed for a library comes first, then their "
        "notes, then the standard node for the format. Look at each node "
        "with get_node_card before its first use.",
        "- For many copies load each asset once and instance it "
        "(copytopoints, or a point instancer in Solaris).",
        "- After bringing one in, check its bounding box against the scene "
        "scale and its up axis, and fix it with a transform, not in the file.",
        "- These are the user's own files: you may name an asset and its "
        "library in your answer.",
        "",
    ]
    used = sum(len(p) + 1 for p in parts)
    listed = 0
    for lib in sorted(libraries, key=lambda l: l["name"].lower()):
        lines = [_library_line(lib)]
        if lib["notes"]:
            notes = " ".join(lib["notes"].split())
            if len(notes) > NOTES_CAP:
                notes = notes[:NOTES_CAP - 3].rstrip() + "..."
            lines.append("  The user's notes: " + notes)
        shown = sorted(f for f, w in lib["workflows"].items() if isinstance(w, dict))
        if shown:
            lines.append("  The user showed how to bring in: " + ", ".join(shown))
        size = sum(len(line) + 1 for line in lines)
        if used + size > SECTION_CAP:
            break
        parts += lines
        used += size
        listed += 1
    if listed < len(libraries):
        parts.append("- and %d more libraries; find_assets searches all of "
                     "them" % (len(libraries) - listed))
    return "\n".join(parts).rstrip() + "\n"


# ----------------------------------------------------------------- sharing

def _private_names(index: Path | None = None) -> set:
    """Asset names that are not ordinary words: 'oak_tree_03', 'bldgA-12'."""
    names = set()
    for lib_id in load(index):
        for name, _rel, _fmt, _frames in catalog(lib_id, index):
            if len(name) >= 4 and re.search(r"[\d_\-.]", name):
                names.add(name.lower())
    return names


def blank_names(text: str, index: Path | None = None) -> str:
    """Replace the name of any library asset in a text with <asset>, so a
    request that is shared does not say which files the user owns."""
    text = str(text or "")
    if not text:
        return text
    try:
        names = _private_names(index)
    except Exception:
        return text
    if not names:
        return text

    def swap(found):
        word = found.group(0)
        bare = word.rstrip(".")
        if bare.lower() in names or split_ext(bare)[0].lower() in names:
            return "<asset>" + word[len(bare):]
        return word

    return _NAMEISH.sub(swap, text)


# ---------------------------------------------------------------- workflow

def file_parms(nodes, root: str) -> list:
    """[(node name, parm name, format)] for every string parameter of the
    nodes whose value is a file inside the library folder."""
    root = _norm(root).lower() + "/"
    out = []
    for node in nodes:
        try:
            parms = list(node.parms())
        except Exception:
            continue
        for parm in parms:
            try:
                value = parm.eval()
                if not isinstance(value, str) or len(value) > 1024:
                    continue
                path = _norm(value)
                if not path.lower().startswith(root):
                    continue
                ext = split_ext(os.path.basename(path))[1]
                if ext:
                    out.append((str(node.name()), str(parm.name()), FORMATS[ext]))
            except Exception:
                continue
    return out


def capture_workflow(lib_id: str, node_paths: list, hou_module=None,
                     index: Path | None = None) -> str:
    """Learn how the user brings this library's assets in from nodes they
    built and selected. Kept with the library, and as one of the user's
    recipes (which is what is shared when they share: no path, no file
    name). Returns a sentence saying what happened."""
    from . import sharing, sharing_schema
    try:
        import hou as real_hou
    except ImportError:
        real_hou = None
    h = hou_module if hou_module is not None else real_hou
    library = load(index).get(lib_id)
    if h is None or library is None:
        return "Open this from inside Houdini to show a workflow."
    nodes = []
    for path in node_paths or []:
        node = h.node(path)
        if node is None:
            continue
        nodes.append(node)
        try:
            if not node.isLockedHDA():
                nodes += list(node.allSubChildren(recurse_in_locked_nodes=False))
        except Exception:
            pass
    if not nodes:
        return "Select the nodes that bring one asset in, then try again."
    found = file_parms(nodes, library["root"])
    if not found:
        return ("None of the selected nodes loads a file from this library's "
                "folder.")
    formats = sorted({fmt for _node, _parm, fmt in found})
    request = "Bring %s assets from an asset library into Houdini" % (
        " and ".join(formats))
    record = None
    try:
        record = sharing.capture([n.path() for n in nodes
                                  if n.parent() not in nodes], request)
    except Exception:
        record = None
    if record is not None:
        summary = sharing_schema.summarize(record, max_chars=WORKFLOW_CHARS)
        summary = summary.split("\n", 1)[1] if "\n" in summary else summary
    else:   # a single node, or one the recipe rules refuse: name the nodes
        summary = "\n".join(sorted({
            "- %s (%s/%s)" % (n.name(), n.type().category().name(),
                              n.type().name()) for n in nodes}))[:WORKFLOW_CHARS]
    workflow = {"summary": summary, "learned": time.time(),
                "parms": sorted({"%s.%s" % (n, p) for n, p, _f in found})}
    with _lock:
        libraries = load(index)
        if lib_id not in libraries:
            return "That library is no longer listed."
        for fmt in formats:
            libraries[lib_id]["workflows"][fmt] = workflow
        save(libraries, index)
    if record is not None:
        try:
            sharing.keep(record)
        except Exception:
            pass
    return "Learned how to bring in %s assets from %d node%s." % (
        " and ".join(formats), len(nodes), "" if len(nodes) == 1 else "s")


def forget_workflow(lib_id: str, fmt: str, index: Path | None = None) -> None:
    with _lock:
        libraries = load(index)
        if lib_id in libraries and libraries[lib_id]["workflows"].pop(fmt, None):
            save(libraries, index)
