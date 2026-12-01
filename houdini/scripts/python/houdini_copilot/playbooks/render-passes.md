---
title: Render passes and AOVs (Karma)
when: Setting up AOVs and render passes: beauty and utility passes, light groups and LPEs, Cryptomatte, multi-part EXR, holdouts and mattes.
nodes: Lop/karmarendersettings, Lop/karmastandardrendervars, Lop/additionalrendervars, Lop/karmacryptomatte, Lop/lpetag, Lop/rendergeometrysettings, Lop/backgroundplate, Lop/usdrender_rop
---
## Workflow
1. Standard passes: in `karmarendersettings`, Image Output tab, AOVs (Render Vars) sub-tab. Turn on what the compositor needs: Beauty (`beauty`), Direct Diffuse (`directdiffuse`), Indirect Diffuse (`indirectdiffuse`), Combined Glossy Reflection (`combinedglossyreflection`), Combined Emission (`combinedemission`), Albedo (`albedo`), Ambient Occlusion (`ambientocclusion`). `karmastandardrendervars` offers the same list as a separate node.
2. Utility passes: Depth (Camera Space) (`hitPz`), N (Smooth Normal) (`hitN`), P (World Space) (`hitP`), Motion Vectors (`motionvectors`), Prim Id (`primid`), Texture Coordinates (`hituv`).
3. Custom passes: `additionalrendervars`, or Extra Render Vars on the settings node. Each has a Name, Source Type (`sourceType#`: raw, primvar, LPE or intrinsic) and Source Name.
4. Light groups: give lights an LPE tag (Karma properties on the light, or `lpetag`, which pairs LPE Tag with Primitives). Then turn on Split per LPE Tag for the pass, for example Beauty Split per LPE Tag (`beautyperlpe`). Tags `key` and `fill` make `C_key` and `C_fill`. LPE Tag AOV Limit (`lpeaovlimit`) caps the count.
5. Cryptomatte: put `karmacryptomatte` upstream of the settings node so its vars join the product. Enable Material IDs (`domtlcrypto`) and primitive path IDs (`doprimcrypto`).
6. Holdouts and mattes: on `rendergeometrysettings` set Holdout Mode (`xn__primvarskarmaobjectholdoutmode_zpbfg`) to Matte for a cutout, or Background for a plate-lit surface. For a shadow catcher over a photo, use `backgroundplate` with the objects and plate, and wire its second output into the settings node's second input.
7. File layout: AOVs normally go into one multi-part EXR. Split Render Product by Render Var (`splitrendervars`) writes one file per AOV. Enable Legacy EXR Mode (`husk_legacyexr` on `usdrender_rop`) writes single-part files for old software.

## Settings that matter
- Depth Sample Blending (`hitPzfilter`) defaults to Sample: Closest, and ids such as Prim Id use an id-coverage filter (`primidfilter`). Do not change them to averaging.
- Precision: depth defaults to 32 bit, normals and motion vectors to 16 bit. Raise them (for example `hitNprecision`) if the compositor relights or reprojects.
- Output Colorspace (`outputcs`) on the product forces one color space on every AOV, data included. Set it per color AOV only.

## Check the result
- Read the stage: vars exist under `/Render/Products/Vars` and are in the product's ordered vars.
- Preview one pass at a time through the Karma viewport Render Outputs list. Do not write frames unless asked.
- Light groups should sum to Beauty.
- Licence limits in the `[license]` block (formats, resolution) take priority.

## Avoid
- Per-LPE splits with many lights and passes: the AOV count explodes.
- Cryptomatte names ending in digits, which some compositors reject.
- A format without layers (PNG, JPG) when using AOVs.
