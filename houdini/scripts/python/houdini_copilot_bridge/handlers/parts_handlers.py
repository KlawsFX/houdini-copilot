"""Parts-file modeling: a big model built section by section from numbers.

The parts file (houdini_copilot_bridge.parts_spec) describes the model before
it is built. These handlers check it, lay it out in one geo object as one
subnet per section holding a stand-in box of its envelope, and check the
built sections against it. The file is kept on the geo object (user data
`houdini_copilot_parts`), so the scene carries its own spec.

    parts.check_parts_spec      the file by arithmetic (read-only)
    parts.build_part_standins   one subnet per section, merged into OUT
    parts.check_parts_assembly  the built sections against the file (read-only)
"""

from __future__ import annotations

# Built-in
import json
from itertools import combinations
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import parts_spec
from houdini_copilot_bridge.dispatcher import register_handler

SPEC_KEY = "houdini_copilot_parts"
STANDIN_KEY = "houdini_copilot_parts_standin"
MERGE_NAME = parts_spec.MERGE_NAME
OUT_NAME = parts_spec.OUT_NAME
# Above this many triangles in a pair, the surface tests are skipped.
PAIR_TRI_CAP = 500_000


def _verb(name: str, parms: dict, inputs: list) -> hou.Geometry:
    out = hou.Geometry()
    verb = hou.sopNodeTypeCategory().nodeVerb(name)
    verb.setParms(parms)
    verb.execute(out, inputs)
    return out


def _stored_spec(geo: hou.Node) -> dict:
    raw = geo.userData(SPEC_KEY)
    if not raw:
        raise hou.OperationFailed(
            f"{geo.path()} has no parts file. Lay it out with "
            "build_part_standins first.")
    return parts_spec.load(raw)


def _geo_object(geo_path: str, create: bool) -> hou.Node:
    node = hou.node(geo_path)
    if node is not None:
        if node.type().name() != "geo":
            raise hou.OperationFailed(f"{geo_path} is not a geo object")
        return node
    if not create:
        raise hou.OperationFailed(f"Node not found: {geo_path}")
    parent_path, _, name = geo_path.rstrip("/").rpartition("/")
    parent = hou.node(parent_path or "/")
    if parent is None or parent.childTypeCategory() != hou.objNodeTypeCategory():
        raise hou.OperationFailed(
            f"{parent_path or '/'} cannot hold a geo object; use a path like /obj/{name}")
    return parent.createNode("geo", name)


###### parts.check_parts_spec

def _check_spec(*, spec: Any = None, geo_path: str = "") -> dict[str, Any]:
    """Check a parts file by arithmetic: envelopes, items, joints, clashes.
    Pass the file, or the geo object that holds one."""
    if spec is None:
        if not geo_path:
            raise ValueError("pass spec, or geo_path of a laid-out model")
        spec = _stored_spec(_geo_object(geo_path, create=False))
    return parts_spec.inspect(spec)

register_handler("parts.check_parts_spec", _check_spec)


###### parts.build_part_standins

def _standin_values(box) -> dict:
    lo, hi = box
    return {"size": [hi[i] - lo[i] for i in range(3)],
            "t": [(hi[i] + lo[i]) / 2 for i in range(3)]}


def _set_standin_box(subnet: hou.Node, box) -> None:
    values = _standin_values(box)
    node = subnet.node("STANDIN")
    if node is None:
        node = subnet.createNode("box", "STANDIN")
    node.parmTuple("size").set(values["size"])
    node.parmTuple("t").set(values["t"])
    node.setUserData(STANDIN_KEY, json.dumps(values))
    out = subnet.node("output0") or subnet.createNode("output", "output0")
    out.setInput(0, node)
    out.setDisplayFlag(True)
    subnet.layoutChildren()


def _is_standin(subnet: hou.Node) -> bool:
    """The section still shows only its stand-in box, as it was laid out.
    A STANDIN whose size or position was changed counts as built."""
    outs = [c for c in subnet.children() if c.type().name() == "output"]
    src = outs[0].input(0) if outs else subnet.displayNode()
    if src is None or not src.userData(STANDIN_KEY):
        return False
    try:
        values = json.loads(src.userData(STANDIN_KEY))
        now = {"size": list(src.parmTuple("size").eval()),
               "t": list(src.parmTuple("t").eval())}
    except (ValueError, AttributeError, TypeError):
        return False
    return all(abs(a - b) <= 1e-6 for key in ("size", "t")
               for a, b in zip(now[key], values[key]))


