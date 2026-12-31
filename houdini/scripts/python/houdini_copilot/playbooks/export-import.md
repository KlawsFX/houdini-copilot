---
title: Export, import and caches
when: Writing and reading file caches, Alembic, USD, FBX, bgeo and image sequences: which node, frame ranges, attributes, path conventions.
nodes: Sop/filecache, Sop/file, Sop/rop_geometry, Sop/rop_alembic, Sop/alembic, Object/alembicarchive, Sop/rop_fbx, Sop/kinefx::rop_fbxanimoutput, Sop/rop_gltf, Lop/usd_rop, Lop/sopimport, Lop/reference, Lop/sublayer, Sop/lopimport, Cop/rop_image, Driver/image
---
## Workflow
1. Pick the format by consumer. Houdini to Houdini: `.bgeo.sc`. Animated geometry for other apps: Alembic. Scenes with shading, instancing and layers: USD. Skeletons and characters: FBX.
2. Geometry cache: `filecache`. Set Base Folder (`basedir`) and Base Name (`basename`), turn on Time Dependent Cache (`timedependent`) for animation, set Evaluate As (`trange`) to Frame Range with Start/End/Inc (`f`), turn on Simulation (`cachesim`) only if frames depend on earlier ones, then Save to Disk (`execute`). It then switches to Load from Disk (`loadfromdisk`). `rop_geometry` writes an explicit Output File (`sopoutput`).
3. Alembic out: `rop_alembic` with Alembic File (`filename`) and Valid Frame Range (`trange`) on a range. Do not put `$F` in the name: one file holds all frames. Save Attributes (`save_attributes`) plus the Point, Vertex, Primitive and Detail Attributes patterns (default `*`) decide what is written. To keep a hierarchy, turn on Build Hierarchy From Attribute (`build_from_path`) and write a `path` string attribute.
4. Alembic in: `alembic` for geometry (Load As `loadmode`, Object Path `objectPath`), or `alembicarchive` at object level for transforms and cameras.
5. USD out: `usd_rop` with LOP Path (`loppath`), Output File (`lopoutput`), Save Style (`savestyle`), Valid Frame Range (`trange`). A time-varying name such as `shot.$F4.usd` gives a file per frame; a fixed name gives one file with time samples.
6. USD in: `reference` or `sublayer` in LOPs (see solaris-layout), `lopimport` into SOPs. `sopimport` Attributes (`attribs`) decides which SOP attributes become primvars (default `* ^__* ^usd*`).
7. FBX: `rop_fbx` for objects (Export `startnode`, Output File `sopoutput`). Skeleton animation: `kinefx::rop_fbxanimoutput` (Output FBX File `outputfilepath`). glTF: `rop_gltf` (Output File `file`).
8. Images: `rop_image` inside a COP network (COP Path `coppath`, Output File `copoutput`) or the `image` ROP in `/out`. Use `$F4` for sequences.

## Settings that matter
- Turn on Create Intermediate Directories (`mkpath`) to avoid missing-folder failures.
- Paths: `$HIP` variables, forward slashes, `$F4` only where one file per frame is wanted, `<UDIM>` for tiles.
- Licence limits in the `[license]` block (export formats, resolution) take priority. If a format is blocked, offer the nearest allowed one.
- FBX export writes textures only if visible in the viewport. Alembic converts attribute scopes (constant to detail, uniform to primitive, facevarying to vertex, varying to point).

## Check the result
Confirm the file exists with a sensible size. Read it back and compare point count, attributes and bounding box with the source.

## Avoid
- A frame range written to a name with no frame variable: each frame overwrites the last (Alembic and single-file USD excepted).
- Simulation off when caching a solver: frames cook out of order.
- Alembic when variants or layered scene description are needed. Use USD.
- Assuming custom attributes survive FBX or Alembic. Check after re-import.
