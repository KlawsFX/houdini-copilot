---
title: Modeling buildings
level: intermediate
summary: Build a parametric three-storey building from a footprint, with real walls, a rule-driven facade of instanced modules, a roof and human dimensions.
nodes: Sop/grid, Sop/polyextrude, Sop/attribwrangle, Sop/boolean, Sop/box, Sop/copytopoints, Sop/merge, Sop/polyexpand2d, Sop/attribpromote, Sop/fuse, Sop/attribdelete
---
## Parameters and footprint
Goal: spare parameters that drive one footprint polygon at Y 0.
Concepts: spare parameters, ch(), Sop/grid, Rows, Columns, real sizes
Done when: width, depth, storeys, storey height, bay and wall thickness exist as parameters, and a single polygon sized by width and depth sits at Y 0.

## Walls with thickness
Goal: a solid wall ring, not a zero-thickness shell.
Concepts: Sop/polyextrude, Inset, Output Side, Divide Into, Output Front, Output Back
Done when: the wall is closed solid geometry as thick as the wall thickness parameter, and its height equals storeys times storey height.

## Facade points by rule
Goal: one point per opening, placed and typed by rule.
Concepts: Sop/attribwrangle, detail mode, rint, bay width, N, variant
Done when: bays per edge equal rint(length / bay), each point has N facing out and an int variant, and the door sits on the ground floor front.

## Modules and instancing
Goal: each module built once and instanced on the points.
Concepts: Sop/copytopoints, Piece Attribute, Pack and Instance, frame, glass, origin
Done when: each variant exists once with its origin at the opening's bottom centre, the copies are packed, and glass is its own 8 mm solid.

## Openings cut cleanly
Goal: holes in the wall that match the modules, with frames and glass seated in them.
Concepts: Sop/boolean, Union, Subtract, cutter boxes, overlap, reveal
Done when: one boolean cuts every cutter, frames overlap the opening by 2 cm, and a door is 0.9 by 2.1 m.

## Roof with overhang
Goal: a closed hip roof that overhangs the walls.
Concepts: Sop/polyexpand2d, Offset Surfaces, edgedist, Sop/attribpromote, Sop/fuse, overhang
Done when: the roof overhangs by 0.3 to 0.6 m, and roof plus walls fuse into closed geometry.

## Survive a change
Goal: a finished building that rebuilds when the numbers change.
Concepts: Sop/attribdelete, Sop/merge, storeys, bay width, height, check_model
Done when: helper attributes are removed, storeys 3 gives the expected height to the millimetre, and the model check comes back clean at storeys 2 and 4.

Exercise: Build a three-storey building from a footprint, with a door, windows by rule, framed glass, a roof with overhang and real dimensions. Change the storey count and bay width, and the model check stays clean.
