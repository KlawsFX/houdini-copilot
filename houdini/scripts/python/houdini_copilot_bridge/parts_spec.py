"""The parts file: a model written down as numbers before anything is built.

A big model (a machine, a vehicle, a prop with many pieces) goes wrong in the
places where two pieces meet: both assume the other makes the bracket, a ring
swings through a drum, a pipe needs space a strut already has. Those mistakes
are cheap to find in a file of numbers and expensive to find in a network of
two hundred nodes. So the model is described first, as sections with a box
each must stay inside (its envelope), the pieces in it, which sections join,
and who builds the joint. Arithmetic checks the file before any node exists,
and the same file checks the built model afterwards.

    {
      "name": "beacon",
      "units": "m",                     # metres, Y up, as in Houdini
      "tolerance": 0.002,              # how far a part may stray, and how
                                       # close two things must be to touch
      "bounds": {"min": [-0.2, 0, -0.2], "max": [0.2, 0.6, 0.2]},
      "sections": {
        "10_base": {
          "what": "Weighted base plate and boss.",
          "envelope": {"min": [-0.15, 0, -0.15], "max": [0.15, 0.05, 0.15]},
          "attaches_to": [],
          "items": [{"id": "plate", "min": [-0.15, 0, -0.15],
                     "max": [0.15, 0.02, 0.15]}]
        },
        "20_post": {"envelope": {...}, "attaches_to": ["10_base"], ...}
      },
      "interfaces": {
        "base_to_post": {"between": ["10_base", "20_post"],
                         "note": "Boss top flat at y 0.05. 20_post builds the flange."}
      }
    }

An item gives its box as `min` and `max`, or as `center` and `size`; items
without a box are read by people and skipped by the arithmetic. Any other
field (count, angles, note) is free.

inspect() checks a file. assembly() checks the measured boxes of what was
built against it. Pure Python, no Houdini.
"""


from __future__ import annotations

import json
import math
import re
from itertools import combinations
from typing import Any

DEFAULT_TOL = 0.002
AXES = "xyz"
# Section names become node names, so they must be valid ones.
NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
# Node names the layout uses itself, next to the section subnets.
MERGE_NAME = "MERGE_SECTIONS"
OUT_NAME = "OUT"
RESERVED = frozenset({MERGE_NAME, OUT_NAME})


class SpecError(ValueError):
    """The file cannot be read as a parts file at all."""


###### Reading

def _number(v: Any) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v))


def _vec(value: Any, where: str) -> list[float]:
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or not all(_number(v) for v in value)):
        raise SpecError(f"{where} must be three finite numbers")
    return [float(v) for v in value]


def _box(entry: Any, where: str) -> tuple[list[float], list[float]] | None:
    """(min, max) from {min, max} or {center, size}; None when it has neither."""
    if not isinstance(entry, dict):
        return None
    corners = "min" in entry or "max" in entry
    centred = "center" in entry or "size" in entry
    if corners and centred:
        raise SpecError(f"{where}: give min and max, or center and size, not both")
    if corners:
        lo, hi = _vec(entry.get("min"), f"{where} min"), _vec(entry.get("max"), f"{where} max")
    elif centred:
        c, s = _vec(entry.get("center"), f"{where} center"), _vec(entry.get("size"), f"{where} size")
        if any(x < 0 for x in s):
            raise SpecError(f"{where}: size cannot be negative")
        lo = [c[i] - s[i] / 2 for i in range(3)]
        hi = [c[i] + s[i] / 2 for i in range(3)]
    else:
        return None
    for i in range(3):
        if lo[i] > hi[i]:
            raise SpecError(f"{where}: min {AXES[i]} {lo[i]:g} is above max {hi[i]:g}")
    return lo, hi


def load(spec: Any) -> dict:
    """The file as a dict, from a dict or a JSON string."""
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError as e:
            raise SpecError(f"not JSON: {e}") from None
    if not isinstance(spec, dict):
        raise SpecError("the parts file must be a JSON object")
    sections = spec.get("sections")
    if not isinstance(sections, dict) or not sections:
        raise SpecError('"sections" must be an object with at least one section')
    return spec


def _tol(spec: dict) -> float:
    tol = spec.get("tolerance", DEFAULT_TOL)
    if not _number(tol) or tol < 0:
        raise SpecError('"tolerance" must be a finite number of metres, 0 or more')
    return float(tol)


