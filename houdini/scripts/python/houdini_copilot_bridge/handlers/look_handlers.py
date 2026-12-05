"""setup_look_rig: the camera, light and ground a realistic shot starts from.

One call measures the subject and builds what a lighter and a camera
operator would set up first: a camera with a lens, height, f-stop and focus
distance that fit the subject's size, a sun and sky (or studio lights) placed
relative to that camera, a ground for the subject to stand on when nothing
holds it up, and on a stage render settings with depth of field and motion
blur on. The numbers come from look_rig; this file reads the scene and makes
nodes, in /stage (Solaris, Karma) or in /obj, whichever the scene is built in.

It reads before it writes: nothing is touched until the subject is found and
the shot is worked out, and a build that fails is put back. Every node it makes
carries the TAG user data, so a second call replaces the rig and nothing
else, and the user's own lights, cameras and render settings are left as
they are and named in the reply.
"""

from __future__ import annotations

# Built-in
import math
import os
import tempfile
import time
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge import headless_capture, look_rig
from houdini_copilot_bridge.dispatcher import register_handler

PREFIX = "look_"
TAG = "houdini_copilot_look_rig"
# Prims an earlier rig left on a stage the display node still carries.
RIG_PRIMS = ("/look/", "/lights/look_", "/cameras/look_", "/Render/look_")
# Distant light intensities. The Karma physical sky gives its own sun about
# 1.33 when it stands high, so an object-level sun is set to match. A night
# shot is exposed about two stops under a day one, not at the moon's true
# level, which would be a black frame.
SUN, MOON = 1.33, 0.33
# With its sun off, the physical sky alone lights the scene: opened up by
# this many stops, as a photographer does under cloud.
OVERCAST_STOPS = 1.75
SKY_BLUE, NIGHT_BLUE, CLOUD = (0.55, 0.7, 1.0), (0.1, 0.15, 0.3), (0.85, 0.9, 1.0)
KEY = 0.6                       # studio key intensity per square metre of distance
RESOLUTION = (1920, 1080)
FRAMES = 13                     # how many frames of a moving subject are measured
BUDGET = 5.0                    # seconds that measuring may take (a simulation cooks)
SIDES = (45.0, -45.0, 90.0, -90.0, 135.0, -135.0, 180.0)   # tried when the view is blocked
POLYGONS = 4_000_000            # most polygons of a stage that rays are cast against
BOXES = 20_000                  # most instances of one instancer met as their boxes


###### Boxes

def _box(points):
    return ([min(p[i] for p in points) for i in range(3)],
            [max(p[i] for p in points) for i in range(3)])


def _union(boxes):
    boxes = list(boxes)
    return ([min(b[0][i] for b in boxes) for i in range(3)],
            [max(b[1][i] for b in boxes) for i in range(3)])


def _size(box):
    return tuple(box[1][i] - box[0][i] for i in range(3))


def _all_flat(boxes) -> bool:
    return all(look_rig.lies_flat(_size(box)) for box in boxes)


def _scaled(box, factor: float):
    return [v * factor for v in box[0]], [v * factor for v in box[1]]


def _moved(points, matrix):
    """The world box of points (an n-by-3 array) under a 4x4 row-vector matrix."""
    import numpy
    m = numpy.array(matrix, dtype=numpy.float64).reshape(4, 4)
    world = numpy.asarray(points, dtype=numpy.float64) @ m[:3, :3] + m[3, :3]
    return world.min(axis=0).tolist(), world.max(axis=0).tolist()


def _geo_box(geo, matrix):
    """The world box of a geometry: of its points when it is plain polygons,
    else of its own box's corners (which a rotation makes too big)."""
    try:
        import numpy
        if geo.intrinsicValue("primitivecount") == geo.countPrimType(hou.primType.Polygon):
            points = numpy.frombuffer(geo.pointFloatAttribValuesAsString("P"),
                                      dtype=numpy.float32).reshape(-1, 3)
            return _moved(points, matrix.asTuple())
    except Exception:
        pass
    box = geo.boundingBox()
    lo, hi = box.minvec(), box.maxvec()
    return _box([tuple(hou.Vector3(x, y, z) * matrix) for x in (lo[0], hi[0])
                 for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])


def _frames() -> list[float]:
    """Frames spread over the playback range, in order."""
    try:
        first, last = (hou.hscriptExpression("$RFSTART"), hou.hscriptExpression("$RFEND"))
    except Exception:
        first = last = hou.frame()
    if last <= first:
        return [hou.frame()]
    count = int(min(FRAMES, last - first + 1))
    return [round(first + (last - first) * i / (count - 1.0)) for i in range(count)]


def _over_time(now, box_at) -> tuple[Any, list | None, str]:
    """The subject's box over the frame range, that range when the subject
    leaves the box it has now, and what to say when looking took too long.
    box_at(frame) -> box."""
    frames = _frames()
    if len(frames) < 2:
        return now, None, ""
    started, seen, looked, said = time.monotonic(), [now], [], ""
    # A simulation cooks every frame on the way to the one asked for, so a
    # jump ahead can cost minutes. One frame's step is taken first to learn
    # what a frame costs, and no jump is made that the time left cannot pay.
    cooked = hou.frame()                    # the furthest frame cooked so far
    each = 0.0                              # seconds per frame beyond it, as last measured
    queue = list(frames)
    if cooked + 1 <= frames[-1]:
        queue.insert(0, cooked + 1)
    while queue:
        frame = queue[0]
        left = BUDGET - (time.monotonic() - started)
        ahead = max(frame - cooked, 0.0)
        if left <= 0.0 or each * ahead > left:
            nearer = cooked + math.floor(left / each) if left > 0.0 and each > 0.0 else cooked
            if nearer - cooked < 2:
                said = ("Measuring the subject over time was slow (a simulation cooks as it "
                        "goes): " + (f"only frames up to {max(looked):g} were looked at."
                                     if looked else "only the current frame was looked at."))
                break
            frame = nearer                  # as far ahead as the time left pays for
        else:
            queue.pop(0)
        before = time.monotonic()
        try:
            seen.append(box_at(frame))
        except Exception:
            break
        looked.append(frame)
        if frame > cooked:
            each, cooked = (time.monotonic() - before) / (frame - cooked), frame
    whole = _union(seen)
    grown = max(a - b for a, b in zip(_size(whole), _size(now)))
    if grown <= 0.1 * max(max(_size(now)), 1e-6) or not looked:
        return now, None, said
    return whole, [min(looked), max(looked)], said


###### Rays

