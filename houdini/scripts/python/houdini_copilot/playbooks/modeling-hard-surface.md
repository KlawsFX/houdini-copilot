---
title: Hard-surface modeling (machines, props, panels)
when: Machines, props, vehicles, furniture, electronics: boolean cuts, bevelled edges, panels, bolts.
nodes: Sop/box, Sop/tube, Sop/circle, Sop/boolean, Sop/groupcreate, Sop/blast, Sop/polyextrude, Sop/mirror, Sop/polybevel, Sop/normal, Sop/copytopoints, Sop/merge, Sop/null, Sop/crease, Sop/subdivide, Sop/polysplit
---
## Workflow

Read `modeling` first. A beginner starts with detail at the wrong size. Work in three passes, in metres, never adding detail before the primary forms read.

1. Primary forms: the large blocks at real size (a 40 cm case, a 1.2 m desk). Model half of a symmetric object, on +X. Drive the dimensions that matter from a few parameters with channel references.
2. Secondary forms: cuts, pockets, insets, raised bosses. `boolean` with Operation (`booleanop`) at Subtract.
3. Symmetry: delete the faces lying on X = 0 with a thin `groupcreate` bounding box (Enable (`groupbounding`), Size (`size`) about 0.0002 in X) and `blast`, then `mirror` with Direction (`dir`) 1, 0, 0 and Enable Consolidate Seam (`consolidatepts`) on. The seam fuses with no duplicate points.
4. Edges, after the mirror so bevels cross the seam cleanly: select hard edges by angle, bevel them, then set normals.
5. Tertiary detail: panel lines, bolts, vents, cables. Kitbash first: search the user's libraries with `find_assets` for greebles and parts.
6. Merge everything into one `null` named OUT.

## Clean booleans

- Both operands closed and manifold. Use `tube` with Primitive Type (`type`) at Polygon and End Caps (`cap`) on.
- Make each cutter overlap: 2 to 5 mm longer than the wall it cuts, never flush with a face.
- Turn on A-B Seams (`useabseamedges`); the edge group (`abseamedges`) holds the cut rim. A later boolean drops the earlier seam group, so bevel each seam right after its cut, or select every hard edge by angle once after all cuts.
- A boolean leaves n-gons on flat faces. They are fine for a bevel-and-normals model. For subdivision, cut them into quads with `polysplit`.

## Edges and normals

- No razor edges. A machined edge is about 0.5 to 3 mm. Use one width across the object; 1.5 mm suits a 40 cm part.
- `groupcreate` with Group Type (`grouptype`) at Edges, Enable (`groupedges`), Min Edge Angle (`dominedgeangle`, `minedgeangle`) at 30 catches every hard edge, seams included.
- `polybevel`, Group Type (`grouptype`) at Edges, Distance (`offset`) in metres. Shape (`filletshape`): Round with Divisions (`divisions`) 3 for a fillet, Chamfer with 1 for a flat cut.
- `normal` with Add Normals to (`type`) at Vertices, Cusp Angle (`cuspangle`) 30, Weighting Method (`method`) at By Face Area. Big flat faces then shade flat: about 1 degree of error against 13 with Each Vertex Equally.

## Mid-poly or subdivision

- Mid-poly (bevel plus normals) suits props, booleans and static parts. Bevel last: it multiplies the count about twenty times.
- Subdivision suits deforming or close-up hero surfaces. All quads, a support loop close to each edge that must stay sharp, or `crease` with Crease (`crease`) on the edge group and `subdivide` with Algorithm (`algorithm`) at OpenSubdiv Catmull-Clark.

## Panels and repeated detail

- Panel: `groupcreate` by normal (Enable (`groupnormal`), Direction (`dir`), Spread Angle (`angle`)), then `polyextrude` Inset (`inset`), then a second `polyextrude` with a negative Distance (`dist`) of 2 to 5 mm.
- Bolts on a circle: `circle` with Primitive Type (`type`) at Polygon and Divisions (`divs`) for the count, then `copytopoints` with Pack and Instance (`pack`). Bevel the bolt itself and seat it 0.5 to 2 mm into the surface. Vents in a row: points on a line, same copy.

## Settings that matter

- Distance (`offset`) on `polybevel` is absolute. Rescale the model and the bevel goes wrong.
- Merge packed copies before `normal`, or `merge` warns that `N` does not match.

## Check the result

Run `check_model` on OUT. A finished hard-surface model has zero `open_edges`, `nonmanifold_edges`, `degenerate_prims`, `duplicate_points`, `unused_points`, `inconsistent_winding` and `hard_edges`, `closed` true and `inside_out` 0. `ngons` may stay on flat faces of a mid-poly model and must be zero for subdivision. `tris` only at bevel corners. Bounding box at real size with the base on the ground. UVs, cleanup, naming, pivots and LODs: read `modeling-finish`.

## Avoid

- Detail before the forms read, or bevels before booleans and the mirror.
- Razor edges, or bevels of different widths on one object.
- Flush cutters and open cutters.
- Flush joints, and overlaps between parts that are not joined (`modeling`, How parts meet). Seat a joined part 2 to 5 mm; read `overlaps` in `check_model` and name each joint.
- Unpacked copies of repeated parts.
- Faces left on the mirror plane: they become doubled internal faces and the seam does not fuse.
