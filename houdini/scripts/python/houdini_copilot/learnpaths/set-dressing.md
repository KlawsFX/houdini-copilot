---
title: Set dressing
level: intermediate
summary: Dress a scene in layers, from masks and large forms to packed, varied instances with depth.
nodes: Sop/file, Sop/matchsize, Sop/maskbyfeature, Sop/attribnoise, Sop/attribwrangle, Sop/scatter, Sop/attribrandomize, Sop/pack, Sop/copytopoints, Sop/distancefromtarget
---
## Bring assets in once
Goal: a few asset variants loaded one time each, at the right size and sitting on the ground.
Concepts: Sop/file, packed disk primitive, Sop/matchsize, Justify Y, real scale, up axis
Done when: at least two asset variants are loaded as packed primitives, each with a bounding box height that is realistic for what it is, and its base at Y 0.

## Masks for where things grow
Goal: a density attribute on the ground that says where each kind of thing may go.
Concepts: Sop/maskbyfeature, slope, ambient occlusion, Sop/attribnoise, clump mask, density
Done when: the ground has a density attribute with values from 0 to 1, with both zero and non-zero points, built from a feature mask times a noise mask.

## First pass, large forms
Goal: a few big pieces scattered by that density.
Concepts: Sop/scatter, Use Density Attribute, Force Total Count, global seed, pscale, hero
Done when: a scatter reads the density attribute, its point count is under 20, and the points carry pscale.

## Second pass, gather around
Goal: medium pieces that cluster just outside the large ones and never inside them.
Concepts: Sop/attribwrangle, nearpoint, removepoint, second input, avoidance radius, band
Done when: the second scatter uses a different seed, has at least five times the first pass point count, and no point is closer to a large point than that point's pscale.

## Variation and variants
Goal: each point differs in size, lean and which variant it will receive.
Concepts: Sop/attribrandomize, pscale range, orient, cone angle, variant attribute, rand
Done when: pscale spans at least 0.7 to 1.4, orient is present, and a variant integer takes at least three different values.

## Packed instancing
Goal: every point gets a copy of only its own variant, as packed instances.
Concepts: Sop/pack, Sop/copytopoints, Pack and Instance, Piece Attribute, packed primitives, variant
Done when: the copy output has packed primitives equal to the point count, and at least three variants appear.

## Depth and transitions
Goal: detail thins out away from the camera, and joins between surfaces are covered.
Concepts: Sop/distancefromtarget, dist, foreground, midground, background, transition layer
Done when: a small-layer scatter has a dist attribute and its point count is lower than before thinning, and a transition layer sits at the foot of the large pieces.

Exercise: Dress a small scene in at least three layers: large, medium and small. Add a transition layer, per-copy variation and a foreground element near the camera.
