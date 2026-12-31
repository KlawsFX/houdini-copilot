---
title: Curves and profiles
level: intermediate
summary: Model from curves: a bent pipe swept along a framed path, a bottle revolved from a profile with wall thickness, and a sagging cable.
nodes: Sop/curve, Sop/resample, Sop/polybevel, Sop/orientalongcurve, Sop/sweep, Sop/circle, Sop/polyfill, Sop/revolve, Sop/polyextrude, Sop/attribwrangle, Sop/labs::cable_generator
---
## A path with a frame
Goal: a rounded, evenly spaced path in metres that carries a frame for the sweep.
Concepts: Sop/curve, Primitive Type, Sop/polybevel, Group Type Points, Sop/resample, Length, Sop/orientalongcurve
Done when: a polygon curve with at least 4 points exists at a real size of about 3 m, a bevel on its corner points rounds the bends, a resample gives even segments, and the points carry both N and up after the orient node.

## Sweep a pipe
Goal: a round pipe following the path, at a real pipe size.
Concepts: Sop/sweep, Sop/circle, Primitive Type Polygon, second input, Radius, Columns, real scale
Done when: a sweep has the path on its first input and a closed circle on its second, the pipe radius is about 57 mm, it has 24 columns, and the section does not twist along the bends.

## Caps and UVs
Goal: a closed pipe with flat quad caps and square texels.
Concepts: End Cap Type None, Sop/polyfill, Fill Mode, Quadrilateral Grid, Deform Patch, Compute UVs, Length-Weighted UVs
Done when: both ends are filled by a polyfill, the model check reports zero open edges and no duplicate points, a uv attribute exists, and V runs well past 1 along the pipe.

## Revolve a bottle
Goal: a bottle surface spun from a half profile, with no point on the axis.
Concepts: Sop/curve, radius on X, height on Y, Sop/revolve, Divisions, Sop/polyfill, Quadrilateral Grid
Done when: a revolve with at least 48 divisions exists, the bottle is about 0.30 m tall and 0.075 m wide, no point lies exactly on the axis, and the base is closed by a quad fill.

## A real wall
Goal: a bottle with a glass wall instead of a single surface.
Concepts: Sop/polyextrude, Distance, Output Back, Extrusion Mode, Point Normal, Reverse Cross Sections, outside size
Done when: an extrude with Output Back on adds a wall of 2 to 4 mm, the outer bounding box is unchanged from the revolve, and the model check reports no inside out.

## A sagging cable
Goal: a cable that droops under its own weight, pinned at both ends.
Concepts: Sop/attribwrangle, cosh, sag, span, rand, Sop/labs::cable_generator, Sop/sweep
Done when: the cable's middle points are lower than its two end points, the sag is 4 to 8 percent of the span, the ends still sit on the plugs, and its radius is 4 to 10 mm.

Exercise: Build three cables of different lengths and sag, swept from one profile with caps. Keep the pipe and the bottle in the scene and end with a clean model check on each.
