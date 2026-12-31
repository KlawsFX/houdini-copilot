---
title: Animation, constraints and KineFX
when: Keyframes and channels, motion paths, constraints, KineFX rigs and motion clips, retargeting, importing FBX or BVH motion.
nodes: Chop/constraintlookat, Chop/constraintpath, Chop/eulerrotationfilter, Sop/kinefx::fbxcharacterimport, Sop/kinefx::fbxanimimport, Sop/kinefx::mocapimport, Sop/kinefx::rigstashpose, Sop/kinefx::rigmatchpose, Sop/kinefx::mappoints, Sop/kinefx::fullbodyik, Sop/kinefx::motionclip, Sop/kinefx::motionclipevaluate, Sop/kinefx::motionclipcycle, Sop/kinefx::motionclipsequence, Sop/kinefx::motionclipblend, Sop/kinefx::motionclipretime, Sop/kinefx::secondarymotion, Sop/kinefx::ragdollcollisionshapes, Sop/kinefx::ragdollsolver, Sop/apex::sceneaddcharacter, Sop/apex::sceneanimate, Sop/apex::sceneimportanimation
---
## Workflow
1. Set frame range and frame rate first. Keys live on parameters: key the ones that change (for example only `tx`), with a value at each key frame. Keys are stored as expressions such as `bezier()`, `linear()` and `constant()`; linear suits mechanical motion, bezier natural motion. A key set with no `accel` has handles of no length and moves linearly whatever its expression: for an ease give each key `slope` 0 and `accel` about a third of the seconds to the next key.
2. Procedural motion needs no keys: use an expression with `$F` or `$T`.
3. Object constraints live in a `constraints` CHOP network. Look At is `constraintlookat`. Follow Path is `constraintpath`: set SOP Path (`soppath`) to the curve and animate Position (`pos`); with Normalized Distance it runs 0 to 1. The shelf tools build these, with a Keep Position option so the object does not jump.
4. Motion paths are a viewport feature of the animate state (bind a control to a motion path), not a node. For scripted work key parameters or use Follow Path.
5. Character animation scene (APEX): `apex::sceneaddcharacter` adds a character, `apex::sceneanimate` holds the animation (its animate state is interactive), `apex::sceneimportanimation` imports clips from files or a catalog.
6. Importing motion: `kinefx::fbxcharacterimport` (FBX character) and `kinefx::fbxanimimport` (animation skeleton) take FBX File (`fbxfile`). For mocap use `kinefx::mocapimport` with File Type (`filetype`) BioVision and BioVision Motion Capture File (`bvhfile`).
7. Mocap lacks a rest pose: add `kinefx::rigstashpose` with Mode (`mode`) store and Attribute Name (`attrib_name`) `rest_transform`, then pose a T-pose.
8. Retarget: import source and target, then `kinefx::rigmatchpose` (target first, source second), `kinefx::mappoints` (pair joints), `kinefx::fullbodyik` with Solver (`solver`): physical FBIK wants sparse mapping, FABRIK dense.
9. Clip editing: `kinefx::motionclip` converts animation to a clip. Edit with `kinefx::motionclipcycle`, `kinefx::motionclipsequence`, `kinefx::motionclipblend`, `kinefx::motionclipretime`. `kinefx::motionclipevaluate` returns animation.

## Settings that matter
- `kinefx::mocapimport`: Scale (`scale`) and Frame Rate (`framerate`) must match the file, or the rig has the wrong size or speed.
- `kinefx::motionclip`: Sample Rate (`samplerate`) and Frame Range (`framerange`).
- `kinefx::motionclipcycle`: Cycles Before (`cyclesbefore`), Cycles After (`cyclesafter`), Blend Start to End (`loop`).
- Blend and sequence clips only when both use the same skeleton.

## Weight and contact, measured

`check_motion` is not in your tool list: call it through `use_read_tool` with `node_path` (an object, or a SOP node), `start`, `end`, `ground` (the height of the ground under it; it is not guessed) and `joints` (point names of the feet, space separated). It reads the frames without moving the playbar, changes nothing, and returns numbers with `notes`:

- `fall.of_gravity`: free fall is 1 (9.81 m/s2) at any size; 0.3 reads as slow motion or a miniature. A jump of height h is in the air for 2 * sqrt(2 * h / 9.81) seconds: 0.5 m is 0.64 s, 15 frames at 24.
- `start_speed_share`, `stop_speed_share`: near 1 means full speed within one frame. Nothing with mass does that: give the keys `accel` (step 1), more for heavier things.
- `constant_velocity_share` near 1: a mechanism. Right for a conveyor or a dolly, wrong for anything alive or thrown.
- `acceleration.peak_g`: tens of g between frames is a pop.
- `ground`: `frames_below` (it goes through the floor), `closest` (it never lands), `landings` with the speed in and after. A landing that is still on the next frame has no bounce or settle.
- `joints`: `slide` is how far a foot travels while it is down. A planted foot does not travel: match the body's speed to stride length times strides per second, or pin the foot with `kinefx::fullbodyik`.

A stylised move breaks these on purpose: the report states, you judge.

## Secondary motion

Add it after the main move is approved, never instead of it.

- Joints that trail (tail, ears, antenna, a held prop): `kinefx::secondarymotion` on the animated skeleton. Joint Group (`jointgroup`) picks them; Effect (`effect`) is Lag/Overshoot (`lag`, `overshoot`), Jiggle (`stiffness`, `jiggledamping`) or Spring (`springconstant`); Effect Multiplier (`effectmult`) scales it.
- Cloth, hair, straps and soft flesh: Vellum over the animated character, cached (`vellum` playbook).
- Falls, hits and collapses: `kinefx::ragdollcollisionshapes` (skeleton on input 1), its two outputs into inputs 1 and 2 of `kinefx::ragdollsolver`. Ground Type (`groundtype`) Ground Plane gives a floor; Enable Activation Frame (`enableactivationframe`, `activationframe`) hands over from the animation mid-shot.
- Parts follow the body a few frames late and settle after it stops. Nothing stops on the same frame.

## Check the result
- Read parameter values at several frames, including first and last.
- For retargets, step through and watch feet and hands for sliding or flipped joints.
- Confirm joint counts and names match before sequencing or blending.

## Sound on the picture
Place each sound cue on the frame where its picture happens (time = frame / frame rate); even 1 or 2 frames early is seen. Before a big hit leave 6 to 12 frames of near silence, so it lands.

## Avoid
- Keying every parameter instead of the ones that move.
- Retargeting without matched rest poses, or with joints mapped to the wrong side.
- 360 degree rotation flips between keys: re-key them, or run extracted rotation data through the `eulerrotationfilter` CHOP.
- Feeding plain animation to MotionClip nodes. Convert with `kinefx::motionclip` first.
