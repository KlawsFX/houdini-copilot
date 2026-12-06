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
POLYGONS = 4_000_000            # most polygons of instanced things that rays are cast against
PRIMS = 20_000                  # most prims of a stage opened one by one for rays
BOXES = 200_000                 # most things met as their boxes instead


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


def _world_points(geo, matrix):
    """The geometry's points in the world, n-by-3."""
    import numpy
    points = numpy.frombuffer(geo.pointFloatAttribValuesAsString("P"),
                              dtype=numpy.float32).reshape(-1, 3).astype(numpy.float64)
    m = numpy.array(matrix.asTuple(), dtype=numpy.float64).reshape(4, 4)
    return points @ m[:3, :3] + m[3, :3]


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


def _simulated(sop) -> bool:
    """Something this SOP's geometry comes from is a simulation: its frames
    are cooked in order, each from the one before, and going back means
    cooking them all again."""
    nodes, queue = {}, [sop]
    while queue and len(nodes) < 2000:
        node = queue.pop()
        if node is None or node.path() in nodes:
            continue
        nodes[node.path()] = node
        queue.extend(node.inputs())
        try:
            queue.extend(other for other in node.references() if isinstance(other, hou.SopNode))
        except hou.Error:
            pass
    for node in nodes.values():
        kind = node.type().name().split("::")[0].lower()
        if any(word in kind for word in ("solver", "dopnet", "dopimport", "dopio", "vellum")):
            return True
        if node.isSubNetwork():
            try:
                inside = node.allSubChildren(recurse_in_locked_nodes=True)
            except hou.Error:
                continue
            if any(isinstance(child, hou.DopNode) or child.type().name().split("::")[0]
                   in ("dopnet", "dopimport") for child in inside):
                return True
    return False


def _stage_simulated(base) -> bool:
    """A simulation feeds the stage this LOP gives: a SOP it brings in comes
    from one, or one is built inside it. Keyframes on a LOP are no
    simulation: any frame of those costs the same."""
    nodes, queue = {}, [base]
    while queue and len(nodes) < 2000:
        node = queue.pop()
        if node is None or node.path() in nodes:
            continue
        nodes[node.path()] = node
        try:
            queue.extend(node.inputs())
            linked = node.references()
            inside = node.allSubChildren(recurse_in_locked_nodes=False)
        except hou.Error:
            continue
        for other in tuple(linked) + tuple(inside):
            if isinstance(other, hou.DopNode):
                return True
            if isinstance(other, hou.SopNode):
                if (other in linked or other.isDisplayFlagSet()) and _simulated(other):
                    return True
            elif isinstance(other, hou.ObjNode) and other in linked:
                shown = other.displayNode() if hasattr(other, "displayNode") else None
                if shown is not None and _simulated(shown):
                    return True
            elif isinstance(other, hou.LopNode) and other in linked:
                queue.append(other)
    return False


def _over_time(now, box_at, simulated: bool = False) -> tuple[Any, list | None, str]:
    """The subject's box over the frame range; the first and last frame it
    was measured at and how many, when it leaves the box it has now; and
    what to say when there was no time to measure it all. box_at(frame) ->
    box. simulated: each frame is cooked from the one before, so it is only
    followed forwards from the frame the scene is at."""
    frames = _frames()
    if len(frames) < 2:
        return now, None, ""
    started, seen, looked = time.monotonic(), [now], []
    current = hou.frame()
    each = per_step = 0.0

    def left() -> float:
        return BUDGET - (time.monotonic() - started)

    def look(frame) -> float | None:
        before = time.monotonic()
        try:
            seen.append(box_at(frame))
        except Exception:
            return None
        looked.append(frame)
        return time.monotonic() - before

    def rest(ahead: float) -> None:
        for frame in look_rig.frames_to_measure(
                [frame for frame in frames if frame not in looked], ahead, each, per_step, left()):
            if left() <= 0.0 or look(frame) is None:
                break

    said = ""
    if not simulated:
        # Any frame costs the same: the one farthest off first, which tells
        # the most, then as many more as the time pays for.
        if left() > 0.0:
            each = look(max(frames, key=lambda frame: abs(frame - current))) or 0.0
            if looked:
                rest(current)
        short = len(looked) < min(len(frames), 6)
    else:
        # A simulation cooks every frame on the way to the one asked for, so
        # a jump ahead can take minutes. The first step also pays for starting
        # the simulation, so it tells nothing about the rest: the two looks
        # after it, one frame on and three frames on, tell what a look costs
        # and what each frame of the way costs.
        took = []
        for frame in (current + 1.0, current + 2.0, current + 5.0):
            if frame > frames[-1] or left() <= 0.0:
                break
            spent = look(frame)
            if spent is None:
                break
            took.append(spent)
        if took:
            if len(took) == 3:
                per_step = max(took[2] - took[1], 0.0) / 2.0
                each = max(took[1] - per_step, 0.0)
            else:
                per_step = took[-1]         # too few looks to tell: all of it is the way
            rest(looked[-1])
        elif current >= frames[-1] and left() > 0.0:
            said = ("The scene is at the last frame of its range, and the subject comes from a "
                    "simulation, which is not cooked backwards: it was measured at this frame "
                    "only. Go to the first frame and call again to hold its whole path.")
        short = not looked or max(looked) < frames[-1]
    if short and not said:
        said = ("Measuring the subject over time was slow"
                + (" (a simulation cooks every frame on the way)" if simulated
                   else f" (about {each:.1f} s a frame)" if each else "")
                + (f": besides the current frame it was looked at on frame {looked[0]:g} of "
                   f"{frames[0]:g} to {frames[-1]:g}." if len(looked) == 1
                   else f": it was looked at on {len(looked)} frames between {min(looked):g} "
                        f"and {max(looked):g} of {frames[0]:g} to {frames[-1]:g}." if looked
                   else ": only the current frame was looked at."))
    whole = _union(seen)
    grown = max(a - b for a, b in zip(_size(whole), _size(now)))
    if grown <= 0.1 * max(max(_size(now)), 1e-6) or not looked:
        return now, None, said
    return whole, [min(min(looked), current), max(max(looked), current), len(looked) + 1], said