def _attaches(sec: dict) -> list[str]:
    value = sec.get("attaches_to") or []
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str)]


def _interfaces(spec: dict) -> dict[str, dict]:
    value = spec.get("interfaces") or {}
    if not isinstance(value, dict):
        return {}
    return {k: v for k, v in value.items() if isinstance(v, dict)}


def _between(entry: dict) -> tuple[str, str] | None:
    pair = entry.get("between")
    if (isinstance(pair, list) and len(pair) == 2
            and all(isinstance(p, str) for p in pair) and pair[0] != pair[1]):
        return pair[0], pair[1]
    return None


###### Box arithmetic

def _overlap(a, b) -> list[float]:
    """How far two boxes overlap along each axis; negative is a gap."""
    return [min(a[1][i], b[1][i]) - max(a[0][i], b[0][i]) for i in range(3)]


def _gap(a, b) -> float:
    """The distance between two boxes; 0 when they touch or overlap."""
    return sum(max(0.0, -d) ** 2 for d in _overlap(a, b)) ** 0.5


def _clash(a, b, tol: float) -> float:
    """How deep two boxes pass into each other (the smallest overlap of the
    three axes), when it is more than `tol` on every axis; else 0."""
    o = _overlap(a, b)
    return min(o) if all(d > tol for d in o) else 0.0


def _meets(a, b) -> bool:
    """The boxes share some volume, however thin (a 1 mm fin counts)."""
    return all(d > 0 for d in _overlap(a, b))


def _same(a, b, tol: float) -> bool:
    return all(abs(a[k][i] - b[k][i]) <= tol for k in (0, 1) for i in range(3))


def _outside(inner, outer, tol: float) -> list[str]:
    """Where `inner` leaves `outer` by more than `tol`, e.g. ["+y 0.012"]."""
    out = []
    for i in range(3):
        if outer[0][i] - inner[0][i] > tol:
            out.append(f"-{AXES[i]} {outer[0][i] - inner[0][i]:.4g}")
        if inner[1][i] - outer[1][i] > tol:
            out.append(f"+{AXES[i]} {inner[1][i] - outer[1][i]:.4g}")
    return out


def _r(v: list[float]) -> list[float]:
    return [round(x, 5) for x in v]


###### The file

def _pairs(spec: dict) -> tuple[set, dict]:
    """The attached pairs, and for each pair the interfaces that name it."""
    attached = set()
    for name, sec in spec["sections"].items():
        if isinstance(sec, dict):
            for other in _attaches(sec):
                if other != name:
                    attached.add(frozenset((name, other)))
    covered: dict[frozenset, list[str]] = {}
    for key, entry in _interfaces(spec).items():
        pair = _between(entry)
        if pair:
            covered.setdefault(frozenset(pair), []).append(key)
    return attached, covered


def _owner(spec: dict, covered: dict, a: str, b: str) -> str:
    """Who owns the space between a and b, as the file says."""
    keys = covered.get(frozenset((a, b)))
    if not keys:
        return (f"No interface covers {a} and {b}: decide which one owns the "
                "space, write it in the file, and fix the other.")
    notes = [f"interface {k}: {str(_interfaces(spec)[k].get('note', '')).strip()}"
             for k in keys]
    return "The file says, " + "; ".join(notes)


