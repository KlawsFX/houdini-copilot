---
title: VEX basics
level: beginner
summary: Write small VEX snippets that read, change and create attributes.
nodes: Sop/grid, Sop/box, Sop/scatter, Sop/attribwrangle, Sop/copytopoints, Sop/attribvop
---
## Your first wrangle
Goal: a grid whose points are lifted into a gentle wave by code instead of by hand.
Concepts: Sop/attribwrangle, Run Over, @P, VEX snippet, semicolon, node errors
Done when: a wrangle follows a grid and the output P.y values are not all the same.

## Attributes in code
Goal: every point of a surface holds its own number and a color made from it.
Concepts: @ptnum, @Cd, float attribute, f@ prefix, v@ prefix, Geometry Spreadsheet
Done when: the output has a custom float point attribute and Cd values that differ between points.

## Randomness and fitting
Goal: scattered points with random heights that stay inside a range you choose.
Concepts: rand, fit, @seed, noise, Sop/scatter, ranges
Done when: scattered points have a height attribute with a minimum and maximum that match the range the learner chose.

## Controls for your code
Goal: the same snippet driven by sliders so you can tune the look without editing code.
Concepts: chf, chi, chv, spare parameter, Edit Parameter Interface, channel reference
Done when: the wrangle has at least one spare parameter and the code reads it with a ch function.

## Choosing what gets changed
Goal: only some points are affected, picked by a rule such as height or distance.
Concepts: if statement, group, comparison, length, Group field, Run Over
Done when: the output has a point group or attribute that marks a strict subset of the points, neither none nor all.

## Looking at neighbours
Goal: each point reacts to the points near it, for example by taking on their average color.
Concepts: nearpoints, pcopen, pcfilter, point, search radius, second input
Done when: a wrangle uses a second input or a neighbour search and the output attribute varies smoothly across the surface.

Exercise: Build a terrain tile. A grid is displaced into hills by noise with tunable height and frequency, colored by slope or height, and a tinted group of the highest points gets small boxes copied onto it.
