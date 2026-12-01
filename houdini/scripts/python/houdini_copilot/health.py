"""Scene health check: a read-only scan for what makes a scene slow, fragile or wasteful.

No AI and no cooking. The scan only reads what Houdini already holds: node
names, flags and wiring, parameter values that are plain numbers or strings,
the errors and warnings the last cook left behind, and how often each node
has cooked. It never changes the scene (no flags, selection, parameters or
frame) and never raises.

What it can and cannot see, checked against Houdini 22:
  * node.errors(), warnings(), cookCount(), isHardLocked(), outputs() and
    dependents() read stored state and do not cook.
  * node.isTimeDependent() DOES cook, so it is not used. A node counts as
    time dependent when one of its own parameters is (Parm.isTimeDependent
    does not cook).
  * node.geometry() cooks, so geometry sizes are not reported.
  * node.lastCookTime() only holds a value when Houdini has been timing
    cooks. In a plain session it is 0 and the scan says so.
  * Parameters with an expression or channel are skipped: evaluating them
    could cook another node.

report() turns the result into compact text for the assistant, headline()
into one line for the panel.
"""

from __future__ import annotations

import os
import re
import time

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

# Every limit in one place. A rule flags a node of one of these types
# (matched on the base type name, so versions and namespaces do not matter)
# when its parameter is above "max" or below "min" (and above zero). "when"
# lists parameters that must hold a given value for the rule to apply.
THRESHOLDS = {
    "scatter_points": {
        "category": "Sop", "types": ("scatter",), "parm": "npts", "kind": "max",
        "limit": 5_000_000, "label": "Scatter points",
        "when": {"generateby": 0, "forcetotal": 1}},
    "pointgenerate_points": {
        "category": "Sop", "types": ("pointgenerate",), "parm": "npts", "kind": "max",
        "limit": 5_000_000, "label": "Generated points"},
    "grid_rows": {
        "category": "Sop", "types": ("grid",), "parm": "rows", "kind": "max",
        "limit": 3000, "label": "Grid rows"},
    "grid_columns": {
        "category": "Sop", "types": ("grid",), "parm": "cols", "kind": "max",
        "limit": 3000, "label": "Grid columns"},
    "subdivision_depth": {
        "category": "Sop", "types": ("subdivide",), "parm": "iterations", "kind": "max",
        "limit": 4, "label": "Subdivision depth"},
    "copy_count": {
        "category": "Sop", "types": ("copy", "duplicate"), "parm": "ncy", "kind": "max",
        "limit": 10_000, "label": "Number of copies"},
    "isooffset_division": {
        "category": "Sop", "types": ("isooffset",), "parm": "divsize", "kind": "min",
        "limit": 0.01, "label": "Division size"},
    "vdb_voxel_size": {
        "category": "Sop", "types": ("vdbfrompolygons", "vdbfromparticles"),
        "parm": "voxelsize", "kind": "min", "limit": 0.005, "label": "Voxel size"},
    "pyro_voxel_size": {
        "category": "Sop", "types": ("pyrosolver",), "parm": "divsize", "kind": "min",
        "limit": 0.02, "label": "Pyro division size"},
    "flip_particle_separation": {
        "category": "Sop", "types": ("flipsolver", "flipsource"), "parm": "particlesep",
        "kind": "min", "limit": 0.02, "label": "Particle separation"},
    "flip_substeps": {
        "category": "Sop", "types": ("flipsolver",), "parm": "substeps", "kind": "max",
        "limit": 8, "label": "FLIP substeps"},
    "pyro_substeps": {
        "category": "Sop", "types": ("pyrosolver",), "parm": "substeps", "kind": "max",
        "limit": 4, "label": "Pyro substeps"},
    "vellum_substeps": {
        "category": "Sop", "types": ("vellumsolver",), "parm": "substeps", "kind": "max",
        "limit": 10, "label": "Vellum substeps"},
    "rbd_substeps": {
        "category": "Sop", "types": ("rbdbulletsolver",), "parm": "substeps", "kind": "max",
        "limit": 20, "label": "RBD substeps"},
    "mpm_substeps": {
        "category": "Sop", "types": ("mpmsolver",), "parm": "globalsubsteps", "kind": "max",
        "limit": 8, "label": "MPM substeps"},
    "dopnet_substeps": {
        "category": "Object", "types": ("dopnet",), "parm": "substep", "kind": "max",
        "limit": 5, "label": "DOP network substeps"},
}

