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
from houdini_copilot_bridge import headless_capture, look_rig, render_layers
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
BUDGET = 5.0                    # seconds that measuring a moving subject may take
# Tried, in this order, when the view from the asked side is blocked.
SIDES = (45.0, -45.0, 90.0, -90.0, 135.0, -135.0, 180.0,
         15.0, -15.0, 30.0, -30.0, 60.0, -60.0, 75.0, -75.0, 105.0, -105.0,
         120.0, -120.0, 150.0, -150.0, 165.0, -165.0)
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


def _scaled(box, factor: float):
    return [v * factor for v in box[0]], [v * factor for v in box[1]]


def _geo_points(geo, matrix):
    """World points that bound a geometry, n-by-3: its own points when it is
    plain polygons, else the corners of its own box (which a rotation
    inside it makes too big)."""
    import numpy
    m = numpy.array(matrix.asTuple(), dtype=numpy.float64).reshape(4, 4)
    try:
        if geo.intrinsicValue("primitivecount") == geo.countPrimType(hou.primType.Polygon):
            points = numpy.frombuffer(geo.pointFloatAttribValuesAsString("P"),
                                      dtype=numpy.float32).reshape(-1, 3)
            if len(points):
                return points.astype(numpy.float64) @ m[:3, :3] + m[3, :3]
    except Exception:
        pass
    box = geo.boundingBox()
    lo, hi = box.minvec(), box.maxvec()
    corners = numpy.array([(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                           for z in (lo[2], hi[2])], dtype=numpy.float64)
    return corners @ m[:3, :3] + m[3, :3]


def _points_box(points):
    return points.min(axis=0).tolist(), points.max(axis=0).tolist()


def _geo_box(geo, matrix):
    """The world box of a geometry."""
    return _points_box(_geo_points(geo, matrix))


def _outermost(flat):
    """Which of the (x, z) points can be corners of their outline seen from
    above: all but those well inside a ring drawn through some of them.
    Which ring does not matter (here: through the outermost in a few
    directions, then in many), since no corner of the outline lies inside
    any ring of the points. So the outline that comes of it is the true
    one, whichever way the points are turned."""
    import numpy
    index = numpy.arange(len(flat))
    for count in (8, 90):
        if len(index) <= 64:
            break
        some = flat[index]
        angles = numpy.radians(numpy.arange(count) * 360.0 / count)
        along = some @ numpy.stack([numpy.cos(angles), numpy.sin(angles)])
        ring = look_rig.outline(some[numpy.unique(along.argmax(axis=0))].tolist())
        if len(ring) < 3:
            continue
        ring = numpy.array(ring)            # counter-clockwise: inside is to the left
        hair = 1e-9 * max(float(numpy.abs(some).max()), 1e-12)
        inside = numpy.ones(len(some), dtype=bool)
        for (ax, az), (bx, bz) in zip(ring, numpy.roll(ring, -1, axis=0)):
            ex, ez = bx - ax, bz - az
            inside &= (ex * (some[:, 1] - az) - ez * (some[:, 0] - ax)
                       > hair * float(numpy.hypot(ex, ez)))
        index = index[~inside]
    return index


def _outer(points, unit: float = 1.0) -> dict:
    """What a shape is made from, of world points (n-by-3): "xz", in
    metres, those that can be corners of its outline seen from above, and
    "low" and "high". A dense mesh has neighbours as far out as any point
    left aside, so of more than 200,000 every second, third... is read
    (which ones does not hang on how the mesh is turned)."""
    import numpy
    points = numpy.asarray(points, dtype=numpy.float64).reshape(-1, 3)
    flat = points[:, (0, 2)]
    if len(flat) > 64:
        flat = flat[::len(flat) // 200_000 + 1]
        flat = flat[_outermost(flat)]
    return {"xz": flat * unit, "low": float(points[:, 1].min()) * unit,
            "high": float(points[:, 1].max()) * unit}


def _joined(parts) -> dict:
    """Several _outer()s as one."""
    import numpy
    parts = list(parts)
    xz = numpy.concatenate([part["xz"] for part in parts])
    if len(xz) > 512:
        three = numpy.zeros((len(xz), 3))
        three[:, (0, 2)] = xz
        xz = _outer(three)["xz"]
    return {"xz": xz, "low": min(part["low"] for part in parts),
            "high": max(part["high"] for part in parts)}


def _shape(outer: dict) -> dict:
    return look_rig.shape(outer["xz"].tolist(), outer["low"], outer["high"])


def _shape_box(shape: dict, unit: float = 1.0):
    """The box along the world's axes of a shape, in scene units."""
    ring = shape["outline"] or [shape["centre"]]
    return ([min(x for x, _ in ring) / unit, shape["low"] / unit, min(z for _, z in ring) / unit],
            [max(x for x, _ in ring) / unit, shape["high"] / unit, max(z for _, z in ring) / unit])


def _eye(shape: dict):
    """The middle of a shape, in metres."""
    return (shape["centre"][0], (shape["low"] + shape["high"]) / 2.0, shape["centre"][1])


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


ANIMATED = ("The subject, or the scene it is in, changes with time. It is framed where it is "
            "at frame {frame:g}: no other frame was looked at. If it moves and its frames are "
            "cheap to get (keyframes, a cached simulation), call again with hold_path=True to "
            "hold its whole path; that cooks it at up to {frames} frames, which an uncached "
            "simulation should not be asked for.")


def _over_time(now: dict, outer_at) -> tuple[dict, dict, list | None, str]:
    """The subject's shape over the frame range and its shape now; the first
    and last frame it was measured at and how many, when it leaves the
    place it has now; and what to say when there was no time to measure it
    all. now: its _outer() at the current frame. outer_at(frame) -> _outer().

    Only when the caller asked for it, who knows what a frame costs: every
    frame looked at is cooked. The frame farthest off first, which tells the
    most, then the rest spread over the range, for as long as BUDGET lasts.
    The clock is read between looks, so one more is always taken; what a
    frame will cost is not foretold beyond "as much as the dearest so far"."""
    here = _shape(now)
    frames = _frames()
    if len(frames) < 2:
        return here, here, None, ""
    started, seen, looked = time.monotonic(), [now], []
    current = hou.frame()
    wanted = look_rig.spread(frames, current)
    each = 0.0
    for frame in wanted:
        spent = time.monotonic() - started
        if looked and spent + each > BUDGET:
            break
        before = time.monotonic()
        try:
            seen.append(outer_at(frame))
        except Exception:
            break
        looked.append(frame)
        each = max(each, time.monotonic() - before)
    said = ""
    if len(looked) < len(wanted):
        said = (f"Measuring the subject over time was slow (about {each:.1f} s a frame): "
                + (f"besides the current frame it was looked at on frame {looked[0]:g} of "
                   f"{frames[0]:g} to {frames[-1]:g}." if len(looked) == 1
                   else f"it was looked at on {len(looked)} frames between {min(looked):g} "
                        f"and {max(looked):g} of {frames[0]:g} to {frames[-1]:g}." if looked
                   else "only the current frame was looked at."))
    whole = _shape(_joined(seen))
    tall = here["high"] - here["low"]
    grown = max(2.0 * (whole["radius"] - here["radius"]), whole["high"] - whole["low"] - tall)
    if grown <= 0.1 * max(2.0 * here["radius"], tall, 1e-6) or not looked:
        return here, here, None, said
    return (whole, here,
            [min(min(looked), current), max(max(looked), current), len(looked) + 1], said)


###### Rays

class _Caster:
    """Rays against what the scene shows. Positions and distances are in
    metres. Everything is held as two geometries in world space, the
    subject's and the rest, so a ray costs the same however many things the
    scene is made of, and every polygon knows the path of the thing it is
    of: what a ray meets can be named. The subject's own surfaces are passed
    through, unless it is its own ground (a terrain)."""

    def __init__(self, unit: float):
        self.unit = unit
        self.names: list = []
        self.geos: dict = {False: None, True: None}
        self.through_subject = True
        self._ids: dict = {}
        self._of: dict = {}

    def name_id(self, name: str) -> int:
        if name not in self._ids:
            self._ids[name] = len(self.names)
            self.names.append(name)
        return self._ids[name]

    def add(self, geo, mine: bool, name, matrix=None) -> None:
        """geo: polygons, in world space unless a matrix takes them there
        (then it is copied, never changed). mine: the geometry is the
        subject's. name: the path of the thing it is of, or one path for
        each polygon, or None when each polygon already holds its name's id
        (from name_id) in `src`."""
        count = geo.intrinsicValue("primitivecount")
        if not count:
            return
        if matrix is not None:
            geo = hou.Geometry(geo)
            geo.transform(matrix)
        if name is None and geo.findPrimAttrib("src") is None:
            name = "the stage"
        if name is not None and not isinstance(name, str):
            name = list(name)
            if len(name) != count:
                name = name[0] if name else "?"
        geo = _bare(geo, ("P", "src") if name is None else ("P",))
        if isinstance(name, str):
            geo.addAttrib(hou.attribType.Prim, "src", self.name_id(name))
        elif name is not None:
            geo.addAttrib(hou.attribType.Prim, "src", 0)
            geo.setPrimIntAttribValues("src", [self.name_id(one) for one in name])
        if self.geos[mine] is None:
            self.geos[mine] = geo
        else:
            self.geos[mine].merge(geo)
        self._of.pop(mine, None)

    def cast(self, origin, direction, first: bool = True, own: bool = False,
             rest: bool = False) -> list:
        """Where the ray meets the scene, nearest first: how far along the
        direction, whether the surface there faces up, and the path of the
        thing it is of. own: meet the subject's surfaces and nothing else.
        rest: meet everything but the subject's."""
        start = hou.Vector3(origin) * (1.0 / self.unit)
        step = hou.Vector3(direction).normalized()
        # Past each surface by a hair: no less than single-precision points
        # are apart that far from the origin.
        gap = max(1e-3, 1e-6 * start.length())
        found = []
        for mine, geo in self.geos.items():
            if geo is None or ((not mine) if own else mine if rest else (
                    mine and self.through_subject)):
                continue
            if mine not in self._of:
                self._of[mine] = geo.primIntAttribValues("src")
            at = start
            for _ in range(1 if first else 256):
                where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
                try:
                    prim = geo.intersect(at, step, where, normal, uvw, min_hit=gap)
                except hou.Error:
                    break
                if prim < 0:
                    break
                found.append(((where - start).length() * self.unit, normal[1] > 0.0,
                              self.names[self._of[mine][prim]]))
                at = hou.Vector3(where)
        return sorted(found)

    def hits(self, origin, direction, first: bool = True, own: bool = False,
             rest: bool = False) -> list[tuple[float, bool]]:
        return [(distance, up) for distance, up, _ in self.cast(origin, direction, first, own, rest)]

    def below(self, x: float, z: float, top: float, own: bool = False,
              rest: bool = False) -> list[tuple[float, bool]]:
        """The surfaces under (x, z) from `top` down: height, and facing up."""
        return [(top - distance, up)
                for distance, up in self.hits((x, top, z), (0.0, -1.0, 0.0), False, own, rest)]

    def resting(self, x: float, z: float, level: float, slack: float) -> list:
        """What lies under (x, z) within slack of level, of everything but
        the subject: (faces up, path) of each thing. A ray stops at the
        first of two surfaces at the very same height (a floor, and the
        bottom of a glass case standing on it), and which of them that is
        is chance; here each thing found is left out of the next look."""
        geo = self.geos[False]
        if geo is None:
            return []
        if False not in self._of:
            self._of[False] = geo.primIntAttribValues("src")
        start = hou.Vector3((x, level + slack, z)) * (1.0 / self.unit)
        found: dict = {}
        for _ in range(8):
            where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
            pattern = "* " + " ".join(f"^@src=={number}" for number in found) if found else None
            try:
                prim = geo.intersect(start, hou.Vector3(0.0, -1.0, 0.0), where, normal, uvw,
                                     pattern=pattern, min_hit=0.0,
                                     max_hit=2.0 * slack / self.unit)
            except hou.Error:
                break
            if prim < 0:
                break
            found[self._of[False][prim]] = normal[1] > 0.0
        return [(up, self.names[number]) for number, up in found.items()]

    def side_met(self, origin, target) -> bool | None:
        """The first surface of the subject on the way from origin to target:
        True when the ray meets its back side (it runs along the surface's
        normal), False when its front, None when it meets none."""
        geo = self.geos[True]
        if geo is None:
            return None
        start = hou.Vector3(origin) * (1.0 / self.unit)
        step = (hou.Vector3(target) * (1.0 / self.unit) - start).normalized()
        where, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
        try:
            prim = geo.intersect(start, step, where, normal, uvw,
                                 min_hit=max(1e-3, 1e-6 * start.length()))
        except hou.Error:
            return None
        return None if prim < 0 else normal.dot(step) > 0.0

    def has_subject(self) -> bool:
        return self.geos[True] is not None

    def empty(self) -> None:
        self.geos = {False: None, True: None}
        self._of = {}

    def free(self, origin, direction) -> float | None:
        """How far the way is clear from origin along direction."""
        found = self.cast(origin, direction)
        return found[0][0] if found else None

    def blocker(self, origin, target) -> str | None:
        """The path of what stands between origin and target, if anything.
        A surface that ends at the target itself is not between them: it is
        short of the target by more than a hair, however far away origin is."""
        offset = hou.Vector3(target) - hou.Vector3(origin)
        length = offset.length()
        found = self.cast(origin, offset)
        return (found[0][2] if found and found[0][0] < length - max(1e-3, 1e-4 * length)
                else None)

    def blocked(self, origin, target) -> bool:
        return self.blocker(origin, target) is not None


def _most(names, limit: int = 3) -> list:
    """The paths that come up most among names, most often first."""
    counts: dict = {}
    for name in names:
        if name is not None:
            counts[name] = counts.get(name, 0) + 1
    return sorted(counts, key=lambda name: (-counts[name], name))[:limit]


def _verb(name: str, parms: dict, *inputs):
    """A SOP's work on geometries, without a node."""
    verb = hou.sopNodeTypeCategory().nodeVerb(name)
    verb.setParms(parms)
    made = hou.Geometry()
    verb.execute(made, list(inputs))
    return made


def _bare(geo, keep=("P",)):
    """The geometry with nothing on it but its shape: what is copied a
    million times should carry no names and matrices along."""
    for attrib in (geo.pointAttribs() + geo.primAttribs() + geo.vertexAttribs()
                   + geo.globalAttribs()):
        if attrib.name() not in keep:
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


def _box_corners(points):
    """The eight corners (8-by-4, w of 1) of the box along the axes of the
    space the points (n-by-3) are in."""
    import numpy
    low, high = points.min(axis=0), points.max(axis=0)
    return numpy.array([(x, y, z, 1.0) for x in (low[0], high[0])
                        for y in (low[1], high[1]) for z in (low[2], high[2])])


def _own_corners(root, at, transforms, depth: int = 0):
    """The corners (8-by-4) of the box round what a prototype shows, along
    the prototype's own axes and before its own transform: worked out from
    the extents of its pieces. (USD's box of a prototype, like its box of
    an instancer with no extent written, follows the world's axes: it
    grows and shrinks as the scene is turned.) None when it shows nothing."""
    import numpy
    from pxr import Usd, UsdGeom
    found = []
    walk = iter(Usd.PrimRange(root, Usd.TraverseInstanceProxies()))
    for part in walk:
        seen = UsdGeom.Imageable(part)
        if seen and (seen.GetVisibilityAttr().Get(at) == UsdGeom.Tokens.invisible
                     or seen.ComputePurpose() in (UsdGeom.Tokens.proxy, UsdGeom.Tokens.guide)):
            walk.PruneChildren()
            continue
        points = None
        if part.IsA(UsdGeom.PointInstancer):
            walk.PruneChildren()
            placed = _placed(UsdGeom.PointInstancer(part), at) if depth < 8 else None
            for number, target in enumerate(placed[2] if placed else ()):
                inner = part.GetStage().GetPrimAtPath(target)
                chosen = placed[1][placed[0] == number]
                corners = _own_corners(inner, at, transforms, depth + 1) if (
                    inner and len(chosen)) else None
                if corners is not None:
                    inside = numpy.einsum("kj,njl->nkl", corners, chosen)[:, :, :3].reshape(-1, 3)
                    inside = _box_corners(inside)[:, :3]
                    points = inside if points is None else numpy.concatenate([points, inside])
        elif part.IsA(UsdGeom.Boundable):
            extent = UsdGeom.Boundable(part).GetExtentAttr().Get(at)
            if extent is None or len(extent) != 2:
                extent = UsdGeom.Boundable.ComputeExtentFromPlugins(UsdGeom.Boundable(part), at)
            if extent is not None and len(extent) == 2:
                points = _box_corners(numpy.array(extent, dtype=numpy.float64))[:, :3]
        if points is None:
            continue
        if part != root:                    # the root's own transform comes with each instance
            m = numpy.array(transforms.ComputeRelativeTransform(part, root)[0],
                            dtype=numpy.float64)
            points = points @ m[:3, :3] + m[3, :3]
        found.append(points)
    return _box_corners(numpy.concatenate(found)) if found else None


def _instancer_points(prim, at, bounds, transforms):
    """World points that bound what a point instancer shows, n-by-3: the
    corners of each prototype's own box at every instance of it. Of very
    many instances, the outermost seen from above are kept, at the lowest
    and the highest any of them reaches. None when it shows nothing."""
    import numpy
    from pxr import UsdGeom
    placed = _placed(UsdGeom.PointInstancer(prim), at)
    if placed is None:
        return None
    indices, xforms, targets = placed
    stage = prim.GetStage()
    outer = numpy.array(transforms.GetLocalToWorldTransform(prim), dtype=numpy.float64)
    found = []
    for number, target in enumerate(targets):
        root = stage.GetPrimAtPath(target)
        which = numpy.nonzero(indices == number)[0]
        if not root or not len(which):
            continue
        corners = _own_corners(root, at, transforms)
        if corners is None:
            continue
        for start in range(0, len(which), 100_000):
            part = which[start:start + 100_000]
            world = numpy.einsum("kj,njl->nkl", corners, xforms[part] @ outer
                                 )[:, :, :3].reshape(-1, 3)
            if len(which) > 100_000:
                rim = world[_outermost(world[:, (0, 2)])]
                world = numpy.concatenate([rim, rim])
                world[:len(rim), 1], world[len(rim):, 1] = world[:, 1].min(), world[:, 1].max()
            found.append(world)
    return numpy.concatenate(found) if found else None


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


def _obj_ignored(ignore: str) -> set:
    """The paths of the objects an ignore list stands for: each object
    named, and every object under a subnet named."""
    paths = set()
    for path in ignore.split():
        node = hou.node(path)
        while isinstance(node, hou.SopNode):
            node = node.parent()
        if node is None:
            raise ValueError(f"No node at {path}: give what to ignore as object or subnet paths.")
        paths.update(one.path() for one in (node,) + tuple(node.allSubChildren())
                     if isinstance(one, hou.ObjNode))
    return paths


def _read_obj(subject: str, ignore: str = "", hold_path: bool = False) -> dict | None:
    import numpy
    unit = 1.0 / (hou.scaleFromMKS("m1") or 1.0)
    left_out = _obj_ignored(ignore)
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
    else:
        boxes = {path: _geo_box(geo, node.worldTransform())
                 for path, (node, geo) in shown.items() if path not in left_out}
        if not boxes:
            return None
        names = look_rig.guess_subject(boxes)
        pairs = [(shown[name][0], shown[name][0].displayNode()) for name in names]
        guessed = True

    def outer_at(frame):
        return _joined(_outer(_geo_points(_polygons(sop.geometryAtFrame(frame)),
                                          node.worldTransformAtTime(hou.frameToTime(frame))),
                              unit) for node, sop in pairs)

    now = _joined(_outer(_geo_points(_polygons(sop.geometry()), node.worldTransform()), unit)
                  for node, sop in pairs)
    moving = None
    changes = any(node.isTimeDependent() or sop.isTimeDependent() for node, sop in pairs)
    if hold_path and changes:
        whole, here, moving, said = _over_time(now, outer_at)
        if said:
            notes.append(said)
    else:
        whole = here = _shape(now)
        if changes:
            notes.append(ANIMATED.format(frame=hou.frame(), frames=FRAMES))
    mine = {node.path() for node, _ in pairs}
    caster = _Caster(unit)
    eye = numpy.array(_eye(whole)) / unit
    everything, aside, far = [_shape_box(whole, unit)], [], whole["radius"] / unit
    for path, (node, geo) in shown.items():
        matrix = node.worldTransform()
        points = _geo_points(geo, matrix)
        everything.append(_points_box(points))
        far = max(far, float(numpy.sqrt(((points - eye) ** 2).sum(axis=1).max())))
        if path in mine or path not in left_out:
            caster.add(_polygons(geo), path in mine, path, matrix)
        else:
            aside.append(_scaled(everything[-1], unit))
    others = [node for node in headless_capture._objects() if not _is_rig(node)]
    return {
        "context": "obj", "unit": unit, "notes": notes, "guessed": guessed, "moving": moving,
        "shape": whole, "shape_now": here,
        "scene": {"centre": _eye(whole), "radius": far * unit},
        "scene_box": _scaled(_union(everything), unit),
        "subject_names": sorted(names), "caster": caster,
        "ignored": sorted(path for path in left_out - mine if path in shown),
        "ignored_boxes": aside, "kept_in": sorted(left_out & mine),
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
                    whole, bounds, transforms, faces) -> str:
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
        group.append(numpy.full(len(which), len(read), dtype=numpy.int64))
        index.append(which)
    lo, hi, weight, plain, owned, group, index = (
        numpy.concatenate(column)
        for column in (lo, hi, weight, plain, owned, group, index))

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

    # pieces[mine][prototype]: (the instancer it is seen through, matrices).
    pieces: dict = {False: {}, True: {}}
    for number, (prim, placed) in enumerate(read, 1):
        chosen = index[(group == number) & opened]
        if len(chosen):
            outer = numpy.array(transforms.GetLocalToWorldTransform(prim), dtype=numpy.float64)
            found: dict = {}
            _expand(stage, (placed[0][chosen], placed[1][chosen], placed[2]), outer[None], at,
                    transforms, found)
            name = str(prim.GetPath())
            for root, matrices in found.items():
                pieces[name in mine].setdefault(root, []).append(
                    (name, numpy.concatenate(matrices)))
    roots = {root: number for number, root in
             enumerate(sorted(set(pieces[False]) | set(pieces[True])), 1)}
    part_of = {single[row]: 2 if owned[row] else 1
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
        """A piece of a prototype is shown unless it is a guide, or it or
        something between it and the prototype's root is made invisible.
        What is above the root does not count: prototypes are kept hidden."""
        prim = stage.GetPrimAtPath(path)
        if UsdGeom.Imageable(prim).ComputePurpose() in (UsdGeom.Tokens.proxy,
                                                       UsdGeom.Tokens.guide):
            return False
        first = True
        while prim and not prim.IsPseudoRoot():
            here = str(prim.GetPath())
            if not first and here in roots:
                break
            seen = UsdGeom.Imageable(prim)
            if seen and seen.GetVisibilityAttr().Get(at) == UsdGeom.Tokens.invisible:
                return False
            if here in roots:
                break
            first, prim = False, prim.GetParent()
        return True

    made: dict = {False: [], True: []}        # (polygons, the path each is of)
    with hou.undos.disabler():
        loader = hou.node("/obj").createNode("geo", PREFIX + "probe")
        try:
            source = loader.createNode("lopimport")
            _set(source, {"loppath": base.path(), "primpattern": "%type:Boundable"})
            packed = hou.Geometry(source.geometry())
            # One packed piece per prim. part: 1 scenery, 2 the subject's, 0
            # not opened (hidden, a guide, a class, an earlier rig's, boxed).
            # piece: the prototype it is geometry of, when that is wanted.
            paths = packed.primStringAttribValues("path")
            packed.addAttrib(hou.attribType.Prim, "part", 0)
            packed.addAttrib(hou.attribType.Prim, "piece", 0)
            packed.addAttrib(hou.attribType.Prim, "src", 0)
            packed.setPrimIntAttribValues("src", [caster.name_id(path) for path in paths])
            packed.setPrimIntAttribValues("part", [part_of.get(path, 0) for path in paths])
            packed.setPrimIntAttribValues("piece", [
                number if number and shown(path) else 0
                for path, number in ((path, holder(path) if roots else 0) for path in paths)])

            def only(source, test: str):
                return _verb("blast", {"group": test, "grouptype": 4, "negate": 1}, source)

            def polygons(pieces_):
                return _verb("unpackusd::2.0", {"output": 1, "limititerations": 0,
                                                "transferattributes": "src"}, pieces_)

            # Two geometries, the subject's and the rest, so no ray has to
            # be walked through the subject surface by surface.
            for part, own in ((1, False), (2, True)):
                piece = only(packed, f"@part=={part}")
                if piece.intrinsicValue("primitivecount"):
                    made[own].append((polygons(piece), None))
            prototypes = only(packed, "@piece>0") if roots else None
            for root, number in roots.items():
                piece = only(prototypes, f"@piece=={number}")
                if not piece.intrinsicValue("primitivecount"):
                    continue
                geo = _bare(polygons(piece))
                for own in (False, True):
                    for name, matrices in pieces[own].get(root, ()):
                        made[own].append((_copies(geo, matrices), name))
        finally:
            loader.destroy()
    names = [str(prim.GetPath()) for prim, _ in read]
    for own in (False, True):
        rows = numpy.nonzero(boxed & (owned == own))[0]
        if len(rows):
            # A box is six polygons, all of the thing it stands for.
            made[own].append((_box_copies(lo[rows], hi[rows]), [
                single[index[row]] if group[row] == 0 else names[group[row] - 1]
                for row in rows for _ in range(6)]))
        for geo, name in made[own]:
            caster.add(geo, own, name)

    count = int(boxed.sum())
    if not count and not dropped:
        return ""
    return (f"The stage is heavy (about {int(float(f'{sum(weights.values()):.2g}')):,} polygons in "
            f"{len(order):,} prims and instances): the ground and what blocks the view were "
            f"looked for against the nearest of it, with {count:,} thing{'s' * (count != 1)} "
            "farther off met as " + ("their boxes" if count != 1 else "its box")
            + (f" and {dropped:,} beyond those left out" if dropped else "") + ".")


def _read_stage(base, subject: str, ignore: str = "", hold_path: bool = False,
                keep_rig: bool = False) -> dict | None:
    import numpy
    from pxr import Usd, UsdGeom, UsdLux, UsdRender
    stage = base.stage()
    if stage is None:
        return None
    unit = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
    time_now = Usd.TimeCode(hou.frame())
    # A rig further up the chain, under nodes added since: its prims are not
    # the scene's. keep_rig: the stage is read as it renders, rig and all.
    old_rig = not keep_rig and any(_is_rig(node) for node in base.parent().children())

    def from_rig(path: str) -> bool:
        return old_rig and (path + "/").startswith(RIG_PRIMS)

    def prim_points(prim, at, bounds, transforms):
        """World points that bound the prim, n-by-3: its own points when it
        has them, else the corners of its own box where it stands (not of
        the box along the world's axes round that)."""
        if prim.IsA(UsdGeom.PointBased):
            points = UsdGeom.PointBased(prim).GetPointsAttr().Get(at)
            if points is not None and len(points):
                m = numpy.array(transforms.GetLocalToWorldTransform(prim), dtype=numpy.float64)
                return numpy.asarray(points, dtype=numpy.float64) @ m[:3, :3] + m[3, :3]
        if prim.IsA(UsdGeom.PointInstancer):
            try:
                points = _instancer_points(prim, at, bounds, transforms)
            except Exception:
                points = None               # then as USD says it is
            if points is not None:
                return points
        bound = bounds.ComputeWorldBound(prim)
        if bound.GetRange().IsEmpty():
            return None
        lo, hi = bound.GetRange().GetMin(), bound.GetRange().GetMax()
        corners = numpy.array([(x, y, z, 1.0) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                               for z in (lo[2], hi[2])], dtype=numpy.float64)
        return (corners @ numpy.array(bound.GetMatrix(), dtype=numpy.float64))[:, :3]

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

    def under(path: str, roots) -> bool:
        return any(path == root or path.startswith(root + "/") for root in roots)

    wanted = subject.replace(",", " ").split()
    left_out = ignore.split()
    missing = [root for root in left_out
               if not root.startswith("/") or root == "/" or not stage.GetPrimAtPath(root)]
    left_out = [root for root in left_out if root not in missing]
    bounds, transforms = caches(time_now)
    boxes, lights, cameras, settings = {}, [], [], []
    weights, instanced, instancers = {}, set(), []
    ignored, beside = set(), []             # what was left out, and its boxes
    kept_in, outers, middles, radii = set(), {}, [], []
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
        points = prim_points(prim, time_now, bounds, transforms)
        if points is None:
            continue
        box = _points_box(points)
        # A ball round each thing, which says how far the scene reaches from
        # the subject whichever way the scene is turned.
        middles.append(points.mean(axis=0))
        radii.append(float(numpy.sqrt(((points - middles[-1]) ** 2).sum(axis=1).max())))
        if under(path, left_out):
            root = next(root for root in left_out if under(path, [root]))
            if not under(path, wanted):
                ignored.add(root)
                beside.append(box)          # it still renders: the scene is as big as before
                continue
            kept_in.add(root)               # the subject is not left out of its own shot
        if wanted and under(path, wanted):
            outers[path] = _outer(points, unit)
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
    if missing:
        raise ValueError(f"No prim at {missing[0]} on the displayed stage: give what to ignore "
                         "as prim paths" + (", not the whole stage" if "/" in missing else "")
                         + ".")
    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y:
        raise ValueError(
            "The stage is Z-up, and the look rig only builds for Y-up stages: a camera and "
            "a sun placed for Y-up would point the wrong way. Build the camera and lights "
            "by hand here, or bring the scene in Y-up.")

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

    def outer_of(name, source, at, cache):
        points = prim_points(source.GetPrimAtPath(name), at, *cache)
        return None if points is None else _outer(points, unit)

    def outer_at(frame):
        at = Usd.TimeCode(frame)
        source = base.stage(frame=frame) if cooks else stage    # the playbar stays put
        cache = caches(at)
        found = [outer_of(name, source, at, cache) for name in names]
        return _joined(part for part in found if part is not None)

    for name in names:
        if name not in outers:
            outers[name] = outer_of(name, stage, time_now, (bounds, transforms))
    now = _joined(outers[name] for name in names if outers[name] is not None)
    moving = None
    # Animation written into the stage costs nothing to read at another
    # time; animation the nodes make is cooked. Either only when asked.
    changes = cooks or any(layer.ListAllTimeSamples() for layer in stage.GetUsedLayers())
    if hold_path and changes:
        whole, here, moving, said = _over_time(now, outer_at)
        if said:
            notes.append(said)
    else:
        whole = here = _shape(now)
        if changes:
            notes.append(ANIMATED.format(frame=hou.frame(), frames=FRAMES))

    caster = _Caster(unit)
    try:
        said = _stage_polygons(caster, base, stage, time_now, boxes, weights, instanced,
                               instancers, set(names), _shape_box(whole, unit), bounds,
                               transforms, faces)
        if said:
            notes.append(said)
    except Exception:
        caster.empty()
        notes.append("The stage could not be turned into polygons to look for the ground "
                     "and for what blocks the view: both went unchecked.")

    eye = numpy.array(_eye(whole)) / unit
    far = float((numpy.sqrt(((numpy.array(middles) - eye) ** 2).sum(axis=1))
                 + numpy.array(radii)).max())
    return {
        "context": "solaris", "unit": unit, "notes": notes, "guessed": guessed,
        "moving": moving, "base": base,
        "shape": whole, "shape_now": here,
        "scene": {"centre": _eye(whole), "radius": max(far * unit, whole["radius"])},
        "scene_box": _scaled(_union(list(boxes.values()) + beside + [_shape_box(whole, unit)]),
                             unit),
        "subject_names": sorted(roots), "caster": caster, "ignored": sorted(ignored),
        "ignored_boxes": [_scaled(box, unit) for box in beside], "kept_in": sorted(kept_in),
        "lights": sorted(lights), "cameras": sorted(cameras), "settings": sorted(settings),
    }


###### Reading cameras and lights

# Millimetres in one of each unit a /obj camera's lens can be set in.
LENS_UNITS = {"mm": 1.0, "m": 1000.0, "nm": 1e-6, "in": 25.4, "ft": 304.8}
Y_UP, Z_UP = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
# Stage light types that are not a point or a patch in space.
SURROUNDING = ("DomeLight", "KarmaSkyDomeLight", "PortalLight", "GeometryLight")
KINDS = {"DistantLight": "distant", "RectLight": "rect", "DiskLight": "disk",
         "SphereLight": "sphere", "CylinderLight": "cylinder", "DomeLight": "dome",
         "KarmaSkyDomeLight": "sky dome", "PortalLight": "portal",
         "GeometryLight": "geometry"}


def _normal(vector):
    length = math.sqrt(sum(part * part for part in vector)) or 1.0
    return tuple(part / length for part in vector)


def _stage_camera(prim, at, metres: float) -> dict:
    """A camera prim as it stands: where, which way it looks, its lens in
    millimetres and its distances in metres."""
    from pxr import Gf, UsdGeom
    matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(at)

    def way(x, y, z):
        vector = matrix.TransformDir(Gf.Vec3d(x, y, z))
        return _normal((vector[0], vector[1], vector[2]))

    camera = UsdGeom.Camera(prim)

    def read(attribute, fallback=0.0):
        value = attribute.Get(at)
        return fallback if value is None else value

    # USD keeps a lens in tenths of a scene unit.
    scale = 100.0 * metres
    horizontal, vertical = (read(camera.GetHorizontalApertureAttr()),
                            read(camera.GetVerticalApertureAttr()))
    near, far = read(camera.GetClippingRangeAttr(), Gf.Vec2f(0.0, 0.0))
    here = matrix.ExtractTranslation()
    return {
        "path": str(prim.GetPath()), "position": (here[0] * metres, here[1] * metres,
                                                  here[2] * metres),
        "forward": way(0.0, 0.0, -1.0), "right": way(1.0, 0.0, 0.0), "up": way(0.0, 1.0, 0.0),
        "projection": str(read(camera.GetProjectionAttr(), "perspective")),
        "focal_mm": read(camera.GetFocalLengthAttr()) * scale, "aperture_mm": horizontal * scale,
        "aspect": horizontal / vertical if vertical else look_rig.ASPECT,
        "fstop": float(read(camera.GetFStopAttr())),
        "focus_m": float(read(camera.GetFocusDistanceAttr())) * metres,
        "near_m": float(near) * metres, "far_m": float(far) * metres}


def _obj_camera(node, unit: float) -> dict:
    """The same for a /obj camera. `unit`: metres in one scene unit."""
    matrix = node.worldTransform()

    def way(x, y, z):
        vector = hou.Vector3(x, y, z).multiplyAsDir(matrix)
        return _normal((vector[0], vector[1], vector[2]))

    units = node.parm("focalunits")
    scale = LENS_UNITS.get(units.evalAsString() if units is not None else "mm", 1.0)
    here = matrix.extractTranslates()
    resolution = (node.evalParm("resx"), node.evalParm("resy"))
    kinds = {0: "perspective", 1: "orthographic"}
    return {
        "path": node.path(), "position": (here[0] * unit, here[1] * unit, here[2] * unit),
        "forward": way(0.0, 0.0, -1.0), "right": way(1.0, 0.0, 0.0), "up": way(0.0, 1.0, 0.0),
        "projection": kinds.get(node.evalParm("projection"), "other"),
        "focal_mm": node.evalParm("focal") * scale, "aperture_mm": node.evalParm("aperture") * scale,
        "aspect": (resolution[0] * node.evalParm("aspect") / resolution[1]
                   if resolution[1] else look_rig.ASPECT),
        "fstop": float(node.evalParm("fstop")), "focus_m": float(node.evalParm("focus")) * unit,
        "near_m": float(node.evalParm("near")) * unit, "far_m": float(node.evalParm("far")) * unit}


def _stage_lights(stage, at, metres: float) -> tuple[list, list]:
    """The lights of a stage that give light, each with where it is or the
    way it points, its intensity and exposure, and the paths of those that
    are hidden or give none."""
    from pxr import Gf, UsdGeom, UsdLux
    on, off = [], []
    for prim in _walk(stage):
        if not prim.HasAPI(UsdLux.LightAPI):
            continue
        api = UsdLux.LightAPI(prim)
        path, kind = str(prim.GetPath()), prim.GetTypeName()
        intensity, exposure = api.GetIntensityAttr().Get(at), api.GetExposureAttr().Get(at)
        if (UsdGeom.Imageable(prim).ComputeVisibility(at) == UsdGeom.Tokens.invisible
                or not intensity):
            off.append(path)
            continue
        matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(at)
        here = matrix.ExtractTranslation()
        word = KINDS.get(kind, kind)
        if prim.HasAPI(UsdLux.ShapingAPI):
            cone = UsdLux.ShapingAPI(prim).GetShapingConeAngleAttr().Get(at)
            if cone is not None and cone < 90.0 and kind != "DistantLight":
                word = "spot"
        light = {"path": path, "kind": word, "intensity": float(intensity),
                 "exposure": float(exposure or 0.0), "towards": None, "position": None}
        if kind == "DistantLight":
            vector = matrix.TransformDir(Gf.Vec3d(0.0, 0.0, -1.0))     # the way its light travels
            light["towards"] = _normal((-vector[0], -vector[1], -vector[2]))
        elif kind not in SURROUNDING:
            light["position"] = (here[0] * metres, here[1] * metres, here[2] * metres)
        colour = api.GetColorAttr().Get(at)
        if colour is not None:
            light["colour"] = [round(float(part), 3) for part in colour]
        if api.GetEnableColorTemperatureAttr().Get(at):
            light["temperature_k"] = round(float(api.GetColorTemperatureAttr().Get(at)))
        if kind == "KarmaSkyDomeLight":
            sky = {name: prim.GetAttribute("inputs:" + name).Get(at)
                   for name in ("solar_azimuth", "solar_altitude")}
            light["sky_parameters"] = {name: round(float(value), 2)
                                       for name, value in sky.items() if value is not None}
        on.append(light)
    return on, off


def _obj_lights(unit: float) -> tuple[list, list]:
    """The same for the light objects of /obj."""
    on, off = [], []
    for node in headless_capture._objects():
        kind = headless_capture._kind(node)
        if kind not in headless_capture.LIGHT_TYPES:
            continue
        if not node.isObjectDisplayed() or not _lit(node):
            off.append(node.path())
            continue
        matrix = node.worldTransform()
        here = matrix.extractTranslates()
        token = node.parm("light_type").evalAsString() if node.parm("light_type") else ""
        light = {"path": node.path(), "kind": "environment" if kind == "envlight" else token or kind,
                 "intensity": float(node.evalParm("light_intensity"))
                 if node.parm("light_intensity") else 1.0,
                 "exposure": float(node.evalParm("light_exposure"))
                 if node.parm("light_exposure") else 0.0, "towards": None, "position": None}
        if token in ("distant", "sun"):
            vector = hou.Vector3(0.0, 0.0, -1.0).multiplyAsDir(matrix)
            light["towards"] = _normal((-vector[0], -vector[1], -vector[2]))
        elif kind != "envlight" and token != "geo":
            light["position"] = (here[0] * unit, here[1] * unit, here[2] * unit)
        if node.parm("light_colorr") is not None:
            light["colour"] = [round(float(node.evalParm("light_color" + channel)), 3)
                               for channel in "rgb"]
        on.append(light)
    return on, off


def _render_camera(context: str, stage, cameras: list) -> str | None:
    """The camera a render goes through, as the scene says it: on a stage the
    camera of its render settings, in /obj the camera of the only render
    node that names one."""
    paths = {camera["path"] for camera in cameras}
    if context == "solaris":
        from pxr import UsdRender
        prim = None
        named = stage.GetMetadata("renderSettingsPrimPath")
        if named:
            prim = stage.GetPrimAtPath(str(named))
        if not prim or not prim.IsA(UsdRender.Settings):
            prim = next((one for one in _walk(stage) if one.IsA(UsdRender.Settings)), None)
        targets = UsdRender.Settings(prim).GetCameraRel().GetTargets() if prim else []
        return str(targets[0]) if targets else None
    found = set()
    for net in (hou.node("/out"), hou.node("/stage")):
        for node in net.children() if net is not None else ():
            parm = node.parm("camera")
            if parm is not None and parm.evalAsString() in paths:
                found.add(parm.evalAsString())
    return next(iter(found)) if len(found) == 1 else None


def _capture_camera(context: str, cameras: list) -> str | None:
    """The camera a capture looks through: the viewport's when there is a
    window, else the one set_viewport_camera named, else the only one."""
    paths = [camera["path"] for camera in cameras]
    named = ""
    if hou.isUIAvailable():
        try:
            viewport = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer).curViewport()
            try:
                named = viewport.cameraPath()
            except Exception:
                camera = viewport.camera()
                named = camera.path() if camera is not None else ""
        except Exception:
            named = ""
    elif headless_capture.chosen_camera:
        named = (headless_capture._stage_camera(headless_capture.chosen_camera)
                 if context == "solaris" else headless_capture.chosen_camera)
    if named in paths:
        return named
    return paths[0] if len(paths) == 1 and not named else None


def _ground_under(caster, position) -> tuple | None:
    """What is straight under a point (metres): how far down, and its path.
    The nearest surface that faces up, else the nearest."""
    hits = sorted(caster.cast(position, (0.0, -1.0, 0.0), False)
                  + caster.cast(position, (0.0, -1.0, 0.0), False, own=True))
    for distance, up, path in hits:
        if up:
            return distance, path
    return (hits[0][0], hits[0][2]) if hits else None


def _elevation(towards, up) -> float:
    return math.degrees(math.asin(max(-1.0, min(1.0, sum(a * b for a, b in zip(towards, up))))))


def _towards(light: dict, reference):
    """The unit vector from the scene to a light: for a sun the reverse of
    its travel, for a lamp from `reference` (the subject's middle) to it."""
    if light["towards"] is not None:
        return light["towards"]
    if light["position"] is None or reference is None:
        return None
    offset = tuple(light["position"][i] - reference[i] for i in range(3))
    return _normal(offset) if sum(part * part for part in offset) > 1e-18 else None


def _where(angle: float) -> str:
    if angle == 90.0:
        return "the side"
    return "behind the camera" if angle < 90.0 else "in front of the camera"


def _shot_cameras_and_lights(context: str, unit_obj: float, stage) -> dict | None:
    if context == "solaris":
        from pxr import Usd, UsdGeom
        at = Usd.TimeCode(hou.frame())
        metres = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
        cameras = [_stage_camera(prim, at, metres) for prim in _walk(stage)
                   if prim.IsA(UsdGeom.Camera)]
        on, off = _stage_lights(stage, at, metres)
        up = Z_UP if UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.z else Y_UP
        return {"context": context, "cameras": cameras, "lights": on, "off": off, "up": up,
                "unit": metres}
    cameras = [_obj_camera(node, unit_obj) for node in headless_capture._objects()
               if headless_capture._kind(node) == "cam"]
    on, off = _obj_lights(unit_obj)
    return {"context": context, "cameras": cameras, "lights": on, "off": off, "up": Y_UP,
            "unit": unit_obj}


def _own_cameras(read: dict) -> list[dict]:
    """The scene's own cameras (not the rig's) as _stage_camera and
    _obj_camera read them."""
    if read["context"] == "solaris":
        from pxr import Usd
        stage, at = read["base"].stage(), Usd.TimeCode(hou.frame())
        return [_stage_camera(stage.GetPrimAtPath(path), at, read["unit"])
                for path in read["cameras"]]
    return [_obj_camera(hou.node(path), read["unit"]) for path in read["cameras"]]


def _given_camera(read: dict, path: str) -> dict:
    """The camera the caller named, read where it stands. It must be one of
    the scene's own: not a rig's, and not something that is not a camera."""
    own = {camera["path"]: camera for camera in _own_cameras(read)}
    if path in own:
        return own[path]
    rigs = path.startswith(RIG_PRIMS[2]) or (
        isinstance(hou.node(path), hou.ObjNode) and _is_rig(hou.node(path)))
    raise ValueError(
        f"{path} is " + ("a camera the look rig made, which a new call replaces: give the "
                         "scene's own" if rigs else "not a camera of the scene")
        + ". Cameras: " + (", ".join(sorted(own)) or "none") + ".")


def _own_camera(given: dict, part: dict, caster) -> dict:
    """The scene's camera in the form _plan works with: where it is and
    what it sees measured, nothing about it chosen. `part`: the framed
    part of the subject, as a shape."""
    position, forward = given["position"], given["forward"]
    target = (part["centre"][0], (part["low"] + part["high"]) / 2.0, part["centre"][1])
    radius = max(math.hypot(part["radius"], (part["high"] - part["low"]) / 2.0), 1e-4)
    distance = math.dist(position, target)
    lens = given["projection"] == "perspective" and given["focal_mm"] > 0.0
    fills, sharp = float("inf"), (0.0, float("inf"))
    if lens:
        fill = look_rig.frame_fill(position, forward, given["right"], given["up"],
                                   look_rig._columns(part), given["focal_mm"],
                                   given["aperture_mm"], given["aspect"])
        fills = fill["extent"]
        if given["fstop"] > 0.0 and given["focus_m"] > 0.0:
            sharp = look_rig.depth_of_field(
                given["focal_mm"], given["fstop"], given["focus_m"],
                look_rig.CONFUSION * given["aperture_mm"] / look_rig.SENSOR)
    under = _ground_under(caster, position)
    return {
        "position": position, "target": target, "forward": forward,
        "rotate": look_rig.aim(forward),
        "bearing": math.degrees(math.atan2(forward[0], -forward[2])) % 360.0,
        "focal": given["focal_mm"], "sensor": given["aperture_mm"], "aspect": given["aspect"],
        "fstop": given["fstop"], "focus": given["focus_m"], "distance": distance,
        "view_from": None, "height_above_ground": None if under is None else under[0],
        "ground_under_camera": None if under is None else position[1] - under[0],
        "fills": fills, "framing": "the scene's own camera: not moved, its lens not changed",
        "cut": False, "near": given["near_m"], "far": given["far_m"],
        "sharp_from": sharp[0], "sharp_to": sharp[1], "radius": radius}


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
    if plan["given"] is None:
        add("cam", "cam", {
            "t": _times(camera["position"], per_metre), "r": camera["rotate"],
            "focal": camera["focal"], "aperture": camera["sensor"], "res": RESOLUTION,
            "fstop": camera["fstop"], "focus": camera["focus"] * per_metre,
            "near": camera["near"] * per_metre, "far": camera["far"] * per_metre,
            "shutter": 0.5})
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
                distance_m=round(lamp["distance"], 3),
                position=[round(v, 3) for v in _times(lamp["position"], per_metre)])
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
        render_layers.add(node)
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
    if plan["given"] is None:
        add("camera", "cam", {
            "primpath": "/cameras/look_cam", "t": _times(camera["position"], per_metre),
            "r": camera["rotate"],
            "focalLength": camera["focal"], "horizontalAperture": camera["sensor"],
            "aspectratiox": 16.0, "aspectratioy": 9.0,
            "fStop": camera["fstop"], "focusDistance": camera["focus"] * per_metre,
            "clippingRange1": camera["near"] * per_metre,
            "clippingRange2": camera["far"] * per_metre,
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
                distance_m=round(lamp["distance"], 3),
                position=[round(v, 3) for v in _times(lamp["position"], per_metre)])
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
        middle = plan["scene"]["centre"]
        span = 2.2 * max(plan["scene"]["radius"], math.dist(camera["position"], middle))
        plan["haze_density"] = look_rig.haze_density(camera["distance"], span)
        add("karmafogbox", "haze", {
            "primpath": "/look/haze", "phase": 0.5,
            # Per metre, so per scene unit it is thinner on a stage in centimetres.
            "density": plan["haze_density"] * plan["unit"],
            "scale": span * per_metre,
            "t": tuple(value * per_metre for value in middle)})
    if not plan["settings"]:
        add("karmarendersettings", "render", {
            "camera": plan["given"]["path"] if plan["given"] else "/cameras/look_cam",
            "resolutionx": RESOLUTION[0],
            "enabledof": 1, "enablemblur": 1})
    if not made:                            # the scene's own camera, lights and settings are all there
        return
    for reader, index in readers:
        reader.setInput(index, made[-1])
    plan["readers"] = [reader.path() for reader, _ in readers]
    made[-1].setDisplayFlag(True)


###### workflow.setup_look_rig

EYE = 1.5                       # metres above the ground a view is checked from
OTHER_SUNS = (50.0, 70.0, 12.0)  # sun heights tried when the asked one is shaded


def _plan(read: dict, shot: str, lighting: str, view_from: float, sun_side: str,
          ground: str, given: dict | None = None) -> dict:
    """Work the shot out from what was read. Touches nothing.

    The subject is met as its shape (look_rig.shape): its outline seen from
    above, the circle round that, and the heights it lies between. Every
    place that is looked at is found from the middle of that circle, out
    towards a side counted from the view that was asked for. Nothing here
    reads the world's axes or where the world's floor is, so a scene that
    is moved, or turned together with the view asked for, gets the same
    shot. What the subject is (land to stand on, a thing indoors) is not
    worked out: the caller says it, with `ground` and `lighting`."""
    caster: _Caster = read["caster"]
    notes = read["notes"]
    whole, now = read["shape"], read["shape_now"]
    low, high = whole["low"], whole["high"]
    height = high - low
    middle = whole["centre"]
    land = ground == "subject"              # the caller says it is its own ground
    if given is not None:
        # The scene's own camera: the side it stands on, seen from the
        # subject, is the view everything else is counted from.
        view_from = math.degrees(math.atan2(given["position"][0] - middle[0],
                                            given["position"][2] - middle[1]))

    def out(turn: float, share: float = 1.0, beyond: float = 0.0):
        return look_rig.spot(whole, view_from + turn, share, beyond)

    # What the subject stands on: look down through it at five places, from
    # its top, for the other surface nearest its base. A boulder can be deep
    # in the ground, and a tower can go up through a canopy, which does not
    # hold it. Something in the subject's top quarter (a hat, a lid) holds it
    # only when it goes on beyond the subject, as ground does. What lies
    # under it with a gap between, however far (a deck, a valley floor, the
    # bottom of a backdrop), does not hold it: the subject hangs above that,
    # and the reply says above what. Whether that is a backdrop to look
    # through is the caller's to say.
    caster.through_subject = True
    slack = max(0.05 * height, 0.02)
    beyond = sum(
        any(low - slack <= level < high for level, _ in caster.below(x, z, high + 1e-3))
        for x, z in (out(turn, 1.0, max(0.4 * look_rig.reach(whole, view_from + turn), 0.5))
                     for turn in (0.0, 90.0, 180.0, 270.0)))
    embedded = beyond >= 3                  # other surfaces go on around it at its height
    ceiling = high - 0.02 * height if embedded else low + 0.75 * height
    spots = [middle] + [out(turn, 0.5) for turn in (45.0, 135.0, 225.0, 315.0)]
    gaps = []
    for x, z in spots:
        under = [surface for surface in caster.below(x, z, high + 1e-3)
                 if surface[0] <= ceiling]
        # Ground faces up. A surface seen from behind counts when no ground
        # holds the subject there (the floor of a room that is one shell).
        nearest = None
        for group in ([surface for surface in under if surface[1]], under):
            if group:
                nearest = min(group, key=lambda surface: abs(surface[0] - low))
                if low - nearest[0] <= slack:
                    break
        gaps.append(None if nearest is None else low - nearest[0])
    standing = "itself" if land else look_rig.stands_on(gaps, height)
    caster.through_subject = not land
    airborne = standing == "air"
    level = low                             # the level it stands on
    if standing == "ground":
        held = sorted(gap for gap in gaps if gap is not None and gap <= slack)
        level = max(low, low - held[len(held) // 2])
    add_ground = ground == "yes" or (ground == "auto" and standing == "nothing")
    ground_y = None
    if add_ground:
        # A hair under a floor that is already there, so the two do not
        # flicker. The subject's own floor counts only where it lies in the
        # very plane of its base (a town in one mesh has its streets there);
        # the inside of a mug or the top of a coin is no floor, and the
        # ground then meets the base exactly. A thing left out of the checks
        # still renders: one whose box begins or ends at the base, under the
        # subject, is taken for a floor there.
        flush = max(1e-4, 1e-5 * height)
        floored = standing in ("ground", "itself") or any(
            up and abs(found - low) <= flush
            for x, z in spots for found, up in caster.below(x, z, high + 1e-3, own=True))
        floored = floored or any(
            lo[0] <= middle[0] <= hi[0] and lo[2] <= middle[1] <= hi[2]
            and min(abs(lo[1] - level), abs(hi[1] - level)) <= max(flush, 1e-3)
            for lo, hi in read["ignored_boxes"])
        ground_y = level - (max(1e-3, 1e-3 * height) if floored else 0.0)

    # What shows: a subject sunk in the ground is framed from the ground up,
    # from the lowest ground under it (on a slope its downhill side shows).
    buried = 0.0
    if standing == "ground":
        buried = max(0.0, -max(gap for gap in gaps if gap is not None))
    shown = dict(whole, low=min(low + buried, high - 0.02 * height))
    chosen_shot = shot if shot != "auto" else look_rig.pick_shot(
        (now["length"], max(now["high"] - max(now["low"], shown["low"]), 1e-6), now["width"]))

    # What the camera must see: points inside the framed part of what shows.
    part, _ = look_rig.framed_shape(shown, chosen_shot, view_from)
    seen = look_rig.sight_points_in(part, view_from)
    top = read["scene_box"][1][1] + 1.0

    def ground_at(x: float, z: float):
        """The ground a camera at (x, z) stands on. On land that is the
        subject, its own top. Otherwise the surface at or under the level
        the subject stands on from which the subject is seen: not a roof or
        a deck over that spot, not a canopy, and not the inside of a solid.
        Where none sees it (a wall is in the way), the ground still."""
        if land:
            own = caster.below(x, z, top, own=True)
            if ground_y is not None:
                own.append((ground_y, True))
            heights = [surface[0] for surface in own if surface[1]] or [s[0] for s in own]
            return max(heights) if heights else None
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

    def place(side: float, **more):
        return look_rig.place_camera(None, None, chosen_shot, side, shape=shown,
                                     scene=read["scene"],
                                     ground_at=None if airborne else ground_at,
                                     airborne=airborne, **more)

    def hidden(camera: dict) -> bool:
        blocked = [caster.blocked(camera["position"], point) for point in seen]
        return blocked[0] or sum(blocked) * 2 >= len(seen)

    inside = False
    if given is not None:
        camera = _own_camera(given, part, caster)
    elif land:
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
                # The land met where the camera looks is what it looks at,
                # not something in the way: short of there by a hair or
                # less is all the way (as for what hides a subject).
                reach = tried["distance"]
                if clear is not None and clear < reach - max(1e-3, 1e-4 * reach):
                    reach = clear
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
            notes.append(f"From {view_from:g} degrees the view across the land is short (it "
                         "rises in front of the camera, or something stands there): the camera "
                         f"stands at {camera['view_from']:g} instead.")
    else:
        camera = place(view_from)
    if given is None and not land and hidden(camera):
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
            footprint = part["radius"]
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

    # What holds the subject up, and what is in the camera's way and over it,
    # by path: the caller knows what those things are, this tool does not.
    held_by = None
    if standing == "ground":
        # Of surfaces at one height (a floor, and the bottom of a case that
        # stands on it), the one that faces up holds it. Where the middle
        # of the subject hangs over nothing, whatever is nearest under it.
        resting = caster.resting(middle[0], middle[1], level, slack)
        if resting:
            held_by = min((not up, path) for up, path in resting)[1]
        else:
            under = [(abs((high + 1e-3 - distance) - level), path) for distance, _, path
                     in caster.cast((middle[0], high + 1e-3, middle[1]), (0.0, -1.0, 0.0), False)]
            held_by = min(under)[1] if under else None
    below = None                            # what it hangs above, and how far
    if standing == "air":
        under = [(low - (high + 1e-3 - distance), path) for distance, _, path
                 in caster.cast((middle[0], high + 1e-3, middle[1]), (0.0, -1.0, 0.0), False)]
        below = min([one for one in under if one[0] > slack], default=None)
    in_view = [] if land else [caster.blocker(camera["position"], point) for point in seen]
    # Which side of the subject's surfaces the camera looks at. A back side
    # renders dark in the capture; a sheet seen from under it, or a room
    # modelled from the outside seen from inside, shows only back sides.
    sides = [caster.side_met(camera["position"], point) for point in seen]
    behind = (sum(one is True for one in sides), sum(one is not None for one in sides))
    over = []
    for distance, _, path in caster.cast(camera["position"], (0.0, 1.0, 0.0), False):
        if path not in [one for one, _ in over]:
            over.append((path, distance))
    if land and over:
        notes.append(
            "Over the camera: " + ", ".join(f"{path} ({distance:.3g} m up)"
                                            for path, distance in over[:3])
            + ". The camera stands on the subject itself, under them. If one of those is "
            "water or ground the camera should stand on, name that one as the subject "
            "instead; if it only hides the view, try another view_from.")
    if any(in_view) and hidden(camera):
        notes.append("In the camera's way: " + ", ".join(_most(in_view)) + ". If they are part "
                     "of the subject (clothes, hair, a shell), name them with it; if they should "
                     "be looked through (glass, a guide), pass them in ignore.")

    # The light. On auto it is picked by the shot, and none is added to a
    # scene that has lights. The kind of light is never changed on what the
    # rays find: a sun that other geometry shades is tried from the other
    # side (when the side was left open), from higher up (over walls) and
    # from low down (under a deck), and if it reaches from nowhere it stays
    # as asked and the reply says what is in the way. Whether that makes the
    # place an interior is for the caller to say.
    chosen_light = look_rig.SHOTS[chosen_shot]["lighting"] if lighting == "auto" else lighting
    if read["lights"] and lighting == "auto":
        chosen_light = None                 # the scene is lit already: add no second key
    recipe = look_rig.LIGHTING[chosen_light] if chosen_light else None
    side = "left" if sun_side == "auto" else sun_side
    altitude = recipe["altitude"] if recipe else None
    light: dict = {}
    measured = not land and (caster.geos[False] is not None or caster.geos[True] is not None)
    sky = None
    if measured:
        rays = look_rig.sky_rays(start=view_from)   # turned with the view, as all else is
        sky = round(100.0 * sum(weight for point in seen for towards, weight in rays
                                if caster.free(point, towards) is None) / len(seen))
        light["sky_seen_percent"] = sky
    if recipe and recipe["angle"] is not None:
        name = "moon" if chosen_light == "night" else "sun"

        # sun_azimuth's plain form puts the sun on the camera's right.
        def azimuth(which: str) -> float:
            return look_rig.sun_azimuth(camera["bearing"], recipe["angle"],
                                        mirrored=which == "left")

        def shade(which: str, lift: float) -> list:
            """For each point the camera should see of the subject: the path
            of what stands between it and the sun, None where it is lit."""
            towards = look_rig.towards_sun(azimuth(which), lift)
            return [(found[0][2] if found else None)
                    for found in (caster.cast(point, towards) for point in seen)]

        def reaches(found: list) -> bool:
            return sum(path is None for path in found) * 2 > len(found)

        if measured:
            found = shade(side, altitude)
            if not reaches(found):
                sides = [side] + ([{"left": "right", "right": "left"}[side]]
                                  if sun_side == "auto" else [])
                lifts = [altitude] + [lift for lift in OTHER_SUNS if abs(lift - altitude) > 5.0]
                for lift, which in ((lift, which) for lift in lifts for which in sides):
                    tried = found if (which, lift) == (side, altitude) else shade(which, lift)
                    if reaches(tried):
                        notes.append(
                            f"Other geometry ({', '.join(_most(found))}) shades the subject "
                            f"from a {name} {altitude:g} degrees up on the {side}, so it stands "
                            f"{lift:g} degrees up on the {which}, from where it reaches it.")
                        side, altitude, found = which, lift, tried
                        break
                else:
                    notes.append(
                        f"From no side, high or low, does the {name} reach most of the "
                        f"subject (in the way: {', '.join(_most(found))}): it lights "
                        f"{sum(path is None for path in found)} of {len(found)} points of it, "
                        f"and {sky}% of the sky is open to it. The {name} was left as asked: "
                        "this tool does not decide whether the subject is indoors. If it is, "
                        "call again with lighting=\"studio\", or light the room through its "
                        "openings and with its own lamps. If what is in the way should let "
                        "light through (a sky dome, glass, leaves), pass its path in ignore; "
                        "if it is part of the subject (clothes), name it with the subject.")
            light[f"{name}_reaches"] = (f"{sum(path is None for path in found)} of "
                                        f"{len(found)} points of the subject")
            if any(found):
                light["shaded_by"] = _most(found)
        camera["sun_azimuth"] = azimuth(side)
    studio = []
    if chosen_light == "studio":
        for lamp in look_rig.studio_lights(camera, side):
            clear = caster.free(camera["target"], lamp["towards"])
            if clear is not None and clear < lamp["distance"] / 0.85:
                lamp = look_rig.move_light(lamp, clear * 0.85)    # inside the walls
            studio.append(lamp)
        # A lamp is a rectangle, and only its middle was kept clear of the
        # walls: where its corners are not, that is said.
        cut = []
        for lamp in studio:
            _, right, up = look_rig._basis(lamp["position"], lamp["centre"])
            half = lamp["size"] / 2.0
            corners = [tuple(lamp["position"][i] + half * (a * right[i] + b * up[i])
                             for i in range(3)) for a in (-1.0, 1.0) for b in (-1.0, 1.0)]
            if any(caster.blocked(lamp["position"], corner) for corner in corners):
                cut.append(lamp["name"])
        if cut:
            notes.append("The space is tight for the studio lamps: part of the "
                         + ", ".join(cut) + " rectangle" + ("s lie" if len(cut) > 1 else " lies")
                         + " in or behind other geometry (a wall, the floor). Make them "
                         "smaller or move them by hand.")
    # The key as the lighting playbooks count it from each camera the scene
    # has, so the caller sees what the choice of camera does to it.
    key_towards = None
    if recipe and recipe["angle"] is not None:
        key_towards = look_rig.towards_sun(camera["sun_azimuth"], altitude)
    elif chosen_light == "studio" and studio:
        key_towards = studio[0]["towards"]
    scene_cameras = []
    if key_towards is not None:
        for other in _own_cameras(read):
            measured = look_rig.light_off_axis(other["forward"], key_towards)
            scene_cameras.append({
                "path": other["path"], "chosen": given is not None and other["path"] == given["path"],
                "key_angle_from_camera_deg": None if measured["angle_from_camera_deg"] is None
                else round(measured["angle_from_camera_deg"], 1),
                "side_of_picture": measured["side_of_picture"]})
    return {
        "context": read["context"], "unit": read["unit"], "base": read.get("base"),
        "given": given, "scene_cameras": scene_cameras,
        "camera": camera, "shot": chosen_shot, "lighting": chosen_light,
        "ground_y": ground_y, "standing": standing, "held_by": held_by, "inside": inside,
        "below": below,
        "studio": studio, "sun_altitude": altitude,
        "light": light, "over_camera": over[:3],
        "from_behind": behind,
        "in_view": (sum(path is not None for path in in_view), len(in_view), _most(in_view)),
        "scene": read["scene"], "settings": read["settings"], "side": side,
        # By the lighting asked for alone, never by what the rays found.
        "haze": bool(recipe and recipe["haze"] and read["context"] == "solaris"),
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
    ignore: str = "",
    hold_path: Any = False,
    camera: str = "",
    **_: Any,
) -> dict[str, Any]:
    """Build the camera, light and ground a realistic shot starts from.

    It measures and reports; it does not decide what things are. Whether
    the subject is indoors, is land to stand on, moves, what is a sky dome,
    glass, clothing or water, is the caller's to say, with `lighting`,
    `ground`, `hold_path`, `subject` and `ignore`.

    What holds, and what does not: a scene moved, or turned about the up
    axis together with view_from, gets the same shot (to within the
    single-precision of its points, which far from the origin is
    millimetres). No frame but the current one is looked at unless
    hold_path is set. With no subject named, the subject is a guess. A
    subject whose size is exactly on the edge between two shots may get
    either. /obj is read whole, so its time grows with its polygons; a
    stage is read within the budgets at the top of this file. Things in
    `ignore` are left out of every check: the camera can end up inside one.
    Studio lamps are kept inside a room by their middles only: in a tight
    one their rectangles can reach into a wall or the floor, and the reply
    says which.

    The scene's own camera is never taken for the shot's: with none named in
    `camera` the rig adds its own, leaves the scene's alone, and the reply
    names each of the scene's cameras with the key's angle off its axis
    (counted as the lighting playbook counts it: 0 is light from behind the
    camera, 180 facing it) so the caller sees the choice. With `camera` the
    rig adds no camera: that one's position and lens are left as they are,
    the side it stands on is the view side, and the key, ground and render
    settings are made for it. The viewport and captures look through it.

    Args:
        subject: What the shot is about: object, subnet or SOP paths in /obj,
            or prim paths on the stage. Name it. Empty takes whatever stands
            on the ground, which is a guess.
        shot: "auto" (by the subject's size) or one of look_rig.SHOTS.
        lighting: "auto" (by the shot, or none when the scene has lights) or
            one of look_rig.LIGHTING, which adds lights whatever is there.
        view_from: The side the camera stands on, in degrees around the
            subject from the world's +Z, positive towards +X.
        sun_side: The side of the picture the key light comes from: "left",
            "right", or "auto": the left, or failing that wherever it
            reaches the subject.
        ground: "auto" adds a ground only when nothing is under the subject;
            "yes" and "no" decide it; "subject" says the subject is itself
            the ground (land, a set), so the camera stands on it and looks
            across it.
        context: "auto", "solaris" or "obj".
        ignore: Paths of things to leave out of every check (the ground,
            what hides the subject, what shades it): a sky dome, glass,
            a guide. They still render.
        hold_path: True looks at the subject over the frame range and holds
            its whole path, cooking it at up to FRAMES frames (at least two,
            whatever they cost). For keyframes and cached simulations.
        camera: The path of a camera the scene already has: an /obj `cam`
            node or a camera prim on the stage. view_from is then taken from
            where it stands and is not used.
    """
    if shot != "auto" and shot not in look_rig.SHOTS:
        raise ValueError(f"Unknown shot '{shot}'. One of: auto, {', '.join(look_rig.SHOTS)}.")
    if lighting != "auto" and lighting not in look_rig.LIGHTING:
        raise ValueError(
            f"Unknown lighting '{lighting}'. One of: auto, {', '.join(look_rig.LIGHTING)}.")
    if (ground not in ("auto", "yes", "no", "subject")
            or context not in ("auto", "solaris", "obj")):
        raise ValueError("ground is auto, yes, no or subject; context is auto, solaris or obj.")
    if sun_side not in ("auto", "left", "right"):
        raise ValueError("sun_side is auto, left or right.")
    try:
        view_from = float(view_from)
        if not math.isfinite(view_from):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("view_from is a number of degrees around the subject from the "
                         "world's +Z, positive towards +X.") from None
    if not isinstance(hold_path, bool):
        if str(hold_path).strip().lower() not in ("true", "false", "1", "0", "yes", "no", ""):
            raise ValueError("hold_path is true or false.")
        hold_path = str(hold_path).strip().lower() in ("true", "1", "yes")

    subject = " ".join(str(subject or "").replace(",", " ").split())
    ignore = " ".join(str(ignore or "").replace(",", " ").split())
    own = " ".join(str(camera or "").split())
    # Read and work everything out first: a call that cannot work changes nothing.
    stage_net = hou.node("/stage")
    base = _stage_base(stage_net) if stage_net is not None else None
    named = subject.replace(",", " ").split()
    if own and context == "auto":
        # A camera object is in /obj; anything else is a prim on the stage.
        context = "obj" if isinstance(hou.node(own), hou.ObjNode) else "solaris"
    if context == "auto" and named and all(
            path.startswith("/obj/") or isinstance(hou.node(path), (hou.ObjNode, hou.SopNode))
            for path in named):
        context = "obj"                     # the subject says which scene is meant
    read = (_read_stage(base, subject, ignore, hold_path)
            if base is not None and context != "obj" else None)
    if read is None:
        broken = (f" Its display node {base.path()} has errors and gives no stage: "
                  + "; ".join(base.errors())[:300] if base is not None and base.errors() else "")
        if context == "solaris":
            raise ValueError("The stage at /stage's display node holds no geometry to light."
                             + broken)
        read = _read_obj(subject, ignore, hold_path)
        if read is None:
            raise ValueError("Nothing is displayed in /stage or /obj to build a look rig for."
                             + broken)
    given = _given_camera(read, own) if own else None
    plan = _plan(read, shot, lighting, view_from, sun_side, ground, given)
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
    camera_path = given["path"] if given else "/cameras/look_cam" if solaris else next(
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

    def size_of(shape: dict):
        return (shape["length"], shape["high"] - shape["low"], shape["width"])

    per_metre = 1.0 / plan["unit"]
    height = camera["height_above_ground"]
    result: dict[str, Any] = {
        "context": plan["context"],
        "shot": plan["shot"],
        "lighting": plan["lighting"] or "none added: the scene's own lights are kept",
        "subject": read["subject_names"][:8],
        # Its length, its height and its width, whichever way it faces.
        "subject_size_m": rounded(size_of(read["shape_now"])),
        "subject_stands_on": {"ground": "a surface in the scene"
                              + (f": {plan['held_by']}" if plan["held_by"] else ""),
                              "itself": "itself: it was named as the ground",
                              "air": "nothing: it hangs " + (
                                  f"{plan['below'][0]:.3g} m above {plan['below'][1]}"
                                  if plan["below"] else "above what is under it"),
                              "nothing": "nothing: there is nothing under it"}[plan["standing"]],
        "camera": {
            "path": camera_path,
            "position": rounded(_times(camera["position"], per_metre)),
            **({"looks_along": rounded(camera["forward"]),
                "bearing_deg": round(camera["bearing"], 1)} if given else
               {"looks_at": rounded(_times(camera["target"], per_metre))}),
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
            **({"scene_camera": True} if given else
               {"shutter": "180 degrees (half a frame)"}),
        },
        "ground_added": plan["ground_y"] is not None,
        "lights": lights,
        "nodes": [node.path() for node in made],
    }
    if len(read["subject_names"]) > 8:
        result["subject_count"] = len(read["subject_names"])
    # What was measured, for the caller to judge: nothing here was acted on
    # beyond moving the camera and the sun to where they see the subject.
    if plan["light"]:
        result["light_on_subject"] = plan["light"]
    blocked, points, blockers = plan["in_view"]
    if blocked:
        result["view_of_subject"] = {"hidden": f"{blocked} of {points} points",
                                     "in_the_way": blockers}
    back, met = plan["from_behind"]
    if back:
        result.setdefault("view_of_subject", {})["from_behind"] = (
            f"{back} of {met} sight lines meet a surface on its back side")
    if plan["over_camera"]:
        result["over_camera"] = [{"path": path, "m_above": round(distance, 2)}
                                 for path, distance in plan["over_camera"]]
    if read["moving"]:
        result["subject_path_size_m"] = rounded(size_of(read["shape"]))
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
    if plan["scene_cameras"]:
        result["scene_cameras"] = plan["scene_cameras"]
    if solaris:
        if made:
            result["display_node"] = made[-1].path()
        result["haze_density_per_m"] = round(plan["haze_density"], 6)
        result["depth_of_field_and_motion_blur"] = (
            "left to the scene's own render settings" if read["settings"]
            else "on, in look_render")
    else:
        result["depth_of_field_and_motion_blur"] = (
            "f-stop, focus and shutter are set on the camera; turn both on in the render node")

    notes = list(read["notes"])
    if read["ignored"]:
        notes.append("Left out of every check as asked: " + ", ".join(read["ignored"][:8])
                     + ". They still render: one that casts shadows (a sky dome) still shades "
                     "the scene, so turn that off on it.")
    if read["kept_in"]:
        notes.append("Named in ignore but part of the subject, so not left out: "
                     + ", ".join(read["kept_in"][:8]) + ".")
    if (plan["shot"] in ("environment", "establishing") and plan["standing"] != "itself"
            and given is None):
        notes.append(f"The subject is {read['shape_now']['length']:.3g} m long and is framed "
                     "whole, from outside it. If it is land or a set to stand on, call again "
                     "with ground=\"subject\": the camera then stands on it and looks across it.")
    if read["guessed"]:
        notes.append("No subject was named, so it was guessed as: "
                     + ", ".join(read["subject_names"][:8])
                     + (" and more" if len(read["subject_names"]) > 8 else "")
                     + ". Name the subject to be sure the shot is about the right thing.")
    if read["moving"] and given is not None:
        notes.append(f"The subject moves over frames {read['moving'][0]:g} to "
                     f"{read['moving'][1]:g}: the ground and the light were worked out from its "
                     f"path, measured at {read['moving'][2]} frames of it.")
    elif read["moving"]:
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
    if given is not None:
        chosen = next((one for one in plan["scene_cameras"] if one["chosen"]), None)
        notes.append(
            f"{given['path']} is the scene's own camera: it was not moved and its lens was not "
            "changed; the rig's key, ground and render settings are made for it, and captures "
            "look through it."
            + (f" The key is {chosen['key_angle_from_camera_deg']:g} degrees off its axis"
               + (f", on the {chosen['side_of_picture']} of the picture"
                  if chosen["side_of_picture"] else "") + "." if chosen
               and chosen["key_angle_from_camera_deg"] is not None else ""))
    if [path for path in read["cameras"] if given is None or path != given["path"]]:
        others = [path for path in read["cameras"] if given is None or path != given["path"]]
        notes.append("The scene's own cameras are untouched: " + ", ".join(others[:8]) + ".")
    if given is None and plan["scene_cameras"]:
        notes.append(
            "The key was placed for the rig's own camera. Each of the scene's cameras sees it "
            "at: " + "; ".join(
                f"{one['path']} {one['key_angle_from_camera_deg']:g} degrees off its axis"
                + (f", on the {one['side_of_picture']}" if one["side_of_picture"] else "")
                for one in plan["scene_cameras"][:8]
                if one["key_angle_from_camera_deg"] is not None)
            + " (0 is light from behind the camera, 180 facing it). If one of them is the "
            "shot's camera, call again with camera=<its path>: the rig then adds no camera "
            "and lights for that one.")
    if read["settings"]:
        notes.append("The stage has render settings (" + ", ".join(read["settings"][:4])
                     + "), left as they are: set their camera to "
                     + (given["path"] if given else "/cameras/look_cam")
                     + " to render through "
                     + ("it." if given else "the rig's camera."))
    if plan["readers"]:
        notes.append("Nodes that read from " + plan["base"].path() + " now read from the rig's "
                     "last node, so they get its camera and lights (check them for lights "
                     "of their own, which add to the rig's): "
                     + ", ".join(plan["readers"][:6]) + ".")
    if back * 2 > met:
        notes.append(
            f"The camera sees the subject from behind: {back} of {met} sight lines meet a "
            "surface on its back side (the surface faces away from the camera, as a sheet does "
            "seen from under it). The capture shows a back side dark. The camera is "
            f"{round(float(camera['position'][1] - read['shape_now']['low']), 2)} m "
            "above the subject's lowest point, and the subject is "
            f"{round(read['shape_now']['high'] - read['shape_now']['low'], 2)} m "
            "high. Turn the surface's normals, "
            + ("move the camera" if given else "change view_from")
            + ", or, if it is land to stand on, call again with ground=\"subject\".")
    if plan["standing"] == "air" and plan["ground_y"] is None:
        notes.append("The subject hangs above what is under it: no ground was added"
                     + ("" if given else ", and the camera is level with it rather than at "
                        "eye height")
                     + ". If what is under it is a backdrop, pass that in ignore; if the "
                     "subject should stand, pass ground=\"yes\".")
    if plan["standing"] == "nothing" and plan["ground_y"] is not None:
        notes.append("Nothing is under the subject, so a ground was laid at its base; pass "
                     "ground=\"no\" if it flies.")
    if recipe and recipe["haze"] and not solaris:
        notes.append("No haze in /obj: add a uniform volume, or build on a stage.")
    if height is None and plan["standing"] != "air":
        notes.append("There is no ground under the camera.")
    notes.append(
        "A starting point measured from the subject, not a finished look: "
        + ("the camera is the scene's own, so its framing is yours to judge"
           if given else "the camera looks across the land at its middle"
           if plan["standing"] == "itself" else "the subject is centred")
        + (", so reframe for composition. " if not given else ". ")
        + "Capture with look on, then change what the shot "
        "needs on these nodes (sun height and side, exposure in stops, lens, camera side); "
        "calling this again replaces the rig. After a change to a light or the lens, "
        "check_shot measures the angles and the lens again.")
    result["note"] = " ".join(notes)
    return result


register_handler("workflow.setup_look_rig", _setup_look_rig)


###### workflow.check_shot

def _lens_sentence(camera: dict, lens: dict) -> str:
    if lens["projection"] != "perspective":
        return f"{camera['path']}: an {lens['projection']} camera, so a lens length does not apply."
    stop = (f"f/{camera['fstop']:g}" if camera["fstop"] > 0
            else "f-stop 0 (no depth of field)")
    return (f"{camera['path']}: {lens['focal_mm']:g} mm lens on a {lens['aperture_mm']:g} mm "
            f"sensor, {lens['full_frame_focal_mm']:.0f} mm on full frame, "
            f"{lens['horizontal_fov_deg']:.0f} degrees across, {stop}, focused at "
            f"{lens['focus_distance_m']:.3g} m.")


def _stands_sentence(camera: dict, stands: dict) -> str:
    parts = []
    if stands.get("height_above_ground_m") is not None:
        parts.append(f"stands {stands['height_above_ground_m']:.3g} m above "
                     f"{stands['ground']}")
    elif stands.get("ground_measured"):
        parts.append("has no surface under it")
    if stands.get("distance_to_subject_m") is not None:
        text = f"is {stands['distance_to_subject_m']:.3g} m from the subject's middle"
        if stands.get("subject_fills_frame") is None:
            text += ", which is behind it or partly behind it"
        else:
            text += f", which fills {stands['subject_fills_frame']:.2f} of the frame (1 is an edge)"
            text += " and goes past the frame edge" if stands["cut_by_frame"] else ""
        if "focus_minus_distance_m" in stands:
            gap = stands["focus_minus_distance_m"]
            text += ("; the focus is on that" if gap == 0 else
                     f"; the focus is {abs(gap):.3g} m " + ("beyond" if gap > 0 else "short of")
                     + " that")
        parts.append(text)
    return f"{camera['path']}: " + ", ".join(parts) + "." if parts else ""


def _check_shot(
    *,
    subject: str = "",
    ignore: str = "",
    context: str = "auto",
    **_: Any,
) -> dict[str, Any]:
    """Measure the shot as it stands: every camera, every light that is on.

    It measures and reports; it does not decide what is good. It changes
    nothing in the scene (a probe object is made and removed while the
    subject is read, with undo off, so the file shows no trace of it).

    For each camera: the lens (focal length, horizontal aperture, the focal
    length on a 36 mm sensor, the angle across, f-stop, focus), where it
    stands (height above the surface under it, distance to the subject's
    middle, the share of the frame the subject fills and whether the frame
    edge cuts it, the focus against that distance, the depth of field) and,
    for each light, the angle off the camera's axis counted as the lighting
    playbooks count it: 0 is light from straight behind the camera, 90 from
    the side, 180 facing the camera, measured round the up axis, with the
    side of the picture it comes from and its height above the horizon. It
    also says which camera captures look through and which a render does.

    What holds, and what does not: a sun is measured by the way it travels;
    a lamp (rect, disk, sphere, point) by where it stands against the
    subject's middle, so with no subject it has no angle; a dome, sky or
    environment light shines from every side and has none, and a Karma
    physical sky is read through the sun prim it makes (its Solar Azimuth is
    a compass bearing and is not this angle). A light's `stops` is its
    intensity and exposure alone, from an intensity of 1: an area light's
    size, any distance, and what a sky makes of its own sun are not in it, so
    compare lights of one kind. The frame is the camera's aperture ratio,
    not the render node's resolution. The viewport's camera is read only
    where a window is open. Only the current frame, and a Y-up stage for the
    subject (cameras and lights are measured on a Z-up one too).

    Args:
        subject: What the shot is about: object, subnet or SOP paths in /obj,
            or prim paths on the stage, as for setup_look_rig. Empty reads
            what stands on the ground, which is a guess and says so.
        ignore: Paths left out of the subject's surroundings (a sky dome,
            glass), as for setup_look_rig.
        context: "auto", "solaris" or "obj".
    """
    if context not in ("auto", "solaris", "obj"):
        raise ValueError("context is auto, solaris or obj.")
    subject = " ".join(str(subject or "").replace(",", " ").split())
    ignore = " ".join(str(ignore or "").replace(",", " ").split())
    named = subject.split()
    stage_net = hou.node("/stage")
    display = stage_net.displayNode() if stage_net is not None else None
    stage = None
    if display is not None:
        try:
            stage = display.stage()
        except Exception:
            stage = None
    if context == "auto" and named and all(
            path.startswith("/obj/") or isinstance(hou.node(path), (hou.ObjNode, hou.SopNode))
            for path in named):
        context = "obj"                     # the subject says which scene is meant
    unit_obj = 1.0 / (hou.scaleFromMKS("m1") or 1.0)
    found = None
    if context != "obj" and stage is not None:
        found = _shot_cameras_and_lights("solaris", unit_obj, stage)
        if context == "auto" and not (found["cameras"] or found["lights"]):
            found = None                    # an empty stage: the scene is in /obj
    if found is None:
        if context == "solaris":
            raise ValueError("The display node of /stage gives no stage to measure.")
        found = _shot_cameras_and_lights("obj", unit_obj, None)
    cameras, lights, up = found["cameras"], found["lights"], found["up"]
    if not cameras and not lights:
        raise ValueError("There is no camera and no light in /stage or /obj to measure.")
    solaris = found["context"] == "solaris"

    notes: list[str] = []
    read = None
    if solaris and up != Y_UP:
        notes.append("The stage is Z-up: the subject was not read, so no distance, framing or "
                     "ground is measured. Cameras and lights are.")
    else:
        read = (_read_stage(display, subject, ignore, False, keep_rig=True) if solaris
                else _read_obj(subject, ignore, False))
    middle = columns = caster = None
    if read is not None:
        middle = _eye(read["shape"])
        columns = look_rig._columns(read["shape"])
        caster = read["caster"]
        # What it says of the time it was read at is said once, below.
        notes += [one for one in read["notes"]
                  if one != ANIMATED.format(frame=hou.frame(), frames=FRAMES)]
        if ANIMATED.format(frame=hou.frame(), frames=FRAMES) in read["notes"]:
            notes.append(f"The scene changes with time: all of this is measured at frame "
                         f"{hou.frame():g}.")
        if read["guessed"]:
            notes.append("No subject was named, so it was read as: "
                         + ", ".join(read["subject_names"][:8])
                         + (" and more" if len(read["subject_names"]) > 8 else "")
                         + ". Name the subject to measure the shot's own.")
    elif not (solaris and up != Y_UP):
        notes.append("Nothing in the scene shows geometry, so there is no subject to measure "
                     "against: no distance, framing, ground, or angle for a lamp.")

    captures = _capture_camera(found["context"], cameras)
    renders = _render_camera(found["context"], stage, cameras)
    result: dict[str, Any] = {
        "context": found["context"], "capture_camera": captures, "render_camera": renders,
        "cameras": [], "lights": [], "lights_off": found["off"],
    }
    if read is not None:
        shape = read["shape_now"]
        result["subject"] = {"paths": read["subject_names"][:8], "guessed": read["guessed"],
                             "middle_m": [round(v, 3) for v in middle],
                             "size_m": [round(float(v), 3) for v in (
                                 shape["length"], shape["high"] - shape["low"], shape["width"])]}
    if found["unit"] != 1.0:
        result["scene_units"] = (f"1 unit is {found['unit']:g} m: every _m field is in metres")

    # The lights, one entry each.
    for light in lights:
        towards = _towards(light, middle)
        entry = {"path": light["path"], "kind": light["kind"],
                 "intensity": round(light["intensity"], 4),
                 "exposure": round(light["exposure"], 3),
                 "stops": None if look_rig.light_stops(light["intensity"], light["exposure"])
                 is None else round(look_rig.light_stops(light["intensity"], light["exposure"]), 2)}
        for key in ("colour", "temperature_k", "sky_parameters"):
            if key in light:
                entry[key] = light[key]
        if towards is not None:
            entry["elevation_deg"] = round(_elevation(towards, up), 1)
        elif light["towards"] is None and light["position"] is None:
            entry["direction"] = "shines from every side: no angle"
        else:
            entry["direction"] = "a lamp: its angle needs a subject to measure from"
        result["lights"].append(entry)

    # The cameras.
    for camera in cameras:
        perspective = camera["projection"] == "perspective" and camera["focal_mm"] > 0
        lens = {"projection": camera["projection"],
                "clip_near_far_m": [round(camera["near_m"], 4), round(camera["far_m"], 1)]}
        if perspective:
            lens.update({
                "focal_mm": round(camera["focal_mm"], 3),
                "aperture_mm": round(camera["aperture_mm"], 3),
                "full_frame_focal_mm": round(look_rig.full_frame_focal(
                    camera["focal_mm"], camera["aperture_mm"]), 1),
                "horizontal_fov_deg": round(look_rig.field_of_view(
                    camera["focal_mm"], camera["aperture_mm"]), 1),
                "fstop": round(camera["fstop"], 3),
                "focus_distance_m": round(camera["focus_m"], 3)})
        forward = camera["forward"]
        entry = {"path": camera["path"], "captures_through": camera["path"] == captures,
                 "renders_through": camera["path"] == renders, "lens": lens,
                 "position_m": [round(v, 3) for v in camera["position"]],
                 "pitch_deg": round(_elevation(forward, up), 1)}
        if up == Y_UP:
            # A compass bearing, north along -Z, as the physical sky counts.
            entry["bearing_deg"] = round(math.degrees(math.atan2(forward[0], -forward[2])) % 360.0, 1)
        stands: dict[str, Any] = {}
        if caster is not None:
            under = _ground_under(caster, camera["position"])
            stands["ground_measured"] = True
            stands["height_above_ground_m"] = None if under is None else round(under[0], 3)
            stands["ground"] = None if under is None else under[1]
            offset = tuple(middle[i] - camera["position"][i] for i in range(3))
            stands["distance_to_subject_m"] = round(math.sqrt(sum(v * v for v in offset)), 3)
            if perspective:
                fill = look_rig.frame_fill(
                    camera["position"], forward, camera["right"], camera["up"],
                    columns, camera["focal_mm"], camera["aperture_mm"], camera["aspect"])
                behind = math.isinf(fill["extent"])
                stands["subject_fills_frame"] = None if behind else round(fill["extent"], 3)
                stands["subject_spans_frame"] = None if behind else {
                    "width": round(fill["width"], 3), "height": round(fill["height"], 3)}
                stands["cut_by_frame"] = behind or fill["extent"] > 1.0
                stands["subject_depth_m"] = [round(fill["near"], 3), round(fill["far"], 3)]
                stands["focus_minus_distance_m"] = round(
                    camera["focus_m"] - stands["distance_to_subject_m"], 3) + 0.0
                if camera["fstop"] > 0 and camera["focus_m"] > 0:
                    near, far = look_rig.depth_of_field(
                        camera["focal_mm"], camera["fstop"], camera["focus_m"],
                        look_rig.CONFUSION * camera["aperture_mm"] / look_rig.SENSOR)
                    stands["sharp_from_to_m"] = [round(near, 3), "infinity" if math.isinf(far)
                                                 else round(far, 3)]
        entry["stands"] = stands
        entry["lights"] = []
        for light, told in zip(lights, result["lights"]):
            towards = _towards(light, middle)
            if towards is None:
                continue
            measured = look_rig.light_off_axis(forward, towards, up)
            entry["lights"].append({
                "light": light["path"],
                "angle_from_camera_deg": None if measured["angle_from_camera_deg"] is None
                else round(measured["angle_from_camera_deg"], 1),
                "side_of_picture": measured["side_of_picture"],
                "elevation_deg": round(measured["elevation_deg"], 1)})
        result["cameras"].append(entry)
        notes.append(_lens_sentence(camera, lens))
        said = _stands_sentence(camera, stands)
        if said:
            notes.append(said)
        for one in entry["lights"][:8]:
            if one["angle_from_camera_deg"] is None:
                notes.append(f"{camera['path']}: {one['light']} points along the vertical or "
                             "the camera does, so it has no angle round the up axis.")
                continue
            angle = one["angle_from_camera_deg"]
            side = ("" if one["side_of_picture"] == "centre"
                    else f" on the {one['side_of_picture']}")
            lift = one["elevation_deg"]
            notes.append(
                f"{camera['path']}: {one['light']} comes from {_where(angle)}{side}, "
                f"{angle:.0f} degrees off the axis, {abs(lift):.0f} degrees "
                f"{'up' if lift >= 0 else 'down'}.")
        if len(entry["lights"]) > 8:
            notes.append(f"{camera['path']}: {len(entry['lights']) - 8} more lights are in "
                         "the reply.")

    # Which camera captures and renders use, and how the lights stand against each other.
    if len(cameras) > 1 or captures or renders:
        notes.append(
            "Captures look through " + (captures or "no camera that is named (set_viewport_camera "
                                        "names one)")
            + "; a render goes through " + (renders or "no camera the scene names") + ".")
    sources = [(entry, light) for entry, light in zip(result["lights"], lights)
               if entry["stops"] is not None and light["kind"] not in
               ("dome", "sky dome", "environment", "portal")]
    if len(sources) > 1:
        sources.sort(key=lambda pair: -pair[0]["stops"])
        top = sources[0][0]
        notes.append(
            f"{top['path']} has the highest intensity with exposure (stop {top['stops']:g}): "
            + ", ".join(f"{entry['path']} is {top['stops'] - entry['stops']:.2f} stops under it"
                        for entry, _ in sources[1:5])
            + ". That is the two numbers on the light, not what falls on the subject.")
    for entry in result["lights"]:
        if entry["kind"] == "sky dome" and "sky_parameters" in entry:
            notes.append(f"{entry['path']}: Solar Azimuth {entry['sky_parameters'].get('solar_azimuth')}"
                         " is a compass bearing, not an angle off a camera's axis; the angles above "
                         "are measured from its sun prim.")
            break
    if found["off"]:
        notes.append("Lights that are hidden or give none, not measured: "
                     + ", ".join(found["off"][:8]) + ".")
    if not cameras:
        notes.append("There is no camera in the scene.")
    if not lights:
        notes.append("There is no light on.")
    result["notes"] = notes
    return result


register_handler("workflow.check_shot", _check_shot)


###### workflow.capture_views: shading modes, a contact sheet of directions, a frame strip

def _capture_views(
    output_path: str,
    views: str = "",
    shading: str = "shaded",
    frames: str = "",
    frame_count: int = 0,
    columns: int = 0,
    pane_name: str | None = None,
) -> dict:
    """See look_views.capture_views. `pane_name` is accepted and ignored: these
    pictures are renders of what is displayed, not of a pane."""
    from houdini_copilot_bridge import look_views
    return look_views.capture_views(output_path, views, shading, frames, frame_count, columns)


register_handler("workflow.capture_views", _capture_views)
