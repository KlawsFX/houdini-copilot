---
title: Set dressing (layering assets into an environment)
when: Dressing a landscape, street or set with many assets in layers: masks, clusters, scatter passes, variants, depth for the camera.
nodes: Sop/heightfield_maskbyfeature, Sop/heightfield_scatter, Sop/maskbyfeature, Sop/attribnoise, Sop/attribwrangle, Sop/scatter, Sop/attribrandomize, Sop/distancefromtarget, Sop/matchsize, Sop/xform, Sop/file, Sop/usdimport, Sop/pack, Sop/copytopoints, Sop/ray, Lop/pointinstancer
---
## Workflow

A beginner scatters one asset evenly. Build the scene in layers instead, each its own scatter pass. Read the `terrain` and `solaris-layout` playbooks first.

1. Assets: look in the user's libraries with `find_assets` before modeling anything. Bring in two to five variants per kind (`file` with Load (`loadtype`) at Packed Disk Primitive, or `usdimport` with File (`filepath1`)), each once. Check the size against a 1.8 m person and the up axis; fix with `xform` or `matchsize` (Justify Y (`justify_y`) at Min puts the base on the ground), never in the file.
2. Masks on the ground: slope, height and occlusion with `heightfield_maskbyfeature`, or on polygons `maskbyfeature` (Use Directional Mask (`usedirectionmask`), Use Ambient Occlusion Mask (`useaomask`)). Add a clump mask with `attribnoise` (Attribute Names (`attribs`), Element Size (`elementsize`)) and multiply the two in `attribwrangle` into one `density`.
3. Pass 1, large forms: `scatter` with Use Density Attribute (`usedensityattrib`) on `density` and a small Force Total Count (`npts`). Size comes in classes, one per pass, never from one wide range: a few large at 2 to 4 times the asset's size, more medium around 1, many small at 0.2 to 0.5. With only a few assets, the same asset serves in several classes.
4. Each later pass reads the earlier points on input 2 of an `attribwrangle`: `nearpoint` gives the distance, then `removepoint` inside the larger asset's radius (`pscale` times its size). Keep a band just outside it to gather medium and small things around the large ones.
5. Variation per point with `attribrandomize`: `pscale` Uniform 0.7 to 1.4 times its class size, `orient` with Distribution (`distribution`) at Direction or Orientation and Use Cone Angle (`useconeangle`) at 5 to 10 degrees for lean. Pick a variant per point with an int, for example `i@variant = int(rand(@ptnum) * 3);`.
6. `copytopoints` with Pack and Instance (`pack`) on. Give each variant a primitive attribute `variant` and turn on Piece Attribute (`useidattrib`, name in `idattrib`): each point then gets only its own variant. In Solaris use `pointinstancer` instead.
7. Transitions, then atmosphere: see the layer lists. Atmosphere and its light belong to `lighting-scenes`; framing to `cinematography`; simulations to `layering-fx`.

## Natural layers, in order

1. Ground or terrain, with macro colour breakup.
2. Large: cliffs, hero trees, buildings. Few, placed by hand or a tiny count.
3. Medium: rocks, shrubs, props. Grouped around the large ones.
4. Small: grass, pebbles, leaf litter, twigs. Many, near the camera only.
5. Transitions where surfaces meet: dirt, moss and pebbles at the foot of walls, rocks and trunks.

About one large to five to ten medium to many small. Roles: one hero (the eye goes there), a few supporting pieces that frame it, filler that is never looked at directly.

## Built and urban layers

Hero buildings, secondary buildings, street furniture (lamps, benches, bins, bollards), signs and cables, vehicles, then decals, wear and litter along kerbs and walls.

## Depth for the camera

- A foreground element close to the lens, the subject in the midground, background silhouettes.
- Detail only near the camera and inside the view. Thin points with `distancefromtarget` (Target (`target`) at Point, writes `dist`) or cull in a wrangle where `toNDC` falls outside 0 to 1 plus a margin.

## Settings that matter

- Scatter Global Seed (`seed`): a different seed per pass, or passes line up.
- Relax Points (`relaxpoints`) evens spacing; turn it off for small debris that should clump.
- Points need `pscale` and `orient` before the copy; `orient` wins over `N`.
- `ray` with Transform Points (`dotrans`) drops copies onto uneven ground.

## Check the result

- Point count per pass, and counts after each avoidance step.
- `copytopoints` output: primitives are packed and equal the point count; all variants appear.
- No copy intersects the hero; small things sit in the ground a little, not floating.
- Capture with `look` from the camera. Look for even spacing, repeated variants side by side, bare joins between surfaces.

## Avoid

- One asset in one even pass.
- Loading an asset per copy, or unpacking instances.
- Full density behind the camera or far outside the view.
- Clean, upright, aligned copies. Things lean, sink and gather in corners and along edges, and nothing is new.
