---
title: Organic and sculpted modeling (rocks, creatures, plants, soft forms)
when: Rocks, cliffs, creatures, plants, soft or eroded forms: VDB sculpting, layered noise, remeshing.
nodes: Sop/sphere, Sop/tube, Sop/box, Sop/merge, Sop/normal, Sop/attribnoise, Sop/bend, Sop/twist, Sop/lattice, Sop/softxform, Sop/mirror, Sop/vdbfrompolygons, Sop/vdbcombine, Sop/vdbsmoothsdf, Sop/vdbreshapesdf, Sop/volumewrangle, Sop/convertvdb, Sop/remesh, Sop/quadremesh, Sop/polyreduce, Sop/subdivide, Sop/measure, Sop/maskbyfeature, Sop/matchsize
---
## Workflow

Extends `modeling`. Trees and landscapes are in `terrain`; cleanup, UVs and LODs in `modeling-finish`. Work in three scales and judge each before the next: primary silhouette, secondary forms (bulges, folds, cuts, strata), tertiary surface (pores, cracks, grain). One noise reads as fake.

1. Primary: overlap two to five unevenly scaled volumes (`sphere` with Primitive Type (`type`) Polygon Mesh, `tube` with End Caps (`cap`)) and `merge` them. Real size now: a boulder is 1 to 3 m, a gourd 0.3 m.
2. Shape with deformers, not point pushing: `bend` (Bend Angle (`bend`), Capture Origin (`origin`), Capture Direction (`dir`), Capture Length (`length`)), `twist` (Operation (`op`): Twist, Bend, Shear, Taper), `lattice`, `softxform` with Soft Radius (`rad`).
3. Large secondary noise on the polygons, before the SDF: `normal`, then `attribnoise` with Attribute Names (`attribs`) `P`, Noise Along Vector (`displace`) on, Range Values (`noiserange`) Zero Centered, Element Size (`elementsize`) near half the object, Max Octaves (`oct`) 2.
4. `vdbfrompolygons` unions everything into one SDF. Voxel Size (`voxelsize`) about size / 100: 0.02 for a 2 m rock, 0.003 for a gourd.
5. Sculpt as a volume: `vdbsmoothsdf` blends joins and weathers (Iterations (`iterations`), Filter Voxel Radius (`radius`)); `vdbreshapesdf` Operation (`operation`) Dilate, Erode, Open, Close; `vdbcombine` Operation (`operation`) SDF Union, SDF Intersection, SDF Difference. Small noise: `volumewrangle` on `@surface`.
6. `convertvdb`, Convert To (`conversion`) Polygons, Adaptivity (`adaptivity`) 0. The result is always closed and manifold, unlike `boolean` on lumpy parts.
7. Even out the mesh, then add tertiary detail (Topology).
8. Break symmetry: after `mirror` (Enable Consolidate Seam (`consolidatepts`)) add a low-frequency `attribnoise` or `softxform` so the halves differ. Detail is dense in creases, sparse on worn faces.

## Rocks and cliffs

- Weather first, break second: smooth the primary SDF, then cut fracture planes so cut edges stay sharp.
- Cutter: `box` at Polygon Mesh with dense divisions, `attribnoise` displacement of 1 to 2 percent of rock size, `vdbfrompolygons` at the same voxel size, `vdbcombine` SDF Difference. Two or three at different angles, each shaving 10 to 20 percent.
- Strata: grooves in `volumewrangle` where `frac(dot(v@P, dip) / 0.11)` is near 0, wobbled by noise. Then one `vdbsmoothsdf` iteration against voxel steps.
- Pores after remeshing: `attribnoise` with Noise Type (`basis`) Worley Cellular F1, a few millimetres.

## Masks for detail

Feed a point attribute to `attribnoise` Blend (`doblend`), Scale Mode (`blendmode`) Use Attribute, Blend Attribute (`blendattrib`). Sources: `measure` with Measure (`measure`) Curvature; `maskbyfeature` with Use Ambient Occlusion Mask (`useaomask`) and Calculate Ambient Occlusion (`enableao`), which writes `exposure`; height; a painted attribute.

## Topology

- Static assets: `remesh`, Target Size (`targetsize`) near the voxel size. It removes the slivers `convertvdb` leaves (smallest polygon 2 percent of the median before, 30 after). Edge Lengths (`sizing`) Adaptive puts density on curvature.
- Subdivided, deformed or hand-UVed: `quadremesh`, Target Quad Count (`targetquadcount`). Faces and limbs need loops around eyes, mouth and joints: use Feature Edges (`featuredges`) or a hand-built cage, and edit with deformers so quads stay quads.
- LODs: `polyreduce` Percent To Keep (`percentage`), Preserve Quads (`preservequads`) on quad meshes.
- Silhouette forms belong in the mesh. Pores, fine cracks and grain under about 1 percent of the object go to displacement or normal maps (`materials`).

## Settings that matter

- Exterior and Interior Band Voxels (`exteriorbandvoxels`, `interiorbandvoxels`), default 3. Offsetting an SDF further than band times voxel size empties it: 0.1 on a 0.02 grid with 4 voxels gave zero polygons, 8 worked.
- `quadremesh` adaptivity (`enableadaptivity`) on raised the largest-to-median quad area from 1.8 to 2.6; turn it off for even quads.
- `matchsize` Justify Y (`justify_y`) Min sets the model on the ground.

## Check the result

Run `check_model(node_path)`. `open_edges`, `nonmanifold_edges`, `degenerate_prims`, `duplicate_points`, `unused_points`, `inconsistent_winding` and `inside_out` must be 0, `closed` true; `quads` above 95 percent for subdivision models, and `subdivide` Depth (`iterations`) 1 stays closed. Largest polygon under 3 times the median. Bounding box at real size, touching the ground. Judge silhouette and all three scales from four sides and above.

`surface_detail` is how bumpy the surface is at polygon scale: about 1 is a smooth blob whatever its outline (a plain sphere reads 0.99 at any polygon count; a box 0.8). Of three rocks built the same way, the one that read as a smooth boulder measured 1.6; the two with pores and broken faces that held up close measured 2.9 and 3.4. `form_detail` is the same after the normals are averaged over each face and its neighbours, so grain drops out. Both high: the form itself is rough. `surface_detail` high and `form_detail` near 1: grain on a smooth form (a sphere with noise at a twentieth of its radius: 2.4 and 1.2).

Low `surface_detail`: raise the pore noise (`attribnoise` amplitude after the remesh, sized to the grain) and make `remesh` Target Size (`targetsize`) small enough that polygons resolve it. Low `form_detail`: bigger cuts, strata or secondary noise at Element Size (`elementsize`) near a quarter of the rock. Raise one thing, check again.

## Avoid

- Tertiary detail before the silhouette works.
- `boolean` on noisy organic parts.
- Large noise on the SDF; displace polygons first.
- Perfect symmetry, even detail, rounded fracture edges.
- Raw `convertvdb` output as the final mesh.