# Other limits.
MAX_ITEMS = 15              # entries kept per finding (the count stays complete)
SCAN_SECONDS = 12.0         # stop walking after this long
SLOW_MIN_MS = 1.0           # a recorded cook time below this is not worth listing
RECOOK_MIN = 100            # a node cooked this often is listed as busy
TD_MIN_BELOW = 4            # a time-dependent node needs this many nodes below it
MAX_FILE_CHECKS = 300       # disk lookups per scan
BFS_LIMIT = 300             # nodes followed when looking downstream

# Node types by base name.
SIM_SOP_TYPES = frozenset({
    "pyrosolver", "flipsolver", "vellumsolver", "rbdbulletsolver", "mpmsolver",
    "whitewatersolver", "shallowwatersolver", "ripplesolver", "solver", "dopnet"})
CACHE_TYPES = frozenset({
    "filecache", "cache", "rop_geometry", "rop_alembic", "rop_fbx", "rop_vdb"})
WRITING_TYPES = frozenset({"filecache", "rop_geometry", "rop_alembic", "rop_fbx", "rop_vdb"})
LOADER_TYPES = frozenset({"filecache", "file", "dopimport", "cache"})
OUTPUT_PARMS = frozenset({
    "sopoutput", "vm_picture", "picture", "lopoutput", "outputimage", "output",
    "copoutput", "savepath", "outputfile"})
OUTPUT_NAME = re.compile(r"^out", re.IGNORECASE)
# object merge keeps its node paths in a multiparm: count parm, name prefix
MULTI_NODE_REFS = {"object_merge": ("numobj", "objpath")}
SKIP_PATH_PREFIXES = ("op:", "opdef:", "oplib:", "temp:", "http:", "https:")

KINDS = ("errors", "uncached_sims", "broken_refs", "heavy", "warnings",
         "time_dependent", "dead", "slow", "recooked", "locked")
TITLES = {
    "errors": "Nodes with errors",
    "warnings": "Nodes with warnings",
    "slow": "Slowest nodes (last recorded cook)",
    "recooked": "Most recooked nodes (cook count)",
    "uncached_sims": "Simulations not cached to disk",
    "heavy": "Heavy or risky settings",
    "dead": "Dead branches (no output, not shown or rendered)",
    "broken_refs": "Broken references",
    "time_dependent": "Time-dependent nodes that recook everything below them each frame",
    "locked": "Locked nodes holding embedded geometry",
}
NAMES = {  # how a count reads in the headline: (one, many)
    "errors": ("error", "errors"),
    "warnings": ("warning", "warnings"),
    "uncached_sims": ("uncached sim", "uncached sims"),
    "broken_refs": ("broken reference", "broken references"),
    "heavy": ("heavy setting", "heavy settings"),
    "dead": ("dead node", "dead nodes"),
    "time_dependent": ("time-dependent node", "time-dependent nodes"),
}
HEADLINE_PARTS = 4
CUT_NOTE_ROOM = 90          # report() keeps this much free for its "cut" note


# ---------------------------------------------------------------- helpers

def _rules_by_type() -> dict:
    table: dict = {}
    for rule in THRESHOLDS.values():
        for base in rule["types"]:
            table.setdefault((rule["category"], base), []).append(rule)
    return table


_RULES = _rules_by_type()


def _base(ntype) -> str:
    """Type name without namespace or version: 'scatter::2.0' -> 'scatter'."""
    try:
        base = ntype.nameComponents()[2]
        if base:
            return base
    except Exception:
        pass
    return str(ntype.name()).split("::")[0]


def _short(text, width=140) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[:width - 3] + "..."


def _number(value) -> str:
    if isinstance(value, float) and value != int(value):
        return f"{value:g}"
    return f"{int(value):,}"


class _Bucket:
    """One finding: the full count and the first MAX_ITEMS entries."""

    def __init__(self):
        self.count = 0
        self.items: list = []

    def add(self, path, detail):
        self.count += 1
        if len(self.items) < MAX_ITEMS:
            self.items.append({"path": str(path), "detail": _short(detail)})

    def out(self) -> dict:
        return {"count": self.count, "items": self.items}


def _flag(node, name) -> bool:
    try:
        fn = getattr(node, name, None)
        return bool(fn()) if fn else False
    except Exception:
        return False


