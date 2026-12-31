"""Water in a real set, and water putting out a fire.

- water_floor: a FLIP splash that collides with the set's floor. Where the
  water nears the walls of its box, the surface is lowered under the floor
  along an irregular line, so no straight edge shows; fine ripples of 4 to
  34 cm keep a calm sheet from mirroring lamps as white plates.
- fire_quench: fire that a wave of water puts out. The water mesh is a moving
  collider in the pyro solver (it pushes air ahead of itself), fuel goes out
  where the water reaches it, and thin smoke rises from the same spots.
"""

from __future__ import annotations

import hou

from . import common

BROKEN_FLOOR = r'''import random

node = hou.pwd()
geo = node.geometry()
random.seed(node.evalParm("seed"))
size, tile = 2.4, 0.3
count = int(size / tile)
box = hou.sopNodeTypeCategory().nodeVerb("box")
xform = hou.sopNodeTypeCategory().nodeVerb("xform")
for ix in range(count):
    for iz in range(count):
        part = hou.Geometry()
        box.setParms({"size": (tile * 0.97, 0.12, tile * 0.97)})
        box.execute(part, [])
        x, z = -size / 2 + (ix + 0.5) * tile, -size / 2 + (iz + 0.5) * tile
        lift = random.uniform(-0.012, 0.012) + (0.035 if random.random() < 0.08 else 0.0)
        lift += 0.07 * max(0.0, (x * x + z * z) ** 0.5 / (size / 2) - 0.55)  # a shallow hollow
        xform.setParms({"t": (x, -0.06 + lift, z),
                        "r": (random.uniform(-2.5, 2.5), random.uniform(-4, 4),
                              random.uniform(-2.5, 2.5))})
        moved = hou.Geometry()
        xform.execute(moved, [part])
        geo.merge(moved)
'''

EDGES = r'''// Lower the sheet towards the walls of the sim box, along an uneven line.
vector centre = chv("centre"), half = chv("half");
float u = abs(@P.x - centre.x) / half.x, v = abs(@P.z - centre.z) / half.z;
float inside = min(half.x, half.z) * (1.0 - pow(pow(u, 3.2) + pow(v, 3.2), 1.0 / 3.2));
float wobble = (noise(@P * set(3, 0, 3)) - 0.5) * 0.12 + (noise(@P * set(11, 0, 11)) - 0.5) * 0.05;
float keep = smooth(0.04 + wobble * 0.5, 0.16 + wobble, inside);
float low = 1.0 - smooth(0.05, 0.12, @P.y - chf("floor"));  // drops and crowns stay
@P.y -= 0.08 * (1.0 - keep) * low;
'''

RIPPLES = r'''// Small waves on the flat parts only.
vector n = normalize(v@N);
float flat = smooth(0.85, 0.99, n.y) * (1.0 - smooth(0.03, 0.12, @P.y - chf("floor")));
float height = 0;
for (int i = 0; i < 9; i++) {
    float length = fit(rand(i + 3.1), 0, 1, 0.04, 0.34);
    float turn = rand(i + 7.7) * 2 * M_PI;
    float speed = sqrt(9.81 * length / (2 * M_PI));
    height += sin((@P.x * cos(turn) + @P.z * sin(turn) - @Time * speed) * 2 * M_PI / length
                  + rand(i) * 6.28) * length;
}
@P.y += height * chf("ripples") * 0.004 * flat;
'''


