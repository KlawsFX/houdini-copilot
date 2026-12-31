---
title: Particles (POP networks)
when: Particle systems: emitters, forces, collisions, trails, geometry instanced on particles.
nodes: Object/dopnet, Dop/popobject, Dop/popsolver, Dop/popsource, Dop/popforce, Dop/popdrag, Dop/popcollisiondetect, Dop/popwrangle, Dop/popkill, Dop/popinstance, Sop/dopimport, Sop/copytopoints, Sop/trail, Sop/filecache
---
## Workflow

Particles are simulated in a DOP network. There is no SOP-level POP solver, so create a `dopnet` object and work inside it. Stay within the hardware limits and keep the birth count low while drafting.

1. In the dopnet, create `popobject` and `popsolver`. Wire the object to the solver's first input (Object). The solver's second input (Pre-Solve) takes forces and modifiers. The third input (Sources, post-solve) takes emitters.
2. `popsource` emits particles. Leave Geometry Source (usecontextgeo) on Use Parameter Values and set SOP (soppath) to the emitter geometry. Choose Emission Type (emittype).
3. `popforce` for gravity. Its default force is zero, so set Force (force) to 0, -9.81, 0 in metres. Add `popdrag` for air resistance. `popwrangle` handles custom per-particle attributes with VEX.
4. `popcollisiondetect` for collisions. Set SOP Path (soppath) to the collider and Response (response) to Die, Stop, Stick or Slide. For bouncing, use static or RBD objects instead.
5. `popkill` removes particles by rule or by bounds.
6. Turn on the display flag on the solver or a node after it.
7. Bring the result back to SOPs with `dopimport`. Cache with `filecache`.
8. To show geometry on particles, use `copytopoints` after `dopimport`, or `popinstance` inside DOPs. For streaks, add `trail` and set Result Type (result) to Connect as Polygons.

## Settings that matter

- Const. Birth Rate (constantrate) on `popsource`. The default is large. Draft with a few hundred.
- Life Expectancy (life) sets how long particles live. Age Particles (doage) on the solver must be on to retire them.
- Initial Velocity (initvel) and Velocity (vel) set the launch speed and direction.
- Max Substeps (substeps) on the solver. Raise it if particles pass through colliders.
- Enable Collision Detection (docollision) on the solver.
- Trail Length (length) on `trail`. Keep it short.

## Check the result

- Cook frames in order. Read the `dopimport` point count at several frames: it should rise with births and flatten when particles start dying.
- Check attributes `v`, `age` and `P`. Compare the bounding box over time.
- With gravity on, the highest and lowest `P.y` should drift down. If nothing moves, the force or the solver wiring is wrong.
- After adding a collider, compare the lowest point with the collider top.
- Read node errors and warnings in the dopnet after each cook.

## Avoid

- Forgetting that Force (force) starts at zero.
- Leaving a force, emitter or collider unwired. Only nodes connected to the solver run.
- Millions of births while drafting.
- Instancing heavy geometry before the motion is approved.
- Writing per-particle expressions as normal parameters. Use VEX for values that must vary per particle.
