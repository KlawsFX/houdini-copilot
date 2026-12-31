"""Measured checks for how real a result is: a scatter, a simulation, a move.

Three read-only reports. Each measures and states what it found; none
changes the scene or decides what is right (scatter_stats, motion_stats).
Frames are read with geometryAtFrame and worldTransformAtTime, so the
playbar stays where the user left it.

All functions run on the main thread via the dispatcher.
"""

from __future__ import annotations

# Built-in
import math
import time
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import motion_stats, scatter_stats
from houdini_copilot_bridge.dispatcher import register_handler

COPIES = 20_000            # copies of a scatter that are measured
GROUND_TESTS = 2_000       # copies whose height over the ground is measured
FRAMES = 240               # frames of a move that are read
BUDGET = 60.0              # seconds a report may spend cooking frames
PACKED = ("PackedGeometry", "PackedDisk", "PackedFragment", "PackedDiskSequence",
          "AlembicRef", "PackedUSD", "PackedAgent")
VARIANT_NAMES = ("variant", "name", "piece", "class")


###### Helpers

def _node(node_path: str) -> hou.Node:
    node = hou.node(node_path)
    if node is None:
        raise hou.OperationFailed(f"Node not found: {node_path}")
    return node


def _sop(node_path: str) -> hou.Node:
    """The SOP node to read: itself, or the display node of an object."""
    node = _node(node_path)
    if isinstance(node, hou.ObjNode) and hasattr(node, "displayNode"):
        shown = node.displayNode()
        if shown is None:
            raise hou.OperationFailed(f"{node_path} holds no geometry to read")
        node = shown
    if not isinstance(node, hou.SopNode):
        raise hou.OperationFailed(
            f"{node_path} is not a SOP node or a geometry object: give the node whose "
            "output is the result")
    return node


def _turn(rows) -> tuple[float, float, float]:
    """Yaw and lean in degrees, and the scale, of a 3 by 3 transform whose
    rows are where the x, y and z axes go."""
    up = hou.Vector3(rows[3], rows[4], rows[5])
    size = up.length()
    lean = math.degrees(math.acos(max(-1.0, min(1.0, up[1] / size)))) if size > 0 else 0.0
    return math.degrees(math.atan2(rows[2], rows[0])), lean, size


def _range(start, end) -> tuple[float, float]:
    first, last = hou.playbar.playbackRange()
    return (float(first if start is None else start), float(last if end is None else end))


###### realism.check_scatter

def _ground_height(ground: hou.Geometry):
    """A function giving the ground's height under (x, z), or None where
    there is no ground: a heightfield's `height` layer, else polygons."""
    for prim in ground.prims()[:64]:
        if prim.type().name() == "Volume":
            try:
                named = prim.attribValue("name")
            except hou.OperationFailed:
                named = ""
            if named == "height":
                box = prim.boundingBox()
                base = prim.vertex(0).point().position()[1]
                low, high = box.minvec(), box.maxvec()

                def height(x, z):
                    if not (low[0] <= x <= high[0] and low[2] <= z <= high[2]):
                        return None
                    return base + prim.sample(hou.Vector3(x, base, z))
                return height
    box = ground.boundingBox()
    top, drop = box.maxvec()[1] + 1.0, box.sizevec()[1] + 2.0
    hit, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()

    def height(x, z):
        found = ground.intersect(hou.Vector3(x, top, z), hou.Vector3(0.0, -drop, 0.0),
                                 hit, normal, uvw)
        return hit[1] if found >= 0 else None
    return height


