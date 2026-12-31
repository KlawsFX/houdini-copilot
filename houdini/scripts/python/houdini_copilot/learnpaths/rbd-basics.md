---
title: RBD basics
level: intermediate
summary: Break solid objects into pieces, hold them with glue, and let them fall and collide.
nodes: Sop/box, Sop/grid, Sop/rbdmaterialfracture, Sop/rbdconfigure, Sop/rbdbulletsolver, Sop/rbdconstraintproperties, Sop/rbdmatchtransforms, Sop/debrissource, Sop/filecache
---
## Pieces from a solid
Goal: a closed shape broken into a manageable number of separate pieces.
Concepts: Sop/rbdmaterialfracture, closed solid, material type, piece count, name attribute, fracture level
Done when: a fracture output has between 20 and 200 pieces, each carrying a name attribute.

## Glue that holds them
Goal: the pieces stay together as one object until something hits them.
Concepts: constraint geometry, glue, constraint primitives, search radius, second output, strength
Done when: the fracture's second output has more than zero constraint primitives.

## Setting up the simulation
Goal: the pieces and their glue are packed and ready, with some pieces fixed in place.
Concepts: Sop/rbdconfigure, packed primitives, active attribute, static pieces, three connections
Done when: a configure node is wired after the fracture and at least one piece has active turned off.

## Falling and colliding
Goal: the object drops onto a floor and stays above it.
Concepts: Sop/rbdbulletsolver, ground plane, gravity, substeps, collision geometry, frame by frame
Done when: at a later frame the lowest point of the pieces is not below the floor height.

## Breaking on impact
Goal: the object holds under gravity and breaks when something strikes it.
Concepts: glue strength, Sop/rbdconstraintproperties, impact, constraint iterations, collision object
Done when: a moving collider is wired into the solver and the piece positions differ clearly from a run without it.

## Dust and debris
Goal: points marking where the pieces separate, ready to drive smoke or dust.
Concepts: Sop/debrissource, emission points, constraint breaking, attributes passed on, source for pyro
Done when: a debris source produces points at a later frame and none at frame 1.

Exercise: Build a falling wall. A wall of bricks stands on the floor, a heavy ball hits it, it collapses with a believable weight, and the result is cached.