def _conflicts(geo: hou.Node | None, spec: dict) -> list[str]:
    """Nodes in the way of the layout, found before anything is changed."""
    if geo is None:
        return []
    found = []
    for name in spec["sections"]:
        node = geo.node(name)
        if node is not None and node.type().name() != "subnet":
            found.append(f"{node.path()} is a {node.type().name()}, not a "
                         "section subnet; rename it or the section.")
    merge = geo.node(MERGE_NAME)
    if merge is not None and merge.type().name() != "merge":
        found.append(f"{merge.path()} is a {merge.type().name()}, not the "
                     "layout's merge; rename it.")
    return found


def _wire_merge(geo: hou.Node, subnets: list, dropped: set) -> hou.Node:
    """Merge the section subnets. Inputs the user added stay; only sections
    taken out of the file are removed."""
    merge = geo.node(MERGE_NAME) or geo.createNode("merge", MERGE_NAME)
    keep = [n for n in merge.inputs() if n is not None
            and not (n.parent() == geo and n.name() in dropped)]
    for subnet in subnets:
        if subnet not in keep:
            keep.append(subnet)
    for i in range(len(merge.inputs()) - 1, -1, -1):
        merge.setInput(i, None)
    for i, node in enumerate(keep):
        merge.setInput(i, node)
    return merge


def _build_standins(*, geo_path: str, spec: Any) -> dict[str, Any]:
    """Lay the model out: one subnet per section, named after it, holding a
    box of its envelope, all merged into OUT. Refuses a file with issues.
    A section whose stand-in was replaced or changed is never touched; an
    untouched stand-in is resized to the file. OUT and anything after the
    merge are left as they are once they exist."""
    report = parts_spec.inspect(spec)
    if not report["ok"]:
        return {"built": False, "issues": report["issues"],
                "message": "Fix the parts file first; nothing was built."}
    spec = parts_spec.load(spec)
    existing = hou.node(geo_path)
    if existing is not None and existing.type().name() != "geo":
        raise hou.OperationFailed(f"{geo_path} is not a geo object")
    conflicts = _conflicts(existing, spec)
    if conflicts:
        return {"built": False, "issues": conflicts,
                "message": "Nothing was built."}
    old = set()
    if existing is not None and existing.userData(SPEC_KEY):
        try:
            old = set(parts_spec.load(existing.userData(SPEC_KEY))["sections"])
        except parts_spec.SpecError:
            pass

    status: dict[str, str] = {}
    with hou.undos.group("Houdini Copilot: lay out parts"):
        geo = _geo_object(geo_path, create=True)
        subnets = []
        for name, sec in spec["sections"].items():
            box = parts_spec._box(sec["envelope"], name)
            subnet = geo.node(name)
            if subnet is None:
                subnet = geo.createNode("subnet", name)
                subnet.setComment(str(sec.get("what", "")))
                subnet.setGenericFlag(hou.nodeFlag.DisplayComment, True)
                _set_standin_box(subnet, box)
                status[name] = "created"
            elif _is_standin(subnet):
                _set_standin_box(subnet, box)
                status[name] = "stand-in resized"
            else:
                status[name] = "kept (already built)"
            subnets.append(subnet)

        merge = _wire_merge(geo, subnets, old - set(spec["sections"]))
        out = geo.node(OUT_NAME)
        wired = False
        if out is None:
            out = geo.createNode("null", OUT_NAME)
            out.setInput(0, merge)
            out.setDisplayFlag(True)
            out.setRenderFlag(True)
            wired = True
        elif not out.inputs() or out.input(0) is None:
            out.setInput(0, merge)
            wired = True
        geo.setUserData(SPEC_KEY, json.dumps(spec, separators=(",", ":")))
        geo.layoutChildren()

    stray = [c.name() for c in geo.children()
             if c.type().name() == "subnet" and c.name() not in spec["sections"]]
    result = {"built": True, "geo_path": geo.path(), "out": out.path(),
              "sections": status, "notes": report["notes"]}
    if not wired:
        result["out_kept"] = "OUT already had an input; its wiring was left alone."
    if stray:
        result["not_in_file"] = stray
    return result

