---
title: VEX (wrangles and attributes)
when: Writing VEX snippets in wrangles, setting attributes, point clouds and neighbours, debugging VEX.
nodes: Sop/attribwrangle, Sop/volumewrangle, Sop/attribvop
---
## Workflow

1. Put an `attribwrangle` after the geometry to change. Use `volumewrangle` for volume fields and `attribvop` for node-based VEX.
2. Choose what the snippet loops over with Run Over (class): Detail (only once), Primitives, Points, Vertices or Numbers. Restrict it with Group (group).
3. Read and write attributes with `@name`. Give the type for anything that is not float: `f@`, `i@`, `v@` (vector), `s@` (string), `3@` and `4@` (matrices), `i[]@` (integer array). `@P`, `@Cd`, `@N`, `@v`, `@id` and `@orient` have known types.
4. Read other inputs with `point(1, "P", n)` or `v@opinput1_P`. Use `xyzdist` for the closest position on a second input.
5. Neighbours: `nearpoints` returns point numbers. `pcopen` plus `pcfilter` returns a filtered average. Both include the point itself when it is within the radius.
6. Make groups with `i@group_name = condition;` or `setpointgroup`.

Examples (displace by noise, then average a color from neighbours):

```
float n = noise(@P * 2.0);
@P.y += fit(n, 0, 1, 0, 0.5);
f@h = n;
```
```
int h = pcopen(0, "P", @P, 0.4, 8);
@Cd = pcfilter(h, "Cd");
```

## Settings that matter

- Run Over (class). Detail when you meant Points runs the code once, not per point.
- Group (group) and Group Type (grouptype) limit the work.
- `chf("name")`, `chi`, `chv` and `chramp` need a matching spare parameter on the node. A missing one silently reads zero.
- Keep later inputs connected when the code uses `point(1, ...)` or `opinput1_`.

## Check the result

- Read node errors and warnings after cooking. A compile problem shows as an error such as an undefined function or a missing semicolon.
- List the output attributes with type and size. A vector has size 3. A float where a vector was expected means the `v@` prefix is missing.
- Read the minimum and maximum of the attribute, and the member count of any group.
- Use `printf("%d\n", @ptnum);` to print to the console. Guard it with `if (@ptnum == 0)`.
- The point count should not change unless the code adds or removes points.

## Avoid

- A missing semicolon. Every statement needs one.
- `@foo = {1,0,0};` without `v@`. It makes a float and only warns about an implicit cast.
- Integer division: `1/2` is 0. Write `1.0/2`.
- `sin` and `cos` take radians.
- `rand` on a vector returns a vector. Cast to `float` for one value.
- Expecting `point(0, ...)` to see values just written with `@`. It reads the input.
- A Volume Wrangle with Group set: the other volumes of its first input read as 0, with no error. Leave Group empty.
- Hard-coded numbers the user will want to tweak. Make them spare parameters.
