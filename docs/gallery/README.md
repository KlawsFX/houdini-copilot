# Gallery: before and after

Made on 2026-12-07 by `tools/make_gallery.py`, on Houdini 22.0.368, without a window.

How to read these:

- The pixels come from the plugin's own capture (`viewport.capture_screenshot`, `look`).
  Without a window that is an OpenGL render in a child hython. It is not Karma.
  It has no bounced light, no reflections of other objects, hard black shadows,
  no depth of field. It shows framing, light direction, shadow shape and colour,
  not a final render. Karma renders are in [Before and after](../before-after/README.md).
- Before: plain grey geometry, the capture's default three-quarter view and its
  default key and fill lights. After: the same scene after the plugin's tools,
  called by the script with fixed arguments. No language model was run.
- Houdini's own test geometries (pig head, rubber toy, shader ball) bring their own
  materials, so their before shows those colours, not grey. The after replaces them with one
  material per object. Because of that, the colour change there is not the rig's doing; the
  camera, light, ground and shadows are.
- The subjects are small scenes the script builds (boxes, a tube, a sphere, a grid),
  in the style of the look corpus. They are not outputs of an eval run.
- The colours of the after are typed values (some from the measured table in
  `materials-realism.md`, some judged by eye). There are no textures or wear.
- The framing differs between the two: the after has the rig's own camera.
- Every image was looked at before it was kept. Re-run the script to regenerate them:
  `python tools/make_gallery.py` (needs Houdini 22 and Pillow).

| Before | After |
|---|---|
| ![A cup on a table, before](cup_before.jpg) | ![A cup on a table, after](cup_after.jpg) |
| **A cup on a table**, plain | **A cup on a table**, plugin tools |
| ![A marble ball on sand, before](marble_before.jpg) | ![A marble ball on sand, after](marble_after.jpg) |
| **A marble ball on sand**, plain | **A marble ball on sand**, plugin tools |
| ![Houdini's pig head, before](pighead_before.jpg) | ![Houdini's pig head, after](pighead_after.jpg) |
| **Houdini's pig head**, plain | **Houdini's pig head**, plugin tools |
| ![Houdini's rubber toy, before](rubbertoy_before.jpg) | ![Houdini's rubber toy, after](rubbertoy_after.jpg) |
| **Houdini's rubber toy**, plain | **Houdini's rubber toy**, plugin tools |
| ![Houdini's shader ball, before](shaderball_before.jpg) | ![Houdini's shader ball, after](shaderball_after.jpg) |
| **Houdini's shader ball**, plain | **Houdini's shader ball**, plugin tools |

## A cup on a table

Commands called, in order (all through the bridge, in one headless Houdini):

- `workflow.create_material cup_ceramic (0.793, 0.793, 0.664), rough 0.3, metal 0.0; workflow.assign_material /obj/cup`
- `workflow.create_material table_oak (0.35, 0.22, 0.11), rough 0.55, metal 0.0; workflow.assign_material /obj/table`
- `workflow.setup_look_rig subject=/obj/cup`

Colour sources: cup: bone; table: a warm brown, judged by eye.
The rig chose shot `macro` and lighting `studio`.
Renderer: OpenGL ROP in a child hython, not Karma. Both images are the same capture call.

## A marble ball on sand

Commands called, in order (all through the bridge, in one headless Houdini):

- `workflow.create_material ball_marble (0.83, 0.791, 0.753), rough 0.25, metal 0.0; workflow.assign_material /obj/ball`
- `workflow.create_material sand (0.44, 0.386, 0.231), rough 0.95, metal 0.0; workflow.assign_material /obj/sand`
- `workflow.setup_look_rig subject=/obj/ball`

Colour sources: ball: marble; sand: sand.
The rig chose shot `product` and lighting `studio`.
Renderer: OpenGL ROP in a child hython, not Karma. Both images are the same capture call.

## Houdini's pig head

Commands called, in order (all through the bridge, in one headless Houdini):

- `workflow.create_material pighead_mat (0.847, 0.638, 0.552), rough 0.5, metal 0.0; workflow.assign_material /obj/subject`
- `workflow.create_material pighead_floor (0.51, 0.51, 0.51), rough 0.9, metal 0.0; workflow.assign_material /obj/ground`
- `workflow.setup_look_rig subject=/obj/subject`

Colour sources: subject: light skin; ground: concrete.
Shipped test geometry `testgeometry_pighead`, read before the material was set: colour (Cd): none; material paths: '/obj/subject/testgeometry_pighead1/shopnet1/Eyes', '/obj/subject/testgeometry_pighead1/shopnet1/Pig', '/obj/subject/testgeometry_pighead1/shopnet1/Pig_no_uv'. The material above replaces whatever it had.
The rig chose shot `medium` and lighting `afternoon`.
Renderer: OpenGL ROP in a child hython, not Karma. Both images are the same capture call.

## Houdini's rubber toy

Commands called, in order (all through the bridge, in one headless Houdini):

- `workflow.create_material rubbertoy_mat (0.8, 0.5, 0.05), rough 0.4, metal 0.0; workflow.assign_material /obj/subject`
- `workflow.create_material rubbertoy_floor (0.51, 0.51, 0.51), rough 0.9, metal 0.0; workflow.assign_material /obj/ground`
- `workflow.setup_look_rig subject=/obj/subject`

Colour sources: subject: a yellow, judged by eye; ground: concrete.
Shipped test geometry `testgeometry_rubbertoy`, read before the material was set: colour (Cd): none; material paths: '/obj/subject/testgeometry_rubbertoy1/shopnet1/ToyShader'. The material above replaces whatever it had.
The rig chose shot `medium` and lighting `afternoon`.
Renderer: OpenGL ROP in a child hython, not Karma. Both images are the same capture call.

## Houdini's shader ball

Commands called, in order (all through the bridge, in one headless Houdini):

- `workflow.create_material shaderball_mat (0.6, 0.06, 0.05), rough 0.25, metal 0.0; workflow.assign_material /obj/subject`
- `workflow.create_material shaderball_floor (0.51, 0.51, 0.51), rough 0.9, metal 0.0; workflow.assign_material /obj/ground`
- `workflow.setup_look_rig subject=/obj/subject`

Colour sources: subject: a red, judged by eye; ground: concrete.
Shipped test geometry `testgeometry_shaderball`, read before the material was set: colour (Cd): none; material paths: '', '/obj/subject/testgeometry_shaderball1/shader_ball/coreface', '/obj/subject/testgeometry_shaderball1/shader_ball/neutral'. The material above replaces whatever it had.
The rig chose shot `product` and lighting `studio`.
Renderer: OpenGL ROP in a child hython, not Karma. Both images are the same capture call.