def inspect(spec: Any) -> dict:
    """Check a parts file by arithmetic, before anything is built.

    Returns `issues` (each a sentence with the numbers), `notes` (places to
    look that are not failures), the section names and `ok` (no issues).
    Raises SpecError only when the file cannot be read at all."""
    spec = load(spec)
    tol = _tol(spec)
    sections = spec["sections"]
    names = list(sections)
    issues: list[str] = []
    notes: list[str] = []

    bounds = None
    if "bounds" in spec:
        bounds = _box(spec["bounds"], "bounds")
        if bounds is None:
            issues.append('"bounds" must be {"min": [x, y, z], "max": [x, y, z]}.')
    if "interfaces" in spec and not isinstance(spec["interfaces"], dict):
        issues.append('"interfaces" must be an object of named entries.')

    env: dict[str, Any] = {}
    items: dict[str, list[tuple[str, Any]]] = {}
    for name, sec in sections.items():
        if not NAME_RE.match(name):
            issues.append(f"{name!r}: not a usable node name. Use letters, "
                          "digits, _ . and -, e.g. 10_base.")
        elif name in RESERVED:
            issues.append(f"{name}: the layout uses this name itself; "
                          "rename the section.")
        if not isinstance(sec, dict):
            issues.append(f"{name}: must be an object.")
            continue
        box = _box(sec.get("envelope"), f"{name} envelope")
        if box is None:
            issues.append(f"{name}: no envelope. Give it min and max, so its "
                          "builder knows the space it owns.")
        else:
            env[name] = box
            if any(box[1][i] - box[0][i] <= tol for i in range(3)):
                issues.append(f"{name}: envelope has no thickness on one axis.")
            if bounds and (out := _outside(box, bounds, tol)):
                issues.append(f"{name}: envelope leaves the bounds by {', '.join(out)} m.")

        raw_attach = sec.get("attaches_to")
        if raw_attach is not None and (
                not isinstance(raw_attach, list)
                or not all(isinstance(v, str) for v in raw_attach)):
            issues.append(f"{name}: attaches_to must be a list of section names.")
        for other in _attaches(sec):
            if other not in sections:
                issues.append(f"{name}: attaches to {other}, which is not a section.")
            elif other == name:
                issues.append(f"{name}: attaches to itself.")

        raw_items = sec.get("items")
        if raw_items is not None and not isinstance(raw_items, list):
            issues.append(f"{name}: items must be a list.")
            raw_items = []
        mine = []
        for n, item in enumerate(raw_items or []):
            if not isinstance(item, dict):
                issues.append(f"{name}: item {n + 1} must be an object.")
                continue
            label = str(item.get("id") or f"item {n + 1}")
            ibox = _box(item, f"{name}.{label}")
            if ibox is None:
                continue
            mine.append((label, ibox))
            if box and (out := _outside(ibox, box, tol)):
                issues.append(f"{name}.{label}: leaves its section's envelope by "
                              f"{', '.join(out)} m.")
            if any(ibox[1][i] - ibox[0][i] <= 0 for i in range(3)):
                issues.append(f"{name}.{label}: has no thickness on one axis; "
                              "it cannot be built as a solid.")
        for (la, ba), (lb, bb) in combinations(mine, 2):
            if _same(ba, bb, tol):
                issues.append(f"{name}.{la} and {name}.{lb} are the same box; "
                              "one is a duplicate.")
        items[name] = mine
        if not raw_items:
            notes.append(f"{name}: no items listed; its builder works from "
                         "'what' alone.")

    for key, entry in _interfaces(spec).items():
        pair = _between(entry)
        if pair is None:
            issues.append(f"interface {key}: needs \"between\": [two different sections].")
            continue
        for other in pair:
            if other not in sections:
                issues.append(f"interface {key}: {other} is not a section.")
    if isinstance(spec.get("interfaces"), dict):
        for key, entry in spec["interfaces"].items():
            if not isinstance(entry, dict):
                issues.append(f"interface {key}: must be an object with "
                              "\"between\" and \"note\".")

    attached, covered = _pairs(spec)
    for a, b in combinations([n for n in names if n in env], 2):
        pair = frozenset((a, b))
        depth = _clash(env[a], env[b], tol)
        if pair in attached:
            gap = _gap(env[a], env[b])
            if gap > tol:
                issues.append(f"{a} and {b} attach, but their envelopes are "
                              f"{gap:.4g} m apart. Move one, or drop the attachment.")
            if pair not in covered:
                issues.append(f"{a} and {b} attach, but no interface says where "
                              "they meet or who builds the joint.")
            if _same(env[a], env[b], tol):
                issues.append(f"{a} and {b} have the same envelope; two sections "
                              "cannot own one space. Make the smaller one tight "
                              "round itself.")
            elif depth:
                notes.append(f"{a} and {b} attach and share space ({depth:.4g} m "
                             "deep). Check the items inside it.")
        elif depth and pair in covered:
            notes.append(f"{a} and {b} share space ({depth:.4g} m deep), as "
                         f"interface {', '.join(covered[pair])} says. Check "
                         "the items inside it.")
        elif depth:
            issues.append(f"{a} and {b} do not attach, but their envelopes "
                          f"overlap {depth:.4g} m. Shrink one, attach them, "
                          "or write an interface that says who has the space.")
        elif pair in covered and _gap(env[a], env[b]) > tol:
            notes.append(f"interface {', '.join(covered[pair])}: {a} and {b} "
                         "neither attach nor meet.")

    # Items of different sections passing through each other, joined or not:
    # joined pieces touch, they do not interpenetrate.
    for a, b in combinations([n for n in names if items.get(n)], 2):
        for la, ba in items[a]:
            for lb, bb in items[b]:
                depth = _clash(ba, bb, tol)
                if depth:
                    issues.append(f"{a}.{la} and {b}.{lb} pass {depth:.4g} m "
                                  "into each other.")

    return {"name": spec.get("name", ""), "sections": names,
            "tolerance": tol, "issues": issues, "notes": notes,
            "ok": not issues}


