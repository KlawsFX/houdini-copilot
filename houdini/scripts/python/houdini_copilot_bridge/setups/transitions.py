"""Transitions from one picture to the next, rendered in Karma.

The pictures are shown as light (emission only), so the first frame is exactly
picture A and the last exactly picture B: they cut into a film without a jump.

- block_flip: the picture becomes a wall of blocks that turn over in a wave,
  like a departure board. Bevels and edge glow only while a block moves.
- dust_transition: picture A breaks into grains that blow away along strands,
  and picture B arrives as grains from the other side and settles.
"""

from __future__ import annotations

import os
import struct
import zlib

import hou

from . import common

WIDE, HIGH = 3.2, 1.8  # the pictures, in metres


def _write_png(path: str, width: int, height: int, rows: list) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    with open(path, "wb") as out:
        out.write(b"\x89PNG\r\n\x1a\n"
                  + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                  + chunk(b"IDAT", zlib.compress(raw))
                  + chunk(b"IEND", b""))


def _stand_in(letter: str) -> str:
    """A small picture written beside the scene, so a fresh scene has one."""
    path = common.scene_folder("tex") + f"/standin_{letter}.png"
    width, height = 320, 180
    rows = []
    for y in range(height):
        row = []
        for x in range(width):
            u, v = x / width, y / height
            ring = ((u - 0.5) * 1.78) ** 2 + (v - 0.5) ** 2 < 0.09
            if letter == "a":
                colour = (235, 190, 90) if ring else (int(20 + 60 * u), 40, int(90 + 90 * v))
            else:
                colour = (90, 210, 220) if ring else (int(110 - 80 * v), int(20 + 50 * u), 30)
            row.extend(colour)
        rows.append(row)
    _write_png(path, width, height, rows)
    return path


def _pictures(picture_a: str, picture_b: str) -> tuple:
    for path in (picture_a, picture_b):
        if path and not os.path.isfile(hou.expandString(path)):
            raise hou.OperationFailed(f"No picture at {path}")
    return picture_a or _stand_in("a"), picture_b or _stand_in("b")


def _picture_material(shot, name: str, prims: str, path: str):
    shader = shot.material(name, prims, base=0.0, specular=0.0, emission=1.0)
    image = shader.parent().createNode("mtlximage", f"{name}_picture")
    image.parm("file").set(path)
    image.parm("filecolorspace").set("srgb_texture")
    shader.setNamedInput("emission_color", image, 0)
    return shader


def _front_camera(shot):
    # 50 mm on a 36 mm film at this distance sees exactly the pictures' width.
    shot.camera((0.0, 0.0, WIDE * 50.0 / 36.0), focal=50.0)


