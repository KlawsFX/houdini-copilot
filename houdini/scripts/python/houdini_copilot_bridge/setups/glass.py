"""Glass that bursts and comes back together.

The object becomes a thin shell (inner faces point inward, or it renders
dark), breaks into shards that are smaller near the hit, flies apart in a
Bullet sim over a ground plane, and returns by reading the sim backwards.
"""

from __future__ import annotations

import hou

from . import common

VELOCITY = r'''// Runs once: each piece (primitive attribute name) gets its own push and spin.
vector centre = getbbox_center(1), hit = chv("hit");
float size = length(getbbox_size(1)) * 0.5, speed = chf("speed");
string names[] = uniquevals(0, "prim", "name");
foreach (string piece; names) {
    int pts[];
    vector c = 0;
    foreach (int pr; expandprimgroup(0, "@name=" + piece))
        foreach (int pt; primpoints(0, pr)) { append(pts, pt); c += vector(point(0, "P", pt)); }
    if (len(pts) == 0) continue;
    c /= len(pts);
    float near = exp(-distance(c, hit) / (size * 0.8));
    vector random = vector(rand(random_shash(piece))) - 0.5;
    vector v = (normalize(c - centre) * 0.6 + normalize(c - hit) * 0.3 + random * 0.6)
               * speed * (0.45 + 0.55 * near) + set(0, speed * 0.25, 0);
    foreach (int pt; pts) {
        setpointattrib(0, "v", pt, v);
        setpointattrib(0, "w", pt, random * chf("spin"));
    }
}
'''

SWEEP = r'''// Bends the floor's far part up along a quarter circle, then straight up.
float past = -@P.z - chf("back"), radius = chf("radius");
if (past > 0) {
    float angle = min(past / radius, M_PI / 2);
    @P.y += radius * (1 - cos(angle)) + max(past - radius * M_PI / 2, 0);
    @P.z = -chf("back") - radius * sin(angle);
}
'''

DENSITY = r'''vector hit = chv("hit");
float size = length(getbbox_size(0)) * 0.5;
f@density = 0.08 + exp(-distance(@P, hit) / (size * 0.45));
'''