def water_floor(floor: str = "", drop: str = "", particle_sep: float = 0.012,
                speed: float = 1.5, area: float = 3.2, seed: int = 4,
                name: str = "water_floor",
                stage: bool = True) -> dict:
    geo = common.new_geo(name)
    if floor:
        ground = common.source(geo, floor, "set_floor", "null")
    else:
        ground = common.python_sop(geo, "set_floor", BROKEN_FLOOR, spec=[
            ("seed", "Seed", int(seed), 0, 100)])
    slab = ground.geometry().boundingBox()
    height, middle = slab.maxvec()[1], slab.center()
    blob = common.source(geo, drop, "water_to_drop", "sphere", type="polymesh", rows=24,
                         cols=48, rad=(0.28, 0.36, 0.28),
                         t=(middle[0], height + 0.7, middle[2]))
    box = blob.geometry().boundingBox()
    centre = box.center()
    # Down to the lowest slab, so water runs into the gaps and lies there.
    low = max(slab.minvec()[1], height - 0.4)
    tank = (area, max(box.maxvec()[1] - low + 0.4, 1.0), area)
    container = common.add(geo, "flipcontainer", "container", particlesep=particle_sep)
    container.parmTuple("size").set(tank)
    container.parmTuple("t").set((centre[0], low - 0.03 + tank[1] / 2.0, centre[2]))
    pour = geo.createNode("flipboundary", "drop_once")
    for index in range(3):
        pour.setInput(index, container, index)
    pour.setInput(3, blob)
    pour.parm("type").set("source")
    pour.parm("activate").setExpression("$F <= 2")
    pour.parm("velocityy").set(-speed)
    walls = geo.createNode("flipcollide", "set_collides")
    for index in range(3):
        walls.setInput(index, pour, index)
    walls.setInput(3, ground)
    solver = geo.createNode("flipsolver", "solver")
    for index in range(3):
        solver.setInput(index, walls, index)
    # A backstop under the set, so water leaking between slabs does not fall for ever.
    solver.parm("useground").set("ground")
    solver.parm("ground_posy").set(low)
    surface = geo.createNode("particlefluidsurface", "surface")
    surface.setInput(0, solver, 0)
    surface.setInput(1, solver, 1)
    surface.setInput(2, solver, 2)
    surface.parm("particlesep").set(particle_sep)
    sunk = common.wrangle(geo, "no_box_edges", EDGES, surface)
    normals = common.add(geo, "normal", "normals", sunk, type=0)
    ripples = common.wrangle(geo, "ripples", RIPPLES, normals, spec=[
        ("ripples", "Ripples", 1.0, 0.0, 4.0)])
    for node in (sunk, ripples):
        group = node.parmTemplateGroup()
        if node is sunk:
            group.append(hou.FloatParmTemplate("centre", "Box Centre", 3,
                                               default_value=tuple(centre)))
            group.append(hou.FloatParmTemplate("half", "Box Half Size", 3,
                                               default_value=(area / 2.0,) * 3))
        group.append(hou.FloatParmTemplate("floor", "Floor Height", 1,
                                           default_value=(height,)))
        node.setParmTemplateGroup(group)
    cache = common.add(geo, "filecache", "cache", ripples)
    out = common.add(geo, "null", "OUT", cache)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": solver.path(), "floor": ground.path(),
              "best_frame": 14, "frames": [1, 60],
              "check": "step from frame 1; then check_sim for water on the walls; "
                       "write the cache before rendering"}
    if not stage:
        return result

    shot = common.Shot(name)
    shot.geometry(out, "water")
    shot.geometry(ground, "floor")
    shot.material("water", f"/{name}/water", base=0.0, transmission=1.0, specular=1.0,
                  specular_IOR=1.333, specular_roughness=0.01,
                  transmission_colorr=0.92, transmission_colorg=0.96, transmission_colorb=0.97)
    wet = shot.material("floor", f"/{name}/floor", base=0.8, base_colorr=0.06,
                        base_colorg=0.055, base_colorb=0.05, specular=0.6)
    common.vary(wet, "specular_roughness", 0.05, 0.5, size=0.35)
    shot.assign()
    shot.around((centre[0], height, centre[2]), area / 3.2)
    aim = (centre[0], height + 0.1, centre[2])
    eye = (centre[0] + 0.6, height + 1.0, centre[2] + 2.3)
    shot.camera(eye, rotate=common.aim(eye, aim), focal=50.0)
    for label, place, width, height_, radiance, colour in (
            ("key", (-2.0, 2.0, -0.5), 1.2, 0.8, 6.0, (1.0, 0.9, 0.78)),
            ("back", (0.8, 1.0, -2.2), 2.4, 0.5, 5.0, (0.7, 0.82, 1.0)),
            ("top", (0.0, 3.0, 0.5), 2.0, 2.0, 0.6, (1.0, 1.0, 1.0))):
        shot.area_light(label, place, aim, width, height_, radiance, colour)
    shot.dome(0.06)
    shot.karma()
    result.update(shot.finish())
    return result


