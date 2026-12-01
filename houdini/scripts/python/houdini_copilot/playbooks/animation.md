---
title: Animation, constraints and KineFX
when: Keyframes and channels, motion paths, constraints, KineFX rigs and motion clips, retargeting, importing FBX or BVH motion.
nodes: Chop/constraintlookat, Chop/constraintpath, Chop/eulerrotationfilter, Sop/kinefx::fbxcharacterimport, Sop/kinefx::fbxanimimport, Sop/kinefx::mocapimport, Sop/kinefx::rigstashpose, Sop/kinefx::rigmatchpose, Sop/kinefx::mappoints, Sop/kinefx::fullbodyik, Sop/kinefx::motionclip, Sop/kinefx::motionclipevaluate, Sop/kinefx::motionclipcycle, Sop/kinefx::motionclipsequence, Sop/kinefx::motionclipblend, Sop/kinefx::motionclipretime, Sop/apex::sceneaddcharacter, Sop/apex::sceneanimate, Sop/apex::sceneimportanimation
---
## Workflow
1. Set frame range and frame rate first. Keys live on parameters: key the ones that change (for example only `tx`), with a value at each key frame. Keys are stored as expressions such as `bezier()`, `linear()` and `constant()`; linear suits mechanical motion, bezier natural motion.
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

## Check the result
- Read parameter values at several frames, including first and last.
- For retargets, step through and watch feet and hands for sliding or flipped joints.
- Confirm joint counts and names match before sequencing or blending.

## Avoid
- Keying every parameter instead of the ones that move.
- Retargeting without matched rest poses, or with joints mapped to the wrong side.
- 360 degree rotation flips between keys: re-key them, or run extracted rotation data through the `eulerrotationfilter` CHOP.
- Feeding plain animation to MotionClip nodes. Convert with `kinefx::motionclip` first.
