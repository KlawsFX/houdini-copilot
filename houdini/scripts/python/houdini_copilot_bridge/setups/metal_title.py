"""Metal letters that catch light like a film title.

The letters are built in one Python SOP: the font's outlines are simplified
(tiny curve steps make the round edge grow spikes), moved inward with exact
mitres, the sharp tips of holes are turned in an arc, and the edge is rounded
in rings. Flat faces stay flat (their normals face forward), so strip lights
in the camera's mirror direction slide across them as clean bands.
"""

from __future__ import annotations

from . import common

CODE = r'''import numpy as np

node = hou.pwd()
geo = node.geometry()
width = node.evalParm("width")
depth = node.evalParm("depth")
round_ = node.evalParm("edge")
rings = node.evalParm("rings")

outlines = geo.freeze()
box = outlines.boundingBox()
scale = width / max(box.sizevec()[0], 1e-9)
centre = np.array(box.center())[:2]


def slim(P, tol):
    """Douglas-Peucker on a closed outline."""
    first = int(np.argmax(np.linalg.norm(P - P.mean(0), axis=1)))
    P = np.roll(P, -first, 0)
    far = int(np.argmax(np.linalg.norm(P - P[0], axis=1)))
    count = len(P)
    closed = np.r_[P, P[:1]]
    keep, todo = {0, far}, [(0, far), (far, count)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        line = closed[b] - closed[a]
        rest = closed[a + 1:b] - closed[a]
        off = np.abs(rest[:, 0] * line[1] - rest[:, 1] * line[0]) / max(np.hypot(*line), 1e-9)
        k = int(np.argmax(off))
        if off[k] > tol:
            keep.add(a + 1 + k)
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return P[sorted(keep)]


def edges(P):
    e = np.roll(P, -1, 0) - P
    e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-12)
    return e, np.c_[-e[:, 1], e[:, 0]]


def mitre(P):
    _, n = edges(P)
    m = np.roll(n, 1, 0)
    return (n + m) / np.maximum(1 + (n * m).sum(1, keepdims=True), 0.08)


def round_tips(P, M, limit=1.25):
    """A sharp corner of a hole has a long mitre that pokes through the top of
    the letter and fills the hole: turn the edge round it in an arc instead."""
    e, n = edges(P)
    m = np.roll(n, 1, 0)
    points, moves = [], []
    for i in range(len(P)):
        turn = float(np.roll(e, 1, 0)[i] @ np.array((e[i, 1], -e[i, 0])))
        if np.hypot(*M[i]) > limit and turn < 0:
            start = np.arctan2(m[i, 1], m[i, 0])
            sweep = (np.arctan2(n[i, 1], n[i, 0]) - start + np.pi) % (2 * np.pi) - np.pi
            for u in np.linspace(0, 1, 13):
                points.append(P[i])
                moves.append((np.cos(start + sweep * u), np.sin(start + sweep * u)))
        else:
            points.append(P[i])
            moves.append(M[i])
    return np.array(points), np.array(moves)


def inset(P, M, r):
    """The outline moved r into the letter. Points that come too close to
    another side sit on the nearest good corner's point."""
    Q = P + M * r
    if r <= 0:
        return Q
    A, d = P, np.roll(P, -1, 0) - P
    t = np.clip(((Q[:, None] - A) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-18), 0, 1)
    near = np.sqrt((((A + t[..., None] * d) - Q[:, None]) ** 2).sum(-1)).min(1)
    good = np.nonzero(near > r * 0.985)[0]
    if not len(good):
        return Q
    n = len(P)
    gap = np.abs(np.arange(n)[:, None] - good)
    return Q[good[np.argmin(np.minimum(gap, n - gap), 1)]]


contours = []
for prim in outlines.prims():
    P = np.array([tuple(v.point().position()) for v in prim.vertices()])[:, :2]
    if len(P) < 3:
        continue
    P = slim((P - centre) * scale, max(width, 0.4) * 1.5e-5)
    x, y = P.T
    area = 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
    contours.append((P, area))
if not contours:
    raise hou.NodeError("The text gave no outlines")
# All material on the left of every contour: outlines counter-clockwise, holes clockwise.
sign = np.sign(max(contours, key=lambda c: abs(c[1]))[1])
contours = [(P[::-1] if sign < 0 else P, a * sign) for P, a in contours]


def ring(target, A, B, za, zb):
    n = len(A)
    pts = target.createPoints([hou.Vector3(float(a), float(b), za) for a, b in A]
                              + [hou.Vector3(float(a), float(b), zb) for a, b in B])
    for i in range(n):
        face = target.createPolygon()
        for q in (n + i, n + (i + 1) % n, (i + 1) % n, i):
            face.addVertex(pts[q])


def cap(target, loops, z, front):
    for P in loops:
        P = P[::-1] if front else P
        face = target.createPolygon()
        for point in target.createPoints([hou.Vector3(float(a), float(b), z) for a, b in P]):
            face.addVertex(point)


angles = np.linspace(0, np.pi / 2, rings + 1)
R = max(min(round_, depth * 0.45), 0.0)
face, edge, side, back = (hou.Geometry() for _ in range(4))
front_loops, back_loops = [], []
for P, area in contours:
    M = mitre(P)
    if area < 0:
        P, M = round_tips(P, M)
    front_loops.append(inset(P, M, R))
    back_loops.append(P)
    ring(side, P, P, -depth, -R if R else 0.0)
    for i in range(rings if R else 0):
        ring(edge, inset(P, M, R * (1 - np.cos(angles[i]))),
             inset(P, M, R * (1 - np.cos(angles[i + 1]))),
             R * float(np.sin(angles[i]) - 1), R * float(np.sin(angles[i + 1]) - 1))
cap(face, front_loops, 0.0, True)
cap(back, back_loops, -depth, False)

verb = hou.sopNodeTypeCategory().nodeVerb


def run(name, source, **parms):
    v = verb(name)
    v.setParms(parms)
    out = hou.Geometry()
    v.execute(out, [source])
    return out


if any(area < 0 for _, area in contours):
    face, back = run("hole", face), run("hole", back)
geo.clear()
for name, part, cusp in (("face", face, 20.0), ("edge", edge, 50.0),
                         ("side", side, 40.0), ("back", back, 20.0)):
    if not part.prims():
        continue
    if part.points():
        part = run("fuse::2.0", part, tol3d=1e-6)
    part = run("divide", part)
    part = run("normal", part, type=1, cuspangle=cusp)
    if name in ("face", "back"):
        flat = (0.0, 0.0, 1.0 if name == "face" else -1.0)
        part.setVertexFloatAttribValues(
            "N", flat * (len(part.vertexFloatAttribValues("N")) // 3))
    group = part.createPrimGroup(name)
    group.add(part.prims())
    geo.merge(part)

# One closed solid per letter: the parts share their border points.
welded = run("fuse::2.0", geo, tol3d=1e-5, recomputenml=0)
geo.clear()
geo.merge(welded)
P = np.array(geo.pointFloatAttribValues("P")).reshape(-1, 3)
if not geo.findPointAttrib("uv"):
    geo.addAttrib(hou.attribType.Point, "uv", (0.0, 0.0, 0.0))
uv = np.c_[P[:, :2] / max(width, 1e-9) + 0.5, np.zeros(len(P))]
geo.setPointFloatAttribValues("uv", uv.ravel().tolist())
'''


