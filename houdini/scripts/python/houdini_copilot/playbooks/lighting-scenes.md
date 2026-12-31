---
title: Lighting by scene type
when: Choosing the light for a kind of scene: time of day, interior, product, portrait, landscape, FX, fire, underwater, fog and light shafts.
nodes: Lop/karmaphysicalsky, Lop/domelight, Lop/distantlight, Lop/light, Lop/portallight, Lop/geometrylight, Lop/karmafogbox
---
## Workflow
0. `setup_look_rig` places a first key relative to its camera (`lighting`: midday, afternoon, golden_hour, overcast, night, studio; `sun_side`: left or right) and lists each light it made (`look_sky` holds the sun on a stage; `look_sun`, `look_moon` in /obj; studio: `look_key`, `look_fill`, `look_rim`, `look_ambient`). On auto it adds no lights to a scene that has some. It never decides indoors: read `light_on_subject`, then call with `studio`, or `ignore` a sky dome or glass. Pass the shot's camera, if the scene has it, as `camera`; else `scene_cameras` gives the key's angle to each. Interiors, practicals and fire need the recipes.
1. Name the motivating source (sun, sky, window, lamp, fire, screen). One key comes from it; other lights fill or separate. Node mechanics are in the lighting playbook.
2. Put the key to the side or three-quarter behind, 45 to 150 degrees off the camera axis. Light from the camera flattens.
3. Set contrast in stops with Exposure (`xn__inputsexposure_vya`). Fill 1 stop under the key is soft (2:1), 2 stops normal (4:1), 3 or more dramatic (8:1).
4. Add a rim opposite the key so the subject's edge separates from the background.
5. Separate values: foreground, midground and background a clear step apart; darken or haze the background.
6. Warm against cool: warm key and cool fill by day, warm practicals in cool ambient at night.
7. Expose for the subject. Shadows stay dark with detail; only sources and speculars clip.
8. Add atmosphere, then a draft (rendering-karma).

## Recipes by scene
Angles from the camera: 0 is behind the camera, 180 faces it.
- Exterior midday: sun 60 to 80 degrees up, at 90 to the side; about 5600 K; sky fill 2 to 3 stops under. `karmaphysicalsky`, light haze.
- Golden hour: sun 2 to 6 degrees up, at 120 to 150 for rims and long shadows; warm sun, cool sky fill 2 stops under; haze with a forward phase. `karmaphysicalsky` and `karmafogbox`.
- Overcast: the sky is the key, brightest overhead, no hard shadows; 6500 to 7500 K; 1 stop. `domelight` with an overcast HDRI, or `karmaphysicalsky` with Enable Sun Light (`enablesun`) off. Keep one side darker for shape.
- Blue hour and night: no sun. Cool `domelight` at 9000 to 12000 K, 3 to 5 stops under the practicals; a moon `distantlight` 20 to 40 degrees up as edge light; warm practicals at 2700 K as the local keys.
- Forest, dappled: sun 30 to 60 degrees up, side or three-quarter back, through real canopy geometry; thin fog so shafts read; 2 to 3 stops.
- Interior daylight: the window is the key, side-on to the subject. Sun `distantlight` through it, sky `domelight` with a `portallight` per window; 5600 to 6500 K against warmer bounce; 3 or more stops of falloff.
- Interior night: each lamp a sphere or disk `light` inside its shade at 2700 to 3000 K, screens and bulbs as `geometrylight`; key from the nearest lamp; moonlight through windows 2 stops under; falloff as in daylight.
- Studio product: large soft rect key overhead or at 45, strip rims behind both sides, one temperature (5600 K), 1 to 2 stops. Glossy and glass show their reflections: shape them with big rects, a dark or gradient background.
- Character portrait: soft key 30 to 45 degrees to the side and 30 to 45 up; fill opposite 1 to 2 stops under; narrow rim behind, opposite the key, at or above key level.
- Wide landscape: sun 5 to 20 degrees up, side or back, so long shadows show the terrain; distance fades to sky colour: `karmafogbox` or Sky Mode (`skymode`) Atmospheric.
- Smoke, dust, spray: key three-quarter back, 120 to 160, so the volume scatters to the camera; dark background; fill 2 to 3 stops under.
- Fire and explosions: the fire is the key. Drop the environment 2 to 4 stops. Volume emission lights the set only through noisy indirect light: add a sphere `light` at the fire's core, about 1900 K, flickering half a stop.
- Underwater: light from above; a `karmafogbox` with a blue-green Color (`color`) as the water; contrast gone within metres.
- Fog and shafts: a hard source (sun with a small Angle (`xn__inputsangle_zta`), or a `light` cone), blocking geometry, fog, the camera facing the light.

## Settings that matter
- `karmaphysicalsky` makes a `sun` DistantLight and a `sky` KarmaSkyDomeLight. Set Solar Altitude (`solar_altitude`) and Solar Azimuth (`solar_azimuth`), or Use (`set_using`) Location/Date/Time with Latitude (`geo_latitude`), Date (`geo_month`, `geo_day`) and Time (`geo_timex`). Solar Azimuth is a compass bearing with north along -Z: 0 puts the sun toward -Z, 90 toward +X, 180 +Z, 270 -X. It is not the recipe angle. Convert: Solar Azimuth = the bearing the camera looks along + 180 - recipe angle (or mirrored: bearing - 180 + angle). A camera looking toward -Z has bearing 0, so a recipe angle of 150 is azimuth 30 or 330. It colours and dims the sun by altitude itself: add no Color Temperature to it. Balance with Sun Exposure (`sun_exposure`) and Sky Exposure (`sky_exposure`); Turbidity (`turbidity`) about 2 is clear, higher is hazier.
- Colour per light: Enable Color Temperature (`xn__inputsenableColorTemperature_omb`), Color Temperature (`xn__inputscolorTemperature_wcb`). Fire 1900 K, tungsten 2700 to 3200, daylight 5600, overcast 6500 to 7500, shade and blue sky 9000 to 12000.
- `karmafogbox`: Density (`density`) is per metre: landscape 0.0005 to 0.002, room with shafts 0.02 to 0.05; the default 0.1 whites out a large set. Scattering Phase (`phase`) 0.3 to 0.7 throws light forward for backlit shafts. Shadow Density (`shadow`) below 1 lets shafts reach further. Add Noise (`addnoise`) for uneven haze. Uniform Scale (`scale`) must enclose camera and set. Karma only, not GL.
- Lights inside fog: Improve Volume Sampling (`xn__inputskarmalightequiangular_1kbff`). Strip lights: Spread (`xn__inputskarmalightspread_wcbff`) below 1.

## Check the result
- `check_shot` (through `use_read_tool`) after you change a light or the lens: per camera, each light's `angle_from_camera_deg` in the convention above, `side_of_picture`, `elevation_deg` and `stops`.
- One shadow direction and one hardness from the key.
- In greyscale the subject is the brightest or most contrasted area, with three value bands.
- No large pure black or clipped white areas except sources.

## Avoid
- Flat front light: the key near the camera.
- Everything equally bright, or a fill as strong as the key.
- Two keys, or an HDRI with a sun plus a second sun.
- Visible lamps, fire and windows that light nothing around them.