# ------------------------------------------------------------------- blocks
BLOCKS = r'''import math

node = hou.pwd()
geo = node.geometry()
columns, rows = node.evalParm("columns"), node.evalParm("rows")
wide, high = 3.2, 1.8
size_x, size_y = wide / columns, high / rows


def octagon(cut, shrink):
    q = [(-.5 + cut, -.5), (.5 - cut, -.5), (.5, -.5 + cut), (.5, .5 - cut),
         (.5 - cut, .5), (-.5 + cut, .5), (-.5, .5 - cut), (-.5, -.5 + cut)]
    return [(x * shrink, y * shrink) for x, y in q]


outline, inner = octagon(.07, .985), octagon(.07, .93)
rings = [(inner, .5), (outline, .42), (outline, -.42), (inner, -.5)]
bevel = [(x, y, z) for ring, z in rings for x, y in ring]
# The same block closed and square: at rest the wall is one flat picture.
square = [(math.copysign(.5, x) if x else 0, math.copysign(.5, y) if y else 0, z)
          for z in (.5, .5, -.5, -.5) for x, y in outline]
faces = [(list(range(8)), "front"), (list(range(31, 23, -1)), "back")]
for r in range(3):
    for j in range(8):
        a, c = r * 8 + j, r * 8 + (j + 1) % 8
        # Only the bevels glow: glowing side walls turn into flat colour bars.
        faces.append(([a, a + 8, c + 8, c], "side" if r == 1 else "rim"))

geo.addAttrib(hou.attribType.Point, "rest_flat", (0.0, 0.0, 0.0))
geo.addAttrib(hou.attribType.Point, "rest_bevel", (0.0, 0.0, 0.0))
geo.addAttrib(hou.attribType.Point, "block", (0.0, 0.0, 0.0))
geo.addAttrib(hou.attribType.Vertex, "uv", (0.0, 0.0, 0.0))
geo.addAttrib(hou.attribType.Prim, "path", "")
geo.addAttrib(hou.attribType.Prim, "glowing", 0.0)
groups = {name: geo.createPrimGroup(name) for name in ("front", "back", "side", "rim")}
for iy in range(rows):
    for ix in range(columns):
        centre = ((ix + .5) * size_x - wide / 2, (iy + .5) * size_y - high / 2, 0.0)
        points = geo.createPoints([centre] * 32)
        for point, flat, bev in zip(points, square, bevel):
            point.setAttribValue("rest_flat", flat)
            point.setAttribValue("rest_bevel", bev)
            point.setAttribValue("block", centre)
        for corners, name in faces:
            face = geo.createPolygon()
            for k in reversed(corners):
                vertex = face.addVertex(points[k])
                x, y, _ = square[k]
                u = x if name != "back" else -x      # reads right after turning over
                vertex.setAttribValue("uv", ((ix + .5 + u) / columns, (iy + .5 + y) / rows, 0.0))
            face.setAttribValue("path", "side" if name == "rim" else name)
            face.setAttribValue("glowing", 1.0 if name == "rim" else 0.03)
            groups[name].add(face)
'''

FLIP = r'''float wide = 3.2, high = 1.8;
vector c = v@block;
float u = c.x / wide + 0.5;
if (chi("from_right")) u = 1.0 - u;
float delay = chf("spread") * (u * 0.8 + abs(c.y) / high * 0.3 + rand(c) * 0.04);
float size = wide / chi("../wall/columns");
function float ease(float x) { float t = clamp(x, 0.0, 1.0); return t * t * t * (t * (6.0 * t - 15.0) + 10.0); }
function vector place(float frame; vector centre, flat, bev; float wait, side, tall, flight, start, lift_by)
{
    float a = clamp((frame - start - wait) / flight, 0.0, 1.0);
    float open = ease(a * 5.0) * (1.0 - ease((a - 0.86) / 0.14));
    vector b = lerp(flat, bev, open) * set(side, tall, side);
    float lift = pow(max(sin(M_PI * a), 0.0), 1.3) * lift_by
                 * (1.0 + pow(sin(centre.x * 7.0 + centre.y * 5.0), 2.0));
    float turn = M_PI * ease((a - 0.18) / 0.62);
    float x = b.x * cos(turn) + b.z * sin(turn);
    float z = -b.x * sin(turn) + b.z * cos(turn);
    return centre + set(x, b.y, z - side * 0.5 + lift);
}
float tall = high / chi("../wall/rows");
float flight = chf("flight"), start = chf("start");
@P = place(@Frame, c, v@rest_flat, v@rest_bevel, delay, size, tall, flight, start, chf("lift"));
v@v = (place(@Frame + 0.25, c, v@rest_flat, v@rest_bevel, delay, size, tall, flight, start, chf("lift")) - @P)
      * 4.0 / @TimeInc;
float a = clamp((@Frame - start - delay) / flight, 0.0, 1.0);
f@glow = chf("glow") * pow(ease(a * 5.0) * (1.0 - ease((a - 0.86) / 0.14)), 1.5);
'''