# -------------------------------------------------------------- fire quench
WAVE = r'''// Stand-in water: a rounded front crossing the fire, then lying there.
float from = chf("arrive"), take = chf("crossing");
float travel = clamp((@Frame - from) / take, 0.0, 1.0);
float front = fit(travel, 0, 1, -1.9, 1.1);
float lip = smooth(0.0, 0.3, front - @P.x);
if (@P.y > 0.02) @P.y *= 0.25 + 0.75 * lip * (0.8 + 0.4 * noise(@P * 5 + @Time));
@P.x = min(@P.x, front + 0.08 * (noise(set(@P.z * 6, @Time, 0)) - 0.5));
'''

OUT_FUEL = r'''// Prev_Frame carries what already went out; input 1 is the water.
if (i@out == 0 && volumesample(1, 0, @P + set(0, 0.03, 0)) < 0.02) {
    i@out = 1;
    f@out_time = @Time;
}
'''

FUEL = r'''float flicker = noise(set(@P.x * 9, @Time * 3, @P.z * 9));
// Holes and hot patches: an evenly fed disc burns as a flat cake with streaks.
float cells = noise(set(@P.x * 5, @Time * 2.5, @P.z * 5)) * 0.65 + flicker * 0.35;
float burning = i@out == 0 ? 1.0 : 0.0;
f@density = 0.0;
f@temperature = burning * fit(cells, 0.44, 0.6, 0.15, 1.7);
f@burn = burning * fit(cells, 0.46, 0.6, 0.0, 1.0);
if (i@out == 1) {                       // thin smoke where it went out
    float since = @Time - f@out_time;
    f@density = 0.5 * exp(-since / 0.9) * fit01(noise(@P * 14 + @Time), 0.2, 1.0);
    f@temperature = 0.3 * exp(-since / 0.5);
    // Rise from the top of the water: inside it the collider swallows it.
    vector hits[], uvws[];
    int prims[];
    int count = intersect_all(1, set(@P.x, -10, @P.z), {0, 20, 0}, hits, prims, uvws);
    float top = 0;
    for (int i = 0; i < count; i++) top = max(top, hits[i].y);
    @P.y = top + chf("lift") + 0.02 * rand(@ptnum);
}
v@v = set(0, 0.4, 0);
// Smoke points are wider: at the flame's size it rises as separate specks.
f@pscale = chf("../fuel_points/dist") * (i@out == 1 ? 3.0 : 1.0);
'''

MASK = r'''vector p = @P; p.y = 0;
if (length(p) > 0.45 * (0.8 + 0.4 * noise(@P * 4))) removepoint(0, @ptnum);
@P.y = 0.03 + 0.02 * rand(@ptnum);
'''


