---
title: Lighting in Solaris (Karma)
when: Adding lights, building a three-point or environment rig, light linking, matching the lighting of a reference image.
nodes: Lop/light, Lop/distantlight, Lop/domelight, Lop/karmaskydomelight, Lop/portallight, Lop/geometrylight, Lop/lightlinker, Lop/lpetag
---
## Workflow
1. Pick the setup. Outdoors: `karmaskydomelight` (procedural sun and sky) or `domelight` with an HDRI. Indoors or studio: area lights from `light`. Lights live under `/lights` (default `/lights/light1`).
2. Environment: on `domelight` set Texture (`xn__inputstexturefile_r3ah`) and rotate it to place the sun; only a dome's rotation matters. For a room lit through windows, add a `portallight` per window and list it in the dome's Portals (`portals`) to cut noise.
3. Sun: `distantlight`, aimed with Enable Look At (`lookatenable`). Shadow softness comes from Angle (`xn__inputsangle_zta`); about 0.5 degrees matches the real sun.
4. Three-point rig with `light`: set Type (`lighttype`) to a rectangle or sphere. Key about 45 degrees to one side of the camera and above the subject. Fill on the other side, larger and one to two stops dimmer. Rim behind the subject, opposite the key, narrow and bright. Aim each with Enable Look At (`lookatenable`) and Look At Primitive (`lookatprim`).
5. Glowing meshes (neon, screens): `geometrylight` instead of an emissive material, so Karma samples them as real lights.
6. Light linking: `lightlinker` rules are light-centric, each with Rule # Prim (`link_prim_#`), Rule # Includes (`link_includes_#`), Rule # Excludes (`link_excludes_#`) and Rule # Type (`link_type_#`): light link or shadow link. Shadow linking works on Karma CPU only.
7. Separate light contributions: tag lights with `lpetag` (see the render-passes playbook).
8. Matching a reference image: read the key direction from shadows, softness from shadow edges, color temperatures from the warmth of lit and shadow areas, and the key to fill ratio from the brightness of the two sides. Build the rig, render a small draft, compare.

## Match a reference, measured

`check_reference` is not in your tool list: call it through `use_read_tool` with `reference_path` (an image file on this machine) and `other_path` (your capture or render; `capture_screenshot` returns its `output_path`). An image attached in the panel has its file path in its caption ("file ..."): pass that as `reference_path`. A link or a video frame has none: ask the user for the file. It reads files, changes nothing, and returns numbers with `notes`:

- `luminance` is linear (1 is display white), `key_stops` the median against 18% grey, `contrast_stops` the p1 to p99 range, `clipped` the shares of black and white pixels.
- `colour`: `warmth_stops` is red over blue (above 0 warm), `dominant` the main colours with shares, `hue` the mean in degrees (meaningless when the picture mixes opposite colours).
- `layout`: `brightest` is where the most light sits in the frame, `thirds` the light and range per third (sky against ground).
- `difference` is other minus reference, in stops: `median_stops` negative means the capture is darker. Change the light by that many stops (each doubles it), then the colour temperature for `warmth_stops`, and measure again.

A viewport capture is not a Karma render: its brightness is not final, so read layout and colour from it. 8-bit files are taken as sRGB and EXR as linear; `colorspace` overrides. The numbers come from a 160 px thumbnail. Depth and subject masks are not measured: Houdini's neural COPs for them (`neural_layertodepth_moge2`, `neural_layertomask_sam2`) have no model weights in the 22.0.368 install (they point at `shfs:` paths and have a Download Models button), so they were not used.

## Settings that matter
- Brightness: Exposure (`xn__inputsexposure_vya`); each stop doubles the light. Intensity is `xn__inputsintensity_i0a`.
- Color: Enable Color Temperature (`xn__inputsenableColorTemperature_omb`), then Color Temperature (`xn__inputscolorTemperature_wcb`). Warm key and cooler fill read as natural.
- Size sets softness: Width (`xn__inputswidth_zta`), Height (`xn__inputsheight_mva`), Radius (`xn__inputsradius_mva`). Turn on Normalize Power (`xn__inputsnormalize_i0a`) so resizing does not change brightness.
- `karmaskydomelight`: Solar Altitude (`xn__inputssolar_altitude_n8a`), Solar Azimuth (`xn__inputssolar_azimuth_06a`), Turbidity (`xn__inputsturbidity_i0a`).

## Check the result
- List the light prims and confirm paths, types and exposures. `check_shot` (not in your tool list: call it through `use_read_tool`) does both and measures each light's `angle_from_camera_deg` for every camera, in the convention of lighting-scenes (0 behind the camera, 180 facing it). Solar Azimuth (`xn__inputssolar_azimuth_06a`) is a compass bearing, not that angle.
- Do a low-resolution draft in the Karma viewport. Look for clipped highlights, black shadows, and lights facing away from the subject (rect, disk and distant lights emit along -Z).

## Avoid
- A dome with a sun in the HDRI plus a separate sun: the scene is lit twice.
- Raising intensity to fix noise. Use larger lights, portals or more samples.
- Lights placed inside geometry.
- Renaming a light or prim after linking it. Rules refer to prim paths, so the link breaks.

## Light for effects
- To measure the light where a volume will be, render a grey ball there with the effect's own lights unlinked. An empty reading is a failure, not zero.
- Area lights made from an effect: hide their geometry and unlink them from the body they touch.
