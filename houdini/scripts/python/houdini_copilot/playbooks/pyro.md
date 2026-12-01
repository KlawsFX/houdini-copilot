---
title: Pyro (smoke, fire, explosions)
when: Smoke, fire, explosions and other gaseous simulations.
nodes: Sop/pyrosource, Sop/attribnoise, Sop/volumerasterizeattributes, Sop/pyrosolver, Sop/pyroburstsource, Sop/pyrosourcespread, Sop/collisionsource, Sop/vdbfrompolygons, Sop/filecache
---
## Workflow

Work at SOP level with the Pyro Solver. Only build a DOP network if the user needs custom microsolvers. Stay within the hardware limits and draft coarse first.

1. `pyrosource` turns the emitter geometry into points carrying simulation attributes. Use its Initialize menu: Source Smoke for smoke, Source Fuel for sparse fire. Use `pyroburstsource` for explosions, or `pyrosourcespread` for fire spreading over a surface.
2. `attribnoise` on those points breaks up constant emission.
3. `volumerasterizeattributes` converts the points into named volumes. List them in Attributes (attributes), for example `density temperature v`.
4. `pyrosolver` takes the volumes on input 1 and collision geometry on input 2. Run its Quick Setups entries Initialize Sources, then Initialize Smoke, Fire or Explosion. Check the Sourcing tab afterwards.
5. Collisions: build an SDF with `collisionsource` or `vdbfrompolygons`, feed it to input 2 and set Collision Type (col_type) to match.
6. `filecache` after the solver caches the result.

## Settings that matter

- Voxel Size (divsize) on the solver sets cost and detail. Use the same value in the rasterize node's Voxel Size (voxelsize). Start at 3 to 5 times the final value.
- Simulation Type (solver): Sparse is the default and cheapest. Dense only when velocity is needed away from visible smoke.
- Reference Fields (resize_field) and Padding (resize_padding) control container growth. If smoke is clipped, raise the padding. Limit Maximum Size (clampsize) caps memory.
- Max Substeps (substeps): 1 is fine for drafts. Raise it for fast motion.
- Look: Buoyancy Scale (buoyancylift), Cooling Rate (tempcooling), Dissipation (dissipation). Add Turbulence (turbulence) first, then Disturbance (disturbance), small.
- Flame Lifespan (flames_lifespan) sets how long fire lives.
- Start Frame (startframe) must match the first frame with sources.

## Check the result

- Cook frame 1, then later frames one at a time. The output volumes are `density`, `temperature`, `flame` and `vel`.
- The bounding box should grow between frames. If it never grows, sourcing is empty.
- Before rasterizing, check the point attributes are non-zero. After, check the volumes are named after the attributes.
- Read errors and warnings after each cook.
- Frame 1 can be empty if the source starts later. Look at frame 5 or later.

## Avoid

- A different voxel size in the rasterize node and the solver.
- Jumping to a late frame before earlier ones are cooked. The solver runs frame by frame from Start Frame. Use Reset Simulation (resimulate) after changing sources.
- Animating the points of `pyroburstsource`. Its parameters are driven by attributes.
- An unlimited container on a first test.
- Raising resolution before motion and timing are right.