register_handler("parts.build_part_standins", _build_standins)


###### parts.check_parts_assembly

# Each point's distance to the other input's surface.
_DIST_VEX = "f@__parts_d = xyzdist(1, @P);"


def _non_poly(g: hou.Geometry) -> list[str]:
    """Primitive types other than polygons, which the surface tests skip."""
    return sorted(t for t in g.primTypeNames()
                  if t != "Poly" and g.countPrimType(t))


class _Surfaces:
    """Triangulated copies of each section, made once and shared by every
    pair it is tested in."""

    def __init__(self, geos: dict[str, hou.Geometry]):
        self.geos = geos
        self._tris: dict[str, hou.Geometry] = {}

    def tris(self, name: str) -> hou.Geometry:
        if name not in self._tris:
            self._tris[name] = _verb("divide", {"convex": 1, "usemaxsides": 1,
                                                "numsides": 3}, [self.geos[name]])
        return self._tris[name]

    def why_not(self, a: str, b: str) -> str | None:
        for n in (a, b):
            other = _non_poly(self.geos[n])
            if other:
                return (f"{n} has {', '.join(other)} primitives; only polygons "
                        "are measured. Convert or unpack a copy to check it")
        count = sum(self.tris(n).intrinsicValue("primitivecount") for n in (a, b))
        if count > PAIR_TRI_CAP:
            return f"{count:,} triangles, over {PAIR_TRI_CAP:,}"
        return None

    def hits(self, a: str, b: str) -> int:
        """Points where the surfaces of a and b touch or cross each other
        (never themselves): Intersection Analysis with one on each input."""
        found = _verb("intersectionanalysis",
                      {"useproxtol": 0, "outputsegs": 0, "useinputnumattrib": 0,
                       "useprimnumattrib": 0, "useprimuvwattrib": 0,
                       "useptnumattrib": 0},
                      [self.tris(a), self.tris(b)])
        return found.intrinsicValue("pointcount")

    def distance(self, a: str, b: str) -> float:
        """The nearest the two surfaces come: each one's points measured to
        the other's surface, both ways."""
        best = float("inf")
        for x, y in ((a, b), (b, a)):
            measured = _verb("attribvop", {"vexsrc": 3, "bindclass": 2,
                                           "vexsnippet": _DIST_VEX},
                             [self.geos[x], self.geos[y]])
            values = measured.pointFloatAttribValues("__parts_d")
            if values:
                best = min(best, min(values))
        return best


def _depth(ga: hou.Geometry, gb: hou.Geometry) -> tuple[float | None, str | None]:
    """How deep the two sections' pieces pass into each other, in metres, with
    the reason when it could not be measured. Both are merged into one
    geometry (a's primitives first) and run through the same analysis as
    geometry.check_model; the deepest overlap between a piece of a and a piece
    of b counts, overlaps inside one section do not. None for the depth when
    nothing is inside."""
    import numpy as np
    from houdini_copilot_bridge import model_check
    from houdini_copilot_bridge.handlers import geometry_handlers as gh

    merged = hou.Geometry(ga)
    merged.merge(gb)
    na = ga.intrinsicValue("primitivecount")
    npts = merged.intrinsicValue("pointcount")
    nverts = merged.intrinsicValue("vertexcount")
    if not nverts:
        return None, None
    topo = hou.Geometry()
    verb = hou.sopNodeTypeCategory().nodeVerb("attribvop")
    verb.setParms({"vexsrc": 3, "bindclass": 3, "vexsnippet": gh._TOPOLOGY_VEX})
    verb.execute(topo, [hou.Geometry(merged)])

    def ints(name):
        return gh._as_array(np, topo.vertexIntAttribValuesAsString(name),
                            nverts, 1, "i").ravel()

    vpt, vpr, vvi, vpoly = (ints("__cm_pt"), ints("__cm_pr"),
                            ints("__cm_vi"), ints("__cm_pl"))
    P = gh._as_array(np, topo.pointFloatAttribValuesAsString("P"), npts, 3, "f")
    hits = hit_map = hit_points = None
    poly_verts = int(np.count_nonzero(vpoly))
    poly_count = int(np.count_nonzero(vpoly.astype(bool) & (vvi == 0)))
    if poly_count and poly_verts - 2 * poly_count <= model_check.INTERSECT_CAP:
        hits, hit_map, hit_points = gh._self_hits(np, merged)
    bb = merged.boundingBox()
    rep = model_check.analyze(
        P, vpt, vpr, vvi, vpoly,
        bbox=(list(bb.minvec()), list(bb.maxvec())),
        hits=hits, hit_map=hit_map, hit_points=hit_points, listed=None)

    overlaps = rep.get("overlaps")
    if overlaps is None:
        why = [s for s in rep.get("skipped", []) if s.startswith("overlap")]
        return None, "; ".join(why) or "overlaps not measured"
    across = [o for o in overlaps if (o["prims"][0] < na) != (o["prims"][1] < na)]
    if not across:
        return None, None
    depths = [o["depth"] for o in across if o["depth"] is not None]
    if not depths:
        return None, "overlap depth not measured (too much work)"
    return float(max(depths)), None


