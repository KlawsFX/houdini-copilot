---
title: Camera and lens (cinematography)
when: Placing a camera for a shot: lens, height, distance, depth of field, motion blur, aspect ratio and framing, so the result looks shot by a professional.
nodes: Lop/camera, Object/cam, Lop/karmarendersettings
---
## Workflow
0. `setup_look_rig` gives a first camera in one call from the subject's measured size (`shot`: establishing, environment, medium, portrait, product, huge, macro, action): lens, height, distance, f-stop, focus and clip planes, with the subject centred. Always name the `subject`: for a shot inside a room name something in it (a table, a character), since a room named whole is framed from outside; say what it cannot tell: `ground="subject"` stands the camera on land or a set (`subject_fills_frame` is then null), `hold_path=True` holds an animated subject's path (not an uncached simulation). It focuses on the subject's middle (on its near face for a portrait), not on a character's eyes, and it does not compose: use the steps below to reframe its `look_cam`, to set focus on the eyes, or to build a camera it cannot (a move, a follow, a second angle). Its reply names what hides the subject and what is over the camera: name clothes with the subject, pass glass or a sky dome in `ignore`.
1. Name the shot first (establishing, medium, close-up, product, huge subject, macro, action) and pick lens, height and f-stop from Lens by shot. Build at real scale in metres: depth of field and perspective follow scene units.
2. Solaris: `camera` LOP. Set Translate (`t`), then aim it with Enable Look At (`lookatenable`) and Look At Primitive (`lookatprim`), a prim path such as `/world/hero`. Object level: `cam` with Look At (`lookatpath`), an object path. Both point down -Z.
3. Pick the sensor: Super 35 is 24.89 x 18.66 mm, full frame 36 x 24 mm. A full-frame focal length divided by about 1.5 gives the Super 35 lens with the same view. The defaults are neither: 20.955 mm on the LOP, 41.4214 mm on `cam`.
4. Measure the camera-to-subject distance (bounding box centre, or the eyes of a character) and type it into Focus Distance. Then set the f-stop.
5. Set the frame: resolution and aspect (Settings that matter), then compose with Framing below.
6. Look through it with `set_viewport_camera` and capture with `look` on. Lighting relative to camera: see lighting-scenes. Foreground, mid and background layers: see set-dressing.

## Lens by shot
Focal lengths are full frame (Super 35 in brackets).
- Vast landscape, establishing: 16 to 24 mm (12 to 18) with a foreground element at 1.6 m or higher, f/8 to f/11. Wide shows space. To stack distant ridges, 85 to 200 mm (60 to 135) from far away compresses depth.
- Environment at human scale: 24 to 35 mm (18 to 25), eye level 1.6 m, f/5.6 to f/8. Reads as standing there.
- Medium shot, general purpose: 35 to 50 mm (25 to 35), chest to eye height, f/4 to f/5.6. Close to natural perspective.
- Portrait, character close-up: 85 to 135 mm (50 to 85), lens at eye level, 1.5 to 3 m away, f/1.8 to f/2.8. Flattering proportions, soft background. Focus on the near eye.
- Product: 85 to 100 mm (60 to 70), slightly above, f/8 to f/16 so the whole object is sharp. A long lens keeps edges straight.
- Huge things from the ground (explosions, buildings, creatures, ocean): 24 to 35 mm (18 to 25) at 1 to 1.6 m looking up, or 85 to 200 mm (60 to 135) from far away with a known-size object in front. f/8 to f/16, focus deep.
- Small things, macro: 90 to 105 mm (60 to 70) close, camera at subject level, f/2.8 to f/5.6. The thin focus band is what reads as small.
- Vehicles, action: 24 to 35 mm (18 to 25) low and close for speed, or 70 to 200 mm (50 to 135) tracking alongside for compression. f/4 to f/8, full 180 degree blur.

## Settings that matter
- `camera` LOP takes millimetres in the UI and writes USD in tenths of a scene unit (35 mm is stored as 0.35 at 1 m per unit). Focal Length (`focalLength`), Horizontal Aperture (`horizontalAperture`). With Control Aperture (`aperture`) at its default, Vertical Aperture follows Aspect Ratio (`aspectratio`). F-Stop (`fStop`) 0 means no depth of field. Focus Distance (`focusDistance`) is in scene units. Clipping Range (`clippingRange`) defaults to 1 to 1000000: lower the near value for close subjects.
- `cam`: Focal Length (`focal`) in Focal Units (`focalunits`, mm by default), one Aperture (`aperture`) that is the horizontal width in the same units. Vertical follows Resolution (`resx`, `resy`) and Pixel Aspect Ratio (`aspect`). F-Stop (`fstop`, default 5.6), Focus Distance (`focus`), Near Clipping (`near`), Far Clipping (`far`).
- Motion blur, 180 degree shutter (half a frame, 1/48 s at 24 fps): `camera` LOP Shutter Open (`xn__shutteropen_0ta`) -0.25 and Shutter Close (`xn__shutterclose_nva`) 0.25, in frames around the current frame. On `cam`, Shutter Time (`shutter`) 0.5. For sparks, debris and spray halve it (0.25 of a frame) so they stay crisp. A wider shutter smears them.
- `karmarendersettings`: Camera (`camera`), Resolution (`resolution`) with Resolution Mode (`res_mode`) at Set Width, Compute Height from Camera, so height follows the camera aspect, Enable Depth of Field (`enabledof`), Enable Motion Blur (`enablemblur`), Velocity Blur (`vblur`) for particles and fluids that carry `v`, Geometry Time Samples (`geosamples`) and Transform Time Samples (`xformsamples`) above 2 for curved fast motion.
- Aspect: 16:9 is 1920 x 1080 or 3840 x 2160; 1.85:1 is 1998 x 1080; 2.39:1 is 2048 x 858 or 1920 x 804. Set the camera aspect to match.

## Framing
- Rule of thirds: subject, eyes or horizon on a third line. Horizon level and off centre: low for sky, high for ground.
- A foreground element (rock, branch, doorway) for depth. Leading lines (roads, rivers, ridges) toward the subject.
- Headroom small in a close-up, more in wide shots. Leave look room on the side the subject faces or moves toward. Keep the subject clear of the frame edge.
- Moves that sell scale: slow push-in, slight lateral move for parallax. A locked-off camera for an FX plate or comparison.

## Check the result
- Read back the camera prim: `focalLength`, `horizontalAperture`, `fStop`, `focusDistance`, `clippingRange`, `shutter:open`, `shutter:close`.
- Focus distance equals the measured camera-to-subject distance. Subject fills the frame as planned. Nothing cut by near or far clip.
- Camera not inside geometry. Horizon level unless a tilt was asked for.

## Avoid
- The default 50 mm camera at a random spot.
- A wide lens close to a hero object unless distortion is wanted.
- Shallow focus on something big: it reads as a miniature. Wide-open aperture on a landscape.
- Subject dead centre by default, a tilted horizon, a camera high above a huge subject.
