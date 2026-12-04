---
title: Finishing a model
level: intermediate
summary: Take a dirty mesh through clean-up, topology, normals, UVs, names, pivot and scale until the model check comes back clean.
nodes: Sop/fuse, Sop/clean, Sop/polydoctor, Sop/groupcreate, Sop/groupexpression, Sop/polyfill, Sop/divide, Sop/normal, Sop/edgecusp, Sop/uvautoseam, Sop/uvflatten, Sop/uvlayout, Sop/name, Sop/attribcreate, Sop/matchsize, Sop/xform, Sop/null
---
## Make a dirty mesh
Goal: a model with known faults, and a first model check that lists them.
Concepts: duplicate points, open edges, n-gon, Sop/blast, Sop/merge, check_model, issues
Done when: the model is a closed shape at a sensible size that has at least three kinds of fault on purpose, and the first model check reports each of them.

## Clean the mesh
Goal: no coincident points, no bad faces and no stray points.
Concepts: Sop/fuse, Snap Distance, Sop/polydoctor, valid_poly_grp, Sop/clean, Manifold-Only Topology, Orient Polygons
Done when: a fuse with a distance near 1/10000 of the largest size removes unused points, and the model check reports zero duplicate points, degenerate faces, unused points and non-manifold edges.

## Fix the topology
Goal: holes filled and n-gons split, in the right order.
Concepts: Sop/groupcreate, Unshared Edges, Sop/polyfill, Single Polygon, Sop/groupexpression, Sop/divide, Maximum Edges
Done when: a group of unshared edges is empty after the fill, a group of faces with more than 4 vertices is empty after the divide, and the model check reports zero open edges and zero n-gons.

## Set the normals
Goal: smooth shading that keeps flat faces flat, with hard edges where needed.
Concepts: Sop/normal, Vertices, Cusp Angle, By Face Area, Sop/edgecusp, Sop/fuse, weld
Done when: a normal node on vertices uses By Face Area, a cusp angle between 30 and 40 is set for a hard-surface model, and the model check reports no inside out and no inconsistent winding.

## Lay out the UVs
Goal: a uv attribute with islands inside 0 to 1 and an even texel density.
Concepts: Sop/uvautoseam, seams group, Sop/uvflatten, Sop/uvlayout, Island Padding, texel density
Done when: a uv attribute exists on vertices, every island lies inside 0 to 1 with no overlap, and the model check reports no flipped or out-of-range UVs.

## Names, pivot and scale
Goal: a named asset at real size, base on the ground, origin at the base centre.
Concepts: Sop/name, shop_materialpath, Sop/attribcreate, Sop/clean, Sop/matchsize, Justify Y, Sop/xform, Sop/null
Done when: a name and a material path exist on the primitives, construction groups and attributes are gone, the lowest point is at Y 0, the object transform is the identity, a null named for the asset has the display flag, and the model check comes back clean.

Exercise: Take a model of your own, or the dirty mesh, and finish it in order: clean mesh, topology, normals, UVs, names, then pivot and scale. Run the model check after each step until it comes back clean.