def _call(node, name, default):
    """Call a no-argument node method that may not exist on every node kind."""
    try:
        return getattr(node, name)()
    except Exception:
        return default


def _reports_a_child(node) -> bool:
    """True for a network (not an asset) whose message only repeats a child's own."""
    try:
        if _flag(node, "isLockedHDA"):
            return False
        return any(kid.errors() or kid.warnings() for kid in node.children())
    except Exception:
        return False


def _downstream(node, want=None, limit=BFS_LIMIT):
    """Walk the outputs below a node. Returns (nodes seen, a match for want or None)."""
    seen = {node.path()}
    stack = [node]
    found = None
    while stack and len(seen) <= limit:
        current = stack.pop()
        try:
            outs = current.outputs()
        except Exception:
            continue
        for out in outs:
            path = out.path()
            if path in seen:
                continue
            seen.add(path)
            if want is not None and found is None and want(out):
                found = out
            stack.append(out)
    return len(seen) - 1, found


def _is_cache(node) -> bool:
    try:
        return _base(node.type()) in CACHE_TYPES and not node.isBypassed()
    except Exception:
        return False


_TYPE_PARMS: dict = {}


def _type_parms(ntype):
    """(file parameter names, node path parameter names) of a node type, cached."""
    key = ntype.nameWithCategory()
    hit = _TYPE_PARMS.get(key)
    if hit is None:
        files, refs = [], []
        try:
            for tpl in ntype.parmTemplateGroup().entriesWithoutFolders():
                if tpl.type() != hou.parmTemplateType.String or tpl.numComponents() != 1:
                    continue
                if "#" in tpl.name():
                    continue
                kind = tpl.stringType()
                if kind == hou.stringParmType.FileReference:
                    # folders are usually where output goes; pre/post are scripts
                    if tpl.fileType() == hou.fileType.Directory:
                        continue
                    if tpl.name().startswith(("pre", "post")):
                        continue
                    files.append(tpl.name())
                elif kind == hou.stringParmType.NodeReference:
                    refs.append(tpl.name())
        except Exception:
            pass
        hit = _TYPE_PARMS[key] = (tuple(files), tuple(refs))
    return hit


def _plain_string(node, name):
    """The raw string of a parameter, or None when it is an expression or unsafe."""
    parm = node.parm(name)
    if parm is None or parm.keyframes():
        return None
    try:
        if parm.isDisabled() or parm.isHidden():
            return None
    except Exception:
        pass
    raw = parm.unexpandedString()
    if not raw or "`" in raw:
        return None
    return raw


DISK_SECONDS = 3.0          # all disk checks of one scan together
_disk = {"since": 0.0, "spent": 0.0}


def _exists(path: str):
    """os.path.exists with a budget, None when it could not be checked.
    Network paths are skipped: an offline server can block for a minute."""
    now = time.monotonic()
    if now - _disk["since"] > 30.0:          # a new scan
        _disk["since"], _disk["spent"] = now, 0.0
    if path.startswith(("//", "\\\\")) or _disk["spent"] > DISK_SECONDS:
        return None
    found = os.path.exists(path)
    _disk["spent"] += time.monotonic() - now
    return found


def _missing_file(node, name, frame):
    """The expanded path when the file is missing on disk, else None."""
    raw = _plain_string(node, name)
    if raw is None or raw.lower().startswith(SKIP_PATH_PREFIXES):
        return None
    try:
        if node.parm(name).isAtDefault():  # defaults are resolved by Houdini itself
            return None
    except Exception:
        pass
    if "\n" in raw or ";" in raw:
        return None
    if any(ch in raw for ch in "*?<>"):
        return None
    raw = raw.replace("${OS}", node.name()).replace("$OS", node.name())
    path = hou.text.expandStringAtFrame(raw, frame)
    if re.search(r"%\d*d", path):
        try:
            path = path % int(frame)
        except Exception:
            return None
    if not path or "$" in path or path.lower().startswith(SKIP_PATH_PREFIXES):
        return None
    return path if _exists(path) is False else None


def _missing_node(node, raw):
    if "*" in raw or " " in raw.strip():
        return False
    try:
        return node.node(raw) is None
    except Exception:
        return False