class _Caster:
    """Rays against what the scene shows. Positions and distances are in
    metres. The subject's own surfaces are passed through, unless it is its
    own ground (a terrain)."""

    def __init__(self, unit: float):
        self.unit = unit
        self.parts = []
        self.through_subject = True

    def add(self, geo, matrix, mine: bool) -> None:
        """mine: the geometry is the subject's."""
        self.parts.append((geo, matrix, matrix.inverted(), mine))

    def hits(self, origin, direction, first: bool = True,
             own: bool = False) -> list[tuple[float, bool]]:
        """Where the ray meets the scene, nearest first: how far along the
        direction, and whether the surface there faces up. own: meet the
        subject's surfaces and nothing else."""
        start = hou.Vector3(origin) * (1.0 / self.unit)
        step = hou.Vector3(direction).normalized()
        found = []
        for geo, matrix, inverse, mine in self.parts:
            if (not mine) if own else (mine and self.through_subject):
                continue
            at = start * inverse
            along = (start + step) * inverse - at
            if along.length() < 1e-12:
                continue
            normals = inverse.transposed()
            # Past each surface by a hair, in the object's own units.
            gap = along.length() * max(1e-3, 1e-5 * start.length())
            for _ in range(1 if first else 256):
                where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
                try:
                    prim = geo.intersect(at, along, where, normal, uvw, min_hit=gap)
                except hou.Error:
                    break
                if prim < 0:
                    break
                found.append((((where * matrix) - start).length() * self.unit,
                              normal.multiplyAsDir(normals)[1] > 0.0))
                at = where
        return sorted(found)

    def below(self, x: float, z: float, top: float, own: bool = False) -> list[tuple[float, bool]]:
        """The surfaces under (x, z) from `top` down: height, and facing up."""
        return [(top - distance, up)
                for distance, up in self.hits((x, top, z), (0.0, -1.0, 0.0), False, own)]

    def has_subject(self) -> bool:
        return any(mine for _, _, _, mine in self.parts)

    def free(self, origin, direction) -> float | None:
        """How far the way is clear from origin along direction."""
        found = self.hits(origin, direction)
        return found[0][0] if found else None

    def blocked(self, origin, target) -> bool:
        offset = hou.Vector3(target) - hou.Vector3(origin)
        clear = self.free(origin, offset)
        return clear is not None and clear < offset.length() * 0.98


def _ground(surfaces, near: float, highest: bool, facing: bool = True):
    """The ground among the surfaces under a point. On a terrain it is the
    top one that faces up (not the underside of a solid one). Otherwise it
    is the one nearest the level the subject stands on, not a roof or a
    canopy over the camera, among those that face the way the surface under
    the subject does: up, or down for a room that is one shell with its
    normals outwards, whose floor is seen from behind."""
    if not surfaces:
        return None
    if highest:
        facing = True
    heights = ([height for height, up in surfaces if up == facing]
               or [height for height, _ in surfaces])
    return max(heights) if highest else min(heights, key=lambda y: abs(y - near))


def _inside(caster, centre, reach: float) -> bool:
    """Walls all round the point and cover over it, within `reach` (beyond
    that it is a backdrop or a sky dome, not a room). Walls are continuous:
    neighbouring rays meet them at like distances, which a crowd or a wood
    around the subject does not give, and those are open overhead."""
    walls = []
    for step in range(24):
        angle = math.radians(step * 15.0)
        clear = caster.free(centre, (math.sin(angle), 0.0, math.cos(angle)))
        walls.append(clear if clear is not None and clear <= reach else None)
    if sum(clear is not None for clear in walls) < 20:
        return False
    jumps = sorted(abs(a - b) / max(min(a, b), 1e-6)
                   for a, b in zip(walls, walls[1:] + walls[:1]) if a is not None and b is not None)
    if not jumps or jumps[len(jumps) // 2] > 0.35:
        return False

    def shut(direction) -> bool:
        clear = caster.free(centre, direction)
        return clear is not None and clear <= reach

    if not shut((0.0, 1.0, 0.0)):
        return False
    slanted = [(math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e))
               for e in (math.radians(70.0), math.radians(45.0))
               for a in (math.radians(turn) for turn in (45.0, 135.0, 225.0, 315.0))]
    return sum(shut(direction) for direction in slanted) >= 6


def _verb(name: str, parms: dict, geo):
    """A SOP's work on a geometry, without a node."""
    verb = hou.sopNodeTypeCategory().nodeVerb(name)
    verb.setParms(parms)
    made = hou.Geometry()
    verb.execute(made, [geo])
    return made


def _box_polygons(entries):
    """Boxes as polygons, each carrying the prim path it stands in for.
    entries: [(path, lo, hi)]."""
    import numpy
    corners = numpy.array([(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)], dtype=float)
    lo = numpy.array([entry[1] for entry in entries], dtype=float)
    hi = numpy.array([entry[2] for entry in entries], dtype=float)
    points = lo[:, None, :] + (hi - lo)[:, None, :] * corners[None, :, :]
    faces = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    geo = hou.Geometry()
    geo.createPoints(points.reshape(-1, 3).tolist())
    geo.createPolygons([tuple(8 * index + corner for corner in face)
                        for index in range(len(entries)) for face in faces])
    geo.addAttrib(hou.attribType.Prim, "path", "")
    geo.setPrimStringAttribValues("path", [entry[0] for entry in entries for _ in faces])
    return geo


def _polygons(geo):
    """The geometry with packed pieces opened, so rays meet them."""
    try:
        if geo.intrinsicValue("primitivecount") != geo.countPrimType(hou.primType.Polygon):
            opened = hou.Geometry()
            hou.sopNodeTypeCategory().nodeVerb("unpack").execute(opened, [geo])
            return opened
    except Exception:
        pass
    return geo


###### Reading /obj

def _is_rig(node) -> bool:
    """A node this tool made. The tag holds the name it was given, so a copy
    the user made of a rig light, or one they renamed, is theirs."""
    return node.userData(TAG) == node.name()


def _scenery(node) -> bool:
    return not _is_rig(node) and headless_capture._kind(node) not in (
        headless_capture.LIGHT_TYPES + headless_capture.HELPERS)


def _shown_geometry(node):
    try:
        geo = node.displayNode().geometry()
        return geo if geo.intrinsicValue("pointcount") else None
    except Exception:
        return None


def _lit(node) -> bool:
    """A light object that is on and gives light."""
    for name in ("light_enable", "light_intensity"):
        parm = node.parm(name)
        if parm is not None and not parm.eval():
            return False
    return True


def _obj_subject(path: str) -> list:
    """(object, SOP) pairs a subject path stands for: one object, one SOP,
    or every geometry object under a subnet."""
    node = hou.node(path)
    if node is None:
        raise ValueError(f"No node at {path}: give the subject as an object or SOP path.")
    if isinstance(node, hou.SopNode):
        owner = node
        while owner is not None and not isinstance(owner, hou.ObjNode):
            owner = owner.parent()
        if owner is None or not node.geometry().intrinsicValue("pointcount"):
            raise ValueError(f"{path} has no geometry to frame.")
        return [(owner, node)]
    found = [(child, child.displayNode()) for child in (node,) + tuple(node.allSubChildren())
             if isinstance(child, hou.ObjNode) and _scenery(child)
             and _shown_geometry(child) is not None]
    if not found:
        raise ValueError(f"{path} has no geometry to frame.")
    # Hidden children (a collision proxy, a guide) are not what is rendered;
    # when all of it is hidden it is still what was asked for.
    return [pair for pair in found if pair[0].isObjectDisplayed()] or found