###### Rays

class _Caster:
    """Rays against what the scene shows. Positions and distances are in
    metres. The subject's own surfaces are passed through, unless it is its
    own ground (a terrain)."""

    def __init__(self, unit: float):
        self.unit = unit
        self.parts = []
        self.through_subject = True

    def add(self, geo, matrix, mine: bool, worn: bool = False) -> None:
        """mine: the geometry is the subject's. worn: it is on the subject
        (a jacket), so it is looked and lit through where the subject is."""
        self.parts.append((geo, matrix, matrix.inverted(), mine, worn))

    def hits(self, origin, direction, first: bool = True, own: bool = False,
             rest: bool = False) -> list[tuple[float, bool]]:
        """Where the ray meets the scene, nearest first: how far along the
        direction, and whether the surface there faces up. own: meet the
        subject's surfaces and nothing else. rest: meet everything but the
        subject's."""
        start = hou.Vector3(origin) * (1.0 / self.unit)
        step = hou.Vector3(direction).normalized()
        found = []
        for geo, matrix, inverse, mine, worn in self.parts:
            if (not mine) if own else mine if rest else (
                    (mine or worn) and self.through_subject):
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

    def below(self, x: float, z: float, top: float, own: bool = False,
              rest: bool = False) -> list[tuple[float, bool]]:
        """The surfaces under (x, z) from `top` down: height, and facing up."""
        return [(top - distance, up)
                for distance, up in self.hits((x, top, z), (0.0, -1.0, 0.0), False, own, rest)]

    def has_subject(self) -> bool:
        return any(part[3] for part in self.parts)

    def free(self, origin, direction) -> float | None:
        """How far the way is clear from origin along direction."""
        found = self.hits(origin, direction)
        return found[0][0] if found else None

    def blocked(self, origin, target) -> bool:
        offset = hou.Vector3(target) - hou.Vector3(origin)
        clear = self.free(origin, offset)
        return clear is not None and clear < offset.length() * 0.98