def _measure(subnet: hou.Node | None) -> tuple[dict | None, hou.Geometry | None]:
    if subnet is None:
        return None, None
    try:
        g = subnet.geometry()
    except hou.Error as e:
        return {"error": str(e).strip()}, None
    errors = subnet.errors()
    if errors:
        return {"error": errors[0].strip().splitlines()[0]}, None
    if g is None or not g.intrinsicValue("primitivecount"):
        return None, None
    bb = g.boundingBox()
    return {"min": list(bb.minvec()), "max": list(bb.maxvec()),
            "prims": g.intrinsicValue("primitivecount"),
            "standin": subnet.type().name() == "subnet" and _is_standin(subnet)}, g


def _check_assembly(*, geo_path: str) -> dict[str, Any]:
    """Measure each section's cooked geometry against the parts file kept on
    the geo object: inside its envelope, touching what it attaches to, not
    touching or passing through what it does not. Positions are in the geo
    object's own space, as the file is."""
    geo = _geo_object(geo_path, create=False)
    spec = _stored_spec(geo)
    tol = parts_spec._tol(spec)
    measured: dict[str, dict | None] = {}
    geos: dict[str, hou.Geometry] = {}
    for name in spec["sections"]:
        measured[name], g = _measure(geo.node(name))
        if g is not None:
            geos[name] = g
    for child in geo.children():
        if child.type().name() == "subnet" and child.name() not in spec["sections"]:
            measured.setdefault(child.name(), None)

    attached, _ = parts_spec._pairs(spec)
    surfaces = _Surfaces(geos)
    contacts: dict[frozenset, dict] = {}
    for a, b in combinations(list(geos), 2):
        pair = frozenset((a, b))
        ba = (measured[a]["min"], measured[a]["max"])
        bb = (measured[b]["min"], measured[b]["max"])
        if pair in attached:
            if parts_spec._gap(ba, bb) > tol:
                continue          # apart already by their boxes
        elif not parts_spec._meets(ba, bb):
            continue
        reason = surfaces.why_not(a, b)
        if reason:
            contacts[pair] = {"skipped": reason}
            continue
        result = {"hits": surfaces.hits(a, b)}
        if pair in attached and not result["hits"]:
            result["distance"] = surfaces.distance(a, b)
        if pair in attached:
            try:
                depth, why = _depth(geos[a], geos[b])
            except Exception as e:  # a failed measure must not fail the check
                depth, why = None, f"{type(e).__name__}: {e}"
            if depth:
                result["depth"] = depth
            elif why:
                result["depth_skipped"] = why
        contacts[pair] = result

    report = parts_spec.assembly(spec, measured, contacts)
    report["geo_path"] = geo.path()
    if report["issues"]:
        report["hint"] = ("Fix a section only inside its own subnet. Bypass "
                          "one section's subnet to see a flaw without it.")
    return report

register_handler("parts.check_parts_assembly", _check_assembly)
