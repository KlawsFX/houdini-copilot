---
title: Fracture-ready models
level: intermediate
summary: Turn a careless model into a named, closed, layered wall with a window that fractures into clean pieces, then prove it.
nodes: Sop/box, Sop/grid, Sop/merge, Sop/blast, Sop/boolean, Sop/polyfill, Sop/polyextrude, Sop/name, Sop/attribcreate, Sop/uvflatten, Sop/rbdmaterialfracture, Sop/measure, Sop/null
---
## A careless model
Goal: a model with the three classic faults, and a test fracture that shows what each one does.
Concepts: Sop/merge, open shell, single-sided wall, overlapping parts, Sop/rbdmaterialfracture, check_model, fracture_blockers
Done when: the model holds two overlapping merged boxes, a box with a missing face and a flat grid, the model check reports it not fracture ready with open edges and overlapping pieces among the blockers, and a fracture of the grid alone leaves it uncut.

## Closed solids with thickness
Goal: every part closed, manifold and thick enough for what it is.
Concepts: Sop/polyfill, Single Polygon, Sop/polyextrude, Output Back, normals out, real thickness
Done when: the open box is filled, the grid is a slab with a real thickness in metres, and the model check reports zero open edges and nothing inside out.

## One solid per part
Goal: overlapping parts joined into one solid, separate objects touching without overlap.
Concepts: Sop/boolean, Union, exact contact, small gap, internal faces, overlapping_pieces
Done when: the two boxes are one solid from a boolean union, and the model check reports zero overlapping pieces and zero self-intersections.

## Build a wall section
Goal: a small brick wall with plaster and a window, built the way it really stands.
Concepts: bricks as pieces, plaster layer, window frame members, mullion, glass pane, exact contact
Done when: a wall of separate closed bricks at real size stands on Y 0 with a plaster slab in exact contact, a window opening holds a frame of four members and a closed glass pane at most 10 mm thick, and the model check reports the wall fracture ready.

## Names, materials and UVs
Goal: every part carries what the fracture and the sim will need.
Concepts: Sop/name, Sop/attribcreate, material attribute, Sop/uvflatten, uv before fracture, Sop/null
Done when: every primitive has a name and a material of brick, concrete, wood or glass, a uv attribute exists on the vertices, and an output null with the display flag holds the wall.

## Fracture and prove it
Goal: a test fracture per material whose pieces are closed and hold the original volume.
Concepts: Group, Material Type, Fracture per Piece, inside group, Sop/measure, Volume, check_model
Done when: the model check reports the wall fracture ready, a chain of fracture nodes cuts each material with its own type, the model check on the pieces reports zero open edges, the total volume of the pieces matches the wall, and name, uv and an inside group exist on the pieces.

Exercise: Build a fracture-ready model of your own, such as a wooden crate or a concrete pillar, and prove it with a test fracture and a volume check.
