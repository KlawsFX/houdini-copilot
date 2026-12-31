"""Light trails: streamlines of air flowing round a body.

Lines are traced through the wind, pushed off the surface and stirred by
turbulence, then lit in moving windows that fade in and out at random. The
floor mirrors them, and they render as their own layer: a plate without trails,
and the trails alone with the body held out.
"""

from __future__ import annotations

import math

import hou

from . import common

SEEDS = r'''// Start points on a wall upstream of the body, thicker toward its middle.
vector lo, hi;
getbbox(1, lo, hi);
vector centre = (lo + hi) * 0.5, size = hi - lo;
vector fwd = normalize(set(cos(radians(ch("direction"))), 0, sin(radians(ch("direction")))));
vector side = normalize(cross(fwd, {0, 1, 0}));
float wide = max(size.x, size.z) * 0.5 + ch("spread");
float back = max(size.x, size.z) * 0.5 + ch("length") * 0.45;
for (int i = 0; i < chi("lines"); i++) {
    float across = (rand(i + 0.11) + rand(i + 0.57) - 1.0) * wide;
    float height = lerp(lo.y, hi.y + ch("spread") * 0.6, rand(i + 0.29));
    height = max(height, ch("floor") + 0.02);
    vector p = set(centre.x, height, centre.z) - fwd * (back + rand(i + 0.71) * 0.5)
               + side * across;
    int pt = addpoint(0, p);
    setpointattrib(0, "id", pt, i);
}
'''

TRACE = r'''// One line per start point: step along the wind, never into the body.
vector fwd = normalize(set(cos(radians(ch("direction"))), 0, sin(radians(ch("direction")))));
int steps = chi("steps");
float step = ch("length") / steps, reach = ch("reach"), turb = ch("turbulence");
vector p = @P, path[];
vector drift = fwd * @Time * ch("speed") * 0.6;
for (int i = 0; i < steps; i++) {
    append(path, p);
    vector v = fwd + curlnoise((p - drift) * ch("swirl_size")) * turb;
    int prim; vector uv;
    float d = xyzdist(1, p, prim, uv);
    vector near = primuv(1, "P", prim, uv);
    vector n = normalize(primuv(1, "N", prim, uv));
    if (dot(p - near, n) < 0) d = -d;
    if (d < reach) {
        float w = 1.0 - smooth(0, reach, max(d, 0));
        v -= n * min(dot(v, n), 0) * w;
        v += n * w * w * 0.9;
    }
    p += normalize(v) * step;
    // Still inside: back out to the surface.
    d = xyzdist(1, p, prim, uv);
    near = primuv(1, "P", prim, uv);
    n = normalize(primuv(1, "N", prim, uv));
    if (dot(p - near, n) < 0) p = near + n * 0.012;
    p.y = max(p.y, ch("floor") + 0.01);
}
// Air has no corners: where the body turned a line hard, round it off.
for (int pass = 0; pass < 14; pass++) {
    vector before[] = path;
    for (int i = 1; i < steps - 1; i++)
        path[i] = lerp(before[i], (before[i - 1] + before[i + 1]) * 0.5, 0.7);
}
int line = addprim(0, "polyline");
for (int i = 0; i < steps; i++) {
    int pt = addpoint(0, path[i]);
    addvertex(0, line, pt);
    setpointattrib(0, "u", pt, float(i) / (steps - 1));
    setpointattrib(0, "id", pt, i@id);
}
removepoint(0, @ptnum);
'''

FLOW = r'''// A window of light runs along each line; lines come and go at random.
float phase = rand(i@id + 0.37), pace = fit01(rand(i@id + 0.83), 0.7, 1.35);
float tail = ch("tail");
float cycle = @Time * ch("speed") * pace / ch("length") + phase;
int round_no = int(floor(cycle));
float t = frac(cycle);
float head = t * (1.0 + tail);
float k = (f@u - (head - tail)) / tail;
float alive = rand(set(i@id, round_no)) < ch("density");
float fade = 0;
if (k >= 0 && k <= 1) fade = k * k * (1.0 - smooth(0.93, 1.0, k));
fade *= alive * smooth(0.0, 0.12, t) * (1.0 - smooth(0.85, 1.0, t));
fade *= fit01(rand(i@id + 5.1), 0.25, 1.0);
if (fade <= 0.002) { removepoint(0, @ptnum); return; }
@width = ch("width") * (0.25 + 0.75 * sqrt(fade));
v@Cd = chv("colour") * fade;
v@alpha3 = set(1, 1, 1) * min(1.0, fade * 1.6);
'''

