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

An item gives its box as `min` and `max`, or as `center` and `size`, or is
a cylinder: `"shape": "cylinder"` with `center`, `axis` ("x", "y" or "z"),
`radius` and `length`. Either may be turned about its own centre with
`"rotate": {"axis": "z", "degrees": 30}` (an angled strut), and repeated round
an axis with `"repeat": {"count": 6, "axis": "y", "about": [0, 0, 0],
"start": 0, "step": 60}` (a bolt circle, vanes; `about` defaults to the
origin, `start` to 0, `step` to 360 / count). Items without a shape are read
by people and skipped by the arithmetic. Any other field (note) is free.

`"joints"` is `"seated"` (the default) or `"flush"`. In a model made for render
joined parts are seated a little into each other on purpose (a column sunk
10 mm into its base): items of attached sections that pass into each other get
a note with the depth, never an issue, and no depth is judged by a limit. With
`"flush"` (fracture, simulation) joined parts touch and do not overlap, so the
same overlap is an issue. Parts of sections that do not attach never cross, in
either mode. The built model is held to the same word: assembly() measures how
deep two attached sections pass into each other, as a note with "seated" and
an issue with "flush".

A section that reaches the ground is held up; any other must attach, through
other sections, to one that does, unless it says `"floats": true` (something
outside the model holds it). The ground is `"ground": y`, else the bottom of
`bounds`, else the lowest envelope.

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
JOINTS = ("seated", "flush")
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


###### Shapes: boxes and cylinders, turned and repeated

_AXIS = {"x": 0, "y": 1, "z": 2}


def _rot(axis: int, degrees: float):
    """A 3x3 rotation matrix (rows) about a world axis."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    if axis == 0:
        return [[1, 0, 0], [0, c, -s], [0, s, c]]
    if axis == 1:
        return [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def _mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _apply(m, v):
    return [sum(m[i][k] * v[k] for k in range(3)) for i in range(3)]


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(v):
    n = _dot(v, v) ** 0.5
    return [x / n for x in v] if n > 1e-9 else None


_I = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class Shape:
    """A box (half sizes along its own axes) or a cylinder (radius, half
    length along one of its own axes), placed by a centre and a rotation."""

    def __init__(self, center, rot, half=None, radius=None, axis=None):
        self.c, self.r = list(center), rot
        self.half, self.radius, self.axis = half, radius, axis

    def dirs(self):
        """Its own axes in world space."""
        return [[self.r[i][j] for i in range(3)] for j in range(3)]

    def turned(self, m, about):
        c = [self.c[i] - about[i] for i in range(3)]
        c = [x + about[i] for i, x in enumerate(_apply(m, c))]
        return Shape(c, _mul(m, self.r), self.half, self.radius, self.axis)

    def reach(self, n) -> float:
        """Half its extent along the unit direction n."""
        d = self.dirs()
        if self.radius is None:
            return sum(abs(_dot(d[j], n)) * self.half[j] for j in range(3))
        k = _dot(d[self.axis], n)
        return abs(k) * self.half + self.radius * max(0.0, 1 - k * k) ** 0.5

    def box(self):
        """Its axis-aligned bounds, exactly."""
        e = [self.reach(v) for v in _I]
        return [self.c[i] - e[i] for i in range(3)], [self.c[i] + e[i] for i in range(3)]

    def corners(self):
        if self.radius is not None:
            return []
        d = self.dirs()
        return [[self.c[i] + sx * self.half[0] * d[0][i] + sy * self.half[1] * d[1][i]
                 + sz * self.half[2] * d[2][i] for i in range(3)]
                for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]


def _axes(a: Shape, b: Shape):
    """Directions that can separate two convex shapes: the box faces, the
    cylinder axes, their cross products, and for a cylinder the directions
    from its axis toward the other shape's centre and corners."""
    da = a.dirs() if a.radius is None else [a.dirs()[a.axis]]
    db = b.dirs() if b.radius is None else [b.dirs()[b.axis]]
    out = list(da) + list(db) + [_cross(x, y) for x in da for y in db]
    for cyl, other in ((a, b), (b, a)):
        if cyl.radius is None:
            continue
        d = cyl.dirs()[cyl.axis]
        for p in [other.c] + other.corners():
            v = [p[i] - cyl.c[i] for i in range(3)]
            k = _dot(v, d)
            out.append([v[i] - k * d[i] for i in range(3)])
        if other.radius is not None:  # nearest points of two axis lines
            e = other.dirs()[other.axis]
            w = [cyl.c[i] - other.c[i] for i in range(3)]
            bb, dd, ee = _dot(d, e), _dot(d, w), _dot(e, w)
            den = 1 - bb * bb
            if den > 1e-9:
                s, u = (bb * ee - dd) / den, (ee - bb * dd) / den
                pa = [cyl.c[i] + s * d[i] for i in range(3)]
                pb = [other.c[i] + u * e[i] for i in range(3)]
                out.append([pb[i] - pa[i] for i in range(3)])
    return [u for u in map(_unit, out) if u]