def _read_obj(subject: str) -> dict | None:
    unit = 1.0 / (hou.scaleFromMKS("m1") or 1.0)
    shown = {}
    for node in headless_capture._objects():
        if node.isObjectDisplayed() and _scenery(node):
            geo = _shown_geometry(node)
            if geo is not None:
                shown[node.path()] = (node, geo)
    notes = []
    if subject:
        names = subject.replace(",", " ").split()
        pairs = [pair for path in names for pair in _obj_subject(path)]
        hidden = sorted({node.path() for node, _ in pairs if not node.isObjectDisplayed()})
        if hidden:
            notes.append("The subject is hidden and will not render: " + ", ".join(hidden) + ".")
        guessed = False
    elif not shown:
        return None
    else:
        boxes = {path: _geo_box(geo, node.worldTransform()) for path, (node, geo) in shown.items()}
        names = look_rig.guess_subject(boxes)
        pairs = [(shown[name][0], shown[name][0].displayNode()) for name in names]
        guessed = True

    def box_at(frame):
        return _union(_geo_box(sop.geometryAtFrame(frame),
                               node.worldTransformAtTime(hou.frameToTime(frame)))
                      for node, sop in pairs)

    parts = [_geo_box(sop.geometry(), node.worldTransform()) for node, sop in pairs]
    now = whole = _union(parts)
    moving = None
    if any(node.isTimeDependent() or sop.isTimeDependent() for node, sop in pairs):
        whole, moving, said = _over_time(now, box_at)
        if said:
            notes.append(said)
    mine = {node.path() for node, _ in pairs}
    caster = _Caster(unit)
    for path, (node, geo) in shown.items():
        caster.add(_polygons(geo), node.worldTransform(), path in mine)
    everything = [_geo_box(geo, node.worldTransform()) for node, geo in shown.values()] + [whole]
    others = [node for node in headless_capture._objects() if not _is_rig(node)]
    return {
        "context": "obj", "unit": unit, "notes": notes, "guessed": guessed, "moving": moving,
        "flat": _all_flat(parts),
        "subject": _scaled(whole, unit), "subject_now": _scaled(now, unit),
        "scene": _scaled(_union(everything), unit),
        "subject_names": sorted(names), "caster": caster,
        "lights": sorted(node.path() for node in others if node.isObjectDisplayed()
                         and headless_capture._kind(node) in headless_capture.LIGHT_TYPES
                         and _lit(node)),
        "cameras": sorted(node.path() for node in others
                          if headless_capture._kind(node) == "cam"),
        "settings": [],
    }


###### Reading a stage

def _stage_base(stage_net):
    """The node the rig goes after: the display node, or the node an earlier
    rig was built after."""
    node = stage_net.displayNode()
    while node is not None and _is_rig(node):
        node = node.inputs()[0] if node.inputs() else None
    return node


def _walk(stage):
    """Every prim a render can show: into instances, but not into the
    prototypes a point instancer keeps under itself."""
    from pxr import Usd, UsdGeom
    walk = iter(Usd.PrimRange(stage.GetPseudoRoot(), Usd.TraverseInstanceProxies()))
    for prim in walk:
        yield prim
        if prim.IsA(UsdGeom.PointInstancer):
            walk.PruneChildren()


