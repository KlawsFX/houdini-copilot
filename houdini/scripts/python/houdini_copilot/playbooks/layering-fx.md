---
title: Layering effects (hero, secondary, detail)
when: Making an FX shot look real: stacking secondary and detail elements (dust, debris, embers, spray, haze) driven by the main sim.
nodes: Sop/rbdbulletsolver, Sop/debrissource, Sop/volumerasterizeattributes, Sop/pyrosolver, Sop/pyrobakevolume, Sop/flipsolver, Sop/whitewatersource, Sop/whitewatersolver, Sop/scatter, Sop/dopnet, Dop/popsource, Dop/popadvectbyvolumes, Dop/popwind, Dop/popkill, Sop/dopimport, Sop/copytopoints, Sop/attribtransfer, Sop/solver, Sop/timeshift, Sop/filecache, Lop/sopimport, Lop/rendergeometrysettings, Lop/light, Lop/karmafogbox
---
## Workflow

One simulation reads as a beginner's shot. Build a stack at three scales: the hero element, secondary elements driven by it, then small detail and atmosphere.

1. Build and approve the hero sim first, at real-world scale (metres, 9.81 gravity). Read its playbook: `pyro`, `flip`, `rbd` or `particles`.
2. Cache it with `filecache`. Every other layer reads that cache, never the live solver.
3. Source each secondary from the cached hero so it inherits position and velocity `v`. Give it its own sim at a coarser setting.
4. Offset in time: dust starts a few frames after the impact and lingers long after; embers outlive the flame; spray hangs after the splash. Shift a whole layer with `timeshift` Frame (`frame`).
5. Add atmosphere last: haze, ground fog, lingering smoke.
6. Cache and render each layer on its own.

## Layer stacks

- Explosion: fireball core, dark smoke, ground dust ring or shockwave, sparks and embers, debris with smoke trails, lingering haze, heat shimmer, and the fire lighting the set.
- Fire or campfire: flames, smoke column, rising embers, heat shimmer, flickering warm light on the ground and faces.
- Water: main body, splashes, spray and mist, foam and bubbles, wet surfaces where it landed.
- Destruction: primary fracture, small secondary debris, dust from cracks and impacts, pebbles and fine grit. The dust is never optional: without it a collapse reads as plastic.
- Weather: rain or snow particles near camera, splashes or settled snow, fog for depth.

## Sourcing secondaries

- Dust from RBD: `debrissource` on the `rbdbulletsolver` first output emits points where pieces separate. Turn on Density Attribute (`createdensityattrib`) and Speed Threshold (`dospeedthreshold`), set Life Span (`lifespan`). Then `volumerasterizeattributes` with Attributes `density v` and Coverage Attribute (`densityattrib`) empty, into `pyrosolver`. Dust where pieces land: the `debrisdust` pyro preset.
- Small debris and pebbles: `copytopoints` small rocks onto `debrissource` points, or emit them as particles from those points.
- Whitewater: `whitewatersource` and `whitewatersolver` on the cached `flipsolver` outputs, as in `flip`.
- Embers and sparks: `scatter` with Group (`group`) `@name=flame` on the pyro cache gives points in the burning region. In a SOP `dopnet`, `popsource` emits them, `popadvectbyvolumes` with Velocity Source (`velsource`) SOP and SOP (`soppath`) on the pyro cache carries them in the fire's `vel`. Bring them back with `dopimport`.
- Smoke from fire: soot emitted by the flame itself, Emit Density From Flame (`soot_doemit`) on `pyrosolver`.
- Rain and snow: `popsource` from a grid above camera, `popwind` Wind Velocity (`windx`) with Amplitude (`amp`) for gusts, `popkill` with bounding Enable (`enablebounding`) to remove particles that leave the view.

## Interaction between layers

- Fire lights its smoke: on `pyrobakevolume` turn on Enable Scatter (`enablescatter`), tune Intensity Scale (`kscatter`).
- Fire lights the set: put a `light` with Type (`lighttype`) Sphere or Point at the fire core, Color Temperature (`xn__inputscolorTemperature_wcb`) around 1800 to 2500 K, and animate Exposure (`xn__inputsexposure_vya`) to flicker with the flame.
- Smoke casts shadows: keep the volume visible to shadow rays; do not fake a dark ground.
- Wet maps: `attribtransfer` Points (`pointattriblist`) moves a `wet` attribute from the fluid particles onto the ground. Accumulate it in a `solver` and let it fade slowly, then drive darker, glossier shading.
- Haze: `karmafogbox` with low Density (`density`) gives depth and catches the fire light.

## Settings that matter

- The simulation budget is per machine. Keep secondaries small: Voxel Size (`divsize`) two to three times the hero's, Limit Maximum Size (`clampsize`) on, Particle Separation (`particlesep`) coarse, Const. Birth Rate (`constantrate`) in the hundreds, Use Max Points (`scatter_useemergencylimit`) on `debrissource`.
- Bound every container to where the camera sees the element. Kill particles outside it.
- Short Life Expectancy (`life`) on embers and rain keeps counts flat.

## Check the result

- Cook each layer from its start frame. Point and voxel counts should stay within budget at the busiest frame.
- Secondaries must move with the hero: compare their `v` direction and bounding box with the primary at the same frame.
- Look at the timing: dust after impact, embers still alive when the flame dies.
- Read the dust volume at a mid frame with `get_geometry_info`: under `volumes` its `density` has a `max` above zero. If it is empty, the source points carry no `density` (Density Attribute off) or the rasterize still has a Coverage Attribute.

## Avoid

- One giant sim holding every element.
- Faking a volume layer (dust, smoke, mist) with spheres or sprites copied to points, or leaving it out to save time. A coarse sim cooks in seconds and reads as real.
- Secondaries sourced from a live, uncached hero.
- Secondaries at hero resolution.
- Merging layers before render. Bring each cache in with its own `sopimport`, use `rendergeometrysettings` Holdout Mode (`xn__primvarskarmaobjectholdoutmode_zpbfg`) Matte for layers that only block others, and finish in comp (`render-passes`, `copernicus`). Light setup belongs in `lighting-scenes`, framing in `cinematography`.
