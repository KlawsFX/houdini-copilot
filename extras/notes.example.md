# Assistant notes

Standing notes the assistant reads at the start of every new chat.
Plain Markdown. Changes apply to new chats.

## My Pyro microsolver assets

Installed in my Houdini (DOP context, namespace `AbsoluteMadman`). Each is a
VEX field wrangle packaged as a DOP node with one input, meant to run as a
microsolver inside a Pyro solver. When a smoke or fire sim needs one of these
effects, use these nodes instead of writing a new wrangle.

- `AbsoluteMadman::BABY_ERODE::1.0` (Baby Erode). Erodes a field over time
  (`field_to_erode`, default `density`). Main controls: `erosion_rate`,
  `erosion_mode`, heat threshold and ramp, optional `protect_core` with core
  density min/max. Use it to thin smoke and break up soft edges.
- `AbsoluteMadman::MAXIMUS_DETAILUS_WHITE::1.0` (Maximus Detailus White).
  Adds turbulence detail to velocity. Main controls: `master_amplitude`,
  `detail_size`, `world_scale`, `time_scale`, `drag_strength`,
  `base_amplitude`, `hot_amplitude`. The noise reacts to speed and heat, and
  has masks for speed, temperature, edge smoothing, core density and a custom
  field. `use_mushroom_destroyer` adds a second layer that breaks up smooth
  rounded plume tops.
  Never use the lowercase `AbsoluteMadman::maximus_detailus_white::1.0`: it is
  a leftover definition with no parameters.
- `AbsoluteMadman::MAXIMUS_DETAILUS_BLACK::1.0` (Maximus Detailus Black).
  Two noise layers: set the fine noise first (`velocity_noise_strength`,
  `velocity_response`), then the big break-up noise (`base_noise_strength`,
  `frequency_multiplier`). Frequency is tied to voxel size
  (`use_fixed_voxel_size`, `manual_voxel_scale`: match it to the sim's voxel
  size). Masks: speed, core density, temperature, pressure, gradient.
- `AbsoluteMadman::Soot_or_Die::1.0` (Soot or die). Makes soot from fire with
  an oxygen model: flame consumes oxygen, oxygen-starved areas produce soot,
  and soot can fade, burn off with temperature or be cleaned by oxygen. Main
  controls: `sooth_intensity`, `flame_eating_oxygen_rate`,
  `oxygen_starved_below`, `sooth_natural_fade_rate`. Fire sims only.

Wiring:

- Both Maximus nodes look the smoke object up by name: set `smoke_name` to the
  real smoke object in that DOP network. Inside a SOP-level Pyro Solver it is
  `pyro`; the default `smokeobject_sparse1` only matches a shelf-built DOP
  setup.
- A SOP-level Pyro Solver exposes an editable subnet at
  `<solver>/dopnet1/FORCES` with `force_output`, `advection_output` and
  `sources_output`. Microsolvers go in there.
- Confirmed once (13 Nov 2026): Maximus Detailus Black wired into
  `force_output` with `smoke_name = pyro` roughly doubled the sideways
  velocity range at frame 24. Density had not visibly changed by that frame,
  so judge the look in the viewport over a longer range.
- Not yet confirmed: the right output for Baby Erode and Soot or die
  (probably `sources_output`), and Maximus White. After adding one, compare
  the sim at two frames with the node bypassed and enabled, and tell me which
  hook-up you used.
- Scenes that use these nodes save as limited-commercial `.hiplc`, because
  the assets are `.otllc`.