def _heavy(node, rules, bucket):
    for rule in rules:
        parm = node.parm(rule["parm"])
        if parm is None or parm.keyframes():
            continue
        if any(_condition_fails(node, key, want) for key, want in rule.get("when", {}).items()):
            continue
        value = parm.eval()
        if not isinstance(value, (int, float)):
            continue
        if rule["kind"] == "max" and value > rule["limit"]:
            bucket.add(node.path(), f"{rule['label']} {_number(value)} is over {_number(rule['limit'])}")
        elif rule["kind"] == "min" and 0 < value < rule["limit"]:
            bucket.add(node.path(), f"{rule['label']} {_number(value)} is under {_number(rule['limit'])}")


def _condition_fails(node, key, want) -> bool:
    other = node.parm(key)
    if other is None or other.keyframes():
        return False
    return other.eval() != want


def _dead_candidate(node, category) -> bool:
    """A SOP or LOP with no outputs that nothing shows, renders or reads."""
    if category not in ("Sop", "Lop"):
        return False
    base = _base(node.type())
    if base == "output" or "rop" in base or "render" in base:
        return False
    if OUTPUT_NAME.match(node.name()):
        return False
    if isinstance(node, getattr(hou, "RopNode", ())):
        return False
    if node.outputs():
        return False
    for flag in ("isDisplayFlagSet", "isRenderFlagSet", "isTemplateFlagSet"):
        if _flag(node, flag):
            return False
    return not node.dependents()


def _time_dependent_parm(node):
    """Name of a parameter that changes with time (reading this does not cook)."""
    for parm in node.parms():
        try:
            if not parm.isTimeDependent():
                continue
            tpl = parm.parmTemplate()
            if tpl.type() == hou.parmTemplateType.String and \
                    tpl.stringType() == hou.stringParmType.FileReference:
                continue
            return parm.name()
        except Exception:
            continue
    return None


def _start_frame() -> float:
    try:
        return float(hou.playbar.frameRange()[0])
    except Exception:
        return 1.0


# ------------------------------------------------------------------- scan

def scan(max_nodes: int = 5000) -> dict:
    """Read the open scene and return its findings. Never cooks, never raises."""
    if hou is None:
        return {"available": False, "error": "Houdini is not running", "truncated": False,
                "scanned": 0, "findings": {}, "facts": {}, "notes": []}
    try:
        return _scan(max(1, int(max_nodes)))
    except Exception as exc:  # the scan must never break the panel
        return {"available": True, "error": f"{type(exc).__name__}: {exc}"[:200],
                "truncated": False, "scanned": 0, "findings": {}, "facts": {}, "notes": []}