def block_flip(picture_a: str = "", picture_b: str = "", columns: int = 48,
               rows: int = 27, start: int = 1, flight: int = 16, spread: int = 14,
               glow_color: tuple = (0.08, 0.34, 0.80), name: str = "block_flip",
               stage: bool = True) -> dict:
    a, b = _pictures(picture_a, picture_b)
    geo = common.new_geo(name)
    wall = common.python_sop(geo, "wall", BLOCKS, spec=[
        ("columns", "Columns", int(columns), 4, 96),
        ("rows", "Rows", int(rows), 4, 54)])
    turn = common.wrangle(geo, "turn_over", FLIP, wall, spec=[
        ("start", "Start Frame", float(start), 1.0, 240.0),
        ("flight", "Flight Frames", float(flight), 4.0, 48.0),
        ("spread", "Wave Frames", float(spread), 0.0, 48.0),
        ("lift", "Lift (m)", 0.12, 0.0, 0.6),
        ("glow", "Edge Glow", 0.75, 0.0, 3.0),
        ("from_right", "From the Right", False, 0, 1)])
    edges = common.wrangle(geo, "glow_on_edges",
                           'f@edge_glow = f@glowing * point(0, "glow", primpoint(0, @primnum, 0));',
                           turn, over="primitives")
    tidy = common.add(geo, "attribdelete", "drop_helpers", edges,
                      ptdel="rest_flat rest_bevel block glow", primdel="glowing")
    out = common.add(geo, "null", "OUT", tidy)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": turn.path(),
              "frames": [start, start + flight + spread + 2],
              "check": "the first frame is picture A, the last is picture B"}
    if not stage:
        return result
    shot = common.Shot(name)
    shot.geometry(out, "wall")
    _picture_material(shot, "front", f"/{name}/wall/front", a)
    _picture_material(shot, "back", f"/{name}/wall/back", b)
    side = shot.material("edge", f"/{name}/wall/side", base=1.0, base_colorr=0.05,
                         base_colorg=0.05, base_colorb=0.055, specular_roughness=0.3,
                         emission_colorr=glow_color[0], emission_colorg=glow_color[1],
                         emission_colorb=glow_color[2])
    glow = side.parent().createNode("mtlxgeompropvalue", "edge_glow")
    glow.parm("signature").set("default")
    glow.parm("geomprop").set("edge_glow")
    side.setNamedInput("emission", glow, 0)
    shot.assign()
    _front_camera(shot)
    shot.area_light("rim_blue", (3.0, 1.2, 0.4), (0.0, 0.0, 0.0), 0.3, 2.5, 6.0, (0.45, 0.62, 1.0))
    shot.area_light("rim_warm", (-3.0, 0.6, 0.4), (0.0, 0.0, 0.0), 0.3, 2.5, 6.0, (1.0, 0.55, 0.22))
    shot.karma()
    result.update(shot.finish())
    return result


# --------------------------------------------------------------------- dust
# Both functions give the share of the transition (0..1) at which a place on
# the picture leaves (A) or has arrived (B); cards and grains share them.
# B follows A by about one flight, so the gap between them is always dust.
TIMES = r'''float wide = 3.2, high = 1.8;
float wind = chi("../grains/from_right") ? -1.0 : 1.0;
function float leaves(vector p; float wind)
{
    float u = p.x * wind / 3.2 + 0.5;
    return 0.02 + 0.58 * clamp(u * 0.8 + (noise(p * 2.6) - 0.5) * 0.5 + 0.05, 0.0, 1.0);
}
function float lands(vector p; float wind)
{
    float u = p.x * wind / 3.2 + 0.5;
    return 0.34 + 0.63 * clamp(u * 0.8 + (noise(p * 2.6 + 7.3) - 0.5) * 0.5 + 0.05, 0.0, 1.0);
}
'''

CARD_A = TIMES + r'''float f = (@Frame - ch("../grains/start")) / ch("../grains/frames");
vector p = 0;
foreach (int pt; primpoints(0, @primnum)) p += vector(point(0, "P", pt));
p /= len(primpoints(0, @primnum));
if (f >= leaves(p, wind)) removeprim(0, @primnum, 1);
'''