CLEAN = r'''if (len(primpoints(0, @primnum)) < 2) removeprim(0, @primnum, 1);'''


def build(source: str = "", lines: int = 420, direction: float = 0.0,
          speed: float = 1.6, turbulence: float = 0.28,
          colour: tuple = (0.25, 0.55, 1.0), intensity: float = 3.5,
          floor: bool = True, name: str = "light_trails",
          stage: bool = True) -> dict:
    geo = common.new_geo(name)
    if source:
        body = common.source(geo, source, "body", "sphere")
        solid = body
    else:
        trunk = common.add(geo, "sphere", "stand_in_body", type="polymesh", rows=60,
                           cols=60, radx=0.24, rady=0.72, radz=0.18, ty=0.74)
        head = common.add(geo, "sphere", "stand_in_head", type="polymesh", rows=40,
                          cols=40, radx=0.14, rady=0.16, radz=0.14, ty=1.6)
        solid = common.add(geo, "merge", "stand_in", trunk, head)
    normals = common.add(geo, "normal", "body_normals", solid, type="typepoint")
    box = normals.geometry().boundingBox()
    floor_y = box.minvec()[1]
    height = box.sizevec()[1]
    length = max(height, box.sizevec()[0]) * 2.8

    nothing = geo.createNode("add", "no_points")
    seeds = common.wrangle(geo, "seeds", SEEDS, nothing, normals, over="detail", spec=[
        ("lines", "Lines", int(lines), 10, 5000),
        ("direction", "Wind Direction (deg)", float(direction), -180.0, 180.0),
        ("spread", "Spread Past the Body", float(height) * 0.18, 0.0, 3.0),
        ("length", "Line Length (m)", float(length), 0.5, 40.0),
        ("floor", "Floor Height", float(floor_y), -10.0, 10.0)])
    trace = common.wrangle(geo, "streamlines", TRACE, seeds, normals, spec=[
        ("steps", "Steps", 90, 20, 300),
        ("reach", "Body Pushes From (m)", float(height) * 0.16, 0.01, 2.0),
        ("turbulence", "Turbulence", float(turbulence), 0.0, 2.0),
        ("swirl_size", "Swirl Frequency", 2.6 / max(float(height), 0.1) * 1.4, 0.1, 20.0)])
    linked = {"direction": 'ch("../seeds/direction")', "length": 'ch("../seeds/length")',
              "floor": 'ch("../seeds/floor")', "speed": 'ch("../flow/speed")'}
    common.controls(trace, "Linked", [(parm, parm.title(), 0.0, 0.0, 1.0)
                                      for parm in linked])
    flow = common.wrangle(geo, "flow", FLOW, trace, spec=[
        ("speed", "Flow Speed (m/s)", float(speed), 0.0, 20.0),
        ("tail", "Streak Length (of line)", 0.42, 0.02, 1.5),
        ("density", "Lines Alive", 0.6, 0.0, 1.0),
        ("width", "Width (m)", float(height) * 0.0028, 0.0005, 0.1)])
    colours = hou.FloatParmTemplate("colour", "Colour", 3, default_value=tuple(colour),
                                    naming_scheme=hou.parmNamingScheme.RGBA,
                                    look=hou.parmLook.ColorSquare)
    group = flow.parmTemplateGroup()
    group.append(colours)
    flow.setParmTemplateGroup(group)
    common.controls(flow, "Linked", [("length", "Line Length", 1.0, 0.0, 40.0)])
    flow.parm("length").setExpression('ch("../seeds/length")')
    for parm, expression in linked.items():
        trace.parm(parm).setExpression(expression)
    clean = common.wrangle(geo, "drop_stubs", CLEAN, flow, over="primitives")
    out = common.add(geo, "null", "OUT", clean)
    common.finish_geo(geo, out)

    shot = common.Shot(name)
    shot.geometry(out, "trails")
    body_out = common.add(geo, "null", "OUT_body", normals)
    shot.geometry(body_out, "body")
    if floor:
        ground = common.new_geo(f"{name}_floor")
        size = length * 3.0
        grid = common.add(ground, "grid", "floor", sizex=size, sizey=size,
                          ty=floor_y, rows=2, cols=2)
        common.finish_geo(ground, grid)
        ground.setDisplayFlag(True)
        shot.geometry(grid, "floor")
        shot.material("floor_gloss", f"/{name}/floor", base_color=(0.015, 0.015, 0.018),
                      specular=0.7, specular_roughness=0.09)
    shot.material("body_dark", f"/{name}/body", base_color=(0.03, 0.03, 0.035),
                  specular=0.6, specular_roughness=0.32)
    glow = shot.material("trail_glow", f"/{name}/trails", base=0.0, specular=0.0,
                         emission=float(intensity))
    for input_name, primvar, label in (("emission_color", "displayColor", "colour"),
                                       ("opacity", "alpha3", "fade")):
        reader = shot.library.createNode("mtlxgeompropvalue", f"read_{label}")
        reader.parm("signature").set("color3")
        reader.parm("geomprop").set(primvar)
        glow.setNamedInput(input_name, reader, "out")
    shot.assign()
    centre = box.center()
    reach = max(height * 3.4, box.sizevec()[0] * 3.5)
    eye = (centre[0], floor_y + height * 0.72, centre[2] + reach)
    aimed = common.aim(eye, (centre[0], floor_y + height * 0.5, centre[2]))
    shot.camera(eye, aimed, focal=45.0)
    shot.area_light("rim_left", (centre[0] - height * 1.4, floor_y + height * 1.3,
                                 centre[2] - height), centre, height * 0.25, height,
                    14.0, (0.55, 0.7, 1.0))
    shot.area_light("rim_right", (centre[0] + height * 1.4, floor_y + height * 1.1,
                                  centre[2] - height * 0.8), centre, height * 0.25,
                    height, 9.0, (1.0, 0.75, 0.55))
    shot.area_light("fill", (centre[0] - height, floor_y + height * 1.6,
                             centre[2] + height * 2.0), centre, height, height, 0.35)
    full = shot.last
    renders = []
    if stage:
        # The plate: the shot without trails.
        shot.node("prune", "no_trails", num_rules=1, primpattern1=f"/{name}/trails")
        plate = shot.karma(samples=64)
        plate.setName(f"{name}_karma_plate", unique_name=True)
        plate.parm("picture").set(f"$HIP/render/{name}_plate.$F4.exr")
        renders.append(plate)
        # The trails alone, the body cutting out what is behind it.
        shot.last = full
        shot.node("prune", "no_lights", num_rules=1,
                  primpattern1=f"/lights/{name}_*")
        shot.node("rendergeometrysettings", "hold_body", primpattern=f"/{name}/body",
                  xn__primvarskarmaobjectholdoutmode_control_02bfg="set",
                  xn__primvarskarmaobjectholdoutmode_zpbfg="Matte")
        layer = shot.karma(samples=64)
        layer.setName(f"{name}_karma_trails", unique_name=True)
        layer.parm("picture").set(f"$HIP/render/{name}_trails.$F4.exr")
        renders.append(layer)
    full.setDisplayFlag(True)
    shot.net.layoutChildren(items=shot.made)
    return {"geo_path": geo.path(), "stage_nodes": [n.path() for n in shot.made],
            "render_nodes": [n.path() for n in renders],
            "controls": [seeds.path(), trace.path(), flow.path()],
            "frames": [1, 96],
            "check": "scrub: streaks travel with the wind and go round the body; "
                     "comp the trails layer over the plate"}
