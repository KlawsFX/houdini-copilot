---
title: Materials and textures (MaterialX, Karma)
when: Building and assigning Karma/MaterialX materials: material library, standard surface, textures, UVs, displacement.
nodes: Lop/materiallibrary, Lop/assignmaterial, Lop/texturemateriallibrary, Lop/karmarendersettings, Vop/mtlxstandard_surface, Vop/mtlximage, Vop/mtlxnormalmap, Vop/mtlxdisplacement, Vop/mtlxtexcoord, Vop/collect, Sop/uvautoseam, Sop/uvflatten, Sop/uvlayout
---
## Workflow
1. Wire the scene into a `materiallibrary`, dive in, and create a Karma Material Builder from the Tab menu (a subnet that filters the menu to nodes Karma supports). Name the subnet after the material. Material VOP defaults to `*`, so each builder becomes a USD material under Material Path Prefix (`matpathprefix`).
2. Inside, use `mtlxstandard_surface`. Drive inputs with `mtlximage`: set File (`file`) and Signature (`signature`) to float for roughness, metalness and height, color3 for color, vector3 for normal maps.
3. Normal map: `mtlximage` (vector3) into `mtlxnormalmap`, then into Normal (`normal`). Displacement: a float map into `mtlxdisplacement`, using Displacement (`displacement`) and Scale (`scale`). End the network with `collect` when a material needs surface and displacement outputs.
4. Assign with a separate `assignmaterial`: Primitives (`primpattern#`) holds prim paths, Material Path (`matspecpath#`) holds a path such as `/materials/wood`.
5. UVs come from SOPs: cut with `uvautoseam`, unfold with `uvflatten`, pack with `uvlayout`. For several tiles set Pack Into (`targettype`) to UDIM and name files with `<UDIM>`, for example `wood.<UDIM>.exr`. Karma reads the `st` primvar by default; add `mtlxtexcoord` only for another UV set.
6. Textures made in Copernicus can drive a material: see the copernicus playbook and `texturemateriallibrary`.
7. Measured values, wear, dirt and displacement that hold up close: `materials-realism`.

## Settings that matter
- Base Color (`base_color`) defaults to grey 0.8. Metalness (`metalness`) should be 0 or 1 except on blends.
- Roughness (`specular_roughness`) defaults to 0.2. IOR (`specular_IOR`) 1.5 suits most non-metals.
- Layers: Coat (`coat`), Transmission (`transmission`) for glass, Subsurface (`subsurface`), Emission (`emission`) with Color (`emission_color`), Opacity (`opacity`).
- Color maps use File Color Space (`filecolorspace`) sRGB, token `srgb_texture`. Roughness, metalness, height and normal maps are data, not color.
- Displacement Style (`truedisplace`) lives on `karmarendersettings`.
- Prefer tiled, mip-mapped `.exr`, `.tx` or `.rat` textures. Karma converts others to `.rat`.

## Check the result
- `get_usd_materials(node_path)`: each material's values, textures, bindings and `notes` (defaults never set, missing files, sRGB on data maps, geometry without `st`), and `without_material`, the geometry rendering with none.
- Do a low-resolution Karma viewport check on one object first.

## Avoid
- Principled Shader and other VEX shaders when targeting Karma XPU. XPU supports MaterialX, USD Preview and Karma nodes.
- Forgetting that the default binding is Weaker Than Descendants: a child with its own binding wins.
- Treating data maps as color.
- Assigning to prim paths the SOP import never created. Check real paths first.
- Expecting `mtlxstandard_surface` to read point attributes such as `Cd` automatically.