def _scan(max_nodes: int) -> dict:
    _TYPE_PARMS.clear()
    started = time.monotonic()
    buckets = {kind: _Bucket() for kind in KINDS}
    notes: list = []
    counts: dict = {}
    scanned = 0
    truncated = False
    frame = _start_frame()
    file_checks = 0
    timed = 0
    slow: list = []
    recooked: list = []
    sims: list = []
    dopnets: list = []
    importers: list = []
    dead: list = []
    td: list = []
    out_of_time = False

    queue = [hou.node("/")]
    head = 0
    while head < len(queue) and not truncated:
        parent = queue[head]
        head += 1
        try:
            kids = parent.children()
        except Exception:
            continue
        for node in kids:
            if scanned >= max_nodes:
                truncated = True
                break
            if time.monotonic() - started > SCAN_SECONDS:
                truncated = out_of_time = True
                break
            scanned += 1
            try:
                category = node.type().category().name()
                base = _base(node.type())
                path = node.path()
                counts[category] = counts.get(category, 0) + 1

                errors = node.errors()
                warnings = node.warnings()
                if (errors or warnings) and _reports_a_child(node):
                    errors = warnings = ()
                if errors:
                    buckets["errors"].add(path, errors[0])
                if warnings:
                    buckets["warnings"].add(path, warnings[0])

                cooks = _call(node, "cookCount", 0)
                last_ms = _call(node, "lastCookTime", 0.0)
                if last_ms and last_ms > 0:
                    timed += 1
                    if last_ms >= SLOW_MIN_MS:
                        slow.append((last_ms, path, cooks))
                if cooks >= RECOOK_MIN:
                    recooked.append((cooks, path))

                if _flag(node, "isHardLocked"):
                    buckets["locked"].add(path, "locked, geometry is stored in the file")

                rules = _RULES.get((category, base))
                if rules:
                    _heavy(node, rules, buckets["heavy"])

                if category == "Object" and base == "dopnet":
                    dopnets.append(node)
                elif category == "Sop" and base in SIM_SOP_TYPES:
                    sims.append(node)
                if category == "Sop" and base == "dopimport":
                    importers.append(node)

                if category != "Driver" and file_checks < MAX_FILE_CHECKS and not node.type().isManager():
                    files, refs = _type_parms(node.type())
                    for name in files:
                        if name in OUTPUT_PARMS:
                            continue
                        if base in WRITING_TYPES:
                            load = node.parm("loadfromdisk")
                            if load is None or not load.eval():
                                continue
                        file_checks += 1
                        missing = _missing_file(node, name, frame)
                        if missing:
                            buckets["broken_refs"].add(path, f"{name}: file not found: {missing}")
                    for name in refs:
                        raw = _plain_string(node, name)
                        if raw and _missing_node(node, raw):
                            buckets["broken_refs"].add(path, f"{name}: no node at {raw}")
                    multi = MULTI_NODE_REFS.get(base)
                    if multi:
                        count_parm = node.parm(multi[0])
                        total = int(count_parm.eval()) if count_parm is not None else 0
                        for i in range(1, min(total, 200) + 1):
                            name = f"{multi[1]}{i}"
                            on = node.parm(f"enable{i}")
                            if on is not None and not on.eval():
                                continue
                            raw = _plain_string(node, name)
                            if raw and _missing_node(node, raw):
                                buckets["broken_refs"].add(path, f"{name}: no node at {raw}")

                if _dead_candidate(node, category):
                    dead.append(node)
                if category == "Sop" and base not in LOADER_TYPES:
                    name = _time_dependent_parm(node)
                    if name:
                        td.append((node, name))

                locked_hda = _flag(node, "isLockedHDA")
                if not locked_hda:
                    queue.append(node)
            except Exception:
                continue

    for node in dead:
        buckets["dead"].add(node.path(), "no outputs, not displayed, not rendered, nothing refers to it")

    for node in sims:
        try:
            _, cache = _downstream(node, _is_cache)
            if cache is None:
                buckets["uncached_sims"].add(
                    node.path(), f"{_base(node.type())} with no File Cache below it")
        except Exception:
            continue
    for dopnet in dopnets:
        try:
            readers = [n for n in importers if _imports(n, dopnet)]
            if any(_downstream(n, _is_cache)[1] is not None for n in readers):
                continue
            if readers:
                detail = f"DOP network read by {len(readers)} DOP Import, none goes into a File Cache"
            else:
                detail = "DOP network with no DOP Import feeding a File Cache"
            buckets["uncached_sims"].add(dopnet.path(), detail)
        except Exception:
            continue

    for node, parm_name in td:
        try:
            below, _ = _downstream(node)
            if below >= TD_MIN_BELOW:
                buckets["time_dependent"].add(
                    node.path(), f"{parm_name} changes with time; {below} nodes below recook every frame")
        except Exception:
            continue

    slow.sort(reverse=True)
    for ms, path, cooks in slow:
        buckets["slow"].add(path, f"{ms:.1f} ms ({cooks} cooks)")
    recooked.sort(reverse=True)
    for cooks, path in recooked:
        buckets["recooked"].add(path, f"cooked {cooks} times")

    if not timed:
        notes.append("cook times are not recorded in this session, so slow nodes cannot be ranked")
    if truncated:
        notes.append(f"scan stopped after {scanned} nodes" +
                     (" (time limit)" if out_of_time else f" (limit {max_nodes})"))
    if file_checks >= MAX_FILE_CHECKS:
        notes.append(f"only the first {MAX_FILE_CHECKS} file paths were checked")
    notes.append("geometry sizes are not reported because reading them would cook the scene")

    return {
        "available": True,
        "error": "",
        "truncated": truncated,
        "scanned": scanned,
        "findings": {kind: bucket.out() for kind, bucket in buckets.items()},
        "facts": _facts(counts, scanned, buckets["locked"].count),
        "notes": notes,
    }


def _imports(importer, dopnet) -> bool:
    raw = _plain_string(importer, "doppath")
    if not raw:
        return False
    try:
        target = importer.node(raw)
    except Exception:
        return False
    return target is not None and target.path() == dopnet.path()


