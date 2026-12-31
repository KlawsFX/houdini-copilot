---
title: Architecture and modular structures (SOPs)
when: Buildings, rooms, roofs, stairs, fences, corridors: real sizes, footprints, facade modules.
nodes: Sop/grid, Sop/polyextrude, Sop/polyexpand2d, Sop/attribpromote, Sop/fuse, Sop/attribwrangle, Sop/boolean, Sop/box, Sop/copytopoints, Sop/attribdelete, Sop/merge, Sop/sweep, Sop/labs::building_generator, Sop/labs::building_from_patterns, Sop/labs::scifi_panels, Sop/labs::cable_generator, Sop/labs::dirtskirt, Sop/labs::edge_damage
---
## Workflow

Read `modeling` first. Build from real sizes, a footprint and modules: every part a closed solid that survives a parameter change.

1. Spare parameters for width, depth, storeys, storey height, bay and wall thickness; nodes read them with `ch()`.
2. Footprint: one polygon at y = 0 (`grid`, Rows (`rows`) and Columns (`cols`) 2, or drawn). `polyextrude` with Distance (`dist`) 0 offsets it: negative Inset (`inset`) grows it, positive shrinks it.
3. Walls: inset by the wall thickness with only Output Side (`outputside`) on (a ring), then `polyextrude` it up with Divide Into (`splittype`) at Connected Components, Output Front (`outputfront`) and Output Back (`outputback`) on. Plinth, bands and cornice are the same ring, a few centimetres proud; `boolean` them into the wall (Operation (`booleanop`) Union). Faces keep their `name`.
4. Facade grid: a detail `attribwrangle` splits each footprint edge into `rint(length / bay)` bays, one row per storey, and adds a point at each sill with `N` out, `up` and an int `variant` chosen by rule: front door, shop windows on the ground floor, windows above, others at corners and the top.
5. Modules: each variant once, origin at the opening's bottom centre, +Z out: frame (box minus box), glass as its own 8 mm solid, sill, door leaf, mullions. `copytopoints` with Piece Attribute (`useidattrib`, `idattrib` on `variant`) and Pack and Instance (`pack`). Copy cutter boxes, unpacked, onto the same points; subtract them in one `boolean`.
6. Floors: 0.2 m slabs from the inner outline, copied per storey, stairwell cut first.
7. Stairs: risers = `rint(storey height / 0.17)`, riser = storey height / risers, tread 0.28, run = (risers - 1) times tread. `polyextrude` the side profile polygon by the width; the slab edge is the last riser. Railings, fences, columns: counted copies, spacing = length / count.

## Roofs

- Hip, any footprint: grow the outline by the overhang (0.3 to 0.6 m); `polyexpand2d` with Output (`output`) at Offset Surfaces, Output Inside (`outputinside`), a large Offset (`offset`) and Create Edge Distance Attribute (`doedgedistattrib`). Promote vertex `edgedist` to points (`attribpromote`, Original Class (`inclass`) Vertex, New Class (`outclass`) Point), add `edgedist * tan(pitch)` to `P.y`, merge onto the outline extruded 0.2 m with Output Front off (fascia, soffit), `fuse` with Remove Repeated Vertices and Degenerate Primitives (`deldegen`): one closed roof.
- Gable: extrude the end profile along the ridge, like the stair. Flat: slab plus a 1 m parapet ring.
- Gutters: `sweep` the eave outline, Surface Shape (`surfaceshape`) Round Tube.

## Real sizes, in metres

Storey 3 (ceiling 2.4 to 2.7), door 0.9 by 2.1, sill 0.9, wall 0.1 to 0.4, riser 0.17, tread 0.28, railing 0.9 to 1.1, brick 0.215 by 0.065, joint 0.01. What a person touches sets the scale. Interiors: skirting, deep reveals, light only through real openings.

## Layers that make it real

Base, body, cornice or eaves, roof; steady rhythm, rare breaks. Frames 0.1 m back in the reveal, projecting sills, trim, pipes, cables (`labs::cable_generator`), signs, base dirt (`labs::dirtskirt`), worn edges (`labs::edge_damage`), slight misalignment, sag in old ridges. `labs::building_generator`, `labs::building_from_patterns` and `labs::scifi_panels` ship here for pattern facades and panels. Try `find_assets` for doors, windows, street furniture first. Street: `set-dressing`. UVs, cleanup, pivots, LODs: `modeling-finish`.

## Settings that matter

- Joined parts overlap 1 to 5 cm, never flush (`modeling`, How parts meet): frames 2 cm wider than the opening, slabs 5 cm into walls, glass 5 mm into frames. Parts that are not joined never cross. Stagger hidden ends: base top 0.15, plinth bottom 0.10, wall bottom 0.12, frame bottom 0.14.
- Only a 0.15 m base touches y = 0; the rest starts inside it.
- Window cutters start at the sill; only door cutters reach through the plinth.
- Cutting wall and plinth separately with one cutter leaves coplanar reveals. Union first.
- `attribdelete` helper attributes before the final `merge`, or it warns.

## Check the result

`check_model(node_path)`: `open_edges` and `nonmanifold_edges` 0, no `degenerate_prims` or `inside_out`, lowest point 0. Height = base + storeys times storey height + fascia + rise, to the millimetre. Top tread one riser below its floor, modules packed. Change storeys and bay width; check again.

## Avoid

- A solid block with windows sunk into its faces. A building is hollow: the walls are a ring, every opening goes right through, and you can see in.
- Zero-thickness walls, floors and windows.
- Flush, coplanar joints. They flicker. Overlap that joins nothing.
- Identical modules in perfect alignment.