def _read_stage(base, subject: str) -> dict | None:
    from pxr import Usd, UsdGeom, UsdLux, UsdRender
    stage = base.stage()
    if stage is None:
        return None
    time_now = Usd.TimeCode(hou.frame())
    # A rig further up the chain, under nodes added since: its prims are not the scene's.
    old_rig = any(_is_rig(node) for node in base.parent().children())

    def from_rig(path: str) -> bool:
        return old_rig and (path + "/").startswith(RIG_PRIMS)

    def prim_box(prim, at, bounds, transforms):
        if prim.IsA(UsdGeom.PointBased):
            points = UsdGeom.PointBased(prim).GetPointsAttr().Get(at)
            if points is not None and len(points):
                return _moved(points, transforms.GetLocalToWorldTransform(prim))
        box = bounds.ComputeWorldBound(prim).ComputeAlignedRange()
        return None if box.IsEmpty() else (list(box.GetMin()), list(box.GetMax()))

    def caches(at):
        return (UsdGeom.BBoxCache(at, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]),
                UsdGeom.XformCache(at))

    def faces(prim) -> float:
        """About how many polygons the prim is when opened for rays."""
        if prim.IsA(UsdGeom.Mesh):
            counts = UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get(time_now)
            return float(len(counts)) if counts is not None else 0.0
        if prim.IsA(UsdGeom.PointInstancer):
            instancer = UsdGeom.PointInstancer(prim)
            each = [sum(faces(part) for part in Usd.PrimRange(stage.GetPrimAtPath(target),
                                                              Usd.TraverseInstanceProxies())
                        if part.IsA(UsdGeom.Gprim))
                    for target in instancer.GetPrototypesRel().GetTargets()]
            return (len(instancer.GetProtoIndicesAttr().Get(time_now) or ())
                    * sum(each) / max(len(each), 1))
        return 100.0

    bounds, transforms = caches(time_now)
    boxes, lights, cameras, settings = {}, [], [], []
    weights, instanced = {}, set()
    for prim in _walk(stage):
        path = str(prim.GetPath())
        if from_rig(path):
            continue
        if prim.IsA(UsdGeom.Camera):
            cameras.append(path)
        elif prim.IsA(UsdRender.Settings):
            settings.append(path)
        elif prim.HasAPI(UsdLux.LightAPI):
            # A light that is hidden or turned down to nothing lights nothing.
            if (UsdGeom.Imageable(prim).ComputeVisibility(time_now) != UsdGeom.Tokens.invisible
                    and UsdLux.LightAPI(prim).GetIntensityAttr().Get(time_now) != 0.0):
                lights.append(path)
        if not (prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer)):
            continue
        if headless_capture._prim_not_rendered(prim, time_now) or headless_capture._is_fog(prim):
            continue
        box = prim_box(prim, time_now, bounds, transforms)
        if box is not None:
            boxes[path] = box
            weights[path] = faces(prim)
            if prim.IsInstanceProxy() or prim.IsA(UsdGeom.PointInstancer):
                instanced.add(path)
    if not boxes:
        return None
    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y:
        raise ValueError(
            "The stage is Z-up, and the look rig only builds for Y-up stages: a camera and "
            "a sun placed for Y-up would point the wrong way. Build the camera and lights "
            "by hand here, or bring the scene in Y-up.")
    unit = UsdGeom.GetStageMetersPerUnit(stage) or 1.0

    notes = []
    if subject:
        roots = subject.replace(",", " ").split()
        names = []
        for root in roots:
            under = [path for path in boxes if path == root or path.startswith(root + "/")]
            if not root.startswith("/") or not stage.GetPrimAtPath(root) or not under:
                raise ValueError(f"No geometry at the prim path {root} on the displayed stage.")
            names += under
        guessed = False
    else:
        roots = names = look_rig.guess_subject(boxes)
        guessed = True

    # Animation written into the stage is read at other times; animation the
    # nodes make needs the stage cooked at other frames.
    cooks = base.isTimeDependent()

    def box_at(frame):
        at = Usd.TimeCode(frame)
        source = base.stage(frame=frame) if cooks else stage    # the playbar stays put
        cache = caches(at)
        found = [prim_box(source.GetPrimAtPath(name), at, *cache) for name in names]
        return _union(box for box in found if box is not None)

    now = whole = _union(boxes[name] for name in names)
    moving = None
    # Only a stage that holds animation is looked at over time.
    if cooks or any(layer.ListAllTimeSamples() for layer in stage.GetUsedLayers()):
        whole, moving, said = _over_time(now, box_at)
        if said:
            notes.append(said)

    # Rays need polygons, and a stage of instances can be more of them than
    # fit in memory. Past a budget, instanced things are met as their boxes,
    # the ones farthest from the subject first; a plain mesh is always opened.
    mine, boxed = set(names), set()
    if sum(weights.values()) > POLYGONS:
        def away(path) -> float:
            lo, hi = boxes[path]
            return sum(max(lo[i] - whole[1][i], whole[0][i] - hi[i], 0.0) ** 2 for i in range(3))

        left = POLYGONS
        for path in sorted(boxes, key=away):
            if path in instanced and weights[path] > min(left, POLYGONS / 4.0):
                boxed.add(path)
            else:
                left -= weights[path]
        if boxed:
            notes.append(
                f"The stage is heavy (about {sum(weights.values()) / 1e6:.0f} million polygons): "
                f"{len(boxed)} instanced things, the farthest from the subject, were met as "
                "their boxes when looking for the ground and for what blocks the view.")

    caster = _Caster(unit)
    with hou.undos.disabler():
        loader = hou.node("/obj").createNode("geo", PREFIX + "probe")
        try:
            source = loader.createNode("lopimport")
            _set(source, {"loppath": base.path(),
                          "primpattern": "%type:Boundable - %descendants(%type:PointInstancer)"})
            packed = hou.Geometry(source.geometry())
            # One packed piece per prim. 1: scenery. 2: the subject's. 0: not
            # rendered (hidden, a guide, a class, an earlier rig's), or met as a box.
            packed.addAttrib(hou.attribType.Prim, "part", 0)
            packed.setPrimIntAttribValues("part", [
                0 if path not in boxes or path in boxed else 2 if path in mine else 1
                for path in packed.primStringAttribValues("path")])
            entries = []
            for path in sorted(boxed):
                prim = stage.GetPrimAtPath(path)
                if prim.IsA(UsdGeom.PointInstancer):
                    instancer = UsdGeom.PointInstancer(prim)
                    count = len(instancer.GetProtoIndicesAttr().Get(time_now) or ())
                    chosen = list(range(0, count, max(1, math.ceil(count / BOXES))))
                    for box in bounds.ComputePointInstanceWorldBounds(instancer, chosen):
                        aligned = box.ComputeAlignedRange()
                        entries.append((path, tuple(aligned.GetMin()), tuple(aligned.GetMax())))
                else:
                    entries.append((path,) + tuple(boxes[path]))
            # Two geometries, the subject's and the rest, so no ray has to
            # be walked through the subject surface by surface.
            for part, own in ((1, False), (2, True)):
                piece = _verb("blast", {"group": f"@part=={part}", "grouptype": 4, "negate": 1},
                              packed)
                geo = (_verb("unpackusd::2.0", {"output": 1, "limititerations": 0}, piece)
                       if piece.intrinsicValue("primitivecount") else hou.Geometry())
                met = [entry for entry in entries if (entry[0] in mine) == own]
                if met:
                    geo.merge(_box_polygons(met))
                if geo.intrinsicValue("primitivecount"):
                    caster.add(geo, hou.hmath.identityTransform(), own)
        except Exception:
            notes.append("The stage could not be turned into polygons to look for the ground "
                         "and for what blocks the view: both went unchecked.")
        finally:
            loader.destroy()

    return {
        "context": "solaris", "unit": unit, "notes": notes, "guessed": guessed,
        "moving": moving, "base": base, "flat": _all_flat(boxes[name] for name in names),
        "subject": _scaled(whole, unit), "subject_now": _scaled(now, unit),
        "scene": _scaled(_union(boxes.values()), unit),
        "subject_names": sorted(roots), "caster": caster,
        "lights": sorted(lights), "cameras": sorted(cameras), "settings": sorted(settings),
    }


###### Making nodes

def _set(node, values: dict) -> None:
    for name, value in values.items():
        target = node.parmTuple(name) if isinstance(value, (tuple, list)) else node.parm(name)
        if target is None:
            raise hou.OperationFailed(f"{node.type().name()} has no parameter {name}")
        target.set(value)


def _clear_rigs() -> bool:
    """Remove what an earlier call made, in both contexts, and nothing else.
    True when there was something to remove."""
    cleared = False
    stage_net = hou.node("/stage")
    if stage_net is not None:
        doomed = [node for node in stage_net.children() if _is_rig(node)]
        if doomed:
            base = _stage_base(stage_net)
            if base is not None:
                base.setDisplayFlag(True)
            for node in doomed:             # nodes added after the rig keep their input
                before = node
                while before is not None and _is_rig(before):
                    before = before.inputs()[0] if before.inputs() else None
                for link in node.outputConnections():
                    if not _is_rig(link.outputNode()):
                        link.outputNode().setInput(link.inputIndex(), before)
            for node in doomed:
                node.destroy()
            cleared = True
    for node in hou.node("/obj").children():
        if _is_rig(node):
            node.destroy()
            cleared = True
    return cleared


def _keep() -> dict:
    """What a failed build needs to put both networks back as they were: the
    rig that is there, saved to a file, and every node's wiring. Undo is not
    relied on: it can be off, and it would leave the failed build to redo."""
    kept: dict = {"rigs": [], "wires": {}, "display": None}
    for net in (hou.node("/stage"), hou.node("/obj")):
        if net is None:
            continue
        rig = [node for node in net.children() if _is_rig(node)]
        if rig:
            handle, path = tempfile.mkstemp(suffix=".cpio")
            os.close(handle)
            net.saveItemsToFile(rig, path)
            kept["rigs"].append((net.path(), path))
        for node in net.children():
            kept["wires"][node.path()] = [
                (link.inputIndex(), link.inputNode().path(), link.outputIndex())
                for link in node.inputConnections()]
    stage_net = hou.node("/stage")
    if stage_net is not None and stage_net.displayNode() is not None:
        kept["display"] = stage_net.displayNode().path()
    return kept


def _put_back(kept: dict) -> None:
    for net in (hou.node("/stage"), hou.node("/obj")):
        for node in net.children() if net is not None else ():
            if _is_rig(node):
                node.destroy()
    for net, path in kept["rigs"]:
        hou.node(net).loadItemsFromFile(path)
    for path, wires in kept["wires"].items():
        node = hou.node(path)
        for index, source, output in wires if node is not None else ():
            feeder, inputs = hou.node(source), node.inputs()
            if feeder is not None and (index >= len(inputs) or inputs[index] != feeder):
                node.setInput(index, feeder, output)
    if kept["display"] and hou.node(kept["display"]) is not None:
        hou.node(kept["display"]).setDisplayFlag(True)


