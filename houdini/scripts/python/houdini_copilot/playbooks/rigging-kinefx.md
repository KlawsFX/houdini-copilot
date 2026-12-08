---
title: Rigging with KineFX and APEX (skeleton, skin capture, deform, autorig, retarget)
when: Building a skeleton for a character or creature, skinning geometry to it, adding IK and controls, retargeting motion onto a rig, checking skin weights.
nodes: Sop/kinefx::rigdoctor, Sop/kinefx::skeleton, Sop/kinefx::skeletonmirror, Sop/kinefx::orientjoints, Sop/kinefx::rigpose, Sop/kinefx::jointcapturebiharmonic, Sop/kinefx::jointcaptureproximity, Sop/kinefx::jointcapturepaint, Sop/kinefx::capturepackedgeo, Sop/kinefx::jointdeform, Sop/bonedeform, Sop/captureattribunpack, Sop/captureattribpack, Sop/attribadjustarray, Sop/attribwrangle, Sop/apex::packcharacter, Sop/apex::autorigbuilder, Sop/apex::autorigcomponent, Sop/apex::configurecharacter, Sop/apex::sceneaddcharacter, Sop/kinefx::biped_setup, Sop/kinefx::biped_retarget, Sop/kinefx::rigstashpose, Sop/kinefx::rigmatchpose, Sop/kinefx::mappoints, Sop/kinefx::fullbodyik, Sop/kinefx::motionclip, Sop/kinefx::motionclipevaluate
---
## Workflow

Extends `animation` (importing, clips, the retarget basics, secondary motion). The skin comes from `modeling-organic` and `retopology`: quads, loops at the joints. A skeleton is points with a `name` and a `transform`, joined by polylines from parent to child. Keep every stage a node; skin and rig stay editable.

1. Skeleton. `kinefx::skeleton` draws joints in the viewport (Create mode, click). Without a viewport, make points in parent order, a polyline through each chain, a unique `name` per point. Then `kinefx::rigdoctor`: Initialize Missing Names (`initmissingnames`), Sanitize Names (`sanitizenames`), Initialize Transforms (`inittransforms`), On Failure (`onfailure`) Error. It writes `name`, `transform` and `localtransform`; place it after every change of hierarchy.
2. Names and sides: `L_` and `R_`, or `_l` and `_r`, never both. `kinefx::skeletonmirror`, Find Tokens (`findtokens`) `L_`, Replace Tokens (`replacetokens`) `R_`, builds the other side.
3. Orientation. `kinefx::orientjoints` with Chain Operation (`chainoperation0`) such as worldup or spine; forward axis is X by default, up Y. Do it before capture: the rest pose is what skin and animation measure from. Scale 1 on every joint.
4. Capture (skin weights), on a closed mesh.
   - `kinefx::jointcapturebiharmonic`: inputs skin, capture skeleton, animated skeleton (the skeletons pass through). Tet Method (`tetmethod`) Adaptive, Exact when weights leak between fingers or tight gaps. Smooth, for organic bodies.
   - `kinefx::jointcaptureproximity`: faster, rougher; tubes and simple shapes. Max. Influences (`maxinfluences`), Drop Off (`dropoff`), Normalize Weights (`normweights`).
   - Rigid parts (armour, props): `kinefx::capturepackedgeo`, 100 percent to one joint.
   - Fix by painting (`kinefx::jointcapturepaint`, viewport) or in code: `captureattribunpack`, edit `boneCapture_data`, `captureattribpack`.