def _facts(counts: dict, scanned: int, locked: int) -> dict:
    facts: dict = {"nodes": scanned, "by_context": dict(sorted(counts.items())), "locked": locked}
    try:
        facts["frame_range"] = [float(v) for v in hou.playbar.frameRange()]
        facts["fps"] = float(hou.fps())
    except Exception:
        pass
    try:
        if not hou.hipFile.isNewFile():
            path = hou.hipFile.path()
            if os.path.isfile(path):
                facts["hip_bytes"] = os.path.getsize(path)
    except Exception:
        pass
    return facts


# ------------------------------------------------------------ text output

def _count(data: dict, kind: str) -> int:
    try:
        return int(data.get("findings", {}).get(kind, {}).get("count", 0))
    except Exception:
        return 0


def _plural(kind: str, count: int) -> str:
    one, many = NAMES[kind]
    return f"{count} {one if count == 1 else many}"


def headline(data: dict) -> str:
    """One short line for the panel status, e.g. '3 errors, 2 uncached sims'."""
    if not data or not data.get("available", True):
        return "Houdini is not available"
    if data.get("error"):
        return "Scan failed"
    parts = [_plural(kind, _count(data, kind)) for kind in NAMES if _count(data, kind)]
    if not parts:
        return "Nothing wrong found"
    shown = parts[:HEADLINE_PARTS]
    if len(parts) > HEADLINE_PARTS:
        shown.append(f"+{len(parts) - HEADLINE_PARTS} more kinds")
    return ", ".join(shown)


def _size(nbytes: int) -> str:
    value = float(nbytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{nbytes} B"


def _totals_line(data: dict) -> str:
    found = []
    for kind in KINDS:
        n = _count(data, kind)
        if n and kind in NAMES:
            found.append(_plural(kind, n))
    scanned = data.get("scanned", 0)
    tail = f"{scanned} nodes scanned" + (", scan cut short" if data.get("truncated") else "")
    return "Scene health: " + (", ".join(found) if found else "nothing wrong found") + f" ({tail})"


def _facts_line(data: dict) -> str:
    facts = data.get("facts") or {}
    bits = []
    contexts = facts.get("by_context") or {}
    if contexts:
        bits.append("nodes " + ", ".join(f"{k} {v}" for k, v in contexts.items()))
    if "hip_bytes" in facts:
        bits.append("hip file " + _size(facts["hip_bytes"]))
    if "frame_range" in facts:
        a, b = facts["frame_range"][:2]
        bits.append(f"frames {a:g}-{b:g} at {facts.get('fps', 0):g} fps")
    if facts.get("locked"):
        bits.append(f"{facts['locked']} locked")
    return "Scene: " + "; ".join(bits) if bits else ""


def report(data: dict, limit: int = 3500) -> str:
    """Compact plain text for the assistant, most important first, within limit."""
    limit = max(80, int(limit))
    if not data or not data.get("available", True):
        return "Scene health: Houdini is not available."[:limit]
    if data.get("error"):
        return f"Scene health: the scan failed ({data['error']})"[:limit]

    head = [_totals_line(data)]
    facts = _facts_line(data)
    if facts:
        head.append(facts)
    notes = ["Notes: " + "; ".join(data.get("notes") or [])] if data.get("notes") else []

    lines = list(head)
    used = len("\n".join(lines))
    reserve = len("\n".join(notes)) + 1 + CUT_NOTE_ROOM
    skipped = False
    for kind in KINDS:
        info = (data.get("findings") or {}).get(kind) or {}
        total = _count(data, kind)
        items = info.get("items") or []
        if not total:
            continue
        header = f"{TITLES[kind]} ({total}):"
        if used + len(header) + 1 + reserve > limit:
            skipped = True
            continue
        block = [header]
        used += len(header) + 1
        shown = 0
        for item in items:
            line = f"  {item.get('path', '')}: {item.get('detail', '')}"
            if used + len(line) + 1 + reserve > limit:
                break
            block.append(line)
            used += len(line) + 1
            shown += 1
        if shown < total:
            more = f"  ... {total - shown} more"
            if used + len(more) + 1 + reserve <= limit:
                block.append(more)
                used += len(more) + 1
            else:
                skipped = True
        lines.extend(block)
    if skipped:
        notes.append("Output was cut to fit; ask for a specific kind of finding for the rest.")
    lines.extend(notes)
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."