def _penetration(a: Shape, b: Shape) -> float:
    """How deep two shapes pass into each other along the shallowest of the
    tested directions; negative is the gap they at least have."""
    best = math.inf
    for n in _axes(a, b):
        d = abs(_dot([b.c[i] - a.c[i] for i in range(3)], n))
        best = min(best, a.reach(n) + b.reach(n) - d)
    return best


def _shape(item: dict, where: str) -> list[Shape] | None:
    """The item as shapes (one per copy), or None when it gives no shape."""
    if item.get("shape") == "cylinder":
        c = _vec(item.get("center"), f"{where} center")
        axis = _AXIS.get(item.get("axis"))
        if axis is None:
            raise SpecError(f'{where}: a cylinder needs "axis": "x", "y" or "z"')
        radius, length = item.get("radius"), item.get("length")
        if not (_number(radius) and _number(length)) or radius < 0 or length < 0:
            raise SpecError(f"{where}: a cylinder needs a radius and a length of 0 or more metres")
        shape = Shape(c, _I, half=float(length) / 2, radius=float(radius), axis=axis)
    elif "shape" in item and item["shape"] != "box":
        raise SpecError(f'{where}: "shape" is "box" or "cylinder"')
    else:
        b = _box(item, where)
        if b is None:
            return None
        lo, hi = b
        shape = Shape([(lo[i] + hi[i]) / 2 for i in range(3)], _I,
                      half=[(hi[i] - lo[i]) / 2 for i in range(3)])
    turn = item.get("rotate")
    if turn is not None:
        if (not isinstance(turn, dict) or turn.get("axis") not in _AXIS
                or not _number(turn.get("degrees"))):
            raise SpecError(f'{where}: "rotate" is {{"axis": "x", "y" or "z", "degrees": n}}')
        shape = shape.turned(_rot(_AXIS[turn["axis"]], turn["degrees"]), shape.c)
    rep = item.get("repeat")
    if rep is None:
        return [shape]
    if not isinstance(rep, dict):
        raise SpecError(f'{where}: "repeat" is {{"count": n, "axis": "y", ...}}')
    count = rep.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 512:
        raise SpecError(f"{where}: repeat count must be a whole number from 1 to 512")
    if rep.get("axis") not in _AXIS:
        raise SpecError(f'{where}: repeat needs "axis": "x", "y" or "z"')
    about = _vec(rep.get("about", [0, 0, 0]), f"{where} repeat about")
    start, step = rep.get("start", 0), rep.get("step", 360.0 / count)
    if not (_number(start) and _number(step)):
        raise SpecError(f"{where}: repeat start and step are degrees")
    axis = _AXIS[rep["axis"]]
    return [shape.turned(_rot(axis, start + k * step), about) for k in range(count)]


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
    joints = spec.get("joints", "seated")
    if joints not in JOINTS:
        issues.append('"joints" must be "seated" (joined parts sink a little '
                      'into each other, for render) or "flush" (joined parts '
                      f'touch and do not overlap, for fracture or simulation), not {joints!r}.')
        joints = "seated"

    env: dict[str, Any] = {}
    items: dict[str, list[tuple[str, Any, str]]] = {}
    unboxed: set[str] = set()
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
            shapes = _shape(item, f"{name}.{label}")
            if shapes is None:
                unboxed.add(name)
                continue
            if "count" in item and "repeat" not in item:
                notes.append(f"{name}.{label}: has a count but no repeat; the "
                             "arithmetic checks one copy. Give repeat with the "
                             "axis and angles to check them all.")
            many = len(shapes) > 1
            for k, s in enumerate(shapes):
                mine.append((f"{label}#{k + 1}" if many else label, s, label))
            ibox = _union([s.box() for s in shapes])
            if box and (out := _outside(ibox, box, tol)):
                issues.append(f"{name}.{label}: leaves its section's envelope by "
                              f"{', '.join(out)} m.")
            s0 = shapes[0]
            if (min(s0.half) <= 0 if s0.radius is None
                    else s0.radius <= 0 or s0.half <= 0):
                issues.append(f"{name}.{label}: has no thickness on one axis; "
                              "it cannot be built as a solid.")
            for (k, a), (j, b) in combinations(enumerate(shapes), 2):
                if _same(a.box(), b.box(), tol):
                    issues.append(f"{name}.{label}: copies {k + 1} and {j + 1} "
                                  "land in the same place; check count and step.")
                    break
                if (depth := _penetration(a, b)) > tol:
                    issues.append(f"{name}.{label}: copies {k + 1} and {j + 1} pass "
                                  f"{depth:.4g} m into each other; fewer copies, "
                                  "a bigger radius or a smaller piece.")
                    break
        for (la, sa, ga), (lb, sb, gb) in combinations(mine, 2):
            if ga != gb and _same(sa.box(), sb.box(), tol) and \
                    (sa.radius is None) == (sb.radius is None):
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
            elif (edge := _edge_only(env[a], env[b], tol)):
                issues.append(f"{a} and {b} attach, but their envelopes only meet "
                              f"{edge}. Let them share a face.")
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

    # Items of different sections that pass into each other. In a model made
    # for render, joined parts are seated a little into each other on purpose
    # (flush coplanar joints flicker and leak light), so for an attached pair
    # that is a note with the depth measured; with "joints": "flush" (fracture,
    # simulation) joined parts touch and do not overlap, so it is an issue.
    # Parts that are not joined never cross. No depth is judged by a limit.
    for a, b in combinations([n for n in names if items.get(n)], 2):
        nearest = (math.inf, "", "")
        joined = frozenset((a, b)) in attached
        deepest: dict[tuple[str, str], float] = {}
        for la, sa, ga in items[a]:
            for lb, sb, gb in items[b]:
                if _gap(sa.box(), sb.box()) > tol:
                    gap = _gap(sa.box(), sb.box())
                else:
                    depth = _penetration(sa, sb)
                    if depth > tol:
                        key = (ga, gb)
                        deepest[key] = max(deepest.get(key, 0.0), depth)
                    gap = max(0.0, -depth)
                if gap < nearest[0]:
                    nearest = (gap, la, lb)
        # One sentence per pair of items (copies of a repeat count once).
        for (la, lb), depth in deepest.items():
            if joined and joints == "seated":
                notes.append(f"{a}.{la} and {b}.{lb} seat {depth:.4g} m "
                             "into each other.")
            elif joined:
                issues.append(f"{a}.{la} and {b}.{lb} pass {depth:.4g} m into "
                              "each other; with \"joints\": \"flush\" joined "
                              "pieces touch and do not overlap.")
            else:
                issues.append(f"{a}.{la} and {b}.{lb} pass {depth:.4g} m into "
                              f"each other, and {a} and {b} do not attach. "
                              "Move one, or attach the sections.")
        # Face-fit: attached sections join through their pieces.
        if frozenset((a, b)) in attached and nearest[0] > tol:
            text = (f"{a} and {b} attach, but none of their items meet: the "
                    f"nearest, {a}.{nearest[1]} and {b}.{nearest[2]}, are at "
                    f"least {nearest[0]:.4g} m apart.")
            if unboxed & {a, b}:
                notes.append(text + " An item without a shape may make the joint.")
            else:
                issues.append(text + " Add the piece that joins them, and say "
                              "in the interface who builds it.")

    issues += _unsupported(spec, sections, env, attached, tol,
                           lambda a, b: _gap(env[a], env[b]) <= tol, "envelope")

    return {"name": spec.get("name", ""), "sections": names,
            "tolerance": tol, "issues": issues, "notes": notes,
            "ok": not issues}


