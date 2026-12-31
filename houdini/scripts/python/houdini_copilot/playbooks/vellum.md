---
title: Vellum (cloth, hair, soft bodies, grains)
when: Cloth, hair and strands, balloons and soft bodies, grains and sand-like piles.
nodes: Sop/vellumconstraints, Sop/vellumconstraints_grain, Sop/vellumsolver, Sop/vellumpostprocess, Sop/vellumattachconstraints, Sop/vdbcollider, Sop/filecache
---
## Workflow

Work in SOPs. Stay within the hardware limits and draft with a low-resolution mesh first.

1. Prepare clean geometry. Cloth needs a clean surface mesh with even point spacing and no duplicate points. Hair needs polylines.
2. `vellumconstraints` builds the constraints. Pick Constraint Type (constrainttype): Cloth for fabric, Hair for strands, Pressure for balloons, Tetrahedral Volume for soft bodies that already have a tetrahedral mesh, Struts for a rough soft body on any mesh. It has three outputs: geometry, constraints, collision geometry.
3. Grains use `vellumconstraints_grain` instead. It can fill a closed volume with points: Create Points from Volume (createpoints).
4. Pinning: put the points to hold in a point group and name it in Pin Points (pingroup), then choose Pin Type (pintype). `vellumattachconstraints` attaches points to a collider.
5. `vellumsolver` takes all three outputs on its three inputs. Put colliders in input 3 as plain polygon geometry. For fast or deforming colliders, `vdbcollider` can feed the solver.
6. `vellumpostprocess` welds seams and cleans the result. Apply Welds (doweld) is on by default.
7. `filecache` caches the result.

## Settings that matter

- Substeps (substeps) and Constraint Iterations (niter) on the solver decide stretchiness. Start with 5 substeps for cloth. Grains need at least 5 or they can explode.
- Stiffness (stretchstiffness) in the stretch section and Stiffness (bendstiffness) in the bend section. Bend stiffness near zero gives many wrinkles. Higher gives stiffer fabric.
- Thickness (thickness) is the collision thickness. Match it to the mesh scale. It resets to a default when a new cloth is configured.
- Self Collisions (doselfcollisions) and Collision Passes (collisionsiter) on the solver.
- Gravity (gravity) and Built-in Wind Drag (winddrag). A little drag keeps cloth from falling flat.
- Particle Size (grainsize) for grains.

## Check the result

- Cook frames one after another from the start frame and read the solver's first output.
- Pinned points must keep their positions. Compare them at frame 1 and a later frame.
- Compare the bounding box with frame 1. A cloth that grows a lot is stretching. Raise substeps or stiffness.
- Compare the lowest height with the collider top. Cloth under it has penetrated.
- Read the constraint output primitive count. Zero means nothing was built.
- Read errors and warnings after each cook.

## Avoid

- Wiring only the first output into the solver. The constraints are on output 2.
- Duplicate or conflicting `id` attributes after merging geometry.
- Default thickness on small meshes.
- High iteration counts instead of more substeps.
- Fast colliders without substeps.
- Changing the mesh after constraints are built. Rebuild the constraints.
