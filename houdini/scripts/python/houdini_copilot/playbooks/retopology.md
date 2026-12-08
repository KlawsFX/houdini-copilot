---
title: Retopology (clean quad meshes for simulation, deformation, UVs and games)
when: Rebuilding a mesh's topology: an uneven scan or VDB result, a surface that will deform or subdivide, a mesh that needs good UVs, a game triangle budget, a base mesh to fit onto a shape.
nodes: Sop/remesh, Sop/quadremesh, Sop/tangentfield, Sop/polyreduce, Sop/topotransfer, Sop/groupcreate, Sop/attribwrangle, Sop/normal, Sop/uvautoseam, Sop/uvflatten, Sop/uvrelax, Sop/uvlayout, Sop/labs::calculate_uv_distortion, Sop/null
---
## Workflow

Extends `modeling-finish` (cleanup, normals, the gate) and `modeling-organic` (VDB sculpt, the usual source). Retopologise last, once the shape is approved, and keep the source: the check measures the new mesh against it.

1. Decide if it is needed. A static render-only asset: no, subdivide at render time. A simulation: even triangles are enough, `remesh`. Anything that deforms, subdivides or gets hand-UVed: quads, `quadremesh`. A game asset: quads first, then `polyreduce`. A clean base mesh to fit onto a new shape: `topotransfer`.
2. Even out the input. `quadremesh` quality follows triangle quality: long slivers give poor quads. Run `remesh` first, Target Size (`targetsize`) about the final quad edge, Edge Lengths (`sizing`) Uniform. Keep it closed and manifold (`modeling-finish`, Clean mesh).
3. Quad count from the use, as low as the silhouette allows. Edge loops where it bends: eyes, mouth, shoulders, elbows, knees.

## Quad Remesh

`quadremesh`, Resolution Mode (`resolution`) Quad Count, Target Quad Count (`targetquadcount`). It also takes Quad Area, Tolerance, Relative Scale and Absolute Scale.

- Method (`method`): Uniform is the default. Rectangular allows quads that stretch but not shear, gives a more regular parameterization and is slower. It is the one for hard surface, with Feature Edges (`featuredges`, an edge group): without them sharp edges round off.
- Quad Sizing (`enableadaptivity`, Adaptivity `adaptivityweight`): more small quads on curvature, large on flat. Right for organic characters; turn it off for hard surface and for even quads.
- Alignment (`globalweight`): higher follows curvature closer but adds poles.
- Symmetry: X, Y, Z (`xaxis`, `yaxis`, `zaxis`) remesh one side; Mirror Output (`mirroroutput`) mirrors it back. Gives symmetric topology.
- If feature edges give a broken result, turn on Use Simple Stitching (`usesimplestitching`); it ignores the feature constraints.

## Edge flow guides

A guide is a vector primitive attribute: the direction the edges should run, per polygon. Make it from guide curves on input 2 of an `attribwrangle` (Run Over Primitives) after `remesh`:

```vex
vector c = 0;
foreach (int p; primpoints(0, @primnum)) c += point(0, "P", p);
c /= len(primpoints(0, @primnum));
int pr; vector uvw;
float d = xyzdist(1, c, pr, uvw);
v@guide = normalize(primduv(1, pr, set(uvw.x, uvw.y), 1, 0));
f@guide_mask = smooth(0.3, 0.0, d);
```

On `quadremesh`: Guide Enable (`guide`) on, Attribute Name (`guideattrib`) `guide`, Mask (`guidemaskattrib`) `guide_mask`, Weight (`localguideweight`), Mode (`guidemode`) Add keeps curvature flow too, Over replaces it. The mask radius 0.3 is in scene units: scale it with the object. Draw curves around the eyes and mouth, along limbs and along the silhouette. `tangentfield` computes the same direction field with the same Alignment options and is quick to look at before spending a full remesh.

## Other tools

- `topotransfer`: input 1 the template (clean topology and UVs, manifold), input 2 the target. Place the template over the target first. Landmarks (`enablelandmarks`) point pairs pull features into place; Rigid Weights (`rigidweights1`) stiff early, loose late. Output keeps the template's edge flow and UVs.
- `polyreduce`, LODs: Target (`target`) Output Polygon Count with Number To Keep (`finalcount`), or Percent To Keep (`percentage`). Preserve Quads (`preservequads`) on, Vertex Attribute Seams (`vattribseamweight`) so UV seams hold. Engines triangulate: the budget is twice the quads.
- `remesh` for simulation: Target Size (`targetsize`) at the spacing the solver needs; Hard Edges Group (`hard_edges`) keeps creases; UV Seams (`uvseams`) Harden keeps UVs.

## UVs after retopology

The new mesh has none. `uvautoseam` writes a `seams` group; `uvflatten`, Seams (`seamgroup`) `seams`, Method (`method`) Spectral (SCP) or Angle-Based (ABF); `uvrelax`, Max Iterations (`maxoptimizationiterations`), Packing Method (`packingmethod`) None because `uvlayout` packs after it (Island Padding `padding`; the rest is in `modeling-finish`). Seams go along the loops where the form turns, away from the camera. `labs::calculate_uv_distortion` writes `uv_distortion`.

## Measured checks

Detail `attribwrangle`, new mesh on input 1, source on input 2, closed meshes only (on an open mesh every boundary point counts as odd):

```vex
int tri = 0, quad = 0, ngon = 0, p3 = 0, p5 = 0, odd = 0;
for (int i = 0; i < nprimitives(0); i++) {
    int c = primvertexcount(0, i);
    if (c == 3) tri++; else if (c == 4) quad++; else ngon++;
}
for (int i = 0; i < npoints(0); i++) {
    int v = neighbourcount(0, i);
    if (v == 3) p3++; else if (v == 5) p5++; else if (v != 4) odd++;
}
float worst = 0, sum = 0;
for (int i = 0; i < npoints(0); i++) {
    int pr; vector uvw;
    float d = xyzdist(1, point(0, "P", i), pr, uvw);
    worst = max(worst, d); sum += d;
}
i@tris = tri; i@quads = quad; i@ngons = ngon;
f@quad_share = float(quad) / max(nprimitives(0), 1);
i@poles3 = p3; i@poles5 = p5; i@odd_valence = odd;
f@max_dev = worst; f@mean_dev = sum / max(npoints(0), 1);
```

## Checks

- `quad_share` 1 for a subdivision or deformation mesh; `ngons` 0.
- Poles: in an all-quad closed mesh, `poles3` minus `poles5` is 8 for a sphere-like shape, 0 for a torus. The total stays below about 2 percent of the points, and none on the face, on a joint or on a curved highlight. `odd_valence` 0.
- `max_dev` under about 1 percent of the object's size, `mean_dev` about ten times less. A target quad count that is too low shows here first.
- Triangle count (`tris` + 2 * `quads`) inside the budget.
- Edge loops at every joint; quads even in size (`modeling-organic`).
- `normal` Cusp Angle (`cuspangle`) per `modeling-finish`; `check_model` on the output null: `inside_out`, `inconsistent_winding`, `degenerate_prims` 0, UV fields near 0.
- Then `look` from three-quarter and side, wireframe on.

## Avoid

- Quad remeshing a mesh with slivers or holes.
- One quad count for every shape; judge by the deformation points.
- Throwing the source away.