def _sky_dome(points, lo, hi) -> bool:
    """A sphere, or part of one, with the subject well inside it: a sky dome
    or a backdrop, not a wall or a roof. points: n-by-3, in the world."""
    import numpy
    points = numpy.asarray(points, dtype=numpy.float64).reshape(-1, 3)
    if len(points) < 24:
        return False
    sample = points[::max(1, len(points) // 2000)]
    # |p|^2 = 2 p.c + (r^2 - |c|^2), solved for the centre c and the radius r.
    try:
        solved = numpy.linalg.lstsq(numpy.hstack([2.0 * sample, numpy.ones((len(sample), 1))]),
                                    (sample * sample).sum(axis=1), rcond=None)[0]
    except numpy.linalg.LinAlgError:
        return False
    centre = solved[:3]
    squared = solved[3] + centre @ centre
    if not squared > 0.0:
        return False
    radius = math.sqrt(squared)
    if numpy.abs(numpy.linalg.norm(sample - centre, axis=1) - radius).max() > 0.02 * radius:
        return False
    if (sample.max(axis=0) - sample.min(axis=0)).min() < 0.2 * radius:
        return False                        # a disc lies on many spheres
    reach = max(math.dist(centre, corner) for corner in look_rig._corners(lo, hi))
    return radius - reach >= 2.0 * max(hi[i] - lo[i] for i in range(3))


def _worn(box, now) -> bool:
    """The thing is on the subject or held against it (a jacket, a strap):
    its middle is inside the subject's box and no part of it reaches far out
    of that. It does not hide the subject or shade it. What lies under the
    subject is what it stands on (a lot, a plinth, a rug), and what holds
    all of it is what it is in (a case, a tent, a crate): neither is worn."""
    if box[1][1] <= now[0][1] + 0.05 * (now[1][1] - now[0][1]):
        return False
    if all(box[0][i] <= now[0][i] and box[1][i] >= now[1][i] for i in range(3)):
        return False
    margin = 0.15 * max(now[1][i] - now[0][i] for i in range(3))
    return all(now[0][i] <= (box[0][i] + box[1][i]) / 2.0 <= now[1][i]
               and box[0][i] >= now[0][i] - margin and box[1][i] <= now[1][i] + margin
               for i in range(3))


def _around(box, inner) -> bool:
    """The box goes round the inner one on every side and over it. Not under
    it: half a sphere stands with its rim on the ground, and feet, a kerb or
    a ditch reach below that."""
    return box[1][1] >= inner[1][1] and all(
        box[0][i] <= inner[0][i] and box[1][i] >= inner[1][i] for i in (0, 2))


DOME = ("{names} looks like a sky dome or backdrop (a sphere around the scene), so it was left "
        "out when looking for the ground, for what hides the subject and for what shades it. "
        "If it casts shadows no sun reaches the scene: turn that off on it.")


def _verb(name: str, parms: dict, *inputs):
    """A SOP's work on geometries, without a node."""
    verb = hou.sopNodeTypeCategory().nodeVerb(name)
    verb.setParms(parms)
    made = hou.Geometry()
    verb.execute(made, list(inputs))
    return made


def _bare(geo):
    """The geometry with nothing on it but its shape: what is copied a
    million times should carry no names and matrices along."""
    for attrib in (geo.pointAttribs() + geo.primAttribs() + geo.vertexAttribs()
                   + geo.globalAttribs()):
        if attrib.name() != "P":
            try:
                attrib.destroy()
            except hou.Error:
                pass
    return geo


def _copies(geo, matrices):
    """The geometry once per matrix (n-by-4-by-4, row vectors), as polygons.
    Copied by Houdini itself: a million copies cost what their polygons do."""
    import numpy
    matrices = numpy.asarray(matrices, dtype=numpy.float32).reshape(-1, 4, 4)
    points = hou.Geometry()
    points.createPoints(((0.0, 0.0, 0.0),) * len(matrices))
    points.setPointFloatAttribValuesFromString(
        "P", numpy.ascontiguousarray(matrices[:, 3, :3]).tobytes())
    points.addAttrib(hou.attribType.Point, "transform", (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0))
    points.setPointFloatAttribValuesFromString(
        "transform", numpy.ascontiguousarray(matrices[:, :3, :3]).tobytes())
    return _verb("copytopoints::2.0", {}, geo, points)


def _box_copies(lo, hi):
    """Boxes as polygons. lo, hi: n-by-3."""
    import numpy
    lo = numpy.asarray(lo, dtype=numpy.float64).reshape(-1, 3)
    hi = numpy.asarray(hi, dtype=numpy.float64).reshape(-1, 3)
    matrices = numpy.zeros((len(lo), 4, 4))
    for axis in range(3):
        matrices[:, axis, axis] = numpy.maximum(hi[:, axis] - lo[:, axis], 1e-6)
    matrices[:, 3, :3] = (lo + hi) / 2.0
    matrices[:, 3, 3] = 1.0
    return _copies(_verb("box", {"size": (1.0, 1.0, 1.0)}), matrices)


###### Point instancers

def _placed(instancer, at):
    """The instances a point instancer shows: the prototype each one is of,
    its matrix (from the prototype's own space to the instancer's), and the
    prototypes' paths. None when it shows nothing."""
    import numpy
    indices = numpy.array(instancer.GetProtoIndicesAttr().Get(at) or (), dtype=numpy.int64)
    mask = instancer.ComputeMaskAtTime(at)
    if len(mask) == len(indices) and len(mask):
        indices = indices[numpy.array(mask, dtype=bool)]
    xforms = numpy.array(instancer.ComputeInstanceTransformsAtTime(at, at) or (),
                         dtype=numpy.float64).reshape(-1, 4, 4)
    if not len(indices) or len(xforms) != len(indices):
        return None
    return indices, xforms, [str(path) for path in instancer.GetPrototypesRel().GetTargets()]


def _instance_boxes(prim, placed, bounds, transforms, weigh):
    """For every instance in placed: its world box (lo and hi, n-by-3), about
    how many polygons it is, and whether there is anything to it."""
    import numpy
    indices, xforms, targets = placed
    stage = prim.GetStage()
    outer = numpy.array(transforms.GetLocalToWorldTransform(prim), dtype=numpy.float64)
    lo, hi = numpy.zeros((len(indices), 3)), numpy.zeros((len(indices), 3))
    weight, real = numpy.zeros(len(indices)), numpy.zeros(len(indices), dtype=bool)
    for number, target in enumerate(targets):
        root = stage.GetPrimAtPath(target)
        which = numpy.nonzero(indices == number)[0]
        if not root or not len(which):
            continue
        # The prototype's box comes with a matrix of its own: its corners
        # are taken through it, not the looser box around them.
        local = bounds.ComputeUntransformedBound(root)
        if local.GetRange().IsEmpty():
            continue
        low, high = local.GetRange().GetMin(), local.GetRange().GetMax()
        corners = numpy.array([(x, y, z, 1.0) for x in (low[0], high[0])
                               for y in (low[1], high[1]) for z in (low[2], high[2])]
                              ) @ numpy.array(local.GetMatrix(), dtype=numpy.float64)
        for start in range(0, len(which), 200_000):
            part = which[start:start + 200_000]
            world = numpy.einsum("kj,njl->nkl", corners, xforms[part] @ outer)[:, :, :3]
            lo[part], hi[part] = world.min(axis=1), world.max(axis=1)
        weight[which], real[which] = max(weigh(root), 1.0), True
    return lo, hi, weight, real


def _expand(stage, placed, outer, at, transforms, pieces: dict, depth: int = 0) -> None:
    """Where every prototype's geometry goes, instancers inside prototypes
    opened too. outer: matrices (k-by-4-by-4) from the instancer's space to
    the world, one per place the instancer itself stands. pieces[path] gets
    matrices that take the prototype at that path, as the stage holds it in
    world space, to each of its instances."""
    import numpy
    from pxr import Usd, UsdGeom
    indices, xforms, targets = placed
    for number, target in enumerate(targets):
        chosen = xforms[indices == number]
        root = stage.GetPrimAtPath(target)
        if not len(chosen) or not root:
            continue
        try:
            back = numpy.linalg.inv(
                numpy.array(transforms.GetLocalToWorldTransform(root), dtype=numpy.float64))
        except numpy.linalg.LinAlgError:
            continue                        # scaled to nothing
        combined = (chosen[:, None] @ outer[None]).reshape(-1, 4, 4)
        pieces.setdefault(target, []).append(back @ combined)
        walk = iter(Usd.PrimRange(root, Usd.TraverseInstanceProxies()))
        for part in walk:
            if part.IsA(UsdGeom.PointInstancer):
                walk.PruneChildren()
                inner = _placed(UsdGeom.PointInstancer(part), at) if depth < 8 else None
                if inner is not None:
                    here = numpy.array(transforms.GetLocalToWorldTransform(part),
                                       dtype=numpy.float64) @ back
                    _expand(stage, inner, here @ combined, at, transforms, pieces, depth + 1)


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
        whole, moving, said = _over_time(now, box_at, any(
            sop.isTimeDependent() and _simulated(sop) for _, sop in pairs))
        if said:
            notes.append(said)
    mine = {node.path() for node, _ in pairs}
    caster = _Caster(unit)
    everything, domes = [whole], []
    for path, (node, geo) in shown.items():
        matrix = node.worldTransform()
        box = _geo_box(geo, matrix)
        everything.append(box)
        if path not in mine and _around(box, whole) and _sky_dome(
                _world_points(geo, matrix), *whole):
            domes.append(path)
            continue
        caster.add(_polygons(geo), matrix, path in mine,
                   path not in mine and _worn(box, now))
    if domes:
        notes.append(DOME.format(names=", ".join(sorted(domes))))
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


def _stage_polygons(caster, base, stage, at, boxes, weights, instanced, instancers, mine,
                    whole, bounds, transforms, faces, now=None) -> str:
    """Give the caster the stage as polygons; returns what to say when not
    all of it could be.

    Rays need polygons, and a stage can hold more of them than fit in
    memory. So everything is taken nearest the subject first. A plain mesh
    is opened whatever its size (the scene holds it already), up to PRIMS of
    them, since opening a prim costs time and memory of its own. Instanced
    things, each instance of a point instancer on its own, are opened while
    POLYGONS lasts. What is not opened is met as its box, up to BOXES of
    them, and what is left beyond that is far off and left out."""
    import numpy
    from pxr import UsdGeom

    low, high = numpy.array(whole[0]), numpy.array(whole[1])

    def away(lo, hi):
        gap = numpy.maximum(numpy.maximum(lo - high, low - hi), 0.0)
        return numpy.sqrt((gap * gap).sum(axis=1))

    # One row per prim, then one per instance of every point instancer.
    instancers = [path for path in instancers if path in boxes]
    single = [path for path in boxes if path not in set(instancers)]
    lo = [numpy.array([boxes[path][0] for path in single], dtype=float).reshape(-1, 3)]
    hi = [numpy.array([boxes[path][1] for path in single], dtype=float).reshape(-1, 3)]
    weight = [numpy.array([weights[path] for path in single], dtype=float)]
    plain = [numpy.array([path not in instanced for path in single], dtype=bool)]
    owned = [numpy.array([path in mine for path in single], dtype=bool)]
    worn = [numpy.array([path not in mine and _worn(boxes[path], now or whole)
                         for path in single], dtype=bool)]
    group = [numpy.zeros(len(single), dtype=numpy.int64)]
    index = [numpy.arange(len(single))]
    read = []
    for path in instancers:
        prim = stage.GetPrimAtPath(path)
        placed = _placed(UsdGeom.PointInstancer(prim), at)
        if placed is None:
            continue
        box_lo, box_hi, heavy, real = _instance_boxes(prim, placed, bounds, transforms, faces)
        which = numpy.nonzero(real)[0]
        read.append((prim, placed))
        lo.append(box_lo[which])
        hi.append(box_hi[which])
        weight.append(heavy[which])
        plain.append(numpy.zeros(len(which), dtype=bool))
        owned.append(numpy.full(len(which), path in mine, dtype=bool))
        worn.append(numpy.zeros(len(which), dtype=bool))
        group.append(numpy.full(len(which), len(read), dtype=numpy.int64))
        index.append(which)
    lo, hi, weight, plain, owned, worn, group, index = (
        numpy.concatenate(column)
        for column in (lo, hi, weight, plain, owned, worn, group, index))

    order = numpy.argsort(away(lo, hi), kind="stable")
    plain_, prim_, weight_ = plain[order], (group == 0)[order], weight[order]
    turn = numpy.cumsum(prim_)              # prims are opened one by one
    # Plain meshes are opened whatever they weigh, so half the budget stays
    # for the instances nearest the subject however heavy the plain ones are.
    left = max(POLYGONS - weight_[plain_ & (turn <= PRIMS)].sum(), POLYGONS / 2.0)
    fits = plain_ | (weight_ <= left)
    spent = numpy.cumsum(numpy.where(fits & ~plain_, weight_, 0.0))
    turn = numpy.cumsum(fits & prim_)
    opened_ = fits & (plain_ | (spent <= left)) & (~prim_ | (turn <= PRIMS))
    rank = numpy.cumsum(~opened_)
    opened = numpy.zeros(len(order), dtype=bool)
    boxed = numpy.zeros(len(order), dtype=bool)
    opened[order] = opened_
    boxed[order] = ~opened_ & (rank <= BOXES)
    dropped = int((~opened_ & (rank > BOXES)).sum())

    pieces: dict = {False: {}, True: {}}
    for number, (prim, placed) in enumerate(read, 1):
        chosen = index[(group == number) & opened]
        if len(chosen):
            outer = numpy.array(transforms.GetLocalToWorldTransform(prim), dtype=numpy.float64)
            _expand(stage, (placed[0][chosen], placed[1][chosen], placed[2]), outer[None], at,
                    transforms, pieces[str(prim.GetPath()) in mine])
    roots = {root: number for number, root in
             enumerate(sorted(set(pieces[False]) | set(pieces[True])), 1)}
    part_of = {single[row]: 2 if owned[row] else 3 if worn[row] else 1
               for row in numpy.nonzero(opened & (group == 0))[0]}
    held: dict = {}

    def holder(path: str) -> int:
        """The prototype the prim at this path is part of: the nearest one
        above it with no instancer between (that one's own are its own)."""
        if path not in held:
            prim = stage.GetPrimAtPath(path) if path else None
            if not prim or prim.IsA(UsdGeom.PointInstancer):
                held[path] = 0
            elif path in roots:
                held[path] = roots[path]
            else:
                held[path] = holder(path.rsplit("/", 1)[0])
        return held[path]

    def shown(path: str) -> bool:
        seen = UsdGeom.Imageable(stage.GetPrimAtPath(path))
        return (seen.ComputePurpose() not in (UsdGeom.Tokens.proxy, UsdGeom.Tokens.guide)
                and seen.GetVisibilityAttr().Get(at) != UsdGeom.Tokens.invisible)

    made: dict = {False: [], True: [], "worn": []}
    with hou.undos.disabler():
        loader = hou.node("/obj").createNode("geo", PREFIX + "probe")
        try:
            source = loader.createNode("lopimport")
            _set(source, {"loppath": base.path(), "primpattern": "%type:Boundable"})
            packed = hou.Geometry(source.geometry())
            # One packed piece per prim. part: 1 scenery, 2 the subject's, 3
            # worn by it, 0 not opened (hidden, a guide, a class, an earlier
            # rig's, boxed).
            # piece: the prototype it is geometry of, when that is wanted.
            paths = packed.primStringAttribValues("path")
            packed.addAttrib(hou.attribType.Prim, "part", 0)
            packed.addAttrib(hou.attribType.Prim, "piece", 0)
            packed.setPrimIntAttribValues("part", [part_of.get(path, 0) for path in paths])
            packed.setPrimIntAttribValues("piece", [
                number if number and shown(path) else 0
                for path, number in ((path, holder(path) if roots else 0) for path in paths)])

            def only(source, test: str):
                return _verb("blast", {"group": test, "grouptype": 4, "negate": 1}, source)

            def polygons(pieces_):
                return _verb("unpackusd::2.0", {"output": 1, "limititerations": 0}, pieces_)

            # Two geometries, the subject's and the rest, so no ray has to
            # be walked through the subject surface by surface.
            for part, own in ((1, False), (2, True), (3, "worn")):
                piece = only(packed, f"@part=={part}")
                if piece.intrinsicValue("primitivecount"):
                    made[own].append(polygons(piece))
            prototypes = only(packed, "@piece>0") if roots else None
            for root, number in roots.items():
                piece = only(prototypes, f"@piece=={number}")
                if not piece.intrinsicValue("primitivecount"):
                    continue
                geo = _bare(polygons(piece))
                for own in (False, True):
                    if root in pieces[own]:
                        made[own].append(_copies(geo, numpy.concatenate(pieces[own][root])))
        finally:
            loader.destroy()
    for own in (False, True, "worn"):
        rows = boxed & (worn if own == "worn" else (owned == own) & ~worn)
        if rows.any():
            made[own].append(_box_copies(lo[rows], hi[rows]))
        if made[own]:
            whole_geo = made[own][0]
            for more in made[own][1:]:
                whole_geo.merge(more)
            if whole_geo.intrinsicValue("primitivecount"):
                caster.add(whole_geo, hou.hmath.identityTransform(), own is True,
                           own == "worn")

    count = int(boxed.sum())
    if not count and not dropped:
        return ""
    return (f"The stage is heavy (about {int(float(f'{sum(weights.values()):.2g}')):,} polygons in "
            f"{len(order):,} prims and instances): the ground and what blocks the view were "
            f"looked for against the nearest of it, with {count:,} thing{'s' * (count != 1)} "
            "farther off met as " + ("their boxes" if count != 1 else "its box")
            + (f" and {dropped:,} beyond those left out" if dropped else "") + ".")


def _read_stage(base, subject: str) -> dict | None:
    import numpy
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

    weighed: dict = {}

    def own(prim) -> float:
        """About how many polygons the prim itself is when opened for rays."""
        if prim.IsA(UsdGeom.Mesh):
            counts = UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get(time_now)
            return float(len(counts)) if counts is not None else 0.0
        return 100.0 if prim.IsA(UsdGeom.Gprim) else 0.0

    def faces(prim) -> float:
        """The same for the prim and all under it. An instancer inside a
        prototype counts once for every instance of that prototype, however
        deep, and every instance counts for at least one polygon."""
        path = str(prim.GetPath())
        if path in weighed:
            return weighed[path]
        weighed[path] = 0.0                 # a prototype that holds itself
        if prim.IsA(UsdGeom.PointInstancer):
            instancer = UsdGeom.PointInstancer(prim)
            each = [max(faces(root), 1.0) if root else 0.0
                    for root in (stage.GetPrimAtPath(target)
                                 for target in instancer.GetPrototypesRel().GetTargets())]
            indices = numpy.array(instancer.GetProtoIndicesAttr().Get(time_now) or (),
                                  dtype=numpy.int64)
            indices = indices[(indices >= 0) & (indices < len(each))]
            total = float(numpy.bincount(indices, minlength=len(each)) @ numpy.array(each)
                          ) if len(each) else 0.0
        else:
            total = own(prim) + sum(
                faces(child) for child in prim.GetFilteredChildren(Usd.TraverseInstanceProxies()))
        weighed[path] = total
        return total

    bounds, transforms = caches(time_now)
    boxes, lights, cameras, settings = {}, [], [], []
    weights, instanced, instancers = {}, set(), []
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
            if prim.IsA(UsdGeom.PointInstancer):
                weights[path] = faces(prim)
                instancers.append(path)
            else:
                weights[path] = own(prim)
                if prim.IsInstanceProxy():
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
        # What the nodes cook may be a simulation brought in: forwards only.
        whole, moving, said = _over_time(now, box_at, cooks and _stage_simulated(base))
        if said:
            notes.append(said)

    # A sky dome is no wall and no roof: it is kept out of the rays.
    domes = []
    for path, box in boxes.items():
        if not _around(box, whole) or path in names or path in instancers:
            continue
        prim = stage.GetPrimAtPath(path)
        matrix = numpy.array(transforms.GetLocalToWorldTransform(prim), dtype=numpy.float64)
        points = None
        if prim.IsA(UsdGeom.Sphere):
            radius = UsdGeom.Sphere(prim).GetRadiusAttr().Get(time_now) or 1.0
            points = radius * numpy.array([
                (math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e))
                for a in (math.radians(turn) for turn in range(0, 360, 45))
                for e in (math.radians(lift) for lift in (-60, -20, 20, 60))])
        elif prim.IsA(UsdGeom.PointBased):
            points = UsdGeom.PointBased(prim).GetPointsAttr().Get(time_now)
        if points is not None and len(points) and _sky_dome(
                numpy.asarray(points, dtype=numpy.float64) @ matrix[:3, :3] + matrix[3, :3],
                *whole):
            domes.append(path)
    if domes:
        notes.append(DOME.format(names=", ".join(sorted(domes))))
    solid = {path: box for path, box in boxes.items() if path not in domes}

    caster = _Caster(unit)
    try:
        said = _stage_polygons(caster, base, stage, time_now, solid, weights, instanced,
                               instancers, set(names), whole, bounds, transforms, faces, now)
        if said:
            notes.append(said)
    except Exception:
        caster.parts = []
        notes.append("The stage could not be turned into polygons to look for the ground "
                     "and for what blocks the view: both went unchecked.")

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
            handle, path = tempfile.mkstemp(prefix=f"look_rig_{os.getpid()}_", suffix=".cpio")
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
        towards = look_rig.towards_sun(camera["sun_azimuth"], plan["sun_altitude"])
        power = MOON if night else SUN
        light("hlight", "moon" if night else "sun", {
            "light_type": "distant", "r": look_rig.aim(tuple(-v for v in towards)),
            "light_intensity": power,
            "light_color": (0.6, 0.7, 1.0) if night else look_rig.sun_colour(plan["sun_altitude"])},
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
        towards = look_rig.towards_sun(camera["sun_azimuth"], plan["sun_altitude"])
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
            sky.update(solar_altitude=plan["sun_altitude"],
                       solar_azimuth=camera["sun_azimuth"])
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

EYE = 1.5                       # metres above the ground a view is checked from
OTHER_SUNS = (50.0, 70.0, 12.0)  # sun heights tried when the asked one is shaded
OPEN_SKY = 0.05                 # share of the sky a subject no sun reaches must see to be outdoors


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
    # only when it goes on beyond the subject, as ground does. What lies far
    # under it (the bottom of a backdrop, a valley floor) does not hold it.
    caster.through_subject = True
    height = size[1]
    slack = max(0.05 * height, 0.02)
    deep = lo[1] - max(20.0 * height, 50.0)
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
    gaps = []
    for x, z in spots:
        under = [surface for surface in caster.below(x, z, hi[1] + 1e-3)
                 if deep <= surface[0] <= ceiling]
        # Ground faces up. A surface seen from behind counts when no ground
        # holds the subject there (the floor of a room that is one shell).
        nearest = None
        for group in ([surface for surface in under if surface[1]], under):
            if group:
                nearest = min(group, key=lambda surface: abs(surface[0] - lo[1]))
                if lo[1] - nearest[0] <= slack:
                    break
        gaps.append(None if nearest is None else lo[1] - nearest[0])
    standing = look_rig.stands_on(gaps, height, lo[1])

    # A terrain is its own ground. Its own top surface is sampled to tell it
    # from a row of houses and from a building, and followed along two lines
    # for sheer steps, which streets between buildings have and land has not.
    tops, cliffs = None, 0
    wide, narrow = max(size[0], size[2]), min(size[0], size[2])
    if caster.has_subject() and wide >= 20.0 and narrow >= 0.25 * wide:
        def top_at(a: float, b: float):
            # From well above it: a ray that starts on a surface misses it.
            own = caster.below(lo[0] + size[0] * a, lo[2] + size[2] * b, hi[1] + 1.0, own=True)
            return max(level for level, _ in own) if own else None

        tops = [top_at(a, b) for a in (0.1, 0.3, 0.5, 0.7, 0.9) for b in (0.1, 0.3, 0.5, 0.7, 0.9)]
        sheer = max(2.0, 0.1 * height)
        for along in (0, 2):
            def on_line(share: float):
                return top_at(share, 0.37) if along == 0 else top_at(0.63, share)

            shares = [0.05 + 0.9 * i / 63.0 for i in range(64)]
            line = [on_line(share) for share in shares]
            for i in range(63):
                near, far = (shares[i], line[i]), (shares[i + 1], line[i + 1])
                # A wall keeps its height however close the two sides are
                # looked at; a steep slope does not.
                for _ in range(6):
                    if near[1] is None or far[1] is None or abs(near[1] - far[1]) <= sheer:
                        break
                    half = (near[0] + far[0]) / 2.0
                    between = (half, on_line(half))
                    if between[1] is None:
                        break
                    near, far = ((near, between) if abs(near[1] - between[1])
                                 >= abs(between[1] - far[1]) else (between, far))
                else:
                    cliffs += 1
    terrain = (look_rig.is_terrain(size, tops, lo[1], cliffs)
               and (tops is not None or read["flat"]))
    caster.through_subject = not terrain
    if terrain:
        standing = "itself"
    airborne = standing == "air"
    level = lo[1]                           # the level it stands on
    if standing == "ground":
        held = sorted(gap for gap in gaps if gap is not None and gap <= slack)
        level = max(lo[1], lo[1] - held[len(held) // 2])
    add_ground = ground == "yes" or (ground == "auto" and standing == "nothing")
    ground_y = None
    if add_ground:
        # A hair under a floor that is already there, the subject's own
        # included (a town in one mesh has its streets), so the two do not
        # flicker.
        floored = standing in ("ground", "itself") or any(
            up and abs(found - lo[1]) <= slack
            for x, z in spots for found, up in caster.below(x, z, hi[1] + 1e-3, own=True))
        ground_y = level - (max(1e-3, 1e-3 * height) if floored else 0.0)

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

    # What the camera must see: points inside the framed part of what shows.
    flo, fhi, _ = look_rig.framed_box(shown_lo, hi, chosen_shot)
    seen = look_rig.sight_points(flo, fhi)
    top = read["scene"][1][1] + 1.0

    def ground_at(x: float, z: float):
        """The ground a camera at (x, z) stands on. On land that is the
        subject, its own top. Otherwise the surface at or under the level
        the subject stands on from which the subject is seen: not a roof or
        a deck over that spot, not a canopy, and not the inside of a solid.
        Where none sees it (a wall is in the way), the ground still."""
        if terrain:
            own = caster.below(x, z, top, own=True)
            if ground_y is not None:
                own.append((ground_y, True))
            heights = [surface[0] for surface in own if surface[1]] or [s[0] for s in own]
            if not heights:
                return None
            water = water_over(x, z, max(heights))
            if water is not None:
                waters.append(water)
                return water
            return max(heights)
        surfaces = caster.below(x, z, top)
        if ground_y is not None:
            surfaces.append((ground_y, True))
        if not surfaces:
            return None

        def sees(surface) -> bool:
            return not caster.blocked((x, surface[0] + EYE, z), seen[0])

        low = sorted((s for s in surfaces if s[0] <= level + slack), key=lambda s: -s[0])
        high = sorted((s for s in surfaces if s[0] > level + slack), key=lambda s: s[0])
        for group in (low, high):
            for facing in (True, False):
                for surface in group:
                    if surface[1] == facing and sees(surface):
                        return surface[0]
            if group is low:
                for surface in low:
                    if surface[1]:
                        return surface[0]   # the ground on the far side of a wall
        return (low or high)[0][0]

    waters: list = []
    even = max(0.02, 1e-4 * wide)

    def water_over(x: float, z: float, land: float):
        """The height of water over the land at (x, z): a level surface
        that is not the land's, above it here and below its highest point,
        which goes on all round as far as where the land comes up through it
        (its shore). A roof, a deck, a crown or a cloud is none of that."""
        sheets = sorted({level for level, up in caster.below(x, z, top, rest=True)
                         if up and land + slack < level < hi[1] - slack}, reverse=True)
        far = max(50.0, 0.05 * wide)
        for sheet in sheets:
            held = 0
            for turn in range(8):
                step, reach = (math.sin(math.radians(45.0 * turn)),
                               math.cos(math.radians(45.0 * turn))), 2.0
                while True:
                    at = (x + step[0] * reach, z + step[1] * reach)
                    if any(abs(level - sheet) <= even
                           for level, _ in caster.below(*at, top, rest=True)):
                        if reach >= far:
                            held += 1       # still water this far out
                            break
                        reach = min(2.0 * reach, far)
                        continue
                    shore = [level for level, _ in caster.below(*at, top, own=True)]
                    held += bool(shore) and max(shore) >= sheet - even
                    break
            if held >= 7:
                return sheet
        return None

    def place(side: float, **more):
        return look_rig.place_camera(shown_lo, hi, chosen_shot, side, scene=read["scene"],
                                     ground_at=None if airborne else ground_at,
                                     airborne=airborne, **more)

    def hidden(camera: dict) -> bool:
        blocked = [caster.blocked(camera["position"], point) for point in seen]
        return blocked[0] or sum(blocked) * 2 >= len(seen)

    inside = False
    if terrain:
        # On the land, looking across it: from the asked side if the view
        # is open there, else from the first side where it is, else from
        # where it is longest (a camera facing a slope sees only the slope).
        camera, best = None, -1.0
        for turn in (0.0,) + SIDES:
            for share in (0.8, 0.6, 0.4):
                tried = place(view_from + turn, within=share)
                if tried["ground_under_camera"] is None:
                    continue
                clear = caster.free(tried["position"], tried["forward"])
                reach = tried["distance"] if clear is None else min(clear, tried["distance"])
                enough = reach >= min(tried["distance"], max(10.0, 0.1 * tried["distance"]))
                if enough or reach > best + 1e-6:
                    camera, best = tried, reach
                if enough:
                    break
            else:
                continue
            break
        if camera is None:
            camera = place(view_from, within=0.8)
        elif best < min(camera["distance"], max(10.0, 0.1 * camera["distance"])):
            notes.append("The view across the land is short from every place tried (clear for "
                         f"{best:.3g} m: a slope, or things on it, are in the way): move the "
                         "camera by hand.")
        elif camera["view_from"] != view_from:
            notes.append(f"From {view_from:g} degrees the land rises in front of the camera: "
                         f"it stands at {camera['view_from']:g} instead.")
        under = camera["ground_under_camera"]
        if under is not None and any(abs(under - water) <= even for water in waters):
            notes.append("Where the camera stands the land is under water (a level surface "
                         "the land rises through): the camera is on the water, as from a boat, "
                         "not on the bed. Give view_from a side where the land is dry to stand "
                         "on the shore.")
    else:
        camera = place(view_from)
    if not terrain and hidden(camera):
        for turn in SIDES:
            other = place(view_from + turn)
            if not hidden(other):
                camera = other
                notes.append(f"The view from {view_from:g} degrees was blocked by other "
                             f"geometry: the camera stands at {view_from + turn:g} instead.")
                break
        else:
            # Hidden from every side: walls, or things all round it. The
            # camera comes in nearer than they are, where there is space to
            # stand between them and the subject.
            footprint = math.hypot(fhi[0] - flo[0], fhi[2] - flo[2]) / 2.0
            room = {}
            for turn in (0.0,) + SIDES:
                angle = math.radians(view_from + turn)
                clear = caster.free(seen[0], (math.sin(angle), 0.0, math.cos(angle)))
                if clear is not None and clear * 0.85 >= 2.0 * footprint:
                    room[view_from + turn] = clear * 0.85
            # The asked side if the subject shows from there, else the roomiest.
            order = sorted(room, key=lambda side: (side != view_from, -room[side]))
            for side in order:
                near = place(side, max_distance=room[side])
                if not hidden(near):
                    camera, inside = near, True
                    break
            else:
                if order:
                    side = max(room, key=room.get)
                    camera, inside = place(side, max_distance=room[side]), True
            if inside:
                notes.append(
                    "From the full distance other geometry hides the subject on every side "
                    "(walls, or things all round it), so the camera stands nearer than they "
                    f"are: {camera['distance']:.2f} m from it with a {camera['focal']:g} mm lens"
                    + (", which is too near to hold all of it" if camera["cut"] else "")
                    + (", and part of it is still hidden" if hidden(camera) else "") + ".")
            else:
                notes.append(
                    "Other geometry hides much of the subject from every side tried, so the "
                    "camera was left where it was first placed. Look at the capture: move or "
                    "hide what is in the way, or name it as part of the subject.")

    chosen_light = look_rig.SHOTS[chosen_shot]["lighting"] if lighting == "auto" else lighting
    if read["lights"] and lighting == "auto":
        chosen_light = None                 # the scene is lit already: add no second key
    recipe = look_rig.LIGHTING[chosen_light] if chosen_light else None
    side = look_rig.key_side(camera["view_from"]) if sun_side == "auto" else sun_side
    covered, altitude = False, recipe["altitude"] if recipe else None
    if recipe and recipe["angle"] is not None:
        # sun_azimuth's plain form puts the sun on the camera's right.
        def azimuth(which: str) -> float:
            return look_rig.sun_azimuth(camera["bearing"], recipe["angle"],
                                        mirrored=which == "left")

        def reaches(which: str, lift: float) -> bool:
            """Most of what the camera sees of the subject is in the light."""
            towards = look_rig.towards_sun(azimuth(which), lift)
            return sum(caster.free(point, towards) is None for point in seen) * 2 > len(seen)

        if not terrain:
            # Can this sun reach the subject at all? From the other side if
            # the side was left open, then from higher up (over walls), then
            # from low down (under a deck). If from nowhere, the subject is
            # indoors or under cover.
            sides = [side] + ([{"left": "right", "right": "left"}[side]]
                              if sun_side == "auto" else [])
            lifts = [altitude] + [lift for lift in OTHER_SUNS if abs(lift - altitude) > 5.0]
            name = "moon" if chosen_light == "night" else "sun"
            for lift, which in ((lift, which) for lift in lifts for which in sides):
                if reaches(which, lift):
                    if (which, lift) != (side, altitude):
                        notes.append(
                            f"Other geometry shades the subject from a {name} {altitude:g} "
                            f"degrees up on the {side}, so it stands {lift:g} degrees up on "
                            f"the {which}, from where it reaches it.")
                    side, altitude = which, lift
                    break
            else:
                rays = look_rig.sky_rays()
                sky = sum(weight for point in seen for towards, weight in rays
                          if caster.free(point, towards) is None) / len(seen)
                covered = sky < OPEN_SKY
                if not covered:
                    notes.append(
                        f"No {name} reaches the subject from either side, high or low, but "
                        f"about {max(round(100.0 * sky), 1)}% of the sky does (it is under "
                        "trees or a deck, or between walls): it stands in open shade, lit by "
                        f"the sky, and the {name} was left as asked to light what is round "
                        "it. Expose for the subject, or add a soft fill from the camera's "
                        "side if it reads too dark.")
                elif lighting == "auto":
                    chosen_light, altitude = "studio", None
                    recipe = look_rig.LIGHTING[chosen_light]
                    notes.append(
                        f"No {name} reaches the subject from either side, high or low, and "
                        "next to none of the sky: it is indoors or under cover, so "
                        "studio lights were placed round it instead. Light an interior "
                        "through its windows or with its own lamps. If the cover is meant to "
                        "let light through (tree crowns, cloth), name a lighting such as "
                        "afternoon and the sun is kept.")
                else:
                    notes.append(
                        f"The {name} is shut off from the subject at every side and height "
                        "tried (it is indoors or under cover), so it lights it only through "
                        "openings. Light an interior through its windows or with its own lamps.")
        if altitude is not None:
            camera["sun_azimuth"] = azimuth(side)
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
        "ground_y": ground_y, "standing": standing, "covered": covered, "inside": inside,
        "studio": studio, "sun_altitude": altitude,
        "scene": read["scene"], "settings": read["settings"], "side": side,
        "haze": bool(recipe and recipe["haze"] and read["context"] == "solaris"
                     and not covered),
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
            "altitude_deg": plan["sun_altitude"],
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
                     f"at {read['moving'][2]} frames of it, so the subject is small in frame. "
                     "To follow it instead, give the camera a look-at and animate the focus.")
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
        "A starting point measured from the subject, not a finished look: "
        + ("the camera looks across the land at its middle" if plan["standing"] == "itself"
           else "the subject is centred") + ", so reframe for composition. "
        "Capture with look on, then change what the shot "
        "needs on these nodes (sun height and side, exposure in stops, lens, camera side); "
        "calling this again replaces the rig.")
    result["note"] = " ".join(notes)
    return result


register_handler("workflow.setup_look_rig", _setup_look_rig)