def _sop_copies(geo: hou.Geometry, variant_attrib: str) -> dict[str, Any]:
    """The copies in a SOP geometry: its packed primitives, or else its
    points."""
    packed = sum(geo.countPrimType(name) for name in PACKED)
    total = packed if packed else geo.intrinsicValue("pointcount")
    stride = total // COPIES + 1
    found: dict[str, Any] = {"total": total, "kind": "packed" if packed else "points",
                             "points": [], "bases": []}
    if packed:
        prims = [p for p in geo.prims() if p.type().name() in PACKED][::stride]
        label = next((n for n in ([variant_attrib] if variant_attrib else VARIANT_NAMES)
                      if geo.findPrimAttrib(n) or geo.findPointAttrib(n)), None)
        on_prim = bool(label and geo.findPrimAttrib(label))
        found.update(sizes=[], variants=[], yaws=[], leans=[], radii=[], size_unit="m",
                     variant_from=label or "the packed geometry each copy shares")
        for prim in prims:
            point = prim.vertex(0).point()
            x0, x1, y0, y1, z0, z1 = prim.intrinsicValue("bounds")
            yaw, lean, _ = _turn(prim.intrinsicValue("transform"))
            found["points"].append(tuple(point.position()))
            found["bases"].append(y0)
            found["sizes"].append(max(x1 - x0, y1 - y0, z1 - z0))
            found["radii"].append(max(x1 - x0, z1 - z0) / 2.0)
            found["yaws"].append(yaw)
            found["leans"].append(lean)
            if label:
                found["variants"].append(prim.attribValue(label) if on_prim
                                         else point.attribValue(label))
            else:
                try:
                    found["variants"].append(prim.intrinsicValue("geometryid"))
                except hou.OperationFailed:
                    found["variants"].append(prim.type().name())
        if not label:       # ids mean nothing to a reader: number them as met
            seen: dict[Any, str] = {}
            found["variants"] = [seen.setdefault(v, f"shape {len(seen) + 1}")
                                 for v in found["variants"]]
        return found

    flat = geo.pointFloatAttribValues("P")
    numbers = range(0, geo.intrinsicValue("pointcount"), stride)
    found["points"] = [(flat[3 * i], flat[3 * i + 1], flat[3 * i + 2]) for i in numbers]
    found["bases"] = [p[1] for p in found["points"]]
    if geo.findPointAttrib("pscale"):
        scales = geo.pointFloatAttribValues("pscale")
        found.update(sizes=[scales[i] for i in numbers], size_unit="pscale")
    label = next((n for n in ([variant_attrib] if variant_attrib else VARIANT_NAMES)
                  if geo.findPointAttrib(n)), None)
    if label:
        attrib = geo.findPointAttrib(label)
        values = (geo.pointStringAttribValues(label) if attrib.dataType() == hou.attribData.String
                  else geo.pointIntAttribValues(label) if attrib.dataType() == hou.attribData.Int
                  else geo.pointFloatAttribValues(label))
        if attrib.size() == 1:
            found.update(variants=[values[i] for i in numbers], variant_from=label)
    if geo.findPointAttrib("orient") and geo.findPointAttrib("orient").size() == 4:
        quats = geo.pointFloatAttribValues("orient")
        found.update(yaws=[], leans=[])
        for i in numbers:
            turn = hou.Quaternion(quats[4 * i:4 * i + 4]).extractRotationMatrix3()
            yaw, lean, _ = _turn(turn.asTuple())
            found["yaws"].append(yaw)
            found["leans"].append(lean)
    return found