5. Deform. `kinefx::jointdeform`: skin with `boneCapture`, capture skeleton, animated skeleton. Skinning Method (`method`) Linear, or Dual Quaternion for twisting limbs (no candy-wrapper pinch). Deform Attribute (`deformattrib`) `boneCapture`. `bonedeform` takes the same three inputs. Pose with `kinefx::rigpose` and test at the extremes: knee, elbow, shoulder, neck twist.
6. Controls and IK (APEX). `apex::packcharacter` packs skin and skeleton: Shape Path (`shapepath`), Skeleton Path (`skelpath`). Then either:
   - `apex::autorigbuilder`: guide and test rig in the viewport. Left (`left`) `L_*`, Right (`right`) `R_*`, Main Axis (`mainaxis`) and Secondary Axis (`secondaryaxis`) must match the skeleton. Character faces +Z.
   - `apex::autorigcomponent`, one component per node, in order: Component Source (`componentsource`) `fktransform`, `bonedeform`, `root`, `spine`, `multiik`, `reversefoot`, `hand`, `neck`, `twist`, `lookat`. Tags on the joints (`attribadjustarray`, point string array `tags`, for example `L_Arm`) say which joints a component takes.
   - Then `apex::configurecharacter` (Enable Full Body IK Configurations `enablefbikconfig`, Enable Mirroring Configurations `enablemirroringconfig`), and `apex::sceneaddcharacter` (Character Name `charactername`) to animate.
7. Retarget onto the rig.
   - Biped: `kinefx::biped_setup` on source and target (Generate T-Pose `dogeneratetpose`, T-Pose Source Attribute `restposeattribute` `rest_transform`), then `kinefx::biped_retarget`: target skeleton on input 1, source animation on input 2.
   - Any other body: `kinefx::rigstashpose` for a missing rest pose (Mode `mode` Store), `kinefx::rigmatchpose`, `kinefx::mappoints` (Auto Map Inline Points `automapinline`), `kinefx::fullbodyik` (Solver `solver`, Iterations `iterations`, Damping `damping`, Pin Root `pinroot`). Details in `animation`.
   - Sample a pose from a clip: `kinefx::motionclip` (Sample Rate `samplerate`), then `kinefx::motionclipevaluate` (Mode `mode` Custom, `frame`).

## Measured checks

Two detail `attribwrangle` nodes. Skin weights, run on `captureattribunpack` output:

```vex
int none = 0, bad = 0, many = 0; float worst = 0;
for (int i = 0; i < npoints(0); i++) {
    float w[] = point(0, "boneCapture_data", i);
    if (len(w) == 0) { none++; continue; }
    float s = 0;
    foreach (float x; w) s += x;
    worst = max(worst, abs(s - 1));
    if (abs(s - 1) > 0.001) bad++;
    if (len(w) > 4) many++;
}
i@unweighted = none; i@unnormalised = bad; i@over_4 = many; f@worst_sum_error = worst;
```

Skin stretch, deformed skin on input 1, rest skin (the capture output) on input 2:

```vex
float worst = 0;
for (int i = 0; i < npoints(0); i++) {
    vector p = point(0, "P", i), r = point(1, "P", i);
    foreach (int n; neighbours(0, i)) {
        vector pn = point(0, "P", n), rn = point(1, "P", n);
        float rest = length(r - rn);
        if (rest > 1e-6) worst = max(worst, length(p - pn) / rest);
    }
}
f@max_edge_stretch = worst;
```

## Checks

- `unweighted` 0 and `unnormalised` 0. Weights add to 1 for every point (`worst_sum_error` under 0.001).
- `over_4` 0 when the target is a game engine or `kinefx::jointcaptureproximity` Max. Influences was 4.
- Names unique, none empty, hierarchy valid: `kinefx::rigdoctor` raises no warning.
- Joint orientation: forward axis (X) points to the child, unit scale on every joint, the same convention on both sides.
- `max_edge_stretch` at the extreme poses under about 2; pinched elbows, candy-wrapper wrists and collapsed shoulders show on a `look` at the extremes.
- Left and right deform mirrored. Hands, feet and head have an influence of their own, not a slice of the parent.
- Retarget: feet do not slide (`check_motion`, `animation`); joint counts and names match before blending clips.

## Avoid

- Capturing a mesh with holes, or before the topology is final.
- Capturing before orienting joints, or after scaling the skeleton.
- Unnamed or duplicate joint names; mixed `L_` and `_l` conventions.
- Painting weights by hand when a capture setting fixes it.
- Retargeting with unmatched rest poses or different joint orders.
