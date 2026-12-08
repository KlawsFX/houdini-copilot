---
title: Finishing a model (the quality gate)
when: The last pass on every model: clean-up, topology, normals, UVs, pivot, then check_model.
nodes: Sop/fuse, Sop/clean, Sop/polydoctor, Sop/groupcreate, Sop/groupexpression, Sop/polyfill, Sop/reverse, Sop/divide, Sop/normal, Sop/edgecusp, Sop/uvautoseam, Sop/uvflatten, Sop/uvrelax, Sop/uvlayout, Sop/uvquickshade, Sop/measure, Sop/labs::calculate_uv_distortion, Sop/name, Sop/attribcreate, Sop/matchsize, Sop/xform, Sop/polyreduce, Sop/convexdecomposition, Sop/null
---
## Workflow

Read this last on any modeling job. Forms come from `modeling-hard-surface`, `modeling-organic`, `modeling-curves` and `modeling-architecture`; this is the finish. Keep the order, one node per job.

1. Clean the mesh.
2. Fix topology.
3. Set normals.
4. Lay out UVs.
5. Name, material attribute, strip construction data.
6. Pivot, scale and orientation.
7. LODs or a proxy, only if asked. Export: see `export-import`.
8. One output null named for the asset, such as `OUT_crate`, with the display flag.

## Clean mesh: find, then fix

- Coincident points. Find: `fuse` with Create Snapped Points Group (`createsnappedgroup`). Fix: `fuse`, Snap Distance (`tol3d`) about 1/10000 of the largest size, Remove All Unused Points (`delunusedpoints`) on. It also drops zero-area faces.
- Bad faces and points. Find: `polydoctor` with Ill-Formed (`illformed`), 5+ Edges (`manyedges`), Globally Small Areas (`glosmallarea`) and Non-Manifold Points (`nonmanifoldpt`) at Mark, Create a group for each attribute (`creategrps`) on. Anything outside `valid_poly_grp` and `valid_pt_grp` is a defect.
- Fix duplicate faces, non-manifold edges, unused points and winding with `clean`: Manifold-Only Topology (`make_manifold`), Orient Polygons (`orientpoly`), Remove Degenerate Primitives (`deldegengeo`), Remove Unused Points (`delunusedpts`). Orient makes winding consistent, not outward: if still `inside_out`, add `reverse`.
- Holes. Find: `groupcreate` on Edges with Unshared Edges (`unshared`). Fix: `polyfill`, Fill Mode (`fillmode`) at Single Polygon. The default, Quadrilaterals, skips holes with an odd number of edges.

## Topology

- Quads where it subdivides or deforms; triangles are fine on static rigid assets. No n-gons on curved surfaces.
- Find n-gons with `groupexpression`: `primvertexcount(0, @primnum) > 4`. Split with `divide`, Maximum Edges (`numsides`) 4. Boolean caps around round holes become triangle fans: fine when static, rebuild when it deforms.
- Even polygon size, no slivers, poles off curved highlights.
- Dense enough when the silhouette stays smooth at the camera distance, no denser. For smooth hero shapes, subdivide at render time.

## Normals

- `normal` on vertices, Weighting Method (`method`) By Face Area, so flat faces beside a bevel stay flat. Cusp Angle (`cuspangle`) 30 to 40 for hard surface, 60 to 180 for organic.
- Explicit hard edges: edge group, `edgecusp`, `normal`, then `fuse` to weld again. Vertex normals survive the weld; split points would count as open edges.
- Compute normals after mirrored or fused joins are merged, never before.

## UVs

- Curve-made parts often arrive with usable UVs: keep them.
- `uvautoseam` writes a `seams` group; `uvflatten` with Seams (`seamgroup`) `seams` unfolds with low stretch; `uvrelax` after it lowers what stretch is left. Move seams where the eye does not go.
- `uvlayout`: Island Padding (`padding`) 4 to 8 at Search Resolution (`resolution`) 1024, Apply Padding Between Islands and Target Boundary (`paddingboundary`) on. Scale Islands to Match Their Surface Areas (`correctareas`) evens texel density across parts from different sources. Pack Into (`targettype`) UDIM Tiles for hero assets.
- Measure: `measure` Area twice, once with Position Attribute (`posattrib`) `uv`. The ratio is texel density; keep it near constant. `labs::calculate_uv_distortion` writes `uv_distortion`, near 0 when clean. Look with `uvquickshade`: even, square checkers.

## Names and placement

- `name` per part; a `shop_materialpath` primitive string via `attribcreate`.
- Strip construction data with a second `clean`: Remove Groups (`dodelgroups`), Remove Attributes (`dodelattribs`) on `tmp_* __* island numnonpacked coverage`. `uvlayout` leaves the last two.
- Real metres, +Y up, facing +Z unless the project says otherwise. `matchsize` with Justify Y (`justify_y`) at Min puts the base on y = 0, centred on the origin. Freeze transforms into points with `xform`; object transform stays identity.

## LODs and proxies

- `polyreduce` Percent To Keep (`percentage`) 50, 25, 10. Vertex Attribute Seams (`vattribseamweight`) weights UV seams. Compare the outline with the source.
- Collision proxy: `convexdecomposition`, Max Concavity (`maxconcavity`).

## The gate

Run `check_model(node_path)` on the output null.

- Zero on every model: `degenerate_prims`, `duplicate_points`, `unused_points`, `nonmanifold_edges`, `inconsistent_winding`, `uv_flipped`, `uv_outside`, `inside_out`.
- UVs for a texture: `uv_density_spread` near 1 (3 shows as sharp beside blurred), `uv_stretched` near 0, `uv_overlap` 0 unless the texture tiles.
- Depends on the model: `open_edges` and `closed` (fine on leaf cards, ground planes, cloth), `ngons` (fine on flat caps of static props), `hard_edges` (expected on a faceted crystal, a bug on a machined part), UVs (not on a proxy).
- `surface_detail`: bumpiness at polygon scale, about 1 for a smooth blob, 3 for a rock with pores and broken faces (`modeling-organic`).
- Always: real size, ground contact, origin at the base centre.
- Joints: `overlapping_pieces` counts pairs of closed pieces that share space. `overlaps` lists up to 12, deepest first, each with a primitive number from both pieces, their `name` values when a `name` attribute exists, and `depth` in metres (null when not measured). Say for each pair which joint it is, at the depth you meant (`modeling`, How parts meet). A pair that is not a joint you intended gets fixed: move the part, or union it. For fracture or a simulation every pair is a fault.
- `converted_prims`: Tube, Sphere, Mesh, NURBS, measured as the polygons they convert to. `unmeasured_prims`: volumes, VDBs: not measured.
- `displayed`: the node you measured is not what the object shows; check that too.
- `enclosed_pieces`: closed pieces wholly inside another. Hidden geometry: delete it or fold it into the outer part.

Loop: run it, fix the worst issue, run it again, until `issues` is empty or each remaining one is explained to the user. Then `look` from three-quarter view and from the side.

## Settings that matter

- Snap Distance (`tol3d`) scales with the object. On a 0.6 m crate with 4 mm bevels, 0.01 welded the bevels away; 0.00006 removed only true duplicates.
- Clean's Fix Overlaps (`fixoverlap`) created degenerate faces on a boolean result. Use Manifold-Only Topology.

## Avoid

- UVs or normals before topology is final.
- One fuse distance for every model.
- Calling a model done without `check_model` and a `look`.
