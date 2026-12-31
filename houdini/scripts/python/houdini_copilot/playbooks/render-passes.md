---
title: Render passes and AOVs (Karma)
when: Setting up AOVs and render passes: beauty and utility passes, light groups and LPEs, Cryptomatte, multi-part EXR, holdouts and mattes.
nodes: Lop/karmarendersettings, Lop/karmastandardrendervars, Lop/additionalrendervars, Lop/karmacryptomatte, Lop/lpetag, Lop/rendergeometrysettings, Lop/backgroundplate, Lop/usdrender_rop, Sop/lopimport
---
## Workflow
1. Standard passes: in `karmarendersettings`, Image Output tab, AOVs (Render Vars) sub-tab. Turn on what the compositor needs: Beauty (`beauty`), Direct Diffuse (`directdiffuse`), Indirect Diffuse (`indirectdiffuse`), Combined Glossy Reflection (`combinedglossyreflection`), Combined Emission (`combinedemission`), Albedo (`albedo`), Ambient Occlusion (`ambientocclusion`). `karmastandardrendervars` offers the same list as a separate node.
2. Utility passes: Depth (Camera Space) (`hitPz`), N (Smooth Normal) (`hitN`), P (World Space) (`hitP`), Motion Vectors (`motionvectors`), Prim Id (`primid`), Texture Coordinates (`hituv`).
3. Custom passes: `additionalrendervars`, or Extra Render Vars on the settings node. Each has a Name, Source Type (`sourceType#`: raw, primvar, LPE or intrinsic) and Source Name.
4. Light groups: give lights an LPE tag (Karma properties on the light, or `lpetag`, which pairs LPE Tag with Primitives). Then turn on Split per LPE Tag for the pass, for example Beauty Split per LPE Tag (`beautyperlpe`). Tags `key` and `fill` make `C_key` and `C_fill`. LPE Tag AOV Limit (`lpeaovlimit`) caps the count.
5. Cryptomatte: put `karmacryptomatte` upstream of the settings node so its vars join the product. Enable Material IDs (`domtlcrypto`) and primitive path IDs (`doprimcrypto`).
6. Holdouts and mattes: on `rendergeometrysettings` set Holdout Mode (`xn__primvarskarmaobjectholdoutmode_zpbfg`) to Matte for a cutout, or Background for a plate-lit surface. For a shadow catcher over a photo, use `backgroundplate` with the objects and plate, and wire its second output into the settings node's second input.
7. File layout: AOVs normally go into one multi-part EXR. Split Render Product by Render Var (`splitrendervars`) writes one file per AOV. Enable Legacy EXR Mode (`husk_legacyexr` on `usdrender_rop`) writes single-part files for old software.

## Checking and delivering
- Depth, N and albedo are switched on for the Karma nodes Copilot creates. Switch them on in a node the user made before rendering review frames too: beams, haze and reflections need them later.
- `check_flicker` (found with more_tools) reads a whole sequence and lists one-frame pops; give `approved` to see only the new ones. Pops do not show in stills.
- `check_shots_match` tables light, black level and shadow colour per shot; a `region` on the same wall or floor in each shows lighting that differs between shots.
- Raw, denoised and approved picture: compare them in several regions (`check_shots_match` with one entry each and the same `region`), not only the mean.
- Splatted light (rays, dust drawn as points) gets dimmer as the picture grows: about 2 times for lines and 4 for points at double size. Scale it, and match each layer's mean light to the approved small picture.
- Final frames: after checking, pack them (half float, DWAA or DWAB, named channels, depth kept as float): a layered 2560 frame drops from over 100 MB to under 20. `hoiiotool in.exr -a -d half -d depth.z=float --compression dwab:45 -o out.exr` as a `start_job` command.

## End check, before calling a shot done
- `look_at` one frame at delivery size with `region` on each effect.
- Per effect, the same frame with and without it, `look_at` with `diff`: "a viewer will not see it" means raise it or drop it. Debris reads as debris at 1:1, not as dots.
- `look_at` 12 consecutive frames and a `clip`: judge motion, not a still.
- `check_flicker` over the range and across every join: pops, `jumps_that_stay`, `over_time` (does the fire still cool).
- Anything switched by frame number (mask, light, visibility) is a hidden cut: check those frames.

## What a pixel reflects
A pale patch on a shiny thing is often something behind the camera. In a Geometry node bring the stage in with `lopimport` (unpacked to polygons) and follow the ray; image pixels count from the top left:

```python
def reflected(geometry, camera, px, py):
    m = camera.worldTransform()
    wide, high = camera.parmTuple("res").eval()
    k = camera.parm("aperture").eval() / camera.parm("focal").eval() / wide
    o = hou.Vector3(0, 0, 0) * m
    d = (hou.Vector3((px + .5 - wide / 2) * k, (high / 2 - py - .5) * k, -1) * m - o).normalized()
    hits = []
    for _ in range(2):                       # what is seen, then what it mirrors
        p, n, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
        number = geometry.intersect(o, d, p, n, uvw)
        if number < 0:
            break
        prim = geometry.prim(number)
        hits.append(prim.stringAttribValue("path") if geometry.findPrimAttrib("path") else number)
        n = n.normalized()
        d = (d - 2 * d.dot(n) * n).normalized()
        o = p + d * 1e-3
    return hits
```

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