def _ground_size(camera: dict) -> float:
    return max(camera["radius"] * 40.0, camera["distance"] * 6.0, 4.0)


def _times(values, factor: float):
    return tuple(v * factor for v in values)


def _obj_rig(plan: dict, made: list, lights: list) -> None:
    obj = hou.node("/obj")
    camera, lighting, per_metre = plan["camera"], plan["lighting"], 1.0 / plan["unit"]

    def add(kind, name, values):
        node = obj.createNode(kind, PREFIX + name)
        node.setUserData(TAG, node.name())
        made.append(node)
        _set(node, values)
        node.moveToGoodPosition()
        return node

    def light(node_type, name, values, **told):
        node = add(node_type, name, values)
        lights.append({"node": node.path(), "intensity": round(values["light_intensity"], 4),
                       "exposure_stops": values.get("light_exposure", 0.0), **told})

    if plan["ground_y"] is not None:
        size = _ground_size(camera) * per_metre
        ground = add("geo", "ground", {"t": (camera["target"][0] * per_metre,
                                             plan["ground_y"] * per_metre,
                                             camera["target"][2] * per_metre)})
        _set(ground.createNode("grid", "ground"), {"size": (size, size), "rows": 2, "cols": 2})
    add("cam", "cam", {
        "t": _times(camera["position"], per_metre), "r": camera["rotate"],
        "focal": camera["focal"], "aperture": camera["sensor"], "res": RESOLUTION,
        "fstop": camera["fstop"], "focus": camera["focus"] * per_metre,
        "near": camera["near"] * per_metre, "far": camera["far"] * per_metre, "shutter": 0.5})
    if lighting is None:
        return
    recipe = look_rig.LIGHTING[lighting]
    if lighting == "studio":
        for lamp in plan["studio"]:
            side = lamp["size"] * per_metre
            light("hlight", lamp["name"], {
                "light_type": "grid", "areasize": (side, side),
                "t": _times(lamp["position"], per_metre), "r": lamp["rotate"],
                "light_intensity": KEY * (lamp["distance"] * per_metre) ** 2,
                "light_exposure": lamp["stops"]},
                kind=lamp["name"], size_m=round(lamp["size"], 3),
                distance_m=round(lamp["distance"], 3))
        light("envlight", "ambient", {"light_intensity": 0.05}, kind="ambient")
    elif lighting == "overcast":
        light("envlight", "sky", {"light_intensity": 1.0, "light_color": CLOUD}, kind="sky")
    else:
        night = lighting == "night"
        towards = look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"])
        power = MOON if night else SUN
        light("hlight", "moon" if night else "sun", {
            "light_type": "distant", "r": look_rig.aim(tuple(-v for v in towards)),
            "light_intensity": power,
            "light_color": (0.6, 0.7, 1.0) if night else look_rig.sun_colour(recipe["altitude"])},
            kind="moon" if night else "sun")
        light("envlight", "sky", {"light_intensity": power / 2.0 ** recipe["fill_stops"],
                                  "light_color": NIGHT_BLUE if night else SKY_BLUE}, kind="sky")


def _stage_rig(plan: dict, made: list, lights: list) -> None:
    from pxr import Usd, UsdLux
    base = plan["base"]
    stage_net = base.parent()
    camera, lighting, per_metre = plan["camera"], plan["lighting"], 1.0 / plan["unit"]
    intensity, exposure = "xn__inputsintensity_i0a", "xn__inputsexposure_vya"
    warmth = {"xn__inputsenableColorTemperature_omb": 1}
    # What reads from the display node (a render node, later edits) reads from the rig.
    readers = [(link.outputNode(), link.inputIndex()) for link in base.outputConnections()]

    def add(kind, name, values):
        node = stage_net.createNode(kind, PREFIX + name)
        node.setUserData(TAG, node.name())
        node.setInput(0, made[-1] if made else base)
        made.append(node)
        _set(node, values)
        node.moveToGoodPosition()
        return node

    def light(node_type, name, values, **told):
        node = add(node_type, name, values)
        lights.append({"node": node.path(), "prim": values["primpath"],
                       "intensity": round(values.get(intensity, 1.0), 4),
                       "exposure_stops": values.get(exposure, 0.0), **told})
        return node

    if plan["ground_y"] is not None:
        size = _ground_size(camera) * per_metre
        thick = size * 0.002
        add("cube", "ground", {
            "primpath": "/look/ground", "size": 1.0, "s": (size, thick, size),
            "t": (camera["target"][0] * per_metre, plan["ground_y"] * per_metre - thick / 2.0,
                  camera["target"][2] * per_metre)})
    add("camera", "cam", {
        "primpath": "/cameras/look_cam", "t": _times(camera["position"], per_metre),
        "r": camera["rotate"],
        "focalLength": camera["focal"], "horizontalAperture": camera["sensor"],
        "aspectratiox": 16.0, "aspectratioy": 9.0,
        "fStop": camera["fstop"], "focusDistance": camera["focus"] * per_metre,
        "clippingRange1": camera["near"] * per_metre, "clippingRange2": camera["far"] * per_metre,
        "xn__shutteropen_0ta": -0.25, "xn__shutterclose_nva": 0.25})
    recipe = look_rig.LIGHTING[lighting] if lighting else None
    if lighting == "studio":
        for lamp in plan["studio"]:
            side = lamp["size"] * per_metre
            light("light", lamp["name"], {
                "primpath": "/lights/look_" + lamp["name"], "lighttype": "UsdLuxRectLight",
                "xn__inputswidth_zta": side, "xn__inputsheight_mva": side,
                "xn__inputsnormalize_i0a": 1, "t": _times(lamp["position"], per_metre),
                "r": lamp["rotate"],
                intensity: KEY * (lamp["distance"] * per_metre) ** 2, exposure: lamp["stops"]},
                kind=lamp["name"], size_m=round(lamp["size"], 3),
                distance_m=round(lamp["distance"], 3))
        light("domelight", "ambient", {"primpath": "/lights/look_ambient", intensity: 0.05},
              kind="ambient")
    elif lighting == "night":
        towards = look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"])
        light("distantlight", "moon", {
            "primpath": "/lights/look_moon", intensity: MOON,
            "r": look_rig.aim(tuple(-v for v in towards)),
            "xn__inputscolorTemperature_wcb": 9000.0, **warmth}, kind="moon")
        light("domelight", "sky", {
            "primpath": "/lights/look_sky", intensity: MOON / 2.0 ** recipe["fill_stops"],
            "xn__inputscolorTemperature_wcb": 12000.0, **warmth}, kind="sky")
    elif lighting is not None:
        sky = {"primpath": "/lights/look_sky"}
        stops = 0.0
        if lighting == "overcast":
            stops = OVERCAST_STOPS
            sky.update(enablesun=0, exposure=stops)
        else:
            sky.update(solar_altitude=recipe["altitude"], solar_azimuth=camera["sun_azimuth"])
        node = light("karmaphysicalsky", "sky", sky,
                     kind="physical sky" + ("" if lighting == "overcast" else " and its sun"))
        if lighting != "overcast":
            # The sky dims its sun as it sinks, as the real one does, and a
            # photographer opens up to match: expose the low sun like a high one.
            at = Usd.TimeCode(hou.frame())
            suns = [UsdLux.LightAPI(prim).GetIntensityAttr().Get(at)
                    for prim in node.stage().Traverse() if prim.GetTypeName() == "DistantLight"
                    and str(prim.GetPath()).startswith("/lights/look_sky")]
            if suns and suns[0]:
                lights[-1]["intensity"] = round(suns[0], 4)
                if suns[0] < SUN:
                    stops = round(math.log2(SUN / suns[0]), 2)
                    node.parm("exposure").set(stops)
        lights[-1]["exposure_stops"] = stops
    if plan["haze"]:
        lo, hi = _union([plan["scene"], (camera["position"], camera["position"])])
        span = max(hi[i] - lo[i] for i in range(3)) * 1.2
        plan["haze_density"] = look_rig.haze_density(camera["distance"], span)
        add("karmafogbox", "haze", {
            "primpath": "/look/haze", "phase": 0.5,
            # Per metre, so per scene unit it is thinner on a stage in centimetres.
            "density": plan["haze_density"] * plan["unit"],
            "scale": span * per_metre,
            "t": tuple((lo[i] + hi[i]) / 2.0 * per_metre for i in range(3))})
    if not plan["settings"]:
        add("karmarendersettings", "render", {
            "camera": "/cameras/look_cam", "resolutionx": RESOLUTION[0],
            "enabledof": 1, "enablemblur": 1})
    for reader, index in readers:
        reader.setInput(index, made[-1])
    plan["readers"] = [reader.path() for reader, _ in readers]
    made[-1].setDisplayFlag(True)


