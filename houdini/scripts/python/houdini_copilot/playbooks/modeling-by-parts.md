---
title: Big models by parts (machines, vehicles, many-piece props)
when: A machine, vehicle or rig of many sections that meet: numbers first, then built section by section.
nodes: Sop/subnet, Sop/box, Sop/output, Sop/merge, Sop/null
---
## Why

A big model goes wrong where two pieces meet: both sides build the bracket, or neither does; a ring swings through a drum; a pipe needs space a strut already has. Those are cheap to find in a file of numbers and expensive in a network of two hundred nodes. So nobody models first. You write the model down, check it by arithmetic, lay it out as plain boxes, and only then build detail, one section at a time.

Three rules:

1. The parts file is the source of truth. Where a reference picture and the file disagree, the file wins.
2. One section, one subnet. While building a section, change nothing outside its subnet. A problem in another section goes back to that section, with its number.
3. Measure, then claim. The checks below report numbers; a section is done when they are clean, not when it looks right in one view.

A prop of up to a couple of dozen pieces in one network skips this and reads `modeling` and `modeling-hard-surface`. The parts file is for several sections, each a network of its own.

## The tools

They are not in your tool list. Call them through `use_read_tool` (`check_parts_spec`, `check_parts_assembly`) and `use_tool` (`build_part_standins`, Build mode).

## Workflow

1. **Size it.** Pick one real dimension (the engine is 2.4 m long) and read the rest as ratios from the reference or the user's description. Metres, Y up, base on the ground, in the geo object's own space: leave its object transform at identity.
2. **Write the parts file.** Sections in build order, named `10_core`, `20_frame`, `30_nozzle` (steps of 10 leave room; letters, digits, `_`, `.` and `-` only; `OUT` and `MERGE_SECTIONS` are taken). Each section has:
   - `what`: one line.
   - `envelope`: the box it must stay inside, `{"min": [x, y, z], "max": [x, y, z]}`. Neighbours' envelopes meet; they need no gap.
   - `attaches_to`: the sections it is physically joined to.
   - `items`: every piece, largest first, each with a shape: a box (`min`/`max`, or `center`/`size`) or a cylinder (`"shape": "cylinder"`, `center`, `axis`, `radius`, `length`). Turn an angled piece with `"rotate": {"axis": "z", "degrees": 30}`. Write a ring of copies as one item with `"repeat": {"count": 6, "axis": "y", "about": [0, 0, 0], "start": 0}` (step defaults to 360 / count), so the arithmetic checks every copy. A `note` for what numbers cannot say.
   - `floats: true` only when something outside the model holds the section up. Every other section must reach the ground or attach, through other sections, to one that does.
   `joints`, top level: `"seated"` (default, render) or `"flush"` (fracture, simulation). Rule: `modeling`, How parts meet.
   Attached sections join through their items: list the flange, pad or bracket that makes each joint, seated into its neighbour (depth in the interface note), in the section the interface says builds it. Add an `interfaces` block, one entry per joint: `{"between": ["10_core", "20_frame"], "note": "Six pads at 30 + 60k degrees, 24 degrees wide. 10_core builds the pads; 20_frame's struts land on them."}`. Most real clashes live here. Round to numbers a person would design with (0.065, not 0.06473). Write out the symmetry: what sits at which angles, so two things at the same angle do not want the same space.
3. **Check the file**: `check_parts_spec(spec)`. Fix each issue by changing a number, then check again; `build_part_standins` refuses a file with issues.
4. **Lay it out**: `build_part_standins(geo_path, spec)`. Each section becomes a subnet holding a box of its envelope, merged into `OUT`. `capture_screenshot` and show the user the blockout: proportions are cheapest to change now.
5. **Set the look on the blockout** if there is a shot: camera, light and ground on the stand-ins, before any detail (`lighting-scenes`, `camera-and-lens`).
6. **Build each section** inside its own subnet: delete the `STANDIN` box and build the real chain into the subnet's `output0`. A section that really is one box may keep `STANDIN` with changed size or position; it then counts as built. Read the `modeling-*` playbook for its kind of form. Take every number from the file. After each section, `check_model` on the subnet and `check_parts_assembly(geo_path)`.
7. **Assembly check**: `check_parts_assembly(geo_path)` on the whole model. It reports sections that fail to cook or leave their envelope (fix in that section), attached sections whose surfaces do not touch, sections left hanging with nothing under them, and unattached sections whose surfaces touch or cross. A note that a section tips (rests on another with its centre beyond the top) needs a fix in the interface, or a move. A joint issue quotes the interface that says who owns it; with no interface for the pair, decide the owner, write it in the file, and fix the other. Fix in one section's subnet only.
8. **Revise the file, not the model.** When a section must change size, change the file, `check_parts_spec`, then `build_part_standins` again: it resizes untouched stand-ins, never touches built sections, and leaves `OUT` and anything you added after the merge as it is. Then `check_parts_assembly`.
9. **Finish**: `modeling-finish` on `OUT`, then look from four sides and above.

## Checking

- `check_parts_spec`: `ok` true. Read the `notes` too: "share space" is a place to look, not a failure. A note "10_base.plate and 20_column.shaft seat 0.01 m into each other" is a joint: check its depth against the interface. Unattached sections' items passing into each other are an issue; with `"flush"`, so are joined ones.
- `check_parts_assembly`: `clean` true and no section `standin` left. Stand-ins that meet are notes until both are built. Joined sections' seat depth is a note; with `"flush"`, an issue. Not measured means not polygons: convert or unpack a copy of packed, NURBS, volume and sphere primitives.
- To pin a flaw to a section, bypass that section's subnet and look again.

## Mistakes to avoid

- Modeling before the file is checked. Every clash found in the file costs one number; found in the network it costs a rebuild.
- Fixing another section's problem from inside yours. Send it to the owner: change the file or that subnet.
- Two sections both building a joint, or neither. Every `attaches_to` pair needs an interface that says who builds what.
- Changing a number in one section and not its neighbour. After a late change, run `check_parts_assembly` again on what is built.
- Calling a section done because one camera angle looks right.