def _stage_copies(node: hou.Node, prim_path: str) -> dict[str, Any]:
    """The copies of the point instancers on a LOP node's stage."""
    from pxr import Usd, UsdGeom
    stage = node.stage()
    at = Usd.TimeCode(hou.frame())
    instancers = [prim for prim in stage.Traverse() if prim.IsA(UsdGeom.PointInstancer)
                  and (not prim_path or str(prim.GetPath()).startswith(prim_path))]
    if not instancers:
        raise hou.OperationFailed(
            f"No point instancer on the stage of {node.path()}"
            + (f" under {prim_path}" if prim_path else "")
            + ": give the SOP node that holds the scattered copies instead")
    boxes = UsdGeom.BBoxCache(at, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    xforms = UsdGeom.XformCache(at)
    found: dict[str, Any] = {"total": 0, "kind": "point instancer", "points": [], "bases": [],
                             "sizes": [], "variants": [], "yaws": [], "leans": [], "radii": [],
                             "size_unit": "m", "variant_from": "the prototype of each instance",
                             "instancers": [str(p.GetPath()) for p in instancers[:8]]}
    for prim in instancers:
        instancer = UsdGeom.PointInstancer(prim)
        places = instancer.GetPositionsAttr().Get(at) or []
        which = instancer.GetProtoIndicesAttr().Get(at) or []
        turns = instancer.GetOrientationsAttr().Get(at) or []
        scales = instancer.GetScalesAttr().Get(at) or []
        targets = instancer.GetPrototypesRel().GetTargets()
        world = xforms.GetLocalToWorldTransform(prim)
        extents = []
        for target in targets:
            try:
                size = boxes.ComputeUntransformedBound(stage.GetPrimAtPath(target)).GetRange().GetSize()
                extents.append((float(size[0]), float(size[1]), float(size[2])))
            except Exception:
                extents.append((0.0, 0.0, 0.0))
        found["total"] += len(places)
        stride = len(places) // COPIES + 1
        for i in range(0, len(places), stride):
            place = world.Transform(places[i])
            scale = scales[i] if i < len(scales) else (1.0, 1.0, 1.0)
            kind = which[i] if i < len(which) else 0
            box = extents[kind] if kind < len(extents) else (0.0, 0.0, 0.0)
            wide = max(box[0] * scale[0], box[2] * scale[2])
            tall = box[1] * scale[1]
            yaw = lean = 0.0
            if i < len(turns):
                q = turns[i]
                im = q.GetImaginary()
                turn = hou.Quaternion(im[0], im[1], im[2], q.GetReal()).extractRotationMatrix3()
                yaw, lean, _ = _turn(turn.asTuple())
            found["points"].append((place[0], place[1], place[2]))
            found["bases"].append(place[1])
            found["sizes"].append(max(wide, tall))
            found["radii"].append(wide / 2.0)
            found["variants"].append(targets[kind].name if kind < len(targets) else str(kind))
            found["yaws"].append(yaw)
            found["leans"].append(lean)
    if not any(found["sizes"]):
        found.pop("sizes"), found.pop("radii")
    return found


def _check_scatter(*, node_path: str, ground_path: str = "", variant_attrib: str = "",
                    prim_path: str = "") -> dict[str, Any]:
    """Measure a scatter: density, spacing, sizes, variants, facing, lean
    and how the copies sit on the ground. Read-only.

    Limits, stated in the reply where they apply: at most 20,000 copies are
    measured (every n-th beyond that, which widens the spacing found), and
    2,000 against the ground; a bare point's base is the point itself; the
    stage's instancers are measured from their prototypes' boxes, and their
    bases are taken at the instance's origin."""
    node = _node(node_path)
    if hasattr(node, "stage") and not isinstance(node, hou.SopNode):
        copies = _stage_copies(node, prim_path)
    else:
        copies = _sop_copies(_sop(node_path).geometry(), variant_attrib)
    points = copies["points"]
    offsets = None
    if ground_path and points:
        height = _ground_height(_sop(ground_path).geometry())
        offsets = [None] * len(points)
        for i in range(0, len(points), len(points) // GROUND_TESTS + 1):
            under = height(points[i][0], points[i][2])
            if under is not None:
                offsets[i] = copies["bases"][i] - under
    sizes = copies.get("sizes")
    report = scatter_stats.report(
        points, sizes=sizes, variants=copies.get("variants"), yaws=copies.get("yaws"),
        leans=copies.get("leans"), radii=copies.get("radii"), offsets=offsets,
        size_unit=copies.get("size_unit", "m"))
    report.update(node_path=node_path, copies=copies["kind"], count=copies["total"],
                  measured=len(points))
    if copies.get("variant_from") and "variants" in report:
        report["variants"]["from"] = copies["variant_from"]
    if copies.get("instancers"):
        report["instancers"] = copies["instancers"]
    if len(points) < copies["total"]:
        report["notes"].append(
            f"{len(points)} of {copies['total']} copies were measured (every "
            f"{copies['total'] // COPIES + 1}th): spacing and overlap are those of the sample")
        report.pop("per_m2", None)
        if report.get("area_m2"):
            report["per_m2"] = round(copies["total"] / report["area_m2"], 4)
    if copies["kind"] == "points":
        report["notes"].append(
            "bare points were measured: sizes are pscale, not metres, and each base is "
            "taken at its point. Measure after the copy for true sizes and overlap")
    if not ground_path:
        report["notes"].append("no ground_path was given: how the copies sit on the ground "
                               "was not measured")
    return report

register_handler("realism.check_scatter", _check_scatter)


###### realism.check_sim

def _frame_stats(geo: hou.Geometry) -> dict[str, Any]:
    import numpy as np
    from houdini_copilot_bridge.handlers.geometry_handlers import _volume_summary
    count = geo.intrinsicValue("pointcount")
    stats: dict[str, Any] = {"points": count}
    box = geo.boundingBox()
    if count or geo.intrinsicValue("primitivecount"):
        stats["size"] = [round(c, 5) for c in box.sizevec()]
        stats["centre"] = [round(c, 5) for c in box.center()]
    if count and geo.findPointAttrib("v"):
        v = np.frombuffer(geo.pointFloatAttribValuesAsString("v"), dtype=np.float32).reshape(-1, 3)
        speed = np.sqrt((v.astype(np.float64) ** 2).sum(axis=1))
        stats["speed_max"] = round(float(speed.max()), 4)
        stats["speed_median"] = round(float(np.median(speed)), 4)
    volumes: dict[str, dict[str, Any]] = {}
    found = _volume_summary(geo, geo.intrinsicValue("primitivecount"))
    for entry in found:
        name = entry.get("name") or f"prim{entry['prim']}"
        part = {k: entry.get(k) for k in ("voxels", "voxel_size", "max")}
        if name[-2:] in (".x", ".y", ".z"):
            # A vector field as three volumes: one entry, its largest
            # component either way.
            name = name[:-2]
            sizes = [abs(entry[k]) for k in ("min", "max") if entry.get(k) is not None]
            part["max"] = max(sizes) if sizes else None
            if name in volumes and part["max"] is not None:
                part["max"] = max(part["max"], volumes[name].get("max") or 0.0)
            volumes[name] = part
        elif name not in volumes:
            volumes[name] = part
    if volumes:
        stats["volumes"] = volumes
        # Volumes alone: their few points are handles, not matter.
        if count <= len(found):
            stats["points"] = 0
            stats.pop("speed_max", None), stats.pop("speed_median", None)
            if (volumes.get("vel") or {}).get("max"):
                stats["speed_max"] = round(float(volumes["vel"]["max"]), 4)
                stats["speed_from"] = "the largest component of the vel volume"
    return stats


MOST_VOXELS = 30_000_000        # a velocity larger than this is not read
EDGE_SAMPLES = 40               # along each side of a face of a sparse grid


def _named(geo: hou.Geometry) -> list:
    """(name, primitive) of the volumes and VDBs."""
    named = geo.findPrimAttrib("name") is not None
    return [(prim.attribValue("name") if named else "", prim) for prim in geo.prims()
            if isinstance(prim, (hou.Volume, hou.VDB))]


def _cut_fields(geo: hou.Geometry, volumes: dict) -> dict:
    """{field: {side: share}} where smoke or fire is cut off by its grid.
    `volumes` as _frame_stats measured them."""
    import numpy as np
    from houdini_copilot_bridge import sim_checks
    found = {}
    for name, prim in _named(geo):
        if name not in ("density", "flame", "temperature"):
            continue
        if isinstance(prim, hou.Volume):
            rx, ry, rz = prim.resolution()
            if rx * ry * rz > MOST_VOXELS:
                continue
            values = np.frombuffer(prim.allVoxelsAsString(), dtype=np.float32).reshape(rz, ry, rx)
            layers, top = sim_checks.faces(values), float(values.max())
        else:                   # sparse: sample the outer layer of the active box
            box = prim.activeVoxelBoundingBox()
            low = [int(v) for v in box.minvec()]
            high = [int(v) for v in box.maxvec()]
            layers = {}
            for axis, letter in enumerate("xyz"):
                u, w = [a for a in range(3) if a != axis]
                for side, at in (("-", low[axis]), ("+", high[axis])):
                    layer = []
                    for i in np.linspace(low[u], high[u], EDGE_SAMPLES).astype(int):
                        for j in np.linspace(low[w], high[w], EDGE_SAMPLES).astype(int):
                            index = [0, 0, 0]
                            index[axis], index[u], index[w] = at, int(i), int(j)
                            layer.append(prim.sample(prim.indexToPos(index)))
                    layers[side + letter] = layer
            top = (volumes.get(name) or {}).get("max") or 0.0
        cut = sim_checks.cut_faces(layers, top)
        if cut:
            found[name] = cut
    return found


def _grid_noise(geo: hou.Geometry) -> float | None:
    """How much the velocity turns back from voxel to voxel (sim_checks.flipping)."""
    import numpy as np
    from houdini_copilot_bridge import sim_checks
    names = ("vel", "vel.x", "vel.y", "vel.z")
    parts = [prim for name, prim in _named(geo) if name in names]
    sparse = [prim for prim in parts if isinstance(prim, hou.VDB)]
    if sparse:                  # read as Houdini volumes, when not too large
        for prim in sparse:
            if np.prod([max(1, v) for v in prim.activeVoxelBoundingBox().sizevec()]) > MOST_VOXELS:
                return None
        only = hou.Geometry(geo)
        only.deletePrims([p for p in only.prims() if p.attribValue("name") not in names])
        verb = hou.sopNodeTypeCategory().nodeVerb("convertvdb")
        verb.setParms({"conversion": 0})          # 0: to Houdini volumes
        dense = hou.Geometry()
        verb.execute(dense, [only])
        parts = list(dense.prims())
    if len(parts) != 3 or len({prim.resolution() for prim in parts}) != 1:
        return None
    arrays = []
    for prim in parts:
        rx, ry, rz = prim.resolution()
        if rx * ry * rz > MOST_VOXELS:
            return None
        arrays.append(np.frombuffer(prim.allVoxelsAsString(), dtype=np.float32).reshape(rz, ry, rx))
    return sim_checks.flipping(arrays)


def _faults(geo: hou.Geometry, stats: dict) -> tuple[dict, list]:
    """Measurements of one frame that a picture hides, and what they mean."""
    import numpy as np
    from houdini_copilot_bridge import sim_checks
    found, notes = {}, []
    cut = _cut_fields(geo, stats.get("volumes") or {})
    if cut:
        found["cut_by_grid"] = cut
        notes.append(f"still full at the edge of its grid, so cut there: {cut}. Raise the "
                     "container's size or max bounds (the ground side of a source is normal)")
    noise = _grid_noise(geo)
    if noise is not None:
        found["velocity_flipping"] = noise
        if noise > sim_checks.FLIPPING:
            notes.append(f"the velocity flips from voxel to voxel in {noise:.0%} of the moving "
                         "voxels (a smooth sim is near 5%): boxy streaks are likely. What "
                         "fixed it: BFECC advection with RK4 tracing, a light hourglass "
                         "filter, disturbance blocks larger than a voxel")
    if stats.get("points", 0) >= 500 and not stats.get("volumes"):
        points = np.frombuffer(geo.pointFloatAttribValuesAsString("P"),
                               dtype=np.float32).reshape(-1, 3)
        piled = sim_checks.walls(points)
        if piled:
            found["against_walls"] = piled
            notes.append(f"points lie flat against a side of their box ({piled}): matter "
                         "piled on the domain wall, or its straight edge showing")
    return found, notes


def _same_points(a: hou.Geometry, b: hou.Geometry | None) -> bool:
    """Do two frames hold the same points, one for one?"""
    if b is None:
        return False
    count = a.intrinsicValue("pointcount")
    if not count or count != b.intrinsicValue("pointcount"):
        return False
    if a.findPointAttrib("id") and b.findPointAttrib("id"):
        return a.pointIntAttribValues("id") == b.pointIntAttribValues("id")
    return True


def _between(geo: hou.Geometry, after: hou.Geometry | None, later: hou.Geometry | None,
             step: float) -> dict[str, Any]:
    """What the points do from this frame to the next, from where they are:
    how fast the fastest and the middle one move, and how fast those that
    speed up downward do so (the median, and the share of points it is taken
    over). Empty when the next frame does not hold the same points: a
    solver's `v` is not relied on, a packed rigid body's can be zero."""
    import numpy as np

    def places(g):
        return np.frombuffer(g.pointFloatAttribValuesAsString("P"),
                             dtype=np.float32).reshape(-1, 3).astype(np.float64)

    if not _same_points(geo, after):
        return {}
    p0, p1 = places(geo), places(after)
    speed = np.sqrt(((p1 - p0) ** 2).sum(axis=1)) / step
    found: dict[str, Any] = {"speed_max": round(float(speed.max()), 4),
                             "speed_median": round(float(np.median(speed)), 4)}
    if _same_points(after, later):
        gain = -(places(later)[:, 1] - 2.0 * p1[:, 1] + p0[:, 1]) / (step * step)
        falling = gain[gain > 1.0]
        if len(falling) >= max(3, 0.01 * len(gain)):
            found["fall"] = {"acceleration": float(np.median(falling)),
                             "share": len(falling) / len(gain)}
    return found


def _check_sim(*, node_path: str, start: float | None = None, end: float | None = None,
                samples: int = 8) -> dict[str, Any]:
    """Read a simulation at frames spread over a range and say what it does
    (and, on the last frame read, fields cut by their grid, grid-noisy velocity
    and matter against the walls):
    whether anything changes, point counts, its size in metres, how fast its
    fastest part moves, what its volumes hold, and how fast its falling
    points fall. Read-only; the playbar is not moved.

    Limits: every frame read is cooked, and a simulation cooks every frame
    before it, so an uncached one costs its whole run up to the last frame
    read; reading stops after about a minute and the reply says how far it
    got. Speeds and falls are measured from where the points are on two and
    three frames in a row, when those frames hold the same points (by `id`
    when there is one); otherwise speed is the `v` attribute's, and where
    there is neither (a volume alone) none is reported."""
    node = _sop(node_path)
    first, last = _range(start, end)
    if last <= first:
        raise hou.OperationFailed(f"The frame range {first:g} to {last:g} is empty")
    fps = hou.fps()
    count = max(2, min(int(samples), 24, int(last - first) + 1))
    wanted = sorted({round(first + (last - first) * i / (count - 1.0)) for i in range(count)})
    started, frames, each = time.monotonic(), [], 0.0
    for frame in wanted:
        spent = time.monotonic() - started
        if frames and spent + each > BUDGET:
            break
        before = time.monotonic()
        geo = node.geometryAtFrame(frame)
        if geo is None:
            raise hou.OperationFailed(f"{node.path()} has no geometry at frame {frame:g}")
        stats = _frame_stats(geo)
        stats["frame"] = frame
        last_read = geo
        if stats["points"] and frame + 1 <= last:
            after = node.geometryAtFrame(frame + 1)
            later = node.geometryAtFrame(frame + 2) if frame + 2 <= last else None
            stats.update(_between(geo, after, later, 1.0 / fps))
        frames.append(stats)
        each = max(each, time.monotonic() - before)
    report = motion_stats.simulation(frames, fps)
    try:
        found, notes = _faults(last_read, frames[-1])
        report.update(found)
        report["notes"] += notes
    except (hou.Error, MemoryError, ValueError) as exc:
        report["notes"].append(f"the last frame could not be read for faults: {exc}")
    report.update(node_path=node.path(), fps=fps, range=[first, last],
                  seconds_spent=round(time.monotonic() - started, 1))
    if len(frames) < len(wanted):
        report["notes"].append(
            f"reading was slow (about {each:.0f} s a frame): {len(frames)} of {len(wanted)} "
            f"frames were read, up to frame {frames[-1]['frame']:g}. Cache the simulation, "
            "or ask for a shorter range")
    source = next((f["speed_from"] for f in frames if f.get("speed_from")), None)
    if source and "speed" in report:
        report["speed"]["from"] = source
    report["frames"] = [{k: v for k, v in f.items() if k not in ("fall", "speed_from")}
                        for f in frames]
    return report

register_handler("realism.check_sim", _check_sim)


###### realism.check_motion

def _check_motion(*, node_path: str, start: float | None = None, end: float | None = None,
                   ground: float | None = None, joints: str = "",
                   contact_height: float = 0.05) -> dict[str, Any]:
    """Measure how one thing moves over a frame range: speed, acceleration
    in g, how it starts and stops, how fast it falls against 9.81 m/s2, and
    where it meets the ground. Read-only; the playbar is not moved.

    node_path: an object (its transform is followed, with the box of its
    geometry for the lowest point) or a SOP node (the centre and the bottom
    of its box are followed). ground: the height of the ground under it,
    which is not guessed: without it nothing is said about contact. joints:
    names of points (`name` attribute, a KineFX skeleton's joints) whose
    slide over the ground is measured while they are within contact_height
    of it.

    Limits: at most 240 frames are read (every n-th beyond that) and
    reading stops after about a minute; the box of a deforming shape is not
    its centre of mass; scene units are taken as metres."""
    node = _node(node_path)
    first, last = _range(start, end)
    if last - first < 2:
        raise hou.OperationFailed(
            f"The frame range {first:g} to {last:g} is too short: three frames at least")
    fps = hou.fps()
    stride = int((last - first) // FRAMES) + 1
    wanted = [first + i * stride for i in range(int((last - first) // stride) + 1)]
    names = [name for name in joints.replace(",", " ").split() if name]
    is_object = isinstance(node, hou.ObjNode)
    sop = None if is_object and not names else _sop(node_path)
    shape = None
    if is_object and hasattr(node, "displayNode") and node.displayNode() is not None:
        shape = node.displayNode()
    samples, lowest, tracks = [], [], {name: [] for name in names}
    started, each = time.monotonic(), 0.0
    for frame in wanted:
        spent = time.monotonic() - started
        if len(samples) >= 3 and spent + each > BUDGET:
            break
        before = time.monotonic()
        if is_object:
            world = node.worldTransformAtTime(hou.frameToTime(frame))
            place = tuple(world.extractTranslates())
            low = place[1]
            if shape is not None:
                geo = shape.geometryAtFrame(frame)
                if geo is not None and geo.intrinsicValue("pointcount"):
                    box = geo.boundingBox()
                    a, b = box.minvec(), box.maxvec()
                    low = min((hou.Vector3(x, y, z) * world)[1]
                              for x in (a[0], b[0]) for y in (a[1], b[1]) for z in (a[2], b[2]))
        else:
            geo = sop.geometryAtFrame(frame)
            if geo is None or not geo.intrinsicValue("pointcount"):
                raise hou.OperationFailed(f"{sop.path()} has no points at frame {frame:g}")
            box = geo.boundingBox()
            place, low = tuple(box.center()), box.minvec()[1]
        if names:
            geo = sop.geometryAtFrame(frame)
            world = (node.worldTransformAtTime(hou.frameToTime(frame)) if is_object
                     else hou.hmath.identityTransform())
            if geo is None or not geo.findPointAttrib("name"):
                raise hou.OperationFailed(
                    f"{sop.path()} has no `name` point attribute to find joints by")
            labels = geo.pointStringAttribValues("name")
            for name in names:
                if name not in labels:
                    raise hou.OperationFailed(
                        f"No point named {name} in {sop.path()}. Names there: "
                        + ", ".join(sorted(set(labels))[:30]))
                point = geo.point(labels.index(name)).position() * world
                tracks[name].append((frame, tuple(point)))
        samples.append((frame, place))
        lowest.append(low)
        each = max(each, time.monotonic() - before)
    report = motion_stats.kinematics(samples, fps, ground=ground, lowest=lowest)
    report.update(node_path=node.path(), follows="object transform" if is_object else "box centre",
                  fps=fps, frames_read=len(samples), every=stride)
    if names:
        if ground is None:
            report["notes"].append("joints were named without a ground height: their slide "
                                   "was not measured")
        else:
            report["joints"] = {name: motion_stats.contacts(track, ground, contact_height, fps)
                                for name, track in tracks.items()}
            for name, found in report["joints"].items():
                if found["slide"] > 0.02:
                    report["notes"].append(
                        f"{name} travels {found['slide']:.3g} m over the ground while it is "
                        f"down ({found['frames_down']} frames within {contact_height:g} m)")
    if ground is None:
        report["notes"].append("no ground height was given: contact was not measured")
    if len(samples) < len(wanted):
        report["notes"].append(
            f"reading was slow (about {each:.1f} s a frame): {len(samples)} of {len(wanted)} "
            f"frames were read, up to frame {samples[-1][0]:g}")
    return report

register_handler("realism.check_motion", _check_motion)
