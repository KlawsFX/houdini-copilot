---
title: Terrain (heightfields)
when: Landscapes, mountains, erosion, masks, scattering over terrain, converting terrain to geometry.
nodes: Sop/heightfield, Sop/heightfield_noise, Sop/heightfield_distort, Sop/heightfield_resample, Sop/heightfield_remap, Sop/heightfield_erode, Sop/heightfield_maskbyfeature, Sop/heightfield_copylayer, Sop/heightfield_scatter, Sop/convertheightfield, Sop/heightfield_output, Sop/labs::tree_trunk_generator::1.1, Sop/labs::tree_branch_generator::1.2, Sop/labs::tree_leaf_generator::1.0, Sop/copytopoints, Sop/attribrandomize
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

## A realistic landscape

- Scale first, in metres: a hillside is 200 to 2000 m across with relief of 50 to 500 m. Trees are 5 to 30 m, so a 10 m patch holds a few trees, not a mountain.
- Trees: `labs::tree_trunk_generator` (Length (trunk_length) defaults to 10), two `labs::tree_branch_generator`, then `labs::tree_leaf_generator`. Wire both outputs of each node, mesh to input 1 and curves to input 2. The prim attribute `tag` holds the generating node's name: use it to give bark and leaves their own colour or material. One tree has over 100k primitives, so build two to four variants with different Randomize (seed) and copytopoints them with Pack and Instance on.
- Placement: masks from slope, height and flow (`heightfield_maskbyfeature`), then `heightfield_scatter` per mask. Thin trees out above a treeline and on steep slopes. Cluster them with a noise-driven density. Randomize `pscale` (0.7 to 1.3), rotation about up and a slight lean with `attribrandomize`.
- Ground: colour the terrain from its layers before converting: rock on slopes, grass on flats, darker dirt in `flow` and `sediment`. Add boulders (noise-displaced spheres) on slopes and clumps of curved grass blades near the camera only.
- Light it with a sun and a sky, then capture with `look` on from eye level. Repetition, flat colour and wrong scale are what make it read as computer-made.

## Check the result

- List volume primitives by `name`: `height` and `mask`, plus the erosion layers after erosion.
- Read the output bounding box: width should match Size (size), height should fit the amplitude.
- After scatter, count points and check `pscale`, `orient` and `N`.
- After conversion, check the polygon count (a 100 by 100 grid gives 9801) and the point attributes `height`, `mask`, `uv`.

## Avoid

- Erosion on a smooth field. It needs features.
- Resampling up before the large shapes are right.
- Converting a huge heightfield to dense polygons while drafting.
- Expecting overhangs. A heightfield cannot hold them. Scatter geometry or convert to VDB.
