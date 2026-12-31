---
title: Faster and cleaner Karma renders
when: Reducing render time or noise in Karma: samples, denoising, ray limits, resolution and region strategies, instancing, procedurals.
nodes: Lop/karmarendersettings, Lop/usdrender_rop, Lop/pointinstancer, Lop/houdinihairprocedural, Lop/houdinicrowdprocedural, Lop/portallight, Cop/denoiseai
---
## Workflow
1. Measure first. Time a small draft (low resolution, one frame). In `karmarendersettings` apply the Optimization AOVs recipe: it adds `cputime`, `indirectraycount`, `primarysamples` and component AOVs showing which objects are slow and which ray type is noisy.
2. Find the noise source. Jagged edges, hair, depth of field and motion blur are primary-sample problems. Grain in shadows, interiors and reflections is secondary noise.
3. Primary first. Raise Primary Samples (`samplesperpixel`) on CPU. While tuning, set Max Secondary Samples (`varianceaa_maxsamples`) to 1. Then raise it to 2 or 3, and use Diffuse Quality (`diffusequality`), Reflection Quality (`reflectquality`) and similar for what remains.
4. XPU, or Convergence Mode (`convergence_mode`) at Path Traced: the main control is Path Traced Samples (`pathtracedsamples`). If `primarysamples` shows pixels stopping early, lower the oracle's Variance Threshold (`oracle_variance`). Light Sampling Quality (`light_sampling_quality`) helps shadows.
5. Denoise last: Denoiser (`denoiser`) Intel OIDN (ships with Houdini) or NVIDIA OptiX (separate install), with Use Albedo (`denoise_usealbedo`) and Use N Input (`denoise_useN`). It cannot rescue badly under-sampled images.
6. Trim ray cost: Diffuse Limit (`diffuselimit`), Reflection Limit (`reflectionlimit`), Refraction Limit (`refractionlimit`) and Volume Limit (`volumelimit`) as low as the look allows. Color Limit (`colorlimit`) clamps fireflies but removes some light.
7. Scene cost: use instances, not copies (`pointinstancer`). `houdinihairprocedural` and `houdinicrowdprocedural` generate or reduce hair and agents at render time. In a dome-lit interior add `portallight`.
8. Resolution: iterate at a percentage (`usdrender_rop` Override Resolution `override_res`, Resolution Scale `res_scale`) or a crop region.

## Settings that matter
- Noise Level (`varianceaa_thresh`) and the oracle's Variance Threshold should match when using the Variance oracle.
- Pixel Oracle (`oracle`): Uniform when strong depth of field or motion blur makes every pixel need full sampling.
- Light Sampling Mode (`light_sampling_mode`): Light Tree for many lights. Dome, distant, point, shaped and filtered lights are never in the tree.
- Sequences: Render All Frames with a Single Process (`allframesatonce`) and Enable Indirect Guiding (`guiding_enable`) help multi-frame jobs.

## Check the result
Change one thing at a time, then compare time and noise on the same draft and re-read the AOVs. Licence limits in the `[license]` block (resolution caps) take priority.

## Avoid
- Raising every sample setting together: secondary samples multiply with primary samples.
- Fixing noise with a denoiser alone, or a very low Color Limit.
- Textures on opacity or transmission: they slow sampling even when constant.
- Roughness under about 0.1 to 0.2 on hair or fur.
- Judging noise on one AOV. The beauty image counts.

## Long sequences
- Render test frames in one husk run with a frame step: a start per frame can spend most of its time loading.
- A moving camera over displaced floors: a fixed dicing camera (karma:global:dicingcamera) saves seconds a frame.
- Karma XPU many-light scenes: read ray counts in the log first; a lower light sampling quality can cut time by 25 % or more with no visible loss after denoising.
- A card braking for heat doubles a frame's time: plan by measured seconds per frame.
