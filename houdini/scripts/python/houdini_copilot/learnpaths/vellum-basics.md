---
title: Vellum basics
level: intermediate
summary: Cloth, pinned fabric, balloons and grains with the Vellum solver.
nodes: Sop/grid, Sop/sphere, Sop/box, Sop/vellumconstraints, Sop/vellumconstraints_grain, Sop/vellumsolver, Sop/vellumpostprocess, Sop/vellumattachconstraints, Sop/filecache
---
## A flat piece of cloth
Goal: a grid that is made ready to behave like fabric, with its constraints visible.
Concepts: Sop/vellumconstraints, cloth, constraint type, point spacing, constraint geometry, three outputs
Done when: a constraints node follows an even grid with the constraint type set to cloth.

## Falling onto something
Goal: the cloth drapes over a sphere instead of passing through it.
Concepts: Sop/vellumsolver, collider input, substeps, thickness, gravity, start frame
Done when: at a later frame the cloth points near the sphere are all outside its surface.

## Pinning
Goal: the cloth hangs from two of its corners like a hammock.
Concepts: point group, pin points, pin type, Sop/vellumattachconstraints, stiffness, stretch
Done when: a point group of corner points is named in the constraints and those points do not move between frames.

## Stiff or floppy
Goal: you can make the same cloth feel like silk, then like canvas.
Concepts: bend stiffness, stretch stiffness, constraint iterations, wrinkles, damping, wind drag
Done when: the bend stiffness differs from its default and the learner can explain how the look changed.

## Balloons and soft bodies
Goal: a sphere that inflates and bounces like a balloon.
Concepts: pressure constraint, pressure stiffness, closed surface, soft body, bounce, Sop/vellumsolver
Done when: a constraints node set to pressure feeds the solver and the sphere volume stays roughly constant over time.

## Grains
Goal: a pile of sand-like points that settles on a surface.
Concepts: Sop/vellumconstraints_grain, grain size, create points from volume, substeps, friction, stacking
Done when: the solver holds at least 1000 grain points and they come to rest above the ground.

Exercise: Build a flag on a pole. A cloth is pinned along one edge, moved by wind drag, shows folds at a stable stiffness, has a postprocess weld, and is cached.
