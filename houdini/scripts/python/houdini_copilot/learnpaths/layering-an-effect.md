---
title: Layering an effect
level: intermediate
summary: Build a shot like a senior artist: a cached hero collapse, then dust, pebbles and haze that all read from it.
nodes: Sop/rbdbulletsolver, Sop/debrissource, Sop/volumerasterizeattributes, Sop/pyrosolver, Sop/copytopoints, Sop/timeshift, Sop/filecache, Lop/sopimport, Lop/karmafogbox
---
## Plan the stack
Goal: a written plan of the layers before any simulation exists.
Concepts: hero, secondary, detail, atmosphere, budget, scale, one cache per layer
Done when: the scene holds a small collapsing wall at real scale in metres, with no secondary solver yet, and the learner has named all four layers and what feeds each.

## Approve the hero
Goal: a small hero collapse that is cheap, believable and cached before anything else is built.
Concepts: Sop/rbdbulletsolver, Sop/filecache, piece count, gravity, frame range, Load from Disk
Done when: a file cache after the bullet solver has written every frame, the pieces number under 150, and at a later frame their lowest point is not below the floor.

## Dust from the fracture
Goal: dust that is born where the pieces separate and moves with them.
Concepts: Sop/debrissource, Sop/volumerasterizeattributes, Sop/pyrosolver, velocity v, density, cached input
Done when: the dust solver's input traces back to the hero file cache and not to the live solver, the debris points carry density and v, and the dust voxel size is at least twice the hero's.

## Small detail
Goal: pebbles and grit scattered off the debris points at low cost.
Concepts: Sop/copytopoints, small rocks, point count, life, inherited velocity, budget
Done when: a copy node places small pieces on the debris points, their count is under 3000 at the busiest frame, and each carries v.

## Timing offsets
Goal: layers that arrive in the right order, not all on frame 1.
Concepts: Sop/timeshift, impact frame, start frame, lingering, overlap, frame offset
Done when: the dust layer's first non-empty frame is later than the hero's impact frame, and its density is still above zero at least 24 frames after the hero has come to rest.

## Separate layers and atmosphere
Goal: every layer cached on its own, with a haze layer last.
Concepts: Sop/filecache, Lop/sopimport, Lop/karmafogbox, density, one cache each, no merge
Done when: at least three separate file caches have written files, each layer enters Solaris through its own sopimport, and a fog box exists with density under 0.05.

Exercise: Build a three-layer shot of a wall collapsing: a cached hero, a dust layer sourced from it that starts after the impact, and a pebble or haze layer. Keep the whole stack under 1 million voxels and 150 pieces, and cache every layer on its own.