def _union(boxes):
    return ([min(b[0][i] for b in boxes) for i in range(3)],
            [max(b[1][i] for b in boxes) for i in range(3)])


def _edge_only(a, b, tol: float) -> str:
    """'along an edge' or 'at a corner' when two touching boxes share no face."""
    thin = sum(1 for d in _overlap(a, b) if d <= tol)
    return {2: "along an edge", 3: "at a corner"}.get(thin, "")


def _ground(spec: dict, env: dict) -> float | None:
    g = spec.get("ground")
    if _number(g):
        return float(g)
    try:
        b = _box(spec.get("bounds"), "bounds")
    except SpecError:
        b = None
    if b:
        return b[0][1]
    return min((e[0][1] for e in env.values()), default=None)


def _unsupported(spec, sections, boxes, attached, tol, joined, what) -> list[str]:
    """Sections that neither reach the ground nor attach, through joined
    sections, to one that does. `joined(a, b)` says an attached pair really
    holds; `boxes` gives each section's bottom."""
    ground = _ground(spec, boxes)
    if ground is None:
        return []
    held = {n for n, b in boxes.items() if b[0][1] <= ground + tol}
    links = [tuple(p) for p in attached if all(n in boxes for n in p) and joined(*p)]
    grew = True
    while grew:
        grew = False
        for a, b in links:
            if (a in held) != (b in held):
                held |= {a, b}
                grew = True
    out = []
    for n, b in boxes.items():
        sec = sections.get(n)
        if n in held or (isinstance(sec, dict) and sec.get("floats") is True):
            continue
        out.append(f"{n} is not held up: its {what} starts at y {b[0][1]:.4g}, "
                   f"above the ground at {ground:.4g}, and nothing it attaches to "
                   "leads down to the ground. Attach it to what carries it, or "
                   'set "floats": true if something outside the model holds it.')
    return out


