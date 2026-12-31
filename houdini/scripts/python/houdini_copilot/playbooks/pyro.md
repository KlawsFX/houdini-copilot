---
title: Pyro (smoke, fire, explosions)
when: Smoke, fire, explosions and other gaseous simulations.
nodes: Sop/pyrosource, Sop/attribnoise, Sop/volumerasterizeattributes, Sop/pyrosolver, Sop/pyroburstsource, Sop/pyrotrailpath, Sop/pyrotrailsource, Sop/pyrosourcespread, Sop/pyrobakevolume, Sop/pointreplicate, Sop/collisionsource, Sop/vdbfrompolygons, Sop/filecache
---
## Start from a preset

`setup_pyro_sim` with a `preset` builds one of Houdini's own tuned setups: sources, a tuned solver (soot, shredding, timing) and a `pyrobakevolume` for the look. Use it for every explosion, fireball, shockwave, fire or smoke plume.

- Ground explosion, wide and low, with fire trails and dark smoke: `groundexplosion`. Finer two-solver variants: `groundexplosiona`, `groundexplosionb`.
- In the air: `aerialexplosion`, `aerialbarrage`, `aerialgroundbarrage`.
- One rising ball of fire: `fireball`, `fireballwithtrails`, `dustfireball`, `shockwavefireball`.
- A ring along the ground: `groundshockwave`, `staggeredgroundshockwaves`, `synchronizedgroundshockwaves`.
- Fire: `bonfire`, `candleflame`, `smokelessflame`, `spreadingfire`, `stylizedfire`.
- Smoke: `billowysmoke`, `wispysmokea`, `wispysmokeb`, `dryice`.
- Small hits: `muzzleflash`, `bullethits`, `debrisdust`. Jet: `thrusterexhaust`.
- On the GPU (OpenCL, mind the free VRAM): `gpugroundexplosion`, `gputorch`.

Read the returned node paths. Change parameters; keep the wiring.

## Shape a preset

Work in this order, stepping the sim after each change.

1. Layout. Each point going into `pyroburstsource` is one burst, so their positions decide the silhouette: a row gives a wide, low wall of fire, a tight cluster one tall column. In `groundexplosion` they come from two `pointreplicate` nodes: Points per Point (nptsperpt) sets how many, Size (size) and Uniform Scale (scale) how far apart.
2. Size of each ball, on `pyroburstsource`: Initial Size (size), Outward Expansion (outexpscale), Velocity (vscale), Rings per Blast (copynum).
3. Timing: the `startframe` point attribute staggers the bursts. Time Scale (timescale) on the solver speeds the whole blast.
4. Height: Buoyancy Scale (buoyancylift) and Cooling Rate (tempcooling). Low buoyancy keeps it on the ground.
5. Dark smoke: on the solver, Emit Density From Flame (soot_doemit) with Emission Scale (soot_amount), and a low Dissipation (dissipation). On `pyrobakevolume`, a dark Smoke Color (smokecolor) and a higher Density Scale (densityscale).
6. Fire: on `pyrobakevolume`, the scatter Intensity Scale (kscatter) and its colour ramp. Flame Lifespan (flames_lifespan) on the solver.
7. Trails: `pyrotrailpath` sets their number (copynum) and speed (vscale).

To resize the whole effect, scale the layout, burst sizes, container and voxel size together.

## Building by hand

Only when no preset fits. Work at SOP level; build a DOP network only for custom microsolvers.

1. `pyrosource` turns emitter geometry into points with simulation attributes (Initialize menu: Source Smoke or Source Fuel). `pyrosourcespread` spreads fire over a surface. `attribnoise` breaks up constant emission.
2. `volumerasterizeattributes` converts the points into named volumes listed in Attributes (attributes), for example `density temperature v`.
3. `pyrosolver` takes the volumes on input 1 and collisions on input 2. Run its Quick Setups: Initialize Sources, then Initialize Smoke, Fire or Explosion.
4. Collisions: an SDF from `collisionsource` or `vdbfrompolygons` on input 2, with Collision Type (col_type) to match. For a flat floor, Y Ground Plane (closeystatus) is enough.
5. `pyrobakevolume` after the solver, displayed. `filecache` caches the result.

Rasterizing a `pyroburstsource` or `pyrotrailsource` needs Attributes `density temperature burn v`, Source Attribute (filterbysrcattrib) on and Coverage Attribute (densityattrib) empty. With the default coverage attribute, density comes out hundreds of times too strong and flame stays at zero.

## Settings that matter

- Voxel Size (divsize) sets cost and detail. A preset's value is already a draft. By hand, start at 3 to 5 times the final value and match it in the rasterize node.
- Padding (resize_padding) if smoke is clipped. Limit Maximum Size (clampsize) caps memory.
- Max Substeps (substeps): 1 for drafts.
- Turbulence (turbulence) first, then Disturbance (disturbance), small. Shredding (shredding) tears flames.
- Start Frame (startframe) must match the first frame with sources.

## Check the result

- Cook frame by frame from Start Frame; use Reset Simulation (resimulate) after changing sources. Never jump to a late frame.
- The bounding box should grow between frames, and `flame` must be above zero while the fire burns.
- Capture with the `pyrobakevolume` displayed and the viewport in perspective, once while the fire burns and once when it is mostly smoke. Plain white or grey smoke means the look node is not displayed: fix that before judging colour or comparing with a reference.

## Rejected looks and silent traps
- Detail added after the sim reads as fake: it comes from the solver. Round balls with crisp detail on them, no horns or mushroom caps.
- Late fire that looks like lava: it must cool over time (tempcooling), flames pointing up, old smoke lit by the scene.
- Karma cuts flame off in blocks where density is zero: give it a little (0.1 x `flame`).
- White smoke from what burned, black from what did not: advect a `burned` field and colour by it.
- Thin smoke that grows mushroom heads: weaker heat and a slow curling air flow draw threads.
- Dust has no temperature, and turbulence is weighted by it: use density as the influence field, or it gets none, silently.
- An empty collision input makes everything solid; a wind source must be one vector volume, not three. Guide wind works per direction: give the positive and negative parts as two sources.
- A sparse sim does not repeat exactly: never join two runs of one shot.
- Scripted stepping holds gigabytes: lower Cache Memory (cachemaxsize) to a few hundred MB.
- `check_sim` (more_tools) reports boxy velocity noise and fields cut by their grid.

## Motion against filmed fire
Colour matched to a photo says nothing about movement. Run `check_flicker` (found with more_tools) on the flames with `region` around them, then on a filmed reference saved as frames at the same frame rate, and compare `flickers_per_second` and `swing_percent`. A torch flickers about 10 times a second; an explosion rises fast and falls off slowly.

## Avoid

- Wiring an explosion from default nodes when a preset exists.
- Delivering a sim with the bare solver displayed.
- Animating the points of `pyroburstsource`.
- Raising resolution before motion and timing are right.
