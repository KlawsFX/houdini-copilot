---
title: Solaris scene layout (USD stage)
when: Building a USD stage in Solaris: importing SOP geometry, references and layers, transforms, instancing, scene organisation.
nodes: Lop/sopimport, Lop/reference, Lop/sublayer, Lop/merge, Lop/xform, Lop/pointinstancer, Lop/scatterinstances, Lop/copytopoints, Lop/restructurescenegraph, Lop/configurelayer, Lop/usd_rop, Lop/camera
---
## Workflow
1. Work in a LOP network (usually `/stage`). Each LOP outputs a whole composed stage; the node with the display flag is the scene.
2. Geometry from SOPs: `sopimport` with SOP Path (`soppath`). Prims without a path land under Import Path Prefix (`pathprefix`, default `/$OS`) as `mesh_0` and similar. To build a hierarchy such as `/world/props/chair`, give the SOP primitives a string attribute named `path` (Path Attributes `pathattr` reads `path` and `name` by default).
3. Files on disk: `reference` places an asset at Primitive Path (`primpath`); give every copy its own path. `sublayer` adds a whole layer, such as a shot file, with no target prim.
4. Join branches with `merge`. Keep Merge Style (`mergestyle`) on a layer-preserving choice unless one flat layer is wanted.
5. Move things with `xform`: Primitives (`primpattern`) takes a path pattern such as `/world/props/*`, then set Translate (`t`), Rotate (`r`), Scale (`s`). This edits the prim transform, not points.
6. Many copies: `pointinstancer` takes prototypes on its second input, with Primitives (`protopattern`) such as `/*`, and reads `pscale`, `orient` and `N` from its inner SOP network. `scatterinstances` scatters prototypes over a surface. `copytopoints` suits small counts. For a few identical assets, turn on Make Instanceable (`instanceable`) on `reference`, or keep Packed Primitives (`packedhandling`) on `sopimport` at Create Native Instances.
7. Organise: cameras under `/cameras` (the `camera` node defaults to `/cameras/camera1`), lights under `/lights`, materials under `/materials`, scene content under `/world`. `restructurescenegraph` reparents or renames prims.
8. Save: in `configurelayer` turn on Set Default Primitive (`setdefaultprim`) and fill Default Primitive (`defaultprim`), then write with `usd_rop`: LOP Path (`loppath`), Output File (`lopoutput`), Save Style (`savestyle`).

## Settings that matter
- `sopimport`: Load As Reference (`asreference`) imports as a payload. Sublayer Style (`copycontents`) set to a copy option lets later LOPs edit the imported prims.
- Up Axis (`upaxis`) and Meters per Unit (`metersperunit`) in `configurelayer` should match referenced files.
- Point attributes `pscale` and `orient` set per-instance size and rotation, and override the node's own settings.

## Check the result
- List the stage prims and confirm the expected paths exist, with no stray `mesh_0`.
- Cook the display node and read warnings: missing files, empty patterns, prototypes not found.
- Compare instance counts and bounding boxes with the request.

## Avoid
- A Primitives pattern that matches nothing: `xform` then silently does nothing.
- Two references on one prim path, which overwrites the first.
- Millions of real prims. Use a point instancer or native instances.
- Expecting a material override to reach instance contents: Hydra may not replace weaker bindings there.
- Editing loaded files directly. LOPs only add override layers above them.
