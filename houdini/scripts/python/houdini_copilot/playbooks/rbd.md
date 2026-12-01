---
title: RBD (rigid bodies and destruction)
when: Rigid body simulations, breaking objects into pieces, glue constraints, debris.
nodes: Sop/rbdmaterialfracture, Sop/rbdconstraintproperties, Sop/rbdconstraintsfromrules, Sop/rbdcluster, Sop/rbdconfigure, Sop/rbdbulletsolver, Sop/rbdmatchtransforms, Sop/rbdexplodedview, Sop/debrissource
---
## Workflow

Use the SOP workflow with the RBD Bullet Solver. All RBD nodes share three connections: geometry, constraint geometry and proxy geometry. Wire all three outputs of each node to the next. Stay within the hardware limits and draft with few pieces.

1. Start from closed, solid geometry. Give separate objects a `name` or group so they can be fractured separately.
2. `rbdmaterialfracture` breaks the object and creates glue constraints. Choose Material Type (materialtype): Concrete, Glass, Wood, Metal or Custom.
3. Optional: `rbdconstraintsfromrules` for extra constraints, for example between two materials. `rbdcluster` groups small pieces into chunks. `rbdconstraintproperties` changes glue strength or switches glue to soft constraints.
4. `rbdconfigure` goes last before the solver. It packs the pieces and sets attributes such as Active. Set group-based rules in its Attributes (attributes) list. Turning Active (active1) off makes the matching pieces static.
5. `rbdbulletsolver` simulates. Put colliders on input 4 and turn on Enable Collision Geometry (usecollisions). For a floor set Ground Type (useground) to Ground Plane.
6. If you simulated low-resolution proxy pieces, `rbdmatchtransforms` copies the motion onto the high-resolution geometry by `name`.
7. `debrissource` makes sources for smoke or dust where pieces separate. Feed them to the pyro workflow.

## Settings that matter

- For Concrete: Fracture Level (concrete_fracturelevel) and Scatter Points (concrete_scatterpts1) set the piece count. Draft with the lowest counts.
- Primary Strength (concrete_primarystrength) is the Concrete glue strength. The default is 10000. A value near 1 falls apart at once. Raise it until the object holds under gravity, lower it until an impact breaks it.
- Bullet Substeps (substeps) and Constraint Iterations (numiteration) on the solver. Raise them for fast impacts or stretchy constraints.
- Friction (friction), Bounce (bounce) and Density (density) on the solver. Use `rbdconfigure` physical attributes for known materials.

## Check the result

- Read the solver's first output: the point count should equal the piece count, with `name` on each point.
- Compare the lowest point height and bounding box at frame 1 and a later frame. Nothing should fall through the ground.
- Count constraint primitives on the second output. Zero means no glue was created. Check Enable Constraints (constraintsenable) and Search Radius (constraintsearchradius).
- Use `rbdexplodedview` to inspect pieces and constraints.
- Read errors and warnings after each cook.

## Avoid

- Packing too early. Edit geometry first, then run `rbdconfigure`.
- Fracturing open or non-manifold geometry.
- Dropping a connection. Without constraints the object falls apart. Without proxy geometry the high-resolution pieces do not follow.
- Very small pieces with few substeps.
- High glue strength and full detail before the motion is approved.