def fire_quench(water: str = "", arrive: int = 30, crossing: int = 24,
                voxel: float = 0.01, name: str = "fire_quench",
                stage: bool = True) -> dict:
    geo = common.new_geo(name)
    if water:
        wave = common.source(geo, water, "water", "null")
    else:
        block = common.add(geo, "box", "water_block", sizex=3.2, sizey=0.16, sizez=1.7,
                           divrate1=65, divrate2=4, divrate3=35, type="polymesh")
        block.parm("ty").set(0.08)
        block.parm("tx").set(-0.35)
        wave = common.wrangle(geo, "water", WAVE, block, spec=[
            ("arrive", "Arrives at Frame", float(arrive), 1.0, 200.0),
            ("crossing", "Crossing Frames", float(crossing), 4.0, 100.0)])
    moving = common.add(geo, "trail", "water_velocity", wave, result="velocity")
    field = common.add(geo, "vdbfrompolygons", "water_distance", moving,
                       voxelsize=float(voxel) * 2.0)
    field.parm("distancename").set("collision")
    # The water's own velocity goes along, so it pushes the air ahead of it.
    field.parm("numattrib").set(1)
    field.parm("attribute1").set("point.v")
    field.parm("attributevdbname1").set("v")
    for parm in ("exteriorbandvoxels", "interiorbandvoxels"):
        field.parm(parm).set(4)

    disc = common.add(geo, "grid", "fuel_area", sizex=1.2, sizey=1.2, rows=2, cols=2)
    cloud = common.add(geo, "scatter::2.0", "fuel_points", disc, npts=2500)
    common.controls(cloud, "Fuel", [("dist", "Point Radius", float(voxel) * 1.6, 0.005, 0.1)])
    shaped = common.wrangle(geo, "fuel_shape", MASK, cloud)
    memory = geo.createNode("solver", "goes_out")
    memory.setInput(0, shaped)
    memory.setInput(1, field)
    inside = memory.node("d/s")
    step = inside.createNode("attribwrangle", "reached_by_water")
    step.setInput(0, inside.node("Prev_Frame"))
    step.setInput(1, inside.node("Input_2"))
    step.parm("snippet").set(OUT_FUEL)
    inside.node("OUT").setInput(0, step)
    fuel = common.wrangle(geo, "burning_fuel", FUEL, memory, moving, spec=[
        ("lift", "Smoke Above Water (m)", float(voxel) * 4.0, 0.0, 0.3)])
    raster = common.add(geo, "volumerasterizeattributes", "fuel_volumes", fuel,
                        voxelsize=float(voxel))
    raster.parm("attributes").set("density temperature burn v")
    if raster.parm("densityattrib"):
        raster.parm("densityattrib").set("")

    # An SDF we build ourselves: the solver's own conversion of a flat moving
    # block swallowed every field in the box.
    solver = common.add(geo, "pyrosolver", "solver", raster, field, startframe=1,
                        divsize=float(voxel), substeps=2, closeystatus="below",
                        closeyat=0.0, col_type="volumevel", col_usevolumevelocity=1,
                        collisionvel="v")
    for parm, value in (("flames_lifespan", 0.45), ("buoyancylift", 0.12),
                        ("enable_disturbance", 1), ("disturbance", 1.0),
                        ("enable_turbulence", 1), ("turbulence", 0.3),
                        ("tempcooling", 0.9),
                        ("enable_dissipation", 1), ("dissipation", 0.1)):
        if solver.parm(parm) is not None:
            solver.parm(parm).set(value)
    # Karma only marches where there is density: flame without any is cut off
    # in blocks as soon as there is smoke elsewhere in the box.
    soot = common.add(geo, "volumewrangle", "soot", solver)
    # No group: it would hide the flame volume from the wrangle.
    soot.parm("snippet").set("@density = max(@density, 0.1 * @flame);")
    baked = common.add(geo, "pyrobakevolume", "look", soot)
    out = common.add(geo, "null", "OUT", baked)
    water_out = common.add(geo, "null", "OUT_water", wave)
    common.finish_geo(geo, out)
    result = {"geo_path": geo.path(), "controls": solver.path(), "water": wave.path(),
              "goes_out_in": memory.path(), "frames": [1, arrive + crossing + 36],
              "check": "step from frame 1: flames burn, go out where the water "
                       "reaches, thin smoke after; cache before rendering"}
    if not stage:
        return result

    shot = common.Shot(name)
    shot.geometry(out, "fire")
    shot.geometry(water_out, "water")
    ground = common.add(geo, "grid", "floor", sizex=10.0, sizey=10.0)
    ground.parm("ty").set(-0.002)
    shot.geometry(ground, "floor")
    # Without the pyro shader Karma draws the smoke and no flame at all.
    shot.material("fire", f"/{name}/fire", kind="kma_pyroshader", enablefire=1,
                  fireint_volumename="flame", fireintscale=18.0, firetempscale=2000.0)
    shot.material("water", f"/{name}/water", base=0.0, transmission=1.0, specular=1.0,
                  specular_IOR=1.333, specular_roughness=0.02)
    wet = shot.material("floor", f"/{name}/floor", base=0.7, base_colorr=0.05,
                        base_colorg=0.045, base_colorb=0.04, specular=0.5)
    common.vary(wet, "specular_roughness", 0.15, 0.55, size=0.5)
    shot.assign()
    aim = (0.0, 0.35, 0.0)
    eye = (0.4, 0.9, 3.2)
    shot.camera(eye, rotate=common.aim(eye, aim), focal=50.0)
    shot.area_light("rim", (1.8, 1.6, -2.0), aim, 0.5, 2.0, 14.0, (0.6, 0.74, 1.0))
    # From behind, so the water and the thin smoke after the fire are seen.
    # Off to the side: straight behind, the water mirrors it as white sheets.
    shot.area_light("back", (-3.4, 2.4, -1.4), aim, 1.0, 1.6, 9.0, (0.75, 0.84, 1.0))
    shot.area_light("fill", (-2.2, 1.4, 1.6), aim, 1.0, 1.0, 0.8, (1.0, 0.86, 0.7))
    shot.karma()
    result.update(shot.finish())
    return result
