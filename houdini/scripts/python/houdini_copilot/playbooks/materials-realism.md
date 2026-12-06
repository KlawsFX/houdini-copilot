---
title: Materials that hold up close (measured values, wear, displacement)
when: Making a material hold up close: measured values, wear and dirt, displacement, even UVs.
nodes: Lop/materiallibrary, Lop/karmarendersettings, Lop/texturemateriallibrary, Vop/mtlxstandard_surface, Vop/mtlxmix, Vop/mtlxdisplacement, Vop/kma_curvature, Vop/kma_ao, Vop/kma_roundededge, Vop/kma_hextiled_triplanar, Cop/grunge_rust, Cop/grunge_leakingstreaks, Cop/grunge_drips, Cop/grunge_moisture, Cop/grunge_moldspots, Cop/grunge_wipetrails, Cop/curvature, Cop/heighttoambientocclusion, Cop/heighttonormal, Cop/maskcombine, Cop/bakegeometrytextures, Cop/usdmaterial, Sop/uvautoseam, Sop/uvflatten, Sop/uvrelax, Sop/uvlayout
---
Extends `materials` (building and assigning) and `copernicus`. No real surface is one colour and one roughness: start from measured values, then break them up where wear and dirt collect.

## Measured values
Base Color (`base_color`) on `mtlxstandard_surface` is linear Rec.709, Karma's default working space: type these as they are. A colour read off an sRGB swatch must be converted first.

- Metals, Metalness (`metalness`) 1: aluminium 0.916 0.923 0.924; silver 0.991 0.985 0.974; gold 1.0 0.766 0.336; copper 0.932 0.623 0.522; brass 0.910 0.778 0.423; stainless steel 0.669 0.639 0.598; iron 0.530 0.513 0.494; titanium 0.441 0.400 0.361.
- Non-metals, metalness 0: charcoal 0.02; tyre rubber 0.023; fresh asphalt 0.02 to 0.04, worn 0.08 to 0.12; bare soil 0.13 to 0.17; grass 0.105 0.133 0.041; brick 0.262 0.095 0.061; sand 0.44 0.386 0.231; concrete 0.51; bone 0.793 0.793 0.664; marble 0.830 0.791 0.753; paper 0.794 0.834 0.884; fresh snow 0.81 to 0.85; skin from 0.847 0.638 0.552 (light) to 0.09 0.05 0.02 (dark), IOR 1.4.
- Clear, Transmission (`transmission`) 1, IOR (`specular_IOR`): water 1.333, ice 1.31, acrylic 1.49, glass 1.52, polycarbonate 1.585, diamond 2.417.

From the Physically Based database (physicallybased.info), Unreal's Physically Based Materials table and Lagarde 2011. They differ by a few hundredths (charcoal 0.02 to 0.04, concrete 0.51 to 0.55, titanium 0.44 to 0.54): good to about 0.05, not exact.

- Non-metals lie between 0.02 and 0.9. Nothing is pure black or white. Clean metals lie between 0.4 and 1.0.
- Metalness is 0 or 1. In between only through a mask. Rust, dust and paint on metal are non-metals: metalness 0 there.
- IOR 1.33 to 1.58 covers nearly every non-metal; the default 1.5 is fine.
- No source measures roughness. Judge it against reference, and never leave one value over a whole surface.

## Wear and dirt
Wear follows shape: edges rub bright, crevices hold dirt, water runs down. Two routes.

In the shader (Karma only; no UVs, no baking):
- `kma_curvature`: outputs `convex` (raised edges), `concave` (creases) and `curvature` (white convex, grey flat, black concave). Max Distance (`maxdistance`, 0.1) is in scene units: the width of the worn band. Raise Convex Scale (`convexscale`) until the gradient shows.
- `kma_ao`: output `visibility`, 1 in the open, 0 in a crevice. Max Distance is unlimited by default: set it to the crevice size.
- `kma_roundededge`: `roundN` into Normal (`normal`) fakes a bevel of Radius (`radius`, 0.01) on razor-sharp edges.
- `kma_hextiled_triplanar`: tiles a File (`file`) with no UVs and no visible repeat; Size (`size`) in scene units.
- Layer with `mtlxmix`: Bg (`bg`) the clean value, Fg (`fg`) the worn one, Mix (`mix`) the mask. Signature (`signature`) color3 for colours. One mix each for colour, roughness, and metalness where paint chips to bare metal.

As textures (Copernicus; needs UVs):
- Patterns: `grunge_rust` (Coverage `coverage`, Softness `softness`), `grunge_leakingstreaks`, `grunge_drips`, `grunge_moisture`, `grunge_moldspots`, `grunge_wipetrails`. Each gives a mono `grunge` mask, with Element Size (`elementsize`), Amplitude (`amp`) and Mask Contrast (`contrast`).
- From the model: `bakegeometrytextures` (inputs `low`, `high`) bakes `occlusion`, `curvature`, `edge`, `cavity`, `thickness`, `height` and `normal` in UV space. From a height layer: `curvature`, `heighttoambientocclusion`, `heighttonormal`.
- Join masks with `maskcombine`; wire the layers into the `usdmaterial` of a `texturemateriallibrary`.

Multiply every shape mask by a noise or grunge pattern: a clean curvature line reads as computer-made. Direction matters: streaks and drips run down, dust lies on faces that look up, rust starts in crevices and where paint chipped. Dirt darkens and roughens; handling polishes.

## Displacement
- A height map (float, data) into `mtlxdisplacement` Displacement (`displacement`). Scale (`scale`, default 1) is in scene units: a 0 to 1 map moves the surface that far. Mortar joints on a metre-scale wall are about 0.005 to 0.02.
- `karmarendersettings` Displacement Style (`truedisplace`): True Displacement is the default; as bump the outline stays smooth. Dicing Quality Scale (`dicingqualityscale`, 1) trades detail for memory.
- Displace what changes the outline (bricks, bark, rock, tread). Use a normal map for what does not (pores, scratches, grain).
- Cusped normals crack open under displacement: keep normals smooth there.

## UVs
- `uvautoseam`, `uvflatten`, `uvrelax`, `uvlayout`. `uvrelax` lowers stretch and turns flipped faces: Solver Iterations (`maxoptimizationiterations`, default 1) 5 to 20.
- `uvlayout` Scale Islands to Match Their Surface Areas (`correctareas`) evens texture detail between parts.
- `check_model` reports `uv_density_spread` (1 is even, 3 shows), `uv_stretched` (share drawn over 2 to 1) and `uv_overlap` (0 for a bake or a painted map; a tiling texture may overlap).

## Check the result
`get_usd_materials(node_path)` on the last LOP. Per material: `values`, `defaults` (never set), `textures` (`found`, `colorspace`), `displacement`, and `notes`: defaults untouched, nothing varying, values outside the measured ranges, sRGB on a data map, a missing file, displacement as bump or out of scale, bound geometry without `st`. `without_material` lists geometry rendering with none. The notes are observations: a stylised look breaks them on purpose. Fix or explain each. Then `look` close: a grazing angle, a crevice, an edge.

## Avoid
- Pure black or white, half metalness, one roughness everywhere.
- Even noise as dirt. It follows shape and gravity.
- Displacement Scale left at 1 on a small prop.
- Baking or painting onto overlapping UVs.
