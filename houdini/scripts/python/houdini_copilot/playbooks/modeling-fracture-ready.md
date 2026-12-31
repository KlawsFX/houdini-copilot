---
title: Fracture-ready models (solids that break cleanly)
when: Models that will be fractured or destroyed: closed solids, real build-up, names, test fracture.
nodes: Sop/boolean, Sop/polyfill, Sop/polyextrude, Sop/clean, Sop/reverse, Sop/divide, Sop/vdbfrompolygons, Sop/convertvdb, Sop/remesh, Sop/name, Sop/attribcreate, Sop/uvflatten, Sop/rest, Sop/matchsize, Sop/merge, Sop/null, Sop/rbdmaterialfracture, Sop/rbdinteriordetail, Sop/rbdmatchtransforms, Sop/measure
---
## Workflow

Model with the `modeling-*` playbooks, prepare here, simulate with `rbd`.

1. Make every breakable part a closed solid with real thickness.
2. One clean solid per part; separate objects stay separate.
3. Build up what the shot breaks: layers and members, not one block.
4. Name each part, add a `material` attribute and UVs.
5. Real size, resting on its support.
6. `check_model`, fix every blocker, then a test fracture.

## Closed solids with thickness

- Closed, manifold, normals out: `polyfill` Fill Mode (`fillmode`) Single Polygon, `clean` Orient Polygons (`orientpoly`), `reverse`.
- An open box fractured into 17 pieces, 29% closed, 4% of the volume, with no error. A single-sided grid was not cut at all.
- Thicken cards: `polyextrude`, Distance (`dist`), Output Back (`outputback`) on.
- Real thickness: brick leaf 100 mm, plaster 10 to 20 mm, window pane 4 to 6 mm, plank 20 to 40 mm, ceramic vase wall 4 to 8 mm.

## One solid per part

- One object in reality: `boolean` Operation (`booleanop`) Union, never a merge. Two overlapping merged boxes fractured into pieces with 14% extra volume. Union with the merge on input A alone fixed it exactly.
- Separate objects: exact contact or a small gap, never overlapping, not even the few millimetres a render seats a joint. No internal faces or self-intersections. `overlapping_pieces` must be 0; in a parts file write `"joints": "flush"`.
- Too messy to fix: `vdbfrompolygons` Voxel Size (`voxelsize`), `convertvdb` Convert To (`conversion`) Polygons, `remesh` Target Size (`targetsize`) twice the voxel. Edges move up to one voxel: keep it under half the smallest detail. On a 1 m block, 0.05 gave 2,268 polygons, 0.01 gave 56,000.

## Build-up that breaks believably

- Brick wall: bricks as pieces, plaster as its own slab in exact contact. Fold each mortar joint into its brick: loose 10 mm mortar strips popped at 0.9 m/s on frame 2 and the wall slumped; folded, it stood.
- Window: frame as four members (stiles and rails), mullion, closed glass panes in exact contact.
- Planks along the grain; rebar cage separate from its concrete.
- `name` per part, a primitive string `material` (concrete, glass, wood, metal) with `attribcreate`. One `rbdmaterialfracture` per material, Group (`group`) such as `@material=glass`, chained by all three outputs.

## Topology and density

- Even polygons, no long slivers. Boolean n-gons on flat faces fracture fine; split curved ones with `divide`, Convex Polygons (`convex`).
- Fracture the clean solid; bevel pieces afterwards.

## Attributes that survive

- Name before fracture: pieces become `wall-0-3` (name, Piece Prefix (`prefix`), level, piece). Unnamed parts become `piece0-...`.
- UVs before fracture (`uvflatten`) carry onto the pieces.
- Cut faces land in the `inside` group, outer faces in `outside`; no parameter renames them. Give `inside` its own material. Interior Detail (`concrete_interiordetail`) adds noise to cut faces: 15 times the polygons, still closed. Later: `rbdinteriordetail`, Interior Group (`interiorgroup`).
- `rest` for procedural shaders.

## Scale and placement

- Metres, base on y = 0 (`matchsize` Justify Y (`justify_y`) Min) or on its support.
- Collision Padding (`margin`) on `rbdbulletsolver` defaults to 0.02 m, thicker than a 6 mm pane: flag thin pieces.

## Proxy and render split

Dense or ornate: a closed low-resolution proxy with the same silhouette. Render model on input 1 of `rbdmaterialfracture`, proxy on input 3: both get the same cuts and names. Bullet simulates the proxy. Render pieces cut elsewhere follow by `name` with `rbdmatchtransforms`.

## Material prep

- Concrete: Material Type (`materialtype`) Concrete, Interior Detail for rough cut faces.
- Glass: a thin closed pane; impact point on input 4, Use Scatter (`glass_usescatter`) off, Use Input Points (`glass_useinput`) on; Radial Crack Number (`glass_radialcracknum`).
- Wood: members along the grain; Fracture Direction (`wood_grainfracturedir`) Vector, Direction Vector (`wood_graindirvector`), Grain Spacing (`wood_grainspacing`, default 0.072 m) below the member width. Turn Fracture per Piece (`fractureperpiece`) on: touching frame members came out 38% closed without it, 100% with it. Enable Cluster (`wood_enablecluster`) is on by default and renames pieces `clusterN`; turn it off to keep names.

## Check the result

1. `check_model(node_path)` on the output null: `fracture_ready` true, `fracture_blockers` empty. Fix every blocker; it caught 208 duplicated bricks.
2. Fracture a copy. `check_model` on it: `open_edges` 0, `closed` true. The test fracture is a side branch, never the display or render output: delete it afterwards and deliver the unfractured model, above all when the user said not to fracture it.
3. `measure` Measure (`measure`) Volume, Accumulate (`integrationdomain`) Throughout, on model and pieces: equal. The test wall: 265 pieces, all closed, volume ratio 1.000, `name`, `uv`, `material` kept.
4. Then it is fracture ready.

## Avoid

- Open shells, single-sided cards, merged overlaps.
- Bevels before fracturing; UVs or names after.
- Wood across touching parts without Fracture per Piece.
- Thin loose strips such as mortar joints.
