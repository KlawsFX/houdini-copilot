---
title: Hard-surface modeling
level: intermediate
summary: Model a machined, mirrored part at real size: block-out, clean cuts, an inset panel, bevelled edges, set normals and instanced bolts.
nodes: Sop/box, Sop/tube, Sop/circle, Sop/boolean, Sop/groupcreate, Sop/blast, Sop/polyextrude, Sop/mirror, Sop/polybevel, Sop/normal, Sop/copytopoints, Sop/merge, Sop/null
---
## Block out the primary form
Goal: half a part from a few large blocks at real size, on the ground, on the +X side.
Concepts: Sop/box, real scale, metres, primary form, half model, channel reference, Sop/merge
Done when: a merge of at least two boxes exists, all of it is at X 0 or above, its lowest point is at Y 0, its half width is about 0.2 m, and a box size uses a channel reference.

## Clean boolean cuts
Goal: a pocket and a through hole cut with no flush faces and no open cutters.
Concepts: Sop/boolean, Sop/tube, Operation, Subtract, End Caps, A-B Seams, overlapping cutter
Done when: a boolean at Subtract has a closed tube as its second input, the tube is 2 to 5 mm longer than the wall, A-B Seams is on, and the result has zero open edges.

## An inset panel
Goal: a shallow recessed panel on one large face, picked by direction.
Concepts: Sop/groupcreate, Enable Normal, Direction, Spread Angle, Sop/polyextrude, Inset, negative Distance
Done when: a group by normal holds only faces pointing one way, an inset extrude follows, a second extrude sinks the panel 2 to 5 mm, and open edges are still zero.

## Mirror the half
Goal: a symmetric part with a fused centre seam and no doubled faces.
Concepts: Sop/groupcreate, Enable Bounding Box, Sop/blast, Sop/mirror, Direction, Consolidate Seam, X = 0
Done when: no face lies on X = 0 before the mirror, the mirror uses direction 1, 0, 0 with Consolidate Seam on, the bounding box is symmetric around X 0, and there are no duplicate points.

## Bevel every hard edge
Goal: every hard edge softened by one width, with flat faces still shading flat.
Concepts: Sop/groupcreate, Min Edge Angle, Sop/polybevel, Distance, Divisions, Sop/normal, By Face Area
Done when: an edge group at 30 degrees feeds a bevel of one distance between 0.5 and 3 mm, a normal node uses By Face Area, and the model check reports no unbevelled hard edges.

## Bolts and the final check
Goal: a ring of instanced bolts, merged into one named output that passes the model check.
Concepts: Sop/circle, Divisions, Sop/copytopoints, Pack and Instance, Sop/merge, Sop/null, OUT
Done when: a circle with at least 6 points feeds a copy to points with packing on, the bolts sit 0.5 mm into the surface, a null named OUT is displayed, and the model check comes back clean.

Exercise: Model a small machined part, such as a control box, at real size. Cut two openings, inset a panel, mirror it, bevel every hard edge and add a ring of bolts. End with a clean model check on OUT.
