---
title: Procedural modeling (SOPs)
when: Building geometry from primitives, booleans, extrude and bevel, copies and instances, UVs, groups, attributes and loops.
nodes: Sop/box, Sop/sphere, Sop/grid, Sop/tube, Sop/boolean, Sop/polyextrude, Sop/polybevel, Sop/groupcreate, Sop/blast, Sop/attribwrangle, Sop/attribcreate, Sop/scatter, Sop/copytopoints, Sop/uvautoseam, Sop/uvflatten, Sop/uvlayout, Sop/block_begin, Sop/block_end
---
## Workflow

Build a chain of small nodes, one job each, with the display flag on the last one.

1. Start from `box`, `sphere`, `tube` or `grid`. For `sphere` set Primitive Type (type) to Polygon Mesh, because the default is a true sphere primitive that polygon tools cannot edit.
2. Select faces, then edit them. `groupcreate` makes a group by bounding box, normal or base group (Group Name (groupname), Group Type (grouptype)). `blast` deletes a group.
3. `polyextrude` on a group: Distance (dist), Inset (inset). `polybevel` rounds edges with Distance (offset). Name the group in Group (group).
4. `boolean` combines two closed solids. Set Operation (booleanop) to Union, Intersect or Subtract.
5. Repeat parts with `scatter` to make points, then `copytopoints`. Point attributes `pscale`, `scale`, `N`, `up` and `orient` drive size and rotation. Turn on Pack and Instance (pack) for many heavy copies.
6. Attributes: `attribwrangle` for logic, `attribcreate` for simple values. Make groups in a wrangle with `i@group_name = condition;`.
7. UVs last, after topology is final: `uvautoseam`, `uvflatten`, then `uvlayout` to pack islands into the 0 to 1 square.
8. Loops use `block_begin` and `block_end`. For repetition set `block_begin` Method (method) to Fetch Feedback and set Max Iterations (maxiter). For per-piece work set Method to Extract Piece or Point, and on `block_end` set Iteration Method (itermethod) to By Pieces or Points and Gather Method (method) to Merge Each Iteration. When scripting, set Block Path (blockpath) on both.

## How parts meet

- For render (the default): joined parts are seated into each other by a stated depth, never flush and coplanar. Flush faces flicker and leak light, and real parts sit in sockets. Depth: 2 to 5 mm on a small prop, 1 to 5 cm on a building.
- Parts that are not joined never cross. Nothing sits wholly hidden inside another part.
- For fracture or simulation: parts meet flush or are one `boolean` union, never overlapping. See `modeling-fracture-ready`.
- `check_model` lists the pairs that pass into each other: see `modeling-finish`.

## Settings that matter

- Distance (dist), Inset (inset) and Distance (offset): small values first, relative to object size.
- Operation (booleanop) and Treat As (asurface) on `boolean`.
- Force Total Count (npts) on `scatter`.
- Piece Attribute (attrib) on `block_end` when pieces come from `name` or `piece`.

## Check the result

- Read point and primitive counts after each step. Extruding one box face should add four faces.
- Read the bounding box. Extrusions and booleans should change it as expected.
- Read group member counts. Zero members means the selection failed.
- Read node warnings. A missing group gives a warning, not an error.
- After UVs, check a `uv` vertex attribute exists with range 0 to 1.
- After a loop, compare counts with one iteration times the number of pieces.

## Avoid

- Polygon nodes on primitive spheres.
- Booleans on open, flat or self-intersecting geometry.
- Large iteration counts before testing 1 or 2.
- Gather Method left on Feedback in a per-piece loop. Only the last piece survives.
- The old For-Each subnetwork and Group nodes. They are deprecated.
- Assuming point order survives a per-piece loop.