def build(text: str = "TITLE", font: str = "", width: float = 4.0,
          depth: float = 0.25, edge: float = 0.016, metal: str = "silver",
          roughness: float = 0.12, floor: bool = True, sweep: bool = True,
          name: str = "metal_title", stage: bool = True) -> dict:
    if not text.strip():
        raise ValueError("Give the title text.")
    if metal not in common.METALS:
        raise ValueError(f"metal is one of: {', '.join(common.METALS)}")
    geo = common.new_geo(name)
    letters = common.add(geo, "font", "text")
    letters.parm("text").set(text)
    if font:
        letters.parm("file").set(font)
    # Contours as separate outlines: the Python node cuts the holes itself.
    for parm in ("hole", "holefaces"):
        if letters.parm(parm):
            letters.parm(parm).set(0)
    if letters.parm("lod"):
        letters.parm("lod").set(6)
    solid = common.python_sop(geo, "solid_letters", CODE, letters, spec=[
        ("width", "Width (m)", float(width), 0.1, 20.0),
        ("depth", "Depth (m)", float(depth), 0.01, 2.0),
        ("edge", "Round Edge (m)", float(edge), 0.0, 0.2),
        ("rings", "Edge Rings", 10, 1, 24),
    ])
    out = common.add(geo, "null", "OUT", solid)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": solid.path(), "text": text,
              "frames": [1, 72],
              "check": "the letters are closed solids with normals of their own: "
                       "nothing to weld or clean"}
    if not stage:
        return result

    shot = common.Shot(name)
    shot.geometry(out, "title")
    colour = common.METALS[metal]
    metal_shader = shot.material("metal", f"/{name}/title", base=1.0, base_colorr=colour[0],
                                 base_colorg=colour[1], base_colorb=colour[2], metalness=1.0)
    common.vary(metal_shader, "specular_roughness", roughness * 0.6, roughness * 1.7,
                size=width * 0.08)
    tall = out.geometry().boundingBox().sizevec()[1]
    if floor:
        ground = common.add(geo, "grid", "floor", sizex=width * 6.0, sizey=width * 6.0)
        ground.parm("ty").set(-tall * 0.5 - 0.005)
        shot.geometry(ground, "floor")
        ground_shader = shot.material("polished", f"/{name}/floor", base=0.6,
                                      base_colorr=0.012, base_colorg=0.012,
                                      base_colorb=0.014,
                                      specular=0.3)
        common.vary(ground_shader, "specular_roughness", 0.04, 0.28, size=width * 0.2)
    shot.assign()
    # The camera looks straight at the faces, so what they mirror sits on the
    # camera's side, inside a small area: brighter above than below, with a
    # thin hot line, gives the faces their bands.
    distance = width * 1.75
    shot.camera((0.0, 0.0, distance), focal=50.0)
    origin = (0.0, 0.0, 0.0)
    near = distance * 0.8
    reach = tall * 0.5 * (1.0 + near / distance)

    def panel(label, y, height, radiance, colour=(1.0, 1.0, 1.0)):
        shot.area_light(label, (0.0, y * reach, near), (0.0, y * reach, 0.0),
                        width * 2.2, height * reach, radiance, colour)

    panel("panel_high", 1.0, 1.7, 0.55, (0.96, 0.98, 1.0))
    panel("panel_low", -1.0, 1.7, 0.06, (0.8, 0.86, 1.0))
    panel("line_high", 0.3, 0.12, 2.2)
    panel("line_low", -0.75, 0.06, 0.8, (1.0, 0.86, 0.7))
    shot.area_light("strip_side", (width * 0.9, width * 0.1, distance * 0.3), origin,
                    width * 0.06, width * 0.6, 4.0, (1.0, 0.82, 0.62))
    shot.area_light("rim", (0.0, width * 0.35, -width * 0.6), origin,
                    width * 2.5, width * 0.08, 5.0, (0.85, 0.93, 1.0))
    if sweep:
        bar = shot.area_light("sweep", (0.0, 0.0, near * 0.98), origin,
                              reach * 0.25, reach * 4.0, 1.8, (1.0, 0.93, 0.8))
        bar.parm("tx").setExpression(f"fit($F, 1, 72, {-width * 1.2}, {width * 1.2})")
        bar.parm("rz").set(24.0)
    shot.karma()
    result.update(shot.finish())
    return result
