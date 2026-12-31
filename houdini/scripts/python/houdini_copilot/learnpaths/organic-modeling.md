---
title: Organic modeling
level: intermediate
summary: Sculpt a hero rock in three scales of detail, cut strata into it, clean its topology and rebuild a soft form in quads.
nodes: Sop/sphere, Sop/merge, Sop/bend, Sop/attribnoise, Sop/vdbfrompolygons, Sop/vdbsmoothsdf, Sop/vdbcombine, Sop/volumewrangle, Sop/convertvdb, Sop/remesh, Sop/measure, Sop/quadremesh, Sop/matchsize
---
## Blockout at real size
Goal: a lumpy primary form of overlapping volumes, about 2 m across.
Concepts: Sop/sphere, Polygon Mesh, Sop/merge, uneven scale, Sop/bend, real size
Done when: three or more spheres of unequal size are merged, bent or stretched so no two match, and the bounding box is between 1.8 and 2.2 m.

## Break the silhouette
Goal: large secondary noise that moves the outline, applied to polygons before any volume.
Concepts: Sop/attribnoise, Noise Along Vector, Zero Centered, Element Size, Max Octaves, Sop/normal
Done when: an attribnoise on P displaces along normals with Element Size near half the rock, Max Octaves 2, and the outline differs from every side.

## Into a volume
Goal: one smooth, weathered signed distance field.
Concepts: Sop/vdbfrompolygons, Voxel Size, Sop/vdbsmoothsdf, Iterations, Filter Voxel Radius, band voxels
Done when: the voxel size is about 0.02 and the smoothed field still holds the whole rock.

## Cut and strata
Goal: sharp fracture cuts and layered grooves in the rock.
Concepts: Sop/vdbcombine, SDF Difference, cutter box, Sop/volumewrangle, frac, dip direction
Done when: two or three cutters at different angles are subtracted, each shaving 10 to 20 percent, and a volumewrangle cuts grooves spaced near 0.11 m, wobbled by noise.

## Clean topology and fine detail
Goal: polygons of even size, with pores that follow the surface.
Concepts: Sop/convertvdb, Adaptivity, Sop/remesh, Target Size, Sop/measure, Worley Cellular F1
Done when: the polygons come from convertvdb at adaptivity 0, remesh target size is near the voxel size, and the largest polygon is under 3 times the median.

## A soft form in quads
Goal: a second soft shape, a gourd about 0.3 m tall, built in quads and checked.
Concepts: Sop/quadremesh, Target Quad Count, enableadaptivity, Sop/matchsize, Justify Y, check_model
Done when: the gourd has over 95 percent quads, sits on Y 0, and the model check comes back clean for it and for the rock.

Exercise: Make the hero rock about 2 m across with a broken silhouette, cut strata, three scales of detail and even topology, plus the quad gourd beside it. Both pass the model check and survive changing a sphere's size.
