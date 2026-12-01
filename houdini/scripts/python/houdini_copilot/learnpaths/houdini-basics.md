---
title: Houdini basics
level: beginner
summary: Find your way around, think in nodes, and build a scattered, instanced scene.
nodes: Sop/box, Sop/sphere, Sop/grid, Sop/xform, Sop/merge, Sop/null, Sop/scatter, Sop/copytopoints, Sop/attribwrangle, Sop/attribrandomize, Sop/color
---
## Finding your way around
Goal: a geometry object that holds a sphere you can see in the viewport and find again in the network editor.
Concepts: Object level, geometry container, SOP level, network editor, display flag, parameter pane, Tab menu
Done when: a geo object exists with a sphere inside it and that sphere has the display flag on.

## Nodes are a chain
Goal: a shape that is built in stages, where changing the first stage visibly changes the final result.
Concepts: input and output, data flow, cooking, Sop/box, Sop/xform, Sop/merge, bypass flag
Done when: at least three connected nodes sit in one geo object and the last one has the display flag.

## Reading geometry
Goal: you can say how many points and primitives a shape has and what data is stored on them.
Concepts: points, primitives, vertices, Geometry Spreadsheet, P attribute, point count
Done when: the scene holds a network with at least two different shapes and the learner can tell the point count of one of them.

## Attributes carry the data
Goal: a surface whose points each have their own color, not one color for all.
Concepts: attribute, Cd, point attribute versus primitive attribute, Sop/color, Sop/attribrandomize, Geometry Spreadsheet
Done when: the output geometry has a Cd point attribute with more than one distinct value.

## Scatter and copy
Goal: many small shapes spread over a surface, each sitting on its own point.
Concepts: Sop/scatter, Sop/copytopoints, template points, density, seed, instancing, normals
Done when: a geometry object holds at least 100 copied shapes placed over a surface.

## Make every copy different
Goal: the copied shapes vary in size and color from one to the next.
Concepts: pscale, Cd, Sop/attribrandomize, Sop/attribwrangle, rand, point attributes carried onto copies
Done when: the copied shapes have at least two clearly different sizes and the points carry pscale before the copy.

Exercise: Build a small forest floor. A grass-colored ground plane carries about 300 shapes of three or more different sizes with varied color, tidy node names, and one null at the end named OUT.