CARD_B = TIMES + r'''float f = (@Frame - ch("../grains/start")) / ch("../grains/frames");
vector p = 0;
foreach (int pt; primpoints(0, @primnum)) p += vector(point(0, "P", pt));
p /= len(primpoints(0, @primnum));
if (f < lands(p, wind)) removeprim(0, @primnum, 1);
'''

UVS = 'v@uv = set(@P.x / 3.2 + 0.5, @P.y / 1.8 + 0.5, 0.0);\n'

GRAINS = TIMES + r'''// Each rest point makes one grain leaving picture A and one arriving for B.
float start = chf("start"), frames = chf("frames"), flight = chf("flight");
float radius = chf("grain") * 0.001, loose = chf("loose"), reach = chf("reach");
string picture_a = chs("picture_a"), picture_b = chs("picture_b");
float f = (@Frame - start) / frames, step = 0.25 / frames;
vector rest = @P;
// Off the grid a little, or the dust shows its rows.
float pitch = sqrt(wide * high / npoints(0));
rest += (set(rand(@ptnum + 31), rand(@ptnum + 47), 0.5) - 0.5) * pitch * 0.8;
float u = rest.x / wide + 0.5, v = rest.y / high + 0.5;
// Strands: neighbours along a thin band move and shine alike.
float strand = noise(set(rest.x * 1.3, rest.y * 17.0, 2.0));
float speed = 0.6 + 1.1 * strand, shine = 0.6 + 1.4 * noise(set(rest.x, rest.y * 23.0, 5.0));

function vector swirl(vector p; float amount; float seed)
{
    return curlnoise(p * 1.7 + seed) * amount * set(0.16, 0.26, 0.1)
           + curlnoise(p * 6.0 + seed) * amount * 0.05;
}
function vector leaving(vector p; float t, gone, flight, wind, speed, reach)
{
    float a = max((t - gone) / flight, 0.0);
    return p + set(wind * a * a * reach * speed, 0.12 * a * a, 0.0) + swirl(p + a, a, 1.0);
}
function vector arriving(vector p; float t, here, flight, wind, speed, reach)
{
    float a = clamp((t - (here - flight)) / flight, 0.0, 1.0);
    float left = pow(1.0 - a, 2.2);
    return p - set(wind * left * reach * speed, -0.1 * left, 0.0) + swirl(p + a, left * 1.4, 9.0);
}

float gone = leaves(rest, wind), here = lands(rest, wind);
if (f >= gone && f < gone + flight) {
    float a = (f - gone) / flight;
    int grain = addpoint(0, leaving(rest, f, gone, flight, wind, speed, reach));
    vector colour = colormap(picture_a, u, v) * lerp(1.0, shine, min(a * 3.0, 1.0));
    setpointattrib(0, "Cd", grain, colour);
    setpointattrib(0, "pscale", grain, radius * (1.0 - 0.5 * a));
    setpointattrib(0, "v", grain, (leaving(rest, f + step, gone, flight, wind, speed, reach)
                   - leaving(rest, f, gone, flight, wind, speed, reach)) / step / frames / @TimeInc);
}
flight = min(flight, here);              // none in the air on the first frame
if (f > here - flight && f < here) {
    float a = (f - (here - flight)) / flight;
    int grain = addpoint(0, arriving(rest, f, here, flight, wind, speed, reach));
    vector colour = colormap(picture_b, u, v) * lerp(shine, 1.0, a * a);
    setpointattrib(0, "Cd", grain, colour);
    setpointattrib(0, "pscale", grain, radius * (0.5 + 0.5 * a));
    setpointattrib(0, "v", grain, (arriving(rest, f + step, here, flight, wind, speed, reach)
                   - arriving(rest, f, here, flight, wind, speed, reach)) / step / frames / @TimeInc);
}
// Loose grains that never settle cross the whole frame once.
if (rand(@ptnum) < loose) {
    float wait = rand(@ptnum + 17) * 0.55, a = (f - wait) / 0.45;
    if (a > 0.0 && a < 1.0) {
        vector from = set(-wind * (1.9 + rand(@ptnum + 3)), rest.y * 1.2, rand(@ptnum + 5) * 0.6 - 0.2);
        vector p = from + set(wind * a * (3.8 + rand(@ptnum + 9) * 1.5), 0, 0) + swirl(from + a, 1.5, 4.0);
        int grain = addpoint(0, p);
        vector colour = colormap(f < 0.5 ? picture_a : picture_b, u, v);
        setpointattrib(0, "Cd", grain, colour * 0.6 * shine);
        setpointattrib(0, "pscale", grain, radius * 0.45);
        setpointattrib(0, "v", grain, set(wind * 4.5 / (0.45 * frames) / @TimeInc, 0, 0));
    }
}
removepoint(0, @ptnum);
'''