###### workflow.setup_look_rig

def _plan(read: dict, shot: str, lighting: str, view_from: float, sun_side: str,
          ground: str) -> dict:
    """Work the shot out from what was read. Touches nothing."""
    lo, hi = read["subject"]
    size = _size(read["subject"])
    caster: _Caster = read["caster"]
    notes = read["notes"]

    # What the subject stands on: look down through it at five places, from
    # its top, for the other surface nearest its base. A boulder can be deep
    # in the ground, and a tower can go up through a canopy, which does not
    # hold it. Something in the subject's top quarter (a hat, a lid) holds it
    # only when it goes on beyond the subject, as ground does.
    caster.through_subject = True
    height = size[1]
    slack = max(0.05 * height, 0.02)
    middle = ((lo[0] + hi[0]) / 2.0, (lo[2] + hi[2]) / 2.0)
    out = (max(0.2 * size[0], 0.5), max(0.2 * size[2], 0.5))
    beyond = sum(
        any(lo[1] - slack <= level < hi[1] for level, _ in caster.below(x, z, hi[1] + 1e-3))
        for x, z in ((lo[0] - out[0], middle[1]), (hi[0] + out[0], middle[1]),
                     (middle[0], lo[2] - out[1]), (middle[0], hi[2] + out[1])))
    embedded = beyond >= 3                  # other surfaces go on around it at its height
    ceiling = hi[1] - 0.02 * height if embedded else lo[1] + 0.75 * height
    spots = [(lo[0] + size[0] * a, lo[2] + size[2] * b)
             for a, b in ((0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75))]
    gaps, faces = [], []
    for x, z in spots:
        under = [surface for surface in caster.below(x, z, hi[1] + 1e-3) if surface[0] <= ceiling]
        # Ground faces up. A surface seen from behind counts when no ground
        # holds the subject there (the floor of a room that is one shell).
        nearest = None
        for group in ([surface for surface in under if surface[1]], under):
            if group:
                nearest = min(group, key=lambda surface: abs(surface[0] - lo[1]))
                if lo[1] - nearest[0] <= slack:
                    break
        gaps.append(None if nearest is None else lo[1] - nearest[0])
        faces.append(None if nearest is None else nearest[1])
    standing = look_rig.stands_on(gaps, height, lo[1])

    # A terrain is its own ground. Its own top surface is sampled to tell it
    # from a row of houses and from a building; an aircraft overhead and a
    # warehouse on a wider ground are as wide and low, and are not terrain.
    tops = None
    wide, narrow = max(size[0], size[2]), min(size[0], size[2])
    if caster.has_subject() and wide >= 20.0 and narrow >= 0.25 * wide:
        tops = []
        for a in (0.1, 0.3, 0.5, 0.7, 0.9):
            for b in (0.1, 0.3, 0.5, 0.7, 0.9):
                own = caster.below(lo[0] + size[0] * a, lo[2] + size[2] * b, hi[1] + 1e-3, own=True)
                tops.append(max(level for level, _ in own) if own else None)
    terrain = (look_rig.is_terrain(size, tops, lo[1]) and standing != "air"
               and not (standing == "ground" and embedded)
               and (tops is not None or read["flat"]))
    caster.through_subject = not terrain
    if terrain:
        standing = "itself"
    airborne = standing == "air"
    level, facing = lo[1], True             # the level it stands on, and which way that faces
    if standing == "ground":
        held = sorted((gap, up) for gap, up in zip(gaps, faces) if gap is not None and gap <= slack)
        level = max(lo[1], lo[1] - held[len(held) // 2][0])
        facing = sum(1 for _, up in held if up) * 2 >= len(held)
    add_ground = ground == "yes" or (ground == "auto" and standing == "nothing")
    ground_y = None
    if add_ground:
        # A hair under a floor that is already there, so the two do not flicker.
        ground_y = level - (max(1e-3, 1e-3 * height) if standing in ("ground", "itself") else 0.0)

    top = read["scene"][1][1] + 1.0

    def ground_at(x: float, z: float):
        surfaces = caster.below(x, z, top)
        if ground_y is not None:
            surfaces.append((ground_y, facing))
        return _ground(surfaces, level, terrain, facing)

    # What shows: a subject sunk in the ground is framed from the ground up,
    # from the lowest ground under it (on a slope its downhill side shows).
    buried = 0.0
    if standing == "ground":
        buried = max(0.0, -max(gap for gap in gaps if gap is not None))
    shown_lo = (lo[0], min(lo[1] + buried, hi[1] - 0.02 * height), lo[2])
    now_lo, now_hi = read["subject_now"]
    chosen_shot = shot if shot != "auto" else look_rig.pick_shot(
        (now_hi[0] - now_lo[0], max(now_hi[1] - max(now_lo[1], shown_lo[1]), 1e-6),
         now_hi[2] - now_lo[2]))

    def place(side: float, **more):
        return look_rig.place_camera(shown_lo, hi, chosen_shot, side, scene=read["scene"],
                                     ground_at=None if airborne else ground_at,
                                     airborne=airborne, within=terrain, **more)

    # What the camera must see: points inside the framed part of what shows.
    flo, fhi, _ = look_rig.framed_box(shown_lo, hi, chosen_shot)
    seen = look_rig.sight_points(flo, fhi)

    def hidden(camera: dict) -> bool:
        blocked = [caster.blocked(camera["position"], point) for point in seen]
        return blocked[0] or sum(blocked) * 2 >= len(seen)

    camera = place(view_from)
    enclosed = False
    if not terrain:
        # A room has walls round the subject, cover over it and space to
        # stand between them and it; a shell wrapped round the subject, a
        # canopy over it, a crowd or a wood around it is not one. Whether the
        # first camera happens to see the subject does not decide it.
        room = {}
        if _inside(caster, seen[0], max(20.0 * max(size), 50.0)):
            for turn in (0.0,) + SIDES:
                side = math.radians(view_from + turn)
                clear = caster.free(seen[0], (math.sin(side), 0.0, math.cos(side)))
                if clear is not None:
                    room[view_from + turn] = clear
        footprint = math.hypot(fhi[0] - flo[0], fhi[2] - flo[2]) / 2.0
        enclosed = bool(room) and max(room.values()) * 0.85 >= 2.0 * footprint
        if enclosed:
            moved = hidden(camera)
            if moved:
                # The asked side if the subject shows from there, else the roomiest.
                for side in sorted(room, key=lambda side: (side != view_from, -room[side])):
                    camera = place(side, max_distance=room[side] * 0.85)
                    if not hidden(camera):
                        break
                else:
                    best = max(room, key=room.get)
                    camera = place(best, max_distance=room[best] * 0.85)
            notes.append(
                "The subject is enclosed (walls around it and cover overhead)"
                + (f": the camera stands inside, {camera['distance']:.2f} m from it with a "
                   f"{camera['focal']:g} mm lens"
                   + (", and that is too near to hold all of it" if camera["cut"] else "")
                   if moved else "")
                + ". A sun and sky outside reach it only through openings: light an "
                "interior through its windows or with its own lamps.")
        elif hidden(camera):
            for turn in SIDES:
                other = place(view_from + turn)
                if not hidden(other):
                    camera = other
                    notes.append(f"The view from {view_from:g} degrees was blocked by other "
                                 f"geometry: the camera stands at {view_from + turn:g} instead.")
                    break
            else:
                notes.append(
                    "Other geometry hides much of the subject from every side tried, so the "
                    "camera was left where it was first placed. Look at the capture: move or "
                    "hide what is in the way, or name it as part of the subject.")

    chosen_light = look_rig.SHOTS[chosen_shot]["lighting"] if lighting == "auto" else lighting
    if enclosed and lighting == "auto":
        chosen_light = "studio"
    if read["lights"] and lighting == "auto":
        chosen_light = None                 # the scene is lit already: add no second key
    recipe = look_rig.LIGHTING[chosen_light] if chosen_light else None
    side = look_rig.key_side(camera["view_from"]) if sun_side == "auto" else sun_side
    if recipe and recipe["angle"] is not None:
        # sun_azimuth's plain form puts the sun on the camera's right.
        camera["sun_azimuth"] = look_rig.sun_azimuth(
            camera["bearing"], recipe["angle"], mirrored=side == "left")
        shade = None if enclosed or terrain else caster.free(
            seen[0], look_rig.towards_sun(camera["sun_azimuth"], recipe["altitude"]))
        if shade is not None:
            notes.append(
                f"Something stands between the subject and the "
                f"{'moon' if chosen_light == 'night' else 'sun'}, {shade:.4g} m from it, and "
                "shades it unless it casts no shadow (a backdrop, a sky dome): change the "
                "light's side or height, or stop that surface casting shadows.")
    studio = []
    if chosen_light == "studio":
        for lamp in look_rig.studio_lights(camera, side):
            clear = caster.free(camera["target"], lamp["towards"])
            if clear is not None and clear < lamp["distance"] / 0.85:
                lamp = look_rig.move_light(lamp, clear * 0.85)    # inside the walls
            studio.append(lamp)
    return {
        "context": read["context"], "unit": read["unit"], "base": read.get("base"),
        "camera": camera, "shot": chosen_shot, "lighting": chosen_light,
        "ground_y": ground_y, "standing": standing, "enclosed": enclosed, "studio": studio,
        "scene": read["scene"], "settings": read["settings"], "side": side,
        "haze": bool(recipe and recipe["haze"] and read["context"] == "solaris"
                     and not enclosed),
        "haze_density": 0.0, "readers": [],
    }


def _setup_look_rig(
    *,
    subject: str = "",
    shot: str = "auto",
    lighting: str = "auto",
    view_from: float = 25.0,
    sun_side: str = "auto",
    ground: str = "auto",
    context: str = "auto",
    **_: Any,
) -> dict[str, Any]:
    """Build the camera, light and ground a realistic shot starts from.

    Args:
        subject: What the shot is about: object, subnet or SOP paths in /obj,
            or prim paths on the stage. Name it. Empty takes whatever stands
            on the ground, which is a guess.
        shot: "auto" (by the subject's size) or one of look_rig.SHOTS.
        lighting: "auto" (by the shot, or none when the scene has lights) or
            one of look_rig.LIGHTING, which adds lights whatever is there.
        view_from: The side the camera stands on, in degrees around the
            subject from its front (+Z), positive towards +X.
        sun_side: The side of the picture the key light comes from: "left",
            "right", or "auto" for the side that lights the face the camera
            mostly sees.
        ground: "auto" adds a ground only when nothing holds the subject up;
            "yes" and "no" decide it.
        context: "auto", "solaris" or "obj".
    """
    if shot != "auto" and shot not in look_rig.SHOTS:
        raise ValueError(f"Unknown shot '{shot}'. One of: auto, {', '.join(look_rig.SHOTS)}.")
    if lighting != "auto" and lighting not in look_rig.LIGHTING:
        raise ValueError(
            f"Unknown lighting '{lighting}'. One of: auto, {', '.join(look_rig.LIGHTING)}.")
    if ground not in ("auto", "yes", "no") or context not in ("auto", "solaris", "obj"):
        raise ValueError("ground is auto, yes or no; context is auto, solaris or obj.")
    if sun_side not in ("auto", "left", "right"):
        raise ValueError("sun_side is auto, left or right.")
    try:
        view_from = float(view_from)
    except (TypeError, ValueError):
        raise ValueError("view_from is a number of degrees around the subject from its "
                         "front (+Z), positive towards +X.") from None

    subject = " ".join(str(subject or "").replace(",", " ").split())
    # Read and work everything out first: a call that cannot work changes nothing.
    stage_net = hou.node("/stage")
    base = _stage_base(stage_net) if stage_net is not None else None
    named = subject.replace(",", " ").split()
    if context == "auto" and named and all(
            path.startswith("/obj/") or isinstance(hou.node(path), (hou.ObjNode, hou.SopNode))
            for path in named):
        context = "obj"                     # the subject says which scene is meant
    read = _read_stage(base, subject) if base is not None and context != "obj" else None
    if read is None:
        broken = (f" Its display node {base.path()} has errors and gives no stage: "
                  + "; ".join(base.errors())[:300] if base is not None and base.errors() else "")
        if context == "solaris":
            raise ValueError("The stage at /stage's display node holds no geometry to light."
                             + broken)
        read = _read_obj(subject)
        if read is None:
            raise ValueError("Nothing is displayed in /stage or /obj to build a look rig for."
                             + broken)
    plan = _plan(read, shot, lighting, view_from, sun_side, ground)
    solaris = plan["context"] == "solaris"
    camera = plan["camera"]
    if plan["standing"] == "air":
        camera["height_above_ground"] = None

    made: list = []
    lights: list = []
    kept = _keep()
    try:
        with hou.undos.group("Copilot: look rig"):
            try:
                _clear_rigs()
                (_stage_rig if solaris else _obj_rig)(plan, made, lights)
            except Exception:
                _put_back(kept)             # the earlier rig included
                raise
    finally:
        for _, path in kept["rigs"]:
            try:
                os.remove(path)
            except OSError:
                pass
    camera_path = "/cameras/look_cam" if solaris else next(
        node.path() for node in made if node.type().name().split("::")[0] == "cam")
    # Captures look through the new camera from here on.
    if hou.isUIAvailable():
        try:
            if solaris:
                viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
                viewer.curViewport().setCamera(camera_path)
            else:
                from houdini_copilot_bridge.handlers import viewport_handlers
                viewport_handlers.set_viewport_camera(camera_path)
        except Exception:
            pass                            # no scene viewer open
    else:
        headless_capture.chosen_camera = camera_path

    def rounded(values, digits=3):
        return [round(float(v), digits) for v in values]

    per_metre = 1.0 / plan["unit"]
    height = camera["height_above_ground"]
    result: dict[str, Any] = {
        "context": plan["context"],
        "shot": plan["shot"],
        "lighting": plan["lighting"] or "none added: the scene's own lights are kept",
        "subject": read["subject_names"][:8],
        "subject_size_m": rounded(_size(read["subject_now"])),
        "subject_stands_on": {"ground": "a surface in the scene",
                              "itself": "itself: it is the ground",
                              "air": "nothing: it is in the air",
                              "nothing": "nothing: it is at the world's floor"}[plan["standing"]],
        "camera": {
            "path": camera_path,
            "position": rounded(_times(camera["position"], per_metre)),
            "looks_at": rounded(_times(camera["target"], per_metre)),
            "frames": camera["framing"],
            "focal_mm": camera["focal"], "sensor_mm": camera["sensor"],
            "fstop": camera["fstop"],
            "focus_distance_m": round(camera["focus"], 3),
            "distance_to_subject_m": round(camera["distance"], 3),
            # Measured down to the surface under the camera; null when there is none.
            "height_above_ground_m": None if height is None else round(height, 3),
            # Of the framed part; null when the camera is too near to hold it.
            "subject_fills_frame": None if math.isinf(camera["fills"])
            else round(camera["fills"], 2),
            "sharp_from_to_m": [round(camera["sharp_from"], 3),
                                "infinity" if math.isinf(camera["sharp_to"])
                                else round(camera["sharp_to"], 3)],
            "clip_near_far_m": [round(camera["near"], 4), round(camera["far"], 1)],
            "shutter": "180 degrees (half a frame)",
        },
        "ground_added": plan["ground_y"] is not None,
        "lights": lights,
        "nodes": [node.path() for node in made],
    }
    if len(read["subject_names"]) > 8:
        result["subject_count"] = len(read["subject_names"])
    if read["moving"]:
        result["subject_path_size_m"] = rounded(_size(read["subject"]))
    if plan["unit"] != 1.0:
        result["scene_units"] = (f"1 unit is {plan['unit']:g} m: positions are in scene units, "
                                 "every _m field in metres")
    if plan["ground_y"] is not None:
        result["ground_size_m"] = round(_ground_size(camera), 2)
    recipe = look_rig.LIGHTING[plan["lighting"]] if plan["lighting"] else None
    if recipe and recipe["angle"] is not None:
        result["key_light"] = {
            "kind": "moon" if plan["lighting"] == "night" else "sun",
            "side_of_picture": plan["side"],
            "altitude_deg": recipe["altitude"],
            "angle_from_camera_deg": recipe["angle"],
            "solar_azimuth": round(camera["sun_azimuth"], 1),
        }
        if not solaris or plan["lighting"] == "night":
            result["key_light"]["sky_fill_stops_under"] = recipe["fill_stops"]
    elif plan["lighting"] == "studio":
        result["key_light"] = {"kind": "soft rectangle", "side_of_picture": plan["side"],
                               "angle_from_camera_deg": 45, "fill_stops_under": 1.5,
                               "rim": "behind the subject, on the fill's side"}
    elif plan["lighting"] == "overcast":
        result["key_light"] = {"kind": "overcast sky, no sun"}
    if solaris:
        result["display_node"] = made[-1].path()
        result["haze_density_per_m"] = round(plan["haze_density"], 6)
        result["depth_of_field_and_motion_blur"] = (
            "left to the scene's own render settings" if read["settings"]
            else "on, in look_render")
    else:
        result["depth_of_field_and_motion_blur"] = (
            "f-stop, focus and shutter are set on the camera; turn both on in the render node")

    notes = list(read["notes"])
    if read["guessed"]:
        notes.append("No subject was named, so it was guessed as: "
                     + ", ".join(read["subject_names"][:8])
                     + (" and more" if len(read["subject_names"]) > 8 else "")
                     + ". Name the subject to be sure the shot is about the right thing.")
    if read["moving"]:
        notes.append(f"The subject moves over frames {read['moving'][0]:g} to "
                     f"{read['moving'][1]:g}: the camera is still and holds the path measured "
                     f"at {FRAMES} frames of it, so the subject is small in frame. To follow "
                     "it instead, give the camera a look-at and animate the focus.")
    if read["lights"]:
        notes.append(
            ("The scene already has lights, so none were added: " if plan["lighting"] is None
             else "The scene already had lights and the rig's were ADDED to them, which lights "
                  "it twice; turn off the ones that are not wanted: ")
            + ", ".join(read["lights"][:8]) + ".")
    if read["cameras"]:
        notes.append("The scene's own cameras are untouched: " + ", ".join(read["cameras"][:8])
                     + ".")
    if read["settings"]:
        notes.append("The stage has render settings (" + ", ".join(read["settings"][:4])
                     + "), left as they are: set their camera to /cameras/look_cam to render "
                     "through the rig's camera.")
    if plan["readers"]:
        notes.append("Nodes that read from " + plan["base"].path() + " now read from the rig's "
                     "last node, so they get its camera and lights (check them for lights "
                     "of their own, which add to the rig's): "
                     + ", ".join(plan["readers"][:6]) + ".")
    if plan["standing"] == "air" and plan["ground_y"] is None:
        notes.append("The subject hangs in the air: no ground was added, and the camera is "
                     "level with it rather than at eye height.")
    if recipe and recipe["haze"] and not solaris:
        notes.append("No haze in /obj: add a uniform volume, or build on a stage.")
    if height is None and plan["standing"] != "air":
        notes.append("There is no ground under the camera.")
    notes.append(
        "A starting point measured from the subject, not a finished look: the subject is "
        "centred, so reframe for composition. Capture with look on, then change what the shot "
        "needs on these nodes (sun height and side, exposure in stops, lens, camera side); "
        "calling this again replaces the rig.")
    result["note"] = " ".join(notes)
    return result


register_handler("workflow.setup_look_rig", _setup_look_rig)
