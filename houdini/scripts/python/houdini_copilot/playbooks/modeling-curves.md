---
title: Modeling from curves and profiles (sweep, revolve, loft)
when: Pipes, cables, trim, bottles, glasses, hulls, text: a section swept, revolved or lofted.
nodes: Sop/curve, Sop/resample, Sop/labs::curve_resample_by_density, Sop/polybevel, Sop/orientalongcurve, Sop/sweep, Sop/circle, Sop/polyfill, Sop/revolve, Sop/polyextrude, Sop/skin, Sop/font, Sop/fuse, Sop/matchsize, Sop/attribwrangle, Sop/labs::cable_generator
---
## Workflow

Read `modeling` first. Aim for a closed, all-quad solid at real size whose section never twists.

1. Path: `curve` in metres, Primitive Type (`outputtype`) Polygon, or NURBS or Bezier for smooth paths. Round sharp bends with `polybevel` on the corner points: Group Type (`grouptype`) Points, Distance (`offset`) about 1.5 pipe diameters, Divisions (`divisions`) 6 to 8.
2. `resample` to even segments with Length (`length`). Treat Polygons As (`treatpolysas`) Subdivision Curves smooths a coarse polyline but pulls corners in and lifts the base; re-seat with `matchsize`. For denser bends use `labs::curve_resample_by_density`, Resample by (`resampleby`) Curvature.
3. `orientalongcurve` writes `N` (tangent) and `up` as a rotation-minimizing frame, which `sweep` reads. Target Up Vector (`upvectortype`) only sets the starting roll.
4. `sweep` with a closed XY profile on input 2 (a `circle` with Primitive Type (`type`) Polygon), or Surface Shape (`surfaceshape`) Round Tube with Radius (`radius`) and Columns (`cols`).
5. Caps: End Cap Type (`endcaptype`) None, then `polyfill`, Fill Mode (`fillmode`) Quadrilateral Grid, Deform Patch (`subdivtoggle`) off for a flat cap. Sweep's Grid cap leaves a pole of repeated-vertex quads.
6. Compute UVs (`computeuvs`) on. With Length-Weighted UVs (`lengthweighteduvs`) U runs 0 to 1 round the section and V by length over circumference (2.87 m pipe, 57 mm radius: V 0 to 8), so texels stay square.

## Revolve (lathe)

- Draw half the outer profile, radius on X, height on Y; revolve round Y. Divisions (`divs`) 48 to 64 for a hero, 16 to 24 far away.
- A profile ending on the axis gives duplicate points, and once fused a triangle fan that creases when subdivided. Stop about one row off the axis and fill the hole with `polyfill` Quadrilateral Grid: all quads, no point with over four edges.
- Wall thickness: `polyextrude` the revolved surface, Distance (`dist`) 0.003 for glass, Output Back (`outputback`) on, Extrusion Mode (`extrusionmode`) Point Normal. It grows along the normals; if the outer size grew, flip Reverse Cross Sections (`reversecrosssections`) on `revolve`. A negative Distance turns the shell inside out.
- A closed profile, such as a flange section, revolves to a pole-free solid; its drawing direction sets which way it faces.

## Loft, text, cables

- `skin` lofts sections in input order; each needs the same point count, start point and direction, or it twists.
- Text: `font` with Hole Faces (`hole`) on and a lower Level of Detail (`lod`). `polyextrude` with Output Back and the Front Boundary Group toggle (`outputfrontseamgrp`) on, `polybevel` that group 2 to 4 mm, then `fuse` the duplicates tight corners leave. The caps are deliberate n-gons.
- Sag: in `attribwrangle` lower the points by a cosh droop, zero at both ends, 4 to 8 percent of the span, varied per cable by `rand` (0.8 to 1.25). Or `labs::cable_generator`, Simulation Type (`simtype`) Pseudo Gravity, Cable Stretch (`targetratio`) 1.03. End it exactly on its plug, leaving along the plug's axis.
- Rope: three offset circles on input 2, Twist Per (`rollper`) Per Unit Distance; Full Twists (`fulltwists`) is then twists per metre. Resample to 12 or more rings per twist; at 5 the strands facet.

## Settings that matter

- Real sizes: cable 4 to 10 mm, DN100 pipe 114 mm, wine bottle 300 by 75 mm, glass wall 2 to 4 mm. Draw a 6 to 10 mm fillet where a flange hub meets its face.
- Columns: 12 for a cable, 24 for a pipe at mid distance, 48 close up.
- Stretch Around Turns (`stretcharoundturns`) on keeps a sharp corner full width (mitred); off, it pinches. Apply Scale Along Curve (`applyscale`) with Scale Ramp (`scaleramp`) tapers horns and handles.

## Check the result

`check_model(node_path)` on the last node. Zero `open_edges` (`closed` true), `nonmanifold_edges`, `degenerate_prims`, `duplicate_points`, `unused_points` and `inconsistent_winding`; `inside_out` 0; quads apart from deliberate caps; UVs present; base on the ground. Ring seams run straight unless twist was asked for. UV layout, naming, pivots and LODs: `modeling-finish`.

## Avoid

- Unresampled paths: uneven rows and kinks.
- Profiles ending on the axis, and sweep Grid caps, on anything to be subdivided.
- A glass or bottle as a single surface.
- Straight, identical or floating cables.
- Hard-surface detail belongs to `modeling-hard-surface`, building trim to `modeling-architecture`.