def dust_transition(picture_a: str = "", picture_b: str = "", start: int = 1,
                    frames: int = 48, grains: int = 250000, from_right: bool = False,
                    name: str = "dust_transition", stage: bool = True) -> dict:
    a, b = _pictures(picture_a, picture_b)
    geo = common.new_geo(name)
    columns = int((grains * WIDE / HIGH) ** 0.5)
    rows = max(int(grains / max(columns, 1)), 2)
    places = common.add(geo, "grid", "grain_places", sizex=WIDE, sizey=HIGH,
                        rows=rows, cols=columns, orient=0, type=0)
    bare = common.wrangle(geo, "points_only", "removeprim(0, @primnum, 0);\n", places,
                          over="primitives")
    cloud = common.wrangle(geo, "grains", GRAINS, bare, spec=[
        ("start", "Start Frame", float(start), 1.0, 240.0),
        ("frames", "Length (frames)", float(frames), 12.0, 240.0),
        ("flight", "Flight (share)", 0.36, 0.1, 0.6),
        ("reach", "Travel (m)", 1.3, 0.3, 6.0),
        ("grain", "Grain Radius (mm)", 2.6, 0.5, 12.0),
        ("loose", "Loose Grains (share)", 0.12, 0.0, 0.3),
        ("from_right", "Wind From the Right", bool(from_right), 0, 1),
        ("picture_a", "Picture A", a, 0, 0),
        ("picture_b", "Picture B", b, 0, 0)])
    out = common.add(geo, "null", "OUT", cloud)

    cards = []
    for label, code, depth in (("card_a", CARD_A, 0.0), ("card_b", CARD_B, -0.002)):
        grid = common.add(geo, "grid", f"{label}_grid", sizex=WIDE, sizey=HIGH,
                          rows=136, cols=241, orient=0)
        cut = common.wrangle(geo, f"{label}_dissolve", code, grid, over="primitives")
        uvs = common.wrangle(geo, f"{label}_uv", UVS, cut, over="vertices")
        cards.append(common.add(geo, "null", f"OUT_{label}", uvs))
        grid.parm("tz").set(depth)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": cloud.path(),
              "frames": [start, start + frames],
              "check": "the first frame is picture A, the last is picture B"}
    if not stage:
        return result
    shot = common.Shot(name)
    shot.geometry(cards[0], "card_a")
    shot.node("sopimport", "card_b", soppath=cards[1].path(), enable_pathprefix=1,
              pathprefix=f"/{name}/card_b", asreference=0)
    shot.node("sopimport", "grains", soppath=out.path(), enable_pathprefix=1,
              pathprefix=f"/{name}/grains", asreference=0)
    _picture_material(shot, "picture_a", f"/{name}/card_a", a)
    _picture_material(shot, "picture_b", f"/{name}/card_b", b)
    dust = shot.material("grain", f"/{name}/grains", base=0.0, specular=0.0, emission=1.0)
    colour = dust.parent().createNode("mtlxgeompropvalue", "grain_colour")
    colour.parm("signature").set("color3")
    colour.parm("geomprop").set("displayColor")
    dust.setNamedInput("emission_color", colour, 0)
    shot.assign()
    _front_camera(shot)
    shot.karma()
    result.update(shot.finish())
    return result
