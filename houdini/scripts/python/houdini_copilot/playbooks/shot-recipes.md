---
title: Film shots (set pieces, handovers, transitions, titles, finish)
when: Making shots that sit in a film: water or fire in a set, glass or cloth, light trails, transitions, metal titles, finishing, joining, sound and export.
nodes: Sop/flipsolver, Sop/pyrosolver, Sop/rbdmaterialfracture, Sop/rbdbulletsolver, Sop/vellumsolver, Sop/timeshift, Sop/polyextrude, Sop/normal, Sop/font, Lop/usdrender_rop, Sop/filecache
---
## Ready-made setups first
`setup_effect` (not listed: `more_tools`, then `use_tool`) builds these as editable nodes on a fresh scene: metal title, block and dust transitions, glass burst and return, silk drape, water on a floor, fire put out by water, light trails, shockwave and heat haze, film finishing, light probe, flicker steadying, shot list with locks, assembly and export. Use one, then change its parameters; the notes below are for what they do not cover.

## Shot list first
Keep it in the project notes: frames, status, the set pieces each frame range needs (floor broken from 1386 on), the artist's wishes with a tick when in the picture, files that are locked. A stage built alone misses them: compare the last and first frames of neighbouring shots early.

## Effects in the set
- Before building, list what each effect must change in the others (floor, water, walker, light). Show a 2-minute coarse test in the real frame, now beside new, before any long sim.
- Water on a broken floor: colliders from the real set. `check_sim` reports points on the walls; sink a thin sheet under the floor along an irregular line. Calm water needs fine ripples (4 to 34 cm) or a lamp mirrors as white sheets.
- Small real fire: cells of half a picture point, steps of 1/192 s, gas rising about 2 m/s (measure it), no turbulence or disturbance, light only from a thin band of the flame field, hardly any blue base, shutter from the gas speed.
- Water strands rising along paths, meshed with the simulated water, control better than a force field.
- Fire put out by water: the arriving mesh is a moving collider in the Pyro solver, fuel goes out where it reaches, air blows ahead of it, thin smoke rises from the same spots after. A timed fade looks fake.
- Glass bursting and returning: Bullet with glued pieces, a ground plane beside thin colliders (pieces fall through), return by playing the cache backwards. Inner faces of a closed shell point inward, or it renders dark.
- Cloth over an object: low friction while it falls, high once it hangs; watch the speed of touching points (it creeps off). Real debris: push points out of its distance field and blur the push. Restart from a cached frame: take P and v, constraints from the flat rest sheet.
- Walk: `check_motion` with `joints` and `ground` for foot slide.
- Light trails: streamlines in air, random fade-outs, their own render layer, mirrored in wet floors from depth so they light the set.
- Simulate breaking things; show a grey movement test before any look work. A sim shorter than the shot freezes: compare its range with every reader.
- An effect lit only by its own linked lights looks pasted in: reuse the shot's rig and haze, add contact (wet floor, small debris, shadows). To light the set from it, render only its lights at low size, add them and dim the rest.
- Move from one effect to another by rendering the same frames without it and subtracting; masking it out tears the background. Take masks from depth differences, colour differences pick up noise.

## Transitions and titles
- Blocks: sort both pictures by column then row so no two cross; bevel and edge glow only in flight, flat at rest. Dust: strands differ in brightness, colour and speed, 10 to 15 % loose grains, entering from outside in one direction. Each object needs its own dissolve mask. Switching with visibility blinks.
- Metal title: simplify the outline (0.02 mm), offset with exact mitres, trim points closer than the offset, round hole corners and count the holes before and after, vertex normals (`check_model`). Strip lights in the camera's mirror direction.

## Renders
- A whole shot: one USD stage with time samples, one husk run through `start_job`. A value missing on some frames becomes time samples Karma ignores: set it on all. Before the full render, compare the render camera with the film camera.
- When a shot continues a sim, particles keep their age; compare brightness and count on the last and first frame.

## Finish (Copernicus, one network for the film)
- Each stage has a strength, 0 gives the old picture exactly. Keep full range until the last step; never clip highlights in a middle step. A missing input (depth, normals, a helper file) stops the run, never falls back silently; remove "done" markers with their files.
- Divide depth by coverage before haze or rays; weight it by opacity for fading objects; give glass and water a second depth behind. Every new object has depth from its first frame, and depth order in comp and finish.
- Light drawn as points or lines grows with the square of the picture width: draw at 1280 and 2560, average down, equal mean. Screen-space kernels scale samples with size. Look at one final-size frame of every shot.
- Lens dirt, droplets and frost last, as out of focus discs, mostly at the edges. Growing frost: tips creep, branch, curl and stop at other ice, each point keeping its freeze time.
- Light beams from one wide depth picture taken from the light, marched per frame, cost seconds. Wet floors mirror 2D effect layers from depth.
- Glow from unclipped light needs a ceiling. Add blur samples one by one (a list of them takes gigabytes). Floor noise gets fewer details with distance.
- Ease or extend anything switched by frame number.

## Cut, sound, export
- Assemble with `start_job` and `$HFS/bin/hffmpeg`. Sound cues on picture frames, a short silence before a big hit; hear each file (hum, crackle) and compare its level with the music.
- YouTube and Vimeo 4K, LinkedIn 1080p under 30 Mbps, peaks at -1 dB.
- Keep every test in a behind-the-scenes folder with a caption; never overwrite one.
