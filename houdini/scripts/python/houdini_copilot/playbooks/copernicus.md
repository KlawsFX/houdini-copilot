---
title: Copernicus (COPs, 2D and texture work)
when: Generating or processing images and textures with Copernicus COP networks, then exporting to file or to a material.
nodes: Lop/copnet, Sop/copnet, Cop/fractalnoise, Cop/checkerboard, Cop/file, Cop/blur, Cop/colorcorrect, Cop/remap, Cop/heighttonormal, Cop/layerproperties, Cop/null, Cop/rop_image, Cop/previewmaterial, Cop/usdmaterial, Cop/sopimport, Cop/rasterizesetup, Cop/rasterizegeo, Lop/texturemateriallibrary, Sop/coppreviewmaterial
---
## Workflow
1. Use Copernicus (node category `Cop`), not the old Compositing network (`Cop2`, shown as COP Network - Old). Create a `copnet` in `/stage` for textures that feed materials, or a `copnet` inside a Geometry node for images used by SOPs.
2. Set network defaults first: Set Default Resolution (`setres`) and Set Default Precision (`setprecision`). Nodes with their own input or settings ignore them.
3. Generate: `fractalnoise` for clouds and grit (Noise Type `noisetype`, Fractal Type `fractaltype`, Max Octaves `oct`, Roughness `rough`, Element Size `elementsize`), `checkerboard` for tests, or `file` to load an image (File Name `filename`, `<UDIM>` for tiles).
4. Process: `blur`, `colorcorrect`, `remap`. `heighttonormal` makes a normal map from height: Normal Type (`normaltype`) offset for shader normal maps, signed for use like `N` in SOPs. `layerproperties` sets Type Info (`typeinfo`) when a layer must count as color, normal, height or mask.
5. From geometry: `sopimport`, then `rasterizesetup` (frame it, or work in UV space) and `rasterizegeo` to rasterize attributes into layers.
6. Mark outputs with `null` nodes. Other networks reference them as `op:/stage/copnet1/null1`.
7. Write a file: `rop_image` with COP Path (`coppath`), Output File (`copoutput`), and Valid Frame Range (`trange`) for sequences. Turn on Compiled Cook (`docompile`) for final writes.
8. Drive a material: in `texturemateriallibrary` dive into its `usdmaterial` and wire layers into inputs such as `base_color`, `specular_roughness` and `bump_normal`; turn on Assign to Geometry and enter the prims. For SOP geometry use `coppreviewmaterial` with Source set to COP. To preview a look inside the COP network, use `previewmaterial`.

## Settings that matter
- Precision (`precision`): b16 is enough for color maps, b32 for height and data.
- Tile Size (`dotiled` toggle, then `tilesize`) on noise repeats seamlessly, and rounds some noise settings to stay valid.
- Signature (`signature`) picks mono or RGB output. Match what the consumer expects.
- Border (`border`) sets sampling outside the image; use wrap for tiling textures.

## Check the result
- Cook the output and check resolution, channel count and value range, not just the preview.
- Confirm a written file exists on disk. Licence limits in the `[license]` block (resolution, formats) take priority.

## Avoid
- Mixing `Cop2` and `Cop` nodes.
- Offset normals where signed are needed, or the reverse.
- Treating roughness, height or normal maps as color.
- Very large resolutions on a small GPU. Copernicus cooks on the GPU and spills to main memory when video memory fills, which is slow. `copcache -c` in the textport clears the cache.
- Referencing a node deep inside a network. Wire it into a `null` and reference that.