def _tips(a, b, ba, bb, tol) -> str:
    """a sits on top of b with its centre beyond b's top: how far, else ''."""
    if abs(ba[0][1] - bb[1][1]) > tol:
        return ""
    o = _overlap(ba, bb)
    if o[0] <= 0 or o[2] <= 0:
        return ""
    beyond = 0.0
    for i in (0, 2):
        c = (ba[0][i] + ba[1][i]) / 2
        beyond = max(beyond, bb[0][i] - c, c - bb[1][i])
    if beyond <= tol:
        return ""
    return (f"{a} rests on {b} with its centre {beyond:.4g} m beyond {b}'s top: "
            "it tips unless the joint is fixed. Say how in the interface, or "
            "move it.")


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
    could not measure, "depth": for an attached pair, how deep the two
    sections' geometry pass into each other in metres, "depth_skipped": why
    that was not measured}. Any key may be missing. A depth above the
    tolerance is a note with "joints": "seated" (the default) and an issue
    with "flush"; the tool reports it and judges no depth by a limit.

    Returns per-section boxes, `issues` (sentences with the number and who
    owns the fix, where the file says) and `clean`."""
    spec = load(spec)
    tol = _tol(spec)
    joints = spec.get("joints", "seated")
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

    apart: set[frozenset] = set()
    for a, b in combinations([n for n in sections if n in built], 2):
        pair = frozenset((a, b))
        c = contacts.get(pair) or {}
        if pair in attached:
            for top, low in ((a, b), (b, a)):
                if top_note := _tips(top, low, built[top], built[low], tol):
                    notes.append(top_note)
            gap = _gap(built[a], built[b])
            distance = c.get("distance")
            if gap > tol:
                distance = gap
            elif c.get("hits") or distance is None or distance <= tol:
                distance = None
            if distance is not None:
                apart.add(pair)
                issues.append(f"{a} and {b} should touch but are {distance:.4g} m "
                              f"apart. {_owner(spec, covered, a, b)}")
            elif c.get("skipped"):
                notes.append(f"{a} and {b}: contact not measured ({c['skipped']}).")
            depth = c.get("depth")
            if _number(depth) and depth > tol:
                if joints == "flush":
                    issues.append(f"{a} and {b} pass {depth:.4g} m into each "
                                  "other; with \"joints\": \"flush\" joined "
                                  "sections touch and do not overlap. "
                                  f"{_owner(spec, covered, a, b)}")
                else:
                    notes.append(f"{a} and {b} seat {depth:.4g} m into each other.")
            elif c.get("depth_skipped"):
                notes.append(f"{a} and {b}: depth not measured "
                             f"({c['depth_skipped']}).")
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

    # Held up: built sections by what was built, the rest by their envelopes.
    boxes = dict(built)
    for name, sec in sections.items():
        if name not in boxes and isinstance(sec, dict):
            try:
                if (e := _box(sec.get("envelope"), name)):
                    boxes[name] = e
            except SpecError:
                pass
    issues += [s for s in _unsupported(
        spec, sections, boxes, attached, tol,
        lambda a, b: frozenset((a, b)) not in apart, "built geometry")
        if s.split(" ", 1)[0] in built]

    return {"name": spec.get("name", ""), "sections": rows, "issues": issues,
            "notes": notes, "clean": not issues}
