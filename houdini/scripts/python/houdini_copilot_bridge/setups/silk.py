"""Silk falling over an object and staying there.

Vellum cloth with little bending stiffness: slippery while it falls so it
slides into folds, gripping once it hangs so it does not creep off. After the
solve, points that sank into the object are pushed out of its distance field
and the push is smoothed, so nothing pokes through.
"""

from __future__ import annotations

import hou

from . import common

LOOSE = r'''// not a flat sheet: soft waves, one side a little earlier
@P.y += 0.05 * (noise(@P * set(1.6, 1, 1.3) + 3) - 0.5) + 0.02 * (noise(@P * 4.1) - 0.5)
        + 0.03 * (@P.x - getbbox_center(0).x);
'''

CLEAN = r'''float gap = chf("gap") * 0.001;
float d = volumesample(1, 0, @P);
v@push = 0;
if (d < gap) v@push = normalize(volumegradient(1, 0, @P)) * (gap - d);
'''


def build(source: str = "", resolution: int = 140, start: int = 1,
          grip: float = 3.0, color: tuple = (0.22, 0.012, 0.02),
          name: str = "silk_drape", stage: bool = True) -> dict:
    geo = common.new_geo(name)
    thing = common.source(geo, source, "object", "sphere", type="polymesh", rows=60,
                          cols=120, rad=(0.45, 0.45, 0.45), t=(0.0, 0.45, 0.0))
    box = thing.geometry().boundingBox()
    centre, size = box.center(), box.sizevec()
    span = max(size[0], size[2])
    side = span * 2.3
    sheet = common.add(geo, "grid", "sheet", sizex=side, sizey=side,
                       rows=int(resolution), cols=int(resolution))
    sheet.parmTuple("t").set((centre[0], box.maxvec()[1] + max(0.06, span * 0.12), centre[2]))
    sheet.parmTuple("r").set((0.0, 27.0, 0.0))
    loose = common.wrangle(geo, "held_loosely", LOOSE, sheet)
    cloth = common.add(geo, "vellumconstraints", "cloth", loose)
    for parm, value in (("constrainttype", "cloth"), ("dothickness", "calcuniform"),
                        ("thickness", 0.004), ("domass", "calcvarying"), ("density", 0.09),
                        ("stretchstiffness", 1.0), ("stretchstiffnessexp", "6"),
                        ("bendstiffness", 1.0), ("bendstiffnessexp", "-5"),
                        ("benddampingratio", 0.05)):
        if cloth.parm(parm) is not None:
            cloth.parm(parm).set(value)
    floor = min(box.minvec()[1], 0.0)
    reach = max(span, size[1])
    ground = common.add(geo, "grid", "floor", sizex=13.0 * reach, sizey=13.0 * reach)
    ground.parmTuple("t").set((centre[0], floor, centre[2]))
    touches = common.add(geo, "merge", "things_it_touches", thing, ground)
    solver = common.add(geo, "vellumsolver", "solver", cloth)
    solver.setInput(1, cloth, 1)
    solver.setInput(2, touches)
    for parm, value in (("startframe", int(start)), ("substeps", 8), ("niter", 60),
                        ("smoothiter", 10), ("veldamping", 0.01), ("useground", 1),
                        ("groundposy", floor - 0.004), ("staticthreshold", 0.6),
                        ("kineticfriction", 0.1)):
        if solver.parm(parm) is not None:
            solver.parm(parm).set(value)
    friction = solver.parm("friction")
    friction.deleteAllKeyframes()
    for frame, value in ((start, 0.1), (start + 10, 0.1), (start + 22, float(grip))):
        key = hou.Keyframe()
        key.setFrame(frame)
        key.setValue(value)
        key.setExpression("linear()", hou.exprLanguage.Hscript)
        friction.setKeyframe(key)
    # Distance to the object, to push out whatever sank into it.
    field = common.add(geo, "vdbfrompolygons", "object_distance", thing)
    field.parm("voxelsize").set(max(span / 150.0, 0.004))
    for parm in ("exteriorbandvoxels", "interiorbandvoxels"):
        if field.parm(parm):
            field.parm(parm).set(8)
    pushed = common.wrangle(geo, "push_out", CLEAN, solver, field, spec=[
        ("gap", "Gap (mm)", 4.0, 0.0, 20.0)])
    soft = common.add(geo, "attribblur", "smooth_push", pushed)
    soft.parm("attributes").set("push")
    soft.parm("iterations").set(6)
    apply = common.wrangle(geo, "apply_push", "@P += v@push * 1.15;\n", soft)
    cache = common.add(geo, "filecache", "cache", apply)
    # The folds are one cell wide: drawn as simulated, their edges are saw teeth.
    fine = common.add(geo, "subdivide", "fine_folds", cache, iterations=1)
    smooth = common.add(geo, "normal", "normals", fine, type=0)
    out = common.add(geo, "null", "OUT", smooth)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": solver.path(), "cloth": cloth.path(),
              "best_frame": start + 60, "frames": [start, start + 72],
              "check": "step from the start frame; if it slides off, raise the grip "
                       "(friction keys on the solver); write the cache before rendering"}
    if not stage:
        return result

    shot = common.Shot(name)
    shot.geometry(out, "silk")
    shot.geometry(thing, "object")
    shot.geometry(ground, "floor")
    shot.material("silk", f"/{name}/silk", base=0.8, base_colorr=color[0],
                         base_colorg=color[1], base_colorb=color[2], specular=0.6,
                         specular_roughness=0.4, specular_anisotropy=0.6, sheen=0.3,
                         sheen_colorr=min(color[0] * 3, 1.0),
                         sheen_colorg=min(color[1] * 3 + 0.02, 1.0),
                         sheen_colorb=min(color[2] * 3 + 0.02, 1.0))
    shot.material("object", f"/{name}/object", base=0.6, base_colorr=0.18, base_colorg=0.18,
                  base_colorb=0.19, specular_roughness=0.4)
    polished = shot.material("floor", f"/{name}/floor", base=0.6, base_colorr=0.03,
                             base_colorg=0.03, base_colorb=0.033, specular=0.35)
    common.vary(polished, "specular_roughness", 0.1, 0.4, size=0.8)
    shot.assign()
    shot.around((centre[0], floor, centre[2]), reach / 0.9)
    aim = (centre[0], centre[1] * 0.7, centre[2])
    eye = (centre[0] + reach * 0.6, centre[1] + reach * 2.0, centre[2] + reach * 4.6)
    shot.camera(eye, rotate=common.aim(eye, aim), focal=60.0)
    for label, place, width, height, radiance, colour in (
            ("key", (-2.5, 2.8, 1.2), 1.0, 1.6, 10.0, (1.0, 0.92, 0.82)),
            ("rim", (2.4, 1.6, -2.2), 0.4, 2.4, 14.0, (0.7, 0.8, 1.0)),
            ("fill", (2.5, 1.2, 2.5), 2.0, 2.0, 0.9, (0.85, 0.9, 1.0))):
        shot.area_light(label, place, aim, width, height, radiance, colour)
    shot.dome(0.09)
    shot.karma()
    result.update(shot.finish())
    return result
