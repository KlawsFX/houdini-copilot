---
title: FLIP (liquids)
when: Water and other liquids, tanks, pours, splashes, viscous fluids, surfacing and whitewater.
nodes: Sop/flipcontainer, Sop/flipboundary, Sop/flipcollide, Sop/flipsource, Sop/flipsolver, Sop/particlefluidsurface, Sop/whitewatersource, Sop/whitewatersolver, Sop/whitewaterpostprocess, Sop/fluidcompress, Sop/filecache
---
## Workflow

Use the SOP FLIP nodes. A DOP network is only needed for custom microsolvers. Stay within the hardware limits and draft coarse.

1. `flipcontainer` defines the domain and the physics (gravity, viscosity, surface tension). Its three outputs are sources, container and collisions. Wire all three through each following node.
2. Add fluid. For a tank, turn on Enable Waterline (dowaterline) on the solver. For a pour, add `flipboundary` with a closed object on input 4 and set Boundary (boundarytype) to Velocity or Pressure. `flipsource` adds no fluid on its own: it turns a closed object into a `surface` volume to wire into that same input 4.
3. `flipcollide` goes before the solver. Put the obstacle on input 4.
4. `flipsolver` takes the three outputs on inputs 1 to 3. Its outputs are fluid particles, container and collisions.
5. `filecache`, optionally after `fluidcompress`, caches the particles. Cache before surfacing.
6. `particlefluidsurface` makes the mesh from the three solver outputs.
7. Whitewater: `whitewatersource`, `whitewatersolver`, `whitewaterpostprocess`, fed by the fluid cache. Cache whitewater separately.

## Settings that matter

- Particle Separation (particlesep) on the container sets particle count and cost. Draft at 3 to 4 times the final value. Use the same value on the surface and compress nodes.
- Size (size) of the container: enclose the action with room for splashes.
- Max Substeps (substeps) on the solver. If fast particles or objects leak, raise Global Substeps (substep) by 1 and match Velocity Substeps (computevelsubstep) on `flipcollide`.
- Volume Collide (dovolume) for closed solids, Surface Collide (dosurface) for thin meshes. Particle Collisions (collision) on the solver: Move Outside Collision for volumes only, Particle when surface collide is used.
- Viscosity: turn on Enable Viscosity (viscosity) and set Viscosity (default_viscosity) on the container. Slow fluids need a lower Time Scale (timescale).
- Surface: Voxel Scale (voxelsize) and Method (surfmethod) on `particlefluidsurface`. Convert To (conversion) chooses polygons or VDB.
- Whitewater Scale (scale) on `whitewatersolver`.

## Check the result

- Cook frames in order from Start Frame (startframe). The solver's point count should rise while sourcing, then stay stable.
- Check points have `v` and `pscale`. Compare the particle bounding box with the container: particles leaving it are deleted.
- Particles inside obstacles mean the collider is open or too thin.
- Surface: count primitives and check the bounds enclose the particles. An empty surface usually means a Particle Separation mismatch.
- Read errors and warnings after each cook.

## Avoid

- Open, flat or tiny source and collision geometry. Use closed solids.
- Full-strength Pressure sourcing at the first frame. It makes fast particles and leaks.
- Surfacing at final quality before the particle motion is approved.
- Running whitewater from an uncached fluid.
