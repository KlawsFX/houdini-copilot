---
title: Terrain (heightfields)
when: Landscapes, mountains, erosion, masks, scattering over terrain, converting terrain to geometry.
nodes: Sop/heightfield, Sop/heightfield_noise, Sop/heightfield_distort, Sop/heightfield_resample, Sop/heightfield_remap, Sop/heightfield_erode, Sop/heightfield_maskbyfeature, Sop/heightfield_copylayer, Sop/heightfield_scatter, Sop/convertheightfield, Sop/heightfield_output
---
## Workflow

A heightfield is a 2D grid stored as volume layers, not polygons. The base layer is `height`, the default mask layer is `mask`. Most nodes take terrain on input 1 and an optional mask on input 2. Work at low resolution and resample up.

1. `heightfield` creates the flat base. It is 1000 by 1000 units by default, so pick the real scale first. Resolution comes from Grid Spacing (gridspacing).
2. `heightfield_noise` makes the large shapes. Use Amplitude (amp) and Element Size (elementsize).
3. `heightfield_distort` adds small disturbances so erosion has features to cut. `heightfield_remap` reshapes the height range.
4. `heightfield_resample` raises resolution in steps once the large shapes are right.
5. `heightfield_erode` adds channels and sediment, and creates the layers `debris`, `sediment`, `flow` and `flowdir`.
6. `heightfield_maskbyfeature` builds masks from slope, height, curvature or direction. Use `heightfield_copylayer` to keep a mask under its own name.
7. `heightfield_scatter` places points for trees or rocks. Turn off Keep Incoming Terrain (keepterrain) to get only the points, which carry `pscale`, `orient` and `N`.
8. `convertheightfield` turns terrain into polygons, polygon soup or VDB for rendering. `heightfield_output` writes images to disk.

## Settings that matter

- Grid Spacing (gridspacing): draft at 8 to 10. The default 2 gives 500 by 500 points.
- Amplitude (amp) is a scale factor, not metres. The default 500 is rarely right. Try 100 to 200 and read the height bounds.
- On `heightfield_erode`: Erosion Feature Size (erosionscale), Spread Iterations (spreaditers), Erosion Rate (erosion). It simulates up to Freeze at Frame (freezeframe). Use Reset Simulation (resimulate) after changes.
- Mask by Slope (maskbyslope) with Min Slope Angle (min_slopeangle).
- Scatter Method (scattermethod): the default By Coverage can make hundreds of thousands of points. Use Total Point Count (totalpointcount) for drafts.
- On `convertheightfield`: Convert to (conversion), Density (lod), and Bake Point Colors (bakecd) for `Cd`.

## Check the result

- List volume primitives by `name`: `height` and `mask`, plus the erosion layers after erosion.
- Read the output bounding box. Width should match Size (size), and height should be plausible for the amplitude.
- After scatter, count points and check `pscale`, `orient` and `N`.
- After conversion, check the polygon count (a 100 by 100 grid gives 9801) and the point attributes `height`, `mask`, `uv`.
- Read errors and warnings after each cook.

## Avoid

- Erosion on a smooth field. It needs features.
- Resampling up before the large shapes are right.
- Converting a huge heightfield to dense polygons while drafting.
- Writing attributes to scatter points while terrain points are still in the stream.
- Expecting overhangs. A heightfield cannot hold them. Scatter geometry or convert to VDB.