###### The built model

def assembly(spec: Any, measured: dict[str, dict | None],
             contacts: dict[frozenset, dict] | None = None) -> dict:
    """Check what was built against the file.

    `measured`: for each section, {"min", "max", "prims", "standin"} of its
    cooked geometry, {"error": message} when it fails to cook, or None when
    it is missing or empty.
    `contacts`: what Houdini measured between two sections' surfaces, for
    the pairs it looked at: {"hits": points where the surfaces touch or
    cross, "distance": the nearest the surfaces come, "skipped": why it
    could not measure}. Any key may be missing.

    Returns per-section boxes, `issues` (sentences with the number and who
    owns the fix, where the file says) and `clean`."""
    spec = load(spec)
    tol = _tol(spec)
    sections = spec["sections"]
    contacts = contacts or {}
    attached, covered = _pairs(spec)
    issues: list[str] = []
    notes: list[str] = []
    rows: dict[str, dict] = {}
    built: dict[str, Any] = {}
    standin: set[str] = set()

    for name, sec in sections.items():
        m = measured.get(name)
        if m and m.get("error"):
            issues.append(f"{name}: fails to cook: {m['error']}. Fix it in {name}.")
            rows[name] = {"built": False, "error": m["error"]}
            continue
        if not m or not m.get("prims"):
            issues.append(f"{name}: not built (no geometry).")
            rows[name] = {"built": False}
            continue
        box = (list(m["min"]), list(m["max"]))
        built[name] = box
        row = {"built": True, "prims": m["prims"], "min": _r(box[0]),
               "max": _r(box[1])}
        envbox = _box(sec.get("envelope"), f"{name} envelope") if isinstance(sec, dict) else None
        if envbox and (out := _outside(box, envbox, tol)):
            row["outside"] = out
            issues.append(f"{name}: leaves its envelope by {', '.join(out)} m. "
                          f"Fix it in {name}.")
        if m.get("standin"):
            row["standin"] = True
            standin.add(name)
            notes.append(f"{name}: still the stand-in box.")
        rows[name] = row

    for name in measured:
        if name not in sections:
            notes.append(f"{name}: built, but not in the parts file.")

    for a, b in combinations([n for n in sections if n in built], 2):
        pair = frozenset((a, b))
        c = contacts.get(pair) or {}
        if pair in attached:
            gap = _gap(built[a], built[b])
            distance = c.get("distance")
            if gap > tol:
                distance = gap
            elif c.get("hits") or distance is None or distance <= tol:
                distance = None
            if distance is not None:
                issues.append(f"{a} and {b} should touch but are {distance:.4g} m "
                              f"apart. {_owner(spec, covered, a, b)}")
            elif c.get("skipped"):
                notes.append(f"{a} and {b}: contact not measured ({c['skipped']}).")
            continue
        if not _meets(built[a], built[b]):
            continue
        if c.get("hits"):
            if standin & {a, b}:
                notes.append(f"{a} and {b}: stand-ins meet; check again once "
                             "both are built.")
            else:
                issues.append(f"{a} and {b} do not attach, but their surfaces "
                              f"touch or cross at {c['hits']} points. "
                              f"{_owner(spec, covered, a, b)}")
        elif c.get("skipped"):
            notes.append(f"{a} and {b}: boxes overlap; surfaces not measured "
                         f"({c['skipped']}).")
        elif "hits" not in c and _clash(built[a], built[b], tol):
            notes.append(f"{a} and {b}: boxes overlap; surfaces not measured.")

    return {"name": spec.get("name", ""), "sections": rows, "issues": issues,
            "notes": notes, "clean": not issues}