def build(source: str = "", pieces: int = 160, thickness: float = 0.012,
          burst: int = 12, return_start: int = 48, return_frames: int = 36,
          speed: float = 3.0, hit: tuple = (), name: str = "glass_burst",
          stage: bool = True) -> dict:
    if not burst < return_start:
        raise ValueError("return_start must come after burst.")
    geo = common.new_geo(name)
    ball = common.source(geo, source, "object", "sphere", type="polymesh", rows=48,
                         cols=96, rad=(0.5, 0.5, 0.5), t=(0.0, 0.75, 0.0))
    shell = common.add(geo, "polyextrude::2.0", "thin_shell", ball, dist=thickness,
                       outputback=1)
    box = shell.geometry().boundingBox()
    centre, size = box.center(), box.sizevec()
    if not hit:
        hit = (centre[0] - size[0] * 0.18, centre[1] + size[1] * 0.12,
               centre[2] + size[2] * 0.5)
    floor = min(box.minvec()[1], 0.0)
    weighted = common.wrangle(geo, "smaller_near_hit", DENSITY, shell)
    weighted.parm("class").set(2)
    group = weighted.parmTemplateGroup()
    group.append(hou.FloatParmTemplate("hit", "Hit Point", 3, default_value=tuple(map(float, hit))))
    weighted.setParmTemplateGroup(group)
    cracks = common.add(geo, "scatter::2.0", "crack_points", weighted, npts=int(pieces))
    if cracks.parm("densityattrib"):
        cracks.parm("densityattrib").set("density")
    if cracks.parm("usedensityattrib"):
        cracks.parm("usedensityattrib").set(1)
    shards = common.add(geo, "voronoifracture::2.0", "shards", shell, cracks)
    push = common.wrangle(geo, "burst_velocity", VELOCITY, shards, shell, over="detail", spec=[
        ("speed", "Speed (m/s)", float(speed), 0.0, 10.0),
        ("spin", "Spin", 8.0, 0.0, 30.0)])
    group = push.parmTemplateGroup()
    group.append(hou.FloatParmTemplate("hit", "Hit Point", 3, default_value=(0.0, 0.0, 0.0)))
    push.setParmTemplateGroup(group)
    for index in range(3):
        push.parmTuple("hit")[index].setExpression(f'ch("../{weighted.name()}/hit{"xyz"[index]}")')

    sim = common.add(geo, "rbdbulletsolver", "bullet", push, startframe=int(burst),
                     useground=1, ground_posy=floor, ground_bounce=0.25, substeps=12,
                     ground_margin=0.002)
    # The default 2 cm padding is thicker than the shards: they would hover or sink.
    for margin in ("collision_margin", "margin"):
        if sim.parm(margin):
            sim.parm(margin).set(0.002)
    cache = common.add(geo, "filecache", "cache", sim)
    back = common.add(geo, "timeshift", "return", cache)
    common.controls(back, "Return", [
        ("burst", "Burst Frame", int(burst), 1, 240),
        ("return_start", "Return Starts", int(return_start), 1, 480),
        ("return_frames", "Return Frames", int(return_frames), 4, 240)])
    back.parm("frame").setExpression(
        'if($F <= ch("return_start"), $F, ch("return_start") - (ch("return_start") - ch("burst"))'
        ' * smooth($F, ch("return_start"), ch("return_start") + ch("return_frames")))')
    whole = common.add(geo, "switch", "whole_or_broken", shell, back)
    whole.parm("input").setExpression(
        'if($F <= ch("../return/burst") || $F >= ch("../return/return_start")'
        ' + ch("../return/return_frames"), 0, 1)')
    out = common.add(geo, "null", "OUT", whole)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": back.path(), "hit_on": weighted.path(),
              "sim": sim.path(), "best_frame": burst + 6, "frames": [1, return_start + return_frames + 4],
              "check": "step frames from the burst; shards must land on the ground, "
                       "not fall through; write the cache before rendering"}
    if not stage:
        return result

    shot = common.Shot(name)
    shot.geometry(out, "glass")
    reach = max(size[0], size[1], size[2])
    shot.around((centre[0], floor, centre[2]), reach)
    ground = common.add(geo, "grid", "floor", sizex=24.0 * reach, sizey=14.0 * reach,
                        rows=120, cols=2)
    ground.parmTuple("t").set((centre[0], floor - 0.002, centre[2]))
    # A studio sweep: it curves up behind the ball, so there is no black horizon.
    sweep = common.wrangle(geo, "studio_sweep", SWEEP, ground, spec=[
        ("back", "Starts Behind (m)", 2.6 * reach, 0.0, 50.0),
        ("radius", "Curve (m)", 3.0 * reach, 0.1, 50.0)])
    sweep.parm("back").set(2.6 * reach - centre[2])
    shot.geometry(common.add(geo, "normal", "floor_normals", sweep, type=0), "floor")
    shot.material("glass", f"/{name}/glass", base=0.0, transmission=1.0, specular=1.0,
                  specular_IOR=1.5, specular_roughness=0.02)
    polished = shot.material("floor", f"/{name}/floor", base=0.7, base_colorr=0.06,
                             base_colorg=0.06, base_colorb=0.068, specular=0.4)
    common.vary(polished, "specular_roughness", 0.08, 0.35, size=1.0)
    shot.assign()
    aim = (centre[0], centre[1] * 0.8, centre[2])
    eye = (centre[0], centre[1] + reach * 0.9, centre[2] + reach * 4.2)
    shot.camera(eye, rotate=common.aim(eye, aim), focal=50.0)
    for label, place, width, height, radiance, colour in (
            ("key", (-3.0, 2.5, 1.5), 0.5, 3.0, 11.0, (1.0, 0.94, 0.86)),
            ("rim", (2.8, 1.8, -2.0), 0.3, 3.0, 14.0, (0.7, 0.82, 1.0)),
            ("top", (0.0, 3.6, -0.5), 3.0, 1.0, 3.0, (1.0, 1.0, 1.0))):
        shot.area_light(label, place, aim, width, height, radiance, colour)
    # A pool of light on the sweep: clear glass only shows against something lit.
    behind = (centre[0], centre[1] + reach * 0.6, centre[2] - reach * 5.0)
    shot.area_light("backdrop", (0.0, 3.4, -1.6), behind, 1.6, 0.6, 60.0, (0.62, 0.74, 1.0))
    shot.dome(0.18)
    shot.karma()
    result.update(shot.finish())
    return result
