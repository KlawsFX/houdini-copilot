---
title: Rendering with Karma
when: Setting up a Karma render: camera, render settings, output, draft versus final, one frame or a sequence.
nodes: Lop/camera, Lop/karmarendersettings, Lop/usdrender_rop
---
## Workflow
1. Camera: add a `camera` LOP (default `/cameras/camera1`). Set Focal Length (`focalLength`), Horizontal Aperture (`horizontalAperture`) and Clipping Range (`clippingRange`). Aim it with Enable Look At (`lookatenable`) or Rotate. Depth of field needs F-Stop (`fStop`) above 0; the default 0 turns it off. Then set Focus Distance (`focusDistance`).
2. Add `karmarendersettings` after the scene, lights and materials. It creates the render settings prim, product and standard render vars, and becomes the stage default.
3. Fill it in: Camera (`camera`) as a USD path such as `/cameras/camera1`, Resolution Mode (`res_mode`), Resolution (`resolution`), Engine Settings (`engine`).
4. Pick the engine once. XPU uses CPU plus NVIDIA GPU, is much faster, and supports MaterialX and Karma shaders, with fewer features. CPU has the full feature set and finer sampling control. They are not pixel-identical.
5. Draft check, nothing written to disk: set the Solaris viewport renderer to Karma CPU or XPU and look at a small region at low quality. Or press Render to MPlay (`renderpreview`) on `usdrender_rop`, with Override Resolution (`override_res`) set to a percentage and Resolution Scale (`res_scale`) at 25 to 50.
6. Final render, only when the user asks. On `usdrender_rop`: LOP Path (`loppath`) (blank uses the node with the display flag), Valid Frame Range (`trange`), Start/End/Inc (`f`), then Render to Disk (`execute`).

## Settings that matter
- Output path, when a render is requested: Output Picture (`picture`) on `karmarendersettings`, for example `$HIP/render/$HIPNAME.$OS.$F4.exr`. A sequence needs `$F4`. `usdrender_rop` can override it with Override Output Image (`outputimage`). Confirm the folder is writable.
- Draft: Primary Samples (`samplesperpixel`) 1 to 4 on CPU, Path Traced Samples (`pathtracedsamples`) 16 to 32 on XPU, 25 to 50 percent resolution, denoiser on.
- Final: raise samples until noise is acceptable (see render-optimization), full resolution, Denoiser (`denoiser`) last.
- Sequences: Render All Frames with a Single Process (`allframesatonce`) avoids recomposing the scene every frame; Skip Existing Frames (`husk_skip_existing_frames`) resumes.

## Check the result
- Read back the render settings prim: camera path exists, resolution, engine, output path.
- Confirm the stage has lights, a camera and bound materials before judging a render.
- After a requested render, confirm files exist and the frame count matches. Licence limits in the `[license]` block (resolution caps, formats) take priority.

## Avoid
- Rendering to disk unprompted.
- An empty Camera (`camera`), or a path not on the stage.
- Switching between CPU and XPU mid-project.
- A sequence without a frame variable in the file name: one file is overwritten.
- Raising samples to hide a lighting problem, or testing at full resolution.

## Traps
- A render product written by hand needs driver:parameters:aov:husk:name on each RenderVar.
- ACEScg: a texture opened both tagged and untagged gives wrong colours, and the denoiser can shift colour and clip negative blue. Convert textures to one space, denoise in Rec.709, compare one frame both ways.
- An object with render visibility `reflect` only does not block a dome light in reflections: it needs `shadow` too.
- A UsdGeomSphere renders about 6 % small: use a mesh where it must match geometry.
