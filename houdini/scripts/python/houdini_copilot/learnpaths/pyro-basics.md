---
title: Pyro basics
level: intermediate
summary: From a source shape to cached smoke and fire, at draft quality first.
nodes: Sop/sphere, Sop/box, Sop/pyrosource, Sop/attribnoise, Sop/volumerasterizeattributes, Sop/pyrosolver, Sop/collisionsource, Sop/filecache
---
## Source points
Goal: a shape that is turned into points carrying smoke attributes, ready to feed a simulation.
Concepts: Sop/pyrosource, density, temperature, point attributes, emitter shape, Initialize menu
Done when: a source node follows a shape and its output points have density and temperature attributes.

## From points to volumes
Goal: the source points become named volumes the solver can read.
Concepts: Sop/volumerasterizeattributes, voxel size, density volume, attribute list, bounding box
Done when: the output holds volumes named density and temperature with a non-empty bounding box.

## First smoke
Goal: a rising column of smoke that you can scrub in time at a coarse resolution.
Concepts: Sop/pyrosolver, Initialize Sources, Initialize Smoke, start frame, voxel size, container
Done when: at frame 20 the solver output has a density volume whose bounding box is larger than at frame 1.

## Shaping the look
Goal: the smoke behaves differently when you change a few forces, and you can say why.
Concepts: buoyancy, cooling rate, dissipation, turbulence, disturbance, Sop/attribnoise
Done when: at least two solver look parameters differ from their defaults and the learner can explain what each did.

## Fire
Goal: the same set-up burns, with a flame field that dies out as it rises.
Concepts: Initialize Fire, fuel, flame, flame lifespan, temperature, burn rate
Done when: the solver output has a flame volume with values above zero at a later frame.

## Meeting an obstacle
Goal: smoke that flows around a solid object instead of through it.
Concepts: Sop/collisionsource, collision SDF, second solver input, collision type, voxel size match
Done when: a collision shape is wired into the solver's second input and the smoke bounding box differs from a run without it.

## Cache it
Goal: a saved simulation on disk that plays back without re-simulating.
Concepts: Sop/filecache, frame range, cache path, Load from Disk, playback
Done when: a file cache after the solver has written files for the whole frame range.

Exercise: Build a campfire. Flames and smoke rise from a small base, a log blocks the flow, the resolution is coarse enough to scrub, and the finished result is cached.
