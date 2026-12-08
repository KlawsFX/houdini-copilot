"""The measurements behind the check_model tool. No Houdini: plain arrays in,
a compact report out, so the logic can be tested without a licence.

The handler (geometry_handlers._check_model) reads the cooked geometry into
arrays: point positions, and for every vertex its point, its primitive, its
place in that primitive and whether the primitive is a closed polygon.
analyze() measures the polygons; issues() turns the numbers into sentences.

Polygons use Houdini's winding: the geometric normal is the negative of the
right-handed (Newell) normal of the vertex order, the same as
hou.Prim.normal(). With that winding a correctly mapped face has a negative
signed UV area, so a positive one is a flipped (mirrored) face.
"""

from __future__ import annotations

import math

HARD_ANGLE = 60.0          # degrees between face normals for a hard edge
REL_TOL = 1e-5             # of the bounding-box diagonal: duplicates, slivers
CAP = 1_000_000            # polygons; above it only the cheap counts are made
EXAMPLES = 3               # element numbers given per issue
INTERSECT_CAP = 500_000    # triangles; above it self-intersections are skipped
THIN = 0.005               # mean thickness 2V/A over the piece's bbox diagonal
PAIR_CAP = 2_000           # piece pairs whose boxes overlap, tested for overlap
SAMPLES = 16               # face centres per piece in the point-inside test
WORK_CAP = 20_000_000      # sample-triangle evaluations in the point-inside test
DEPTH_CAP = 10_000_000     # point-triangle evaluations measuring how deep pieces overlap
DEPTH_STEPS = 5            # sample points along the part of an edge inside the other's box
DEPTH_EXTRA = 3_000        # surface sample points per piece and direction, besides vertices
OVERLAPS = 12              # overlapping pairs listed, deepest first
ROW_CAP = 20_000           # intersection points tested for face-to-face contact
UV_STRETCH = 2.0           # a texture drawn this many times longer one way than the other
UV_GRID = 128              # cells along the longer side of the UVs, to find overlaps

# The checks that need edges, skipped above CAP.
FULL_CHECKS = ("open_edges", "nonmanifold_edges", "pieces", "degenerate_prims",
               "duplicate_points", "inconsistent_winding", "inside_out",
               "hard_edges", "uv_flipped", "uv_zero", "uv_outside",
               "uv_density_spread", "uv_stretched", "uv_overlap",
               "self_intersections", "overlapping_pieces", "enclosed_pieces",
               "thin")

# What blocks a clean fracture (measured with rbdmaterialfracture in
# Houdini 22). Duplicate points alone do not: two boxes touching corner to
# corner fracture cleanly; an unfused seam already shows as open edges.
FRACTURE_KEYS = ("open_edges", "nonmanifold_edges", "inside_out",
                 "degenerate_prims", "inconsistent_winding",
                 "self_intersections", "overlapping_pieces")


def _np():
    import numpy
    return numpy


def _first(np, values, limit=EXAMPLES) -> list[int]:
    """Up to `limit` distinct values, in the order they appear."""
    seen: list[int] = []
    for v in np.asarray(values).ravel()[: limit * 8].tolist():
        if v not in seen:
            seen.append(int(v))
            if len(seen) == limit:
                break
    return seen


def placement(bmin, bmax) -> dict:
    """Size of the box, its lowest y, and where the origin sits inside it
    per axis (0 = min side, 0.5 = middle, 1 = max side; outside 0..1 means
    the origin is outside the box)."""
    size = [float(b) - float(a) for a, b in zip(bmin, bmax)]
    origin = []
    for a, s in zip(bmin, size):
        origin.append(round(-float(a) / s, 2) + 0.0 if s > 0 else 0.5)
    return {"size": [round(s, 4) for s in size],
            "min_y": round(float(bmin[1]), 4),
            "origin": origin}


def _components(np, n, lo, hi):
    """Root point of every point's connected piece (hook and jump)."""
    parent = np.arange(n)
    while True:
        a, b = parent[lo], parent[hi]
        low, high = np.minimum(a, b), np.maximum(a, b)
        moved = low != high
        if not moved.any():
            return parent
        np.minimum.at(parent, high[moved], low[moved])
        while True:
            jumped = parent[parent]
            if np.array_equal(jumped, parent):
                break
            parent = jumped


def analyze(P, vpt, vpr, vvi, vpoly, uv=None, bbox=None,
            cap: int = CAP, hits=None, hit_map=None, hit_points=None,
            listed: int | None = OVERLAPS) -> dict:
    """Measure the closed polygons of a geometry.

    P: (points, 3) positions. vpt, vpr, vvi, vpoly: per vertex of every
    primitive, its point, primitive number, index within the primitive and
    1 when the primitive is a closed polygon. uv: per vertex (vertices, 2)
    or None. bbox: (min, max) of the whole geometry, else taken from P.
    hits: the self-intersection points (Intersection Analysis), each a
    sequence of the primitives it lies on, or None when that check was
    skipped. hit_map maps those numbers to primitive numbers (the analysis
    runs on a triangulated copy); None when they already are. hit_points:
    the positions of those points, if known. listed: how many overlapping
    pairs `overlaps` holds, deepest first; None for all of them.
    """
    np = _np()
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    vpt = np.asarray(vpt, dtype=np.int64)
    vpr = np.asarray(vpr, dtype=np.int64)
    vvi = np.asarray(vvi, dtype=np.int64)
    vpoly = np.asarray(vpoly).astype(bool)
    n = len(P)

    if bbox is None:
        bbox = (P.min(axis=0), P.max(axis=0)) if n else ((0, 0, 0), (0, 0, 0))
    bmin = np.asarray(bbox[0], dtype=np.float64)
    bmax = np.asarray(bbox[1], dtype=np.float64)
    diag = float(np.linalg.norm(bmax - bmin))
    tol = max(diag * REL_TOL, 1e-12)

    used = np.zeros(n, dtype=bool)
    used[vpt] = True
    rep: dict = {"unused_points": int(n - used.sum())}
    examples: dict = {}
    if rep["unused_points"]:
        examples["unused_points"] = _first(np, np.flatnonzero(~used))

    pt, pr, vi = vpt[vpoly], vpr[vpoly], vvi[vpoly]
    order = np.lexsort((vi, pr))
    pt, pr = pt[order], pr[order]
    uvp = None
    if uv is not None:
        uvp = np.asarray(uv, dtype=np.float64).reshape(-1, 2)[vpoly][order]
    V = len(pt)
    if V:
        new = np.empty(V, dtype=bool)
        new[0] = True
        np.not_equal(pr[1:], pr[:-1], out=new[1:])
        starts = np.flatnonzero(new)
        fid = np.cumsum(new) - 1
    else:
        starts = np.zeros(0, dtype=np.int64)
        fid = np.zeros(0, dtype=np.int64)
    F = len(starts)
    prim_of = pr[starts] if F else np.zeros(0, dtype=np.int64)
    counts = np.diff(np.append(starts, V))
    rep.update(polys=F, tris=int((counts == 3).sum()),
               quads=int((counts == 4).sum()), ngons=int((counts > 4).sum()))
    if rep["ngons"]:
        examples["ngons"] = _first(np, prim_of[counts > 4])

    none = {k: None for k in FULL_CHECKS}
    if F > cap:
        rep.update(none, edges=None, closed=None, hard_edge_share=None,
                   surface_detail=None, form_detail=None, overlaps=None, overlap_depth_max=None, examples=examples,
                   skipped=[f"over {cap:,} polygons: only counts were made"])
        return rep
    if F == 0:
        rep.update({k: 0 for k in FULL_CHECKS}, edges=0, closed=None,
                   hard_edge_share=0.0, surface_detail=None,
                   form_detail=None, pieces=0, uv_outside=0.0,
                   overlaps=[], overlap_depth_max=None,
                   examples=examples, skipped=[])
        return rep

    # Half-edges: each vertex to the next one of its polygon.
    nxt = np.arange(1, V + 1)
    nxt[np.append(starts[1:] - 1, V - 1)] = starts
    a, b = pt, pt[nxt]
    repeat = a == b
    distinct = counts - np.bincount(fid[repeat], minlength=F)

    Pa, Pb = P[a], P[b]
    cross = np.cross(Pa, Pb)
    A = -0.5 * np.stack([np.bincount(fid, cross[:, k], minlength=F)
                         for k in range(3)], axis=1)
    area = np.linalg.norm(A, axis=1)
    degen = (distinct < 3) | (area <= tol * tol)
    rep["degenerate_prims"] = int(degen.sum())
    if degen.any():
        examples["degenerate_prims"] = _first(np, prim_of[degen])
    safe = np.where(area > 0, area, 1.0)
    Nf = A / safe[:, None]
    C = np.stack([np.bincount(fid, Pa[:, k], minlength=F) for k in range(3)],
                 axis=1) / counts[:, None]

    # Edges.
    keep = ~repeat
    ea, eb, ef = a[keep], b[keep], fid[keep]
    lo, hi = np.minimum(ea, eb), np.maximum(ea, eb)
    key = lo * max(n, 1) + hi
    uniq, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    E = len(uniq)
    per = cnt[inv]
    rep["edges"] = int(E)
    rep["open_edges"] = int((cnt == 1).sum())
    rep["closed"] = rep["open_edges"] == 0
    rep["nonmanifold_edges"] = int((cnt > 2).sum())
    if rep["open_edges"]:
        examples["open_edges"] = _first(np, prim_of[ef[per == 1]])
    if rep["nonmanifold_edges"]:
        examples["nonmanifold_edges"] = _first(np, prim_of[ef[per > 2]])

    pair = np.flatnonzero(per == 2)
    pair = pair[np.argsort(inv[pair], kind="stable")]
    h1, h2 = pair[0::2], pair[1::2]
    f1, f2 = ef[h1], ef[h2]
    agree = (ea[h1] < eb[h1]) != (ea[h2] < eb[h2])
    agree |= f1 == f2
    rep["inconsistent_winding"] = int((~agree).sum())
    if rep["inconsistent_winding"]:
        examples["inconsistent_winding"] = _first(np, prim_of[f1[~agree]])
    dot = (Nf[f1] * Nf[f2]).sum(axis=1) * np.where(agree, 1.0, -1.0)
    hard = ~degen[f1] & ~degen[f2] & (f1 != f2) & (
        dot < math.cos(math.radians(HARD_ANGLE)))
    rep["hard_edges"] = int(hard.sum())
    rep["hard_edge_share"] = round(rep["hard_edges"] / E, 3) if E else 0.0
    if rep["hard_edges"]:
        examples["hard_edges"] = _first(np, prim_of[f1[hard]])
    rep.update(_surface_detail(np, P, uniq, max(n, 1), Nf, f1, f2, agree, dot,
                               degen, F, float((bmax - bmin).max())))

    # Pieces, and which closed ones are inside out.
    ulo, uhi = uniq // max(n, 1), uniq % max(n, 1)
    root = _components(np, n, ulo, uhi)
    froot = root[pt[starts]]
    labels, flabel = np.unique(froot, return_inverse=True)
    rep["pieces"] = int(len(labels))
    leaky = np.zeros(len(labels), dtype=bool)
    bad = np.flatnonzero(cnt != 2)
    if len(bad):
        leaky[np.searchsorted(labels, root[ulo[bad]])] = True
    volume = np.bincount(flabel, (C * A).sum(axis=1) / 3.0,
                         minlength=len(labels))
    inside = ~leaky & (volume < -(diag ** 3) * 1e-9)
    rep["inside_out"] = int(inside.sum())
    if rep["inside_out"]:
        first_face = np.zeros(len(labels), dtype=np.int64)
        first_face[flabel[::-1]] = np.arange(F)[::-1]
        examples["inside_out"] = _first(np, prim_of[first_face[inside]])

    skipped: list[str] = []
    closed_piece = ~leaky
    L = len(labels)
    parea = np.bincount(flabel, area, minlength=L)
    vlabel = flabel[fid]
    pmin = np.full((L, 3), np.inf)
    pmax = np.full((L, 3), -np.inf)
    for k in range(3):
        np.minimum.at(pmin[:, k], vlabel, P[pt, k])
        np.maximum.at(pmax[:, k], vlabel, P[pt, k])
    pdiag = np.linalg.norm(pmax - pmin, axis=1)
    denom = parea * pdiag
    ratio = np.where(denom > 0, 2 * np.abs(volume) / np.where(denom > 0, denom, 1), 0)
    thin = closed_piece & (ratio < THIN)
    rep["thin"] = int(thin.sum())
    if rep["thin"]:
        first_face = np.zeros(L, dtype=np.int64)
        first_face[flabel[::-1]] = np.arange(F)[::-1]
        examples["thin"] = _first(np, prim_of[first_face[thin]])

    pairs: set = set()
    if hits is None:
        rep["self_intersections"] = None
    else:
        real_faces, hit_pairs = _real_hits(np, hits, hit_map, prim_of, F, Nf,
                                           C, flabel, closed_piece, tol,
                                           P, hit_points, pt, starts, counts)
        rep["self_intersections"] = int(len(real_faces))
        if len(real_faces):
            examples["self_intersections"] = _first(np, prim_of[real_faces])
        pairs |= hit_pairs
    geom = _piece_geometry(np, P, pt, starts, counts, fid, flabel, L)
    inside_pairs, complete, enclosed = _inside_pairs(
        np, geom, P, pt, starts, flabel, closed_piece, pmin, pmax, pdiag, Nf,
        tol, pairs)
    pairs |= inside_pairs
    if not complete:
        skipped.append("overlapping_pieces: too many piece pairs to test them all")
    measured = pairs or (complete and hits is not None)
    rep["overlapping_pieces"] = len(pairs) if pairs else 0 if measured else None
    rep["enclosed_pieces"] = len(enclosed) if measured else None
    rep["overlaps"] = [] if measured else None
    rep["overlap_depth_max"] = None
    if pairs:
        first_face = np.zeros(L, dtype=np.int64)
        first_face[flabel[::-1]] = np.arange(F)[::-1]
        examples["overlapping_pieces"] = _first(
            np, prim_of[first_face[[a for pair in sorted(pairs) for a in pair]]])
        depths, unmeasured = _depths(np, sorted(pairs), geom, pmin, pmax, tol)
        if unmeasured:
            skipped.append(f"overlaps: depth not measured for {unmeasured} "
                           "pairs (too much work)")
        known = [d for d in depths.values() if d is not None]
        rep["overlap_depth_max"] = _sig(max(known)) if known else None
        ranked = sorted(depths, key=lambda q: (depths[q] is None,
                                               -(depths[q] or 0.0), q))
        rep["overlaps"] = [
            {"prims": [int(prim_of[first_face[q[0]]]), int(prim_of[first_face[q[1]]])],
             "depth": None if depths[q] is None else _sig(depths[q])}
            for q in ranked[:listed]]

    # Duplicate points: same cell of a grid one tolerance wide.
    cells = np.round(P / tol).astype(np.int64)
    _u, first_of, group = np.unique(cells, axis=0, return_index=True,
                                    return_inverse=True)
    group = np.asarray(group).ravel()
    rep["duplicate_points"] = int(n - len(first_of))
    if rep["duplicate_points"]:
        extra = np.ones(n, dtype=bool)
        extra[first_of] = False
        examples["duplicate_points"] = _first(np, np.flatnonzero(extra))

    # UVs.
    if uvp is None:
        rep.update(uv_flipped=None, uv_zero=None, uv_outside=None,
                   uv_density_spread=None, uv_stretched=None, uv_overlap=None)
    else:
        ua, va = uvp[:, 0], uvp[:, 1]
        s = ua * va[nxt] - ua[nxt] * va
        uvarea = 0.5 * np.bincount(fid, s, minlength=F)
        uvtol = 1e-12
        flipped = (uvarea > uvtol) & ~degen
        zero = (np.abs(uvarea) <= uvtol) & ~degen
        rep["uv_flipped"] = int(flipped.sum())
        rep["uv_zero"] = int(zero.sum())
        if flipped.any():
            examples["uv_flipped"] = _first(np, prim_of[flipped])
        if zero.any():
            examples["uv_zero"] = _first(np, prim_of[zero])
        cu = np.bincount(fid, ua, minlength=F) / counts
        cv = np.bincount(fid, va, minlength=F) / counts
        eps = 1e-6
        out = (cu < -eps) | (cu > 1 + eps) | (cv < -eps) | (cv > 1 + eps)
        total = np.abs(uvarea).sum()
        rep["uv_outside"] = (round(float(np.abs(uvarea[out]).sum() / total), 3)
                             if total > 0 else 0.0)
        rep.update(_uv_spread(np, uvp, P[pt], starts, counts, area, uvarea,
                              ~degen & ~zero))

    rep["examples"] = examples
    rep["skipped"] = skipped
    return rep


def _surface_detail(np, P, uniq, n, Nf, f1, f2, agree, dot, degen, F,
                    extent) -> dict:
    """How bumpy the surface is, as a number for the caller to read: nothing
    is judged here.

    surface_detail: the mean angle between neighbouring faces over the angle
    a smooth sphere of the same size and polygon size would show (mean edge
    length over the radius, which is half the longest side of the box). About
    1 for a smooth blob whatever its outline; pores, grain and cracks read
    several times that.
    form_detail: the same ratio after each face's normal is averaged with
    its neighbours' (one ring, about three polygons wide). Grain finer than
    that averages away, so a high surface_detail over a form_detail near 1
    is fine grain on a plain form, and both high is lumpy or rough at the
    scale of the forms. Measured on hython spheres: a smooth sphere reads
    0.98 to 0.99 at 1,700 to 28,000 polygons; the same sphere with broad
    noise 1.0 to 3.3 (form_detail 1.0 to 2.1), with fine noise 1.5 to 4.4
    (form_detail 1.1 to 1.7).

    Both are None when there is no pair of neighbouring faces to measure.
    The reference is a sphere: flat walls and long thin shapes read below 1
    and a box 0.8, so it is for organic surfaces, not hard-surface ones. Very
    uneven polygon sizes make the mean edge length, and so the number, less
    exact."""
    none = {"surface_detail": None, "form_detail": None}
    ok = ~degen[f1] & ~degen[f2] & (f1 != f2)
    length = float(np.linalg.norm(P[uniq // n] - P[uniq % n], axis=1).mean()) if len(uniq) else 0.0
    if not ok.any() or length <= 0.0 or extent <= 0.0:
        return none
    reference = length / (0.5 * extent)
    fine = float(np.arccos(np.clip(dot[ok], -1.0, 1.0)).mean())
    # Blur: every face's normal plus its neighbours', turned the same way.
    sign = np.where(agree, 1.0, -1.0)[ok, None]
    a, b = f1[ok], f2[ok]
    blur = np.where(degen[:, None], 0.0, Nf)
    for k in range(3):
        blur[:, k] += np.bincount(a, (Nf[b, k] * sign[:, 0]), minlength=F)
        blur[:, k] += np.bincount(b, (Nf[a, k] * sign[:, 0]), minlength=F)
    length_of = np.linalg.norm(blur, axis=1)
    blur = blur / np.where(length_of > 0, length_of, 1.0)[:, None]
    coarse = float(np.arccos(np.clip(
        (blur[a] * blur[b]).sum(axis=1) * sign[:, 0], -1.0, 1.0)).mean())
    return {"surface_detail": round(fine / reference, 2),
            "form_detail": round(coarse / reference, 2)}


def _uv_spread(np, uvp, Pv, starts, counts, area, uvarea, good) -> dict:
    """How evenly the UVs spread a texture over the surface. Measured, for
    the caller to judge: what is right depends on what the map is for.

    uv_density_spread: how many times more texture a square metre gets
    where it gets most than where it gets least (the 95th over the 5th
    percentile by surface area; 1 is even).
    uv_stretched: the share of the surface where a texture is drawn more
    than UV_STRETCH times longer one way than the other.
    uv_overlap: what share of the UV area lies on top of other UVs, as a
    grid of points sees it. A tiling texture overlaps on purpose; a bake
    or a painted map must not."""
    none = {"uv_density_spread": None, "uv_stretched": None, "uv_overlap": None}
    if not good.any():
        return none
    weight = np.where(good, area, 0.0)
    total = float(weight.sum())
    if total <= 0.0:
        return none
    found = {}

    density = np.sqrt(np.abs(uvarea[good]) / area[good])
    order = np.argsort(density)
    share = np.cumsum(area[good][order]) / total
    low = density[order][np.searchsorted(share, 0.05)]
    high = density[order][min(np.searchsorted(share, 0.95), len(order) - 1)]
    found["uv_density_spread"] = round(float(high / low), 2) if low > 0 else None

    # At the first corner of every polygon: how the surface there is drawn
    # in UV, as the two lengths a small UV circle has on the surface.
    here, after, before = starts, starts + 1, starts + counts - 1
    e1, e2 = Pv[after] - Pv[here], Pv[before] - Pv[here]
    d1, d2 = uvp[after] - uvp[here], uvp[before] - uvp[here]
    det = d1[:, 0] * d2[:, 1] - d2[:, 0] * d1[:, 1]
    usable = good & (np.abs(det) > 1e-18)
    safe = np.where(usable, det, 1.0)
    a, b, c, d = d2[:, 1] / safe, -d2[:, 0] / safe, -d1[:, 1] / safe, d1[:, 0] / safe
    s11, s12, s22 = (e1 * e1).sum(axis=1), (e1 * e2).sum(axis=1), (e2 * e2).sum(axis=1)
    x11, x12, x21, x22 = s11 * a + s12 * c, s11 * b + s12 * d, s12 * a + s22 * c, s12 * b + s22 * d
    g11, g12, g22 = a * x11 + c * x21, a * x12 + c * x22, b * x12 + d * x22
    middle, off = (g11 + g22) / 2.0, np.sqrt(((g11 - g22) / 2.0) ** 2 + g12 ** 2)
    small = np.maximum(middle - off, 0.0)
    long_ = usable & (middle + off > UV_STRETCH ** 2 * small)
    found["uv_stretched"] = round(float(area[long_].sum() / total), 3)

    found["uv_overlap"] = _uv_overlap(np, uvp, starts, counts, good)
    return found


def _uv_overlap(np, uvp, starts, counts, good):
    """The share of the UV area that lies on top of other UVs: of the
    points of a UV_GRID grid over the UVs that some polygon covers, how
    much of the covering is a second, third... polygon. None when it was
    not measured."""
    tris = []
    for k in range(1, int(counts.max()) - 1):       # each polygon as a fan of triangles
        base = starts[good & (counts > k + 1)]
        if len(base):
            tris.append(np.stack([uvp[base], uvp[base + k], uvp[base + k + 1]], axis=1))
    if not tris:
        return None
    tris = np.concatenate(tris)
    low = tris.min(axis=(0, 1))
    size = float((tris.max(axis=(0, 1)) - low).max())
    if size <= 0.0:
        return None
    # In grid steps, with the grid's points at whole numbers. The points sit
    # a hair off the middle of their cells, so none lies on the shared edge
    # of two neatly laid out polygons.
    tris = (tris - low) / (size / UV_GRID) - np.array([0.50031, 0.50027])
    first = np.ceil(tris.min(axis=1)).astype(np.int64)
    span = np.floor(tris.max(axis=1)).astype(np.int64) - first + 1

    def covers(t, x, y):
        def side(a, b):
            return (x - b[..., 0]) * (a[..., 1] - b[..., 1]) - (a[..., 0] - b[..., 0]) * (y - b[..., 1])
        d1, d2, d3 = side(t[:, 0], t[:, 1]), side(t[:, 1], t[:, 2]), side(t[:, 2], t[:, 0])
        return ~(((d1 < 0) | (d2 < 0) | (d3 < 0)) & ((d1 > 0) | (d2 > 0) | (d3 > 0)))

    grid = np.zeros((UV_GRID + 1, UV_GRID + 1), dtype=np.int64)
    some = span.min(axis=1) >= 1
    small = some & (span.max(axis=1) <= 8)
    for di in range(8):
        for dj in range(8):
            pick = np.flatnonzero(small & (span[:, 0] > di) & (span[:, 1] > dj))
            if not len(pick):
                continue
            x, y = first[pick, 0] + di, first[pick, 1] + dj
            inside = covers(tris[pick], x, y)
            np.add.at(grid, (np.clip(x[inside], 0, UV_GRID), np.clip(y[inside], 0, UV_GRID)), 1)
    large = np.flatnonzero(some & ~small)
    if len(large) > 4000:
        return None
    for index in large:
        x, y = np.meshgrid(np.arange(first[index, 0], first[index, 0] + span[index, 0]),
                           np.arange(first[index, 1], first[index, 1] + span[index, 1]),
                           indexing="ij")
        inside = covers(tris[index][None], x, y)
        np.add.at(grid, (np.clip(x[inside], 0, UV_GRID), np.clip(y[inside], 0, UV_GRID)), 1)
    covered = int(grid.sum())
    return round(float(np.maximum(grid - 1, 0).sum() / covered), 3) if covered else None


def _on_points(np, P, Q, size):
    """Which points of Q lie within about `size` of a point of P."""
    def keys(cells):
        c = cells & 0x1FFFFF
        return (c[:, 0] << 42) | (c[:, 1] << 21) | c[:, 2]
    have = np.unique(keys(np.floor(P / size).astype(np.int64)))
    cells = np.floor(Q / size).astype(np.int64)
    near = np.zeros(len(Q), dtype=bool)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                near |= np.isin(keys(cells + np.array([dx, dy, dz])), have)
    return near


def _real_hits(np, hits, hit_map, prim_of, F, Nf, C, flabel, closed_piece, tol,
               P=None, hit_points=None, pt=None, starts=None, counts=None):
    """The faces that cut through other faces, and the pairs of closed
    pieces that cut through each other. Contact is left out: a point where
    two of its faces lie in one plane (pieces touching face to face), and a
    point on a vertex of the model (pieces touching at corners and edges,
    as the pieces of a fracture do)."""
    from itertools import chain
    hits = list(hits)
    if not hits:
        return np.zeros(0, dtype=np.int64), set()
    lengths = np.fromiter((len(h) for h in hits), dtype=np.int64, count=len(hits))
    flat = np.fromiter(chain.from_iterable(hits), dtype=np.int64,
                       count=int(lengths.sum()))
    if hit_map is not None:
        flat = np.asarray(hit_map, dtype=np.int64)[flat]
    size = int(max(prim_of.max(), flat.max())) + 1
    face_of = np.full(size, -1, dtype=np.int64)
    face_of[prim_of] = np.arange(F)
    faces = face_of[flat]
    width = int(lengths.max())
    grid = np.full((len(hits), width), -1, dtype=np.int64)
    rows = np.repeat(np.arange(len(hits)), lengths)
    cols = np.arange(len(flat)) - np.repeat(np.cumsum(lengths) - lengths, lengths)
    grid[rows, cols] = faces
    valid = grid >= 0
    distinct = valid.sum(axis=1)
    if width > 1:
        srt = np.sort(np.where(valid, grid, -1), axis=1)
        distinct = (srt[:, 1:] != srt[:, :-1]) & (srt[:, 1:] >= 0)
        distinct = distinct.sum(axis=1) + (srt[:, 0] >= 0)
    contact = distinct < 2        # a curve or a single face: not a cut
    if hit_points is not None and P is not None and len(P):
        contact |= _on_points(np, P, np.asarray(hit_points, dtype=np.float64)
                              .reshape(-1, 3), 10 * tol)
    combos = [(i, j) for i in range(width) for j in range(i + 1, width)]
    for i, j in combos:
        fi, fj = grid[:, i], grid[:, j]
        ok = (fi >= 0) & (fj >= 0) & (fi != fj)
        si, sj = np.maximum(fi, 0), np.maximum(fj, 0)
        parallel = np.abs((Nf[si] * Nf[sj]).sum(axis=1)) > 1 - 1e-5
        plane = np.abs(((C[sj] - C[si]) * Nf[si]).sum(axis=1)) <= 10 * tol
        contact |= ok & parallel & plane
    contact |= _touching(np, grid, contact, combos, flabel, Nf, C, tol, P,
                         pt, starts, counts)
    real = grid[~contact]
    real_faces = np.unique(real[real >= 0])
    pairs: set = set()
    piece = np.where(real >= 0, flabel[np.maximum(real, 0)], -1)
    for i, j in combos:
        a, b = piece[:, i], piece[:, j]
        ok = (a >= 0) & (b >= 0) & (a != b)
        ok &= closed_piece[np.maximum(a, 0)] & closed_piece[np.maximum(b, 0)]
        for x, y in zip(np.minimum(a, b)[ok].tolist(), np.maximum(a, b)[ok].tolist()):
            pairs.add((x, y))
    return real_faces, pairs


def _touching(np, grid, contact, combos, flabel, Nf, C, tol, P, pt, starts,
              counts):
    """Points where two pieces only touch: at the point, all the faces of
    one piece stay on one side of the plane of a face of the other (an
    edge or a face resting on it, as between the pieces of a fracture).
    Faces that cross cut each other's planes. Every pair of pieces at the
    point must be such contact."""
    rows = np.flatnonzero(~contact)
    touching = np.zeros(len(grid), dtype=bool)
    if not len(rows) or P is None:
        return touching
    sub = grid[rows]
    piece = np.where(sub >= 0, flabel[np.maximum(sub, 0)], -1)
    cross = np.zeros(len(rows), dtype=bool)
    for i, j in combos:
        cross |= (piece[:, i] >= 0) & (piece[:, j] >= 0) & (piece[:, i] != piece[:, j])
    step = 10 * tol
    memo: dict = {}

    def one_side(face, others):
        """Do all vertices of the faces `others` lie on one side of the
        plane of `face`?"""
        key = (face, others)
        if key not in memo:
            d = np.concatenate([
                (P[pt[starts[g]:starts[g] + counts[g]]] - C[face]) @ Nf[face]
                for g in others])
            memo[key] = bool((d >= -step).all() or (d <= step).all())
        return memo[key]

    for r in np.flatnonzero(cross)[:ROW_CAP].tolist():
        faces = {}
        for f, q in zip(sub[r].tolist(), piece[r].tolist()):
            if f >= 0:
                faces.setdefault(q, set()).add(f)
        ok = True
        owners = sorted(faces)
        for x in range(len(owners)):
            for y in range(x + 1, len(owners)):
                fa = tuple(sorted(faces[owners[x]]))
                fb = tuple(sorted(faces[owners[y]]))
                if not (any(one_side(f, fb) for f in fa)
                        or any(one_side(f, fa) for f in fb)):
                    ok = False
                    break
            if not ok:
                break
        touching[rows[r]] = ok
    return touching


def _winding(np, Q, T):
    """Generalised winding number of each point of Q (s, 3) for the
    triangles T (t, 3, 3): about 1 inside a closed piece, 0 outside."""
    A = T[None, :, 0, :] - Q[:, None, :]
    B = T[None, :, 1, :] - Q[:, None, :]
    Cc = T[None, :, 2, :] - Q[:, None, :]
    la, lb, lc = (np.linalg.norm(X, axis=2) for X in (A, B, Cc))
    num = (A * np.cross(B, Cc)).sum(axis=2)
    den = (la * lb * lc + (A * B).sum(axis=2) * lc + (A * Cc).sum(axis=2) * lb
           + (B * Cc).sum(axis=2) * la)
    return np.abs(2 * np.arctan2(num, den).sum(axis=1) / (4 * math.pi))


def _sig(value: float) -> float:
    """A number to 4 significant digits."""
    return float(f"{value:.4g}")


def _piece_geometry(np, P, pt, starts, counts, fid, flabel, L):
    """(triangles, points): functions giving, for a piece, the fan triangles
    of its faces (t, 3, 3) and the positions of its distinct points."""
    n = max(len(P), 1)
    V = len(pt)
    local = np.arange(V) - starts[fid]
    mid = (local >= 1) & (local <= counts[fid] - 2)
    j = np.flatnonzero(mid)
    tri = np.stack([P[pt[starts[fid[j]]]], P[pt[j]], P[pt[j + 1]]], axis=1)
    tri_piece = flabel[fid[j]]
    by_piece = np.argsort(tri_piece, kind="stable")
    bounds = np.searchsorted(tri_piece[by_piece], np.arange(L + 1))
    key = np.unique(flabel[fid] * n + pt)
    key_piece, key_point = key // n, key % n
    point_bounds = np.searchsorted(key_piece, np.arange(L + 1))

    def triangles(piece):
        return tri[by_piece[bounds[piece]:bounds[piece + 1]]]

    def points(piece):
        return P[key_point[point_bounds[piece]:point_bounds[piece + 1]]]

    return triangles, points


def _inside_pairs(np, geom, P, pt, starts, flabel, closed_piece, pmin, pmax,
                  pdiag, Nf, tol, known):
    """Pairs of closed pieces whose boxes overlap and where points on the
    faces of one, nudged just inside it, lie inside the other: one piece
    inside another, or two overlapping without their faces crossing. Flush
    contact is not an overlap: the nudged points stay outside. Also the
    pieces wholly inside another one (all their sample points inside it),
    for pairs whose faces do not cross. Returns (pairs, complete, enclosed)."""
    closed = np.flatnonzero(closed_piece)
    enclosed: set = set()
    if len(closed) < 2:
        return set(), True, enclosed
    lo, hi = pmin[closed], pmax[closed]
    order = np.argsort(lo[:, 0])
    candidates = []
    margin = 10 * tol
    for rank, i in enumerate(order):
        for j in order[rank + 1:]:
            if lo[j, 0] >= hi[i, 0] - margin:
                break
            if np.all(lo[j] < hi[i] - margin) and np.all(lo[i] < hi[j] - margin):
                a, b = int(closed[i]), int(closed[j])
                pair = (min(a, b), max(a, b))
                if pair not in known:
                    candidates.append(pair)
                    if len(candidates) > PAIR_CAP:
                        return set(), False, enclosed
    if not candidates:
        return set(), True, enclosed
    triangles, _points = geom
    face_piece_order = np.argsort(flabel, kind="stable")
    face_bounds = np.searchsorted(flabel[face_piece_order], np.arange(len(pdiag) + 1))

    def samples(piece):
        faces = face_piece_order[face_bounds[piece]:face_bounds[piece + 1]]
        if len(faces) > SAMPLES:
            faces = faces[np.linspace(0, len(faces) - 1, SAMPLES).astype(int)]
        # The centre of each face's first fan triangle: on the face even
        # when the polygon is concave and its mean point is not.
        first = (P[pt[starts[faces]]] + P[pt[starts[faces] + 1]]
                 + P[pt[starts[faces] + 2]]) / 3.0
        return first - Nf[faces] * (1e-3 * pdiag[piece])

    # Two sample points inside the other piece, in either direction, make
    # an overlap: one alone can be a sample on a boundary or a sliver.
    found, work = set(), 0
    for a, b in candidates:
        inside = 0
        for x, y in ((a, b), (b, a)):
            T = triangles(y)
            Q = samples(x)
            work += len(T) * len(Q)
            if work > WORK_CAP:
                return found, False, enclosed
            count = int((_winding(np, Q, T) > 0.5).sum())
            if count == len(Q) and count >= 2:
                enclosed.add(x)
            inside += count
            if inside >= 2:
                found.add((a, b))
                break
    return found, True, enclosed


def _closest_distance(np, Q, T):
    """Distance from each point of Q (s, 3) to the nearest of the triangles
    T (t, 3, 3): the closest point on a triangle by its vertex, edge and
    face regions, taken for all pairs at once (in chunks)."""
    a, b, c = T[None, :, 0, :], T[None, :, 1, :], T[None, :, 2, :]
    ab, ac = b - a, c - a
    out = np.empty(len(Q))
    step = max(1, 200_000 // max(len(T), 1))

    def dot(u, v):
        return (u * v).sum(axis=2)

    with np.errstate(all="ignore"):
        for k in range(0, len(Q), step):
            p = Q[k:k + step, None, :]
            ap, bp, cp = p - a, p - b, p - c
            d1, d2 = dot(ab, ap), dot(ac, ap)
            d3, d4 = dot(ab, bp), dot(ac, bp)
            d5, d6 = dot(ab, cp), dot(ac, cp)
            vc, vb, va = d1 * d4 - d3 * d2, d5 * d2 - d1 * d6, d3 * d6 - d5 * d4
            total = va + vb + vc
            at = np.where(total != 0, total, 1.0)[..., None]
            best = a + ab * (vb[..., None] / at) + ac * (vc[..., None] / at)
            e = (d4 - d3) / ((d4 - d3) + (d5 - d6))
            best = np.where(((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0))[..., None],
                            b + (c - b) * e[..., None], best)
            best = np.where(((vb <= 0) & (d2 >= 0) & (d6 <= 0))[..., None],
                            a + ac * (d2 / (d2 - d6))[..., None], best)
            best = np.where(((d6 >= 0) & (d5 <= d6))[..., None], c, best)
            best = np.where(((vc <= 0) & (d1 >= 0) & (d3 <= 0))[..., None],
                            a + ab * (d1 / (d1 - d3))[..., None], best)
            best = np.where(((d3 >= 0) & (d4 <= d3))[..., None], b, best)
            best = np.where(((d1 <= 0) & (d2 <= 0))[..., None], a, best)
            best = np.where(np.isfinite(best), best, a)      # a degenerate triangle
            dist = np.sqrt(((p - best) ** 2).sum(axis=2))
            out[k:k + step] = dist.min(axis=1)
    return out


def _surface_samples(np, T, lo, hi):
    """Deterministic sample points on the surface of the triangles T (t, 3, 3)
    that lie in the box lo..hi: the centre of each triangle, and on each of
    its three edges and three medians (vertex to the middle of the opposite
    edge) the part inside the box, taken at DEPTH_STEPS evenly spaced points
    from its entry to its exit (the ends included). The medians run across the
    faces, so thin pieces crossing a face are met there too."""
    if not len(T):
        return np.zeros((0, 3))
    near = np.all((T.max(axis=1) >= lo) & (T.min(axis=1) <= hi), axis=1)
    T = T[near]
    if not len(T):
        return np.zeros((0, 3))
    v0, v1, v2 = T[:, 0], T[:, 1], T[:, 2]
    mid = lambda p, q: (p + q) / 2.0
    starts = np.concatenate([v0, v1, v2, v0, v1, v2])
    ends = np.concatenate([v1, v2, v0, mid(v1, v2), mid(v2, v0), mid(v0, v1)])
    d = ends - starts
    with np.errstate(all="ignore"):
        t_lo, t_hi = (lo - starts) / d, (hi - starts) / d
    flat = d == 0
    inside = (starts >= lo) & (starts <= hi)
    near_t = np.where(flat, np.where(inside, -np.inf, np.inf), np.minimum(t_lo, t_hi))
    far_t = np.where(flat, np.where(inside, np.inf, -np.inf), np.maximum(t_lo, t_hi))
    enter = np.maximum(near_t.max(axis=1), 0.0)
    leave = np.minimum(far_t.min(axis=1), 1.0)
    hit = enter <= leave
    steps = np.linspace(0.0, 1.0, DEPTH_STEPS)
    t = enter[hit, None] + (leave - enter)[hit, None] * steps[None, :]
    on_segments = (starts[hit, None, :] + d[hit, None, :] * t[:, :, None]).reshape(-1, 3)
    return np.concatenate([on_segments, T.mean(axis=1)])


def _depths(np, pairs, geom, pmin, pmax, tol):
    """How deep each overlapping pair of pieces passes into each other, in
    scene units: the deepest sampled point of either piece below the surface
    of the other (a point of x whose winding number for the triangles of y is
    above 0.5; its distance to the nearest triangle of y; the largest over
    both directions).

    The points are the vertices, and the surface points of _surface_samples
    (the centre of every triangle, DEPTH_STEPS points along each edge and
    median inside the other piece's box), so a thin box pushed through a tube
    is measured even when no vertex lies inside. The depth comes from sampled
    points only, so it is a lower bound: the real deepest point can lie
    between samples, by up to about a quarter of the length of the stretch
    of an edge inside the other's box. None when no sampled point lies inside
    the other piece, or when the vertices alone would take more than
    DEPTH_CAP evaluations; the surface points are added while the pair's
    share of the cap lasts (at most DEPTH_EXTRA per direction, evenly thinned
    when there are more). Returns ({pair: depth or None}, how many pairs
    were left unmeasured for the cap)."""
    triangles, points = geom
    result: dict = {}
    work = unmeasured = 0
    for a, b in pairs:
        jobs = []
        for x, y in ((a, b), (b, a)):
            pts = points(x)
            keep = np.all((pts > pmin[y] - tol) & (pts < pmax[y] + tol), axis=1)
            T = triangles(y)
            extra = _surface_samples(np, triangles(x), pmin[y] - tol, pmax[y] + tol)
            jobs.append((pts[keep], extra, T))
        cost = sum(len(Q) * len(T) for Q, _e, T in jobs)
        if work + cost > DEPTH_CAP:
            result[(a, b)] = None
            unmeasured += 1
            continue
        work += cost
        deepest = 0.0
        for Q, extra, T in jobs:
            if not len(T):
                continue
            room = min(DEPTH_EXTRA, (DEPTH_CAP - work) // (2 * len(T)))
            if len(extra) > room:
                extra = extra[np.linspace(0, len(extra) - 1, room).astype(np.int64)]                     if room > 0 else extra[:0]
            work += len(extra) * len(T)
            Q = np.concatenate([Q, extra]) if len(extra) else Q
            if not len(Q):
                continue
            inside = np.zeros(len(Q), dtype=bool)
            step = max(1, 200_000 // len(T))
            for k in range(0, len(Q), step):
                inside[k:k + step] = _winding(np, Q[k:k + step], T) > 0.5
            if inside.any():
                deepest = max(deepest, float(_closest_distance(np, Q[inside], T).max()))
        result[(a, b)] = deepest if deepest > tol else None
    return result, unmeasured


def fracture(rep: dict) -> tuple:
    """(fracture_ready, fracture_blockers): ready when there is a polygon
    and none of FRACTURE_KEYS is non-zero; None when one of them was not
    measured and nothing else blocks."""
    if not rep.get("polys"):
        return False, ["polys"]
    blockers = [k for k in FRACTURE_KEYS if rep.get(k)]
    if blockers:
        return False, blockers
    if any(rep.get(k) is None for k in FRACTURE_KEYS):
        return None, []
    return True, []


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _metres(value: float) -> str:
    text = f"{value:.3g}"
    return f"{value:.6f}".rstrip("0") if "e" in text else text


def _pct(share: float) -> str:
    return f"{share * 100:.0f}%" if share >= 0.01 else f"{share * 100:.1f}%"


def unmeasured_sentence(kinds) -> str | None:
    """One sentence for the primitives that cannot be measured (not polygons
    and not surfaces that convert to them: volumes, VDBs, metaballs...), by
    type name ({"Volume": 2, "MetaBall": 1}), or None when there are none."""
    kinds = {k: v for k, v in (kinds or {}).items() if v}
    if not kinds:
        return None
    total = sum(kinds.values())
    names = ", ".join(f"{v} {k}" for k, v in
                      sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0])))
    what = ("1 primitive is not a polygon" if total == 1
            else f"{total} primitives are not polygons")
    return (f"{what} ({names}) and {'was' if total == 1 else 'were'} not "
            "measured: convert to polygons first (convertvolume, convertvdb)")


def converted_sentence(kinds) -> str:
    """A fact for the report: surface primitives measured as the polygons
    they convert to ({"Tube": 4})."""
    names = ", ".join(f"{v} {k}" for k, v in
                      sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0])))
    total = sum(kinds.values())
    return (f"{names} primitive{'' if total == 1 else 's'} "
            f"{'was' if total == 1 else 'were'} measured as the polygons "
            "they convert to (primitive numbers in examples refer to that "
            "converted copy)")


def same_geometry(a: dict, b: dict, tol: float = 1e-4) -> bool:
    """Whether two geometries look the same cheaply: equal point and
    primitive counts and bounding boxes equal to `tol` of the larger
    diagonal. Each is {"points", "prims", "bmin", "bmax"}. A null after a
    node is the same geometry; node identity says nothing."""
    if (a["points"], a["prims"]) != (b["points"], b["prims"]):
        return False
    diag = max(math.dist(a["bmin"], a["bmax"]), math.dist(b["bmin"], b["bmax"]), 1e-12)
    return all(abs(x - y) <= tol * diag
               for k in ("bmin", "bmax") for x, y in zip(a[k], b[k]))


def displayed_sentence(measured_path: str, shown_path: str, here: dict,
                       there: dict) -> str:
    """The fact that the measured node is not what the object shows."""
    if (here["points"], here["prims"]) == (there["points"], there["prims"]):
        detail = (f"{shown_path} has the same counts but a different bounding "
                  "box")
    else:
        detail = (f"{shown_path} has {there['prims']:,} primitives against "
                  f"{here['prims']:,} measured here")
    return f"{measured_path} is not what the object shows: {detail}"


def issues(rep: dict) -> list[str]:
    """Plain sentences for what is wrong, worst first, each with its count
    and the node that usually fixes it."""
    out: list[str] = []

    def count(key):
        return rep.get(key) or 0

    if not rep.get("polys"):
        other = rep.get("other") or {}
        if other:
            kinds = ", ".join(f"{v} {k}" for k, v in sorted(other.items()))
            out.append(f"no polygons to check, only {kinds} "
                       "(unpack or convert to polygons first)")
        elif rep.get("prims") == 0:
            out.append("no geometry: the node outputs nothing")
        return out
    if count("nonmanifold_edges"):
        out.append(f"{_n(count('nonmanifold_edges'), 'non-manifold edge')}: more than "
                   "two polygons share an edge (polydoctor, or delete the "
                   "extra faces)")
    if count("self_intersections"):
        out.append(f"{_n(count('self_intersections'), 'polygon')} cutting "
                   "through other polygons (boolean union, or vdbfrompolygons "
                   "then convertvdb for a messy mesh)")
    if count("overlapping_pieces"):
        n = count("overlapping_pieces")
        deep = rep.get("overlap_depth_max")
        out.append(f"{_n(n, 'pair')} of closed pieces "
                   f"{'passes' if n == 1 else 'pass'} into each other"
                   + (f", up to {_metres(deep)} m deep" if deep else "")
                   + ": right where joined parts are seated for a render, a "
                   "fault where the parts are not joined; for fracture or a "
                   "simulation make them meet flush or boolean union")
    if count("enclosed_pieces"):
        out.append(f"{_n(count('enclosed_pieces'), 'closed piece')} wholly inside "
                   "another: hidden geometry (delete it, or boolean union)")
    if count("inside_out"):
        out.append(f"{_n(count('inside_out'), 'closed piece')} inside out: "
                   "normals point inwards (reverse)")
    if count("inconsistent_winding"):
        out.append(f"{_n(count('inconsistent_winding'), 'edge')} between polygons "
                   "facing opposite ways (clean with Orient Polygons, or "
                   "polydoctor)")
    if count("degenerate_prims"):
        out.append(f"{_n(count('degenerate_prims'), 'degenerate polygon')}: zero area "
                   "or fewer than 3 distinct points (clean with Remove "
                   "Degenerate Primitives)")
    if count("duplicate_points"):
        out.append(f"{_n(count('duplicate_points'), 'duplicate point')} on top of "
                   "others (fuse)")
    if count("open_edges"):
        out.append(f"{_n(count('open_edges'), 'open edge')}: the mesh is not closed "
                   "(polyfill, or fuse then clean)")
    sentence = unmeasured_sentence(rep.get("unmeasured_prims"))
    if sentence:
        out.append(sentence)
    if count("hard_edges"):
        out.append(f"{_n(count('hard_edges'), 'hard edge')} sharper than "
                   f"{HARD_ANGLE:.0f} degrees with no bevel "
                   f"({_pct(rep.get('hard_edge_share') or 0)} of edges): razor "
                   "edges read as computer-made (polybevel)")
    if count("thin"):
        out.append(f"{_n(count('thin'), 'closed piece')} thinner than "
                   f"{THIN * 100:.1f}% of its size: a skin, not a solid "
                   "(polyextrude to a real thickness)")
    if count("ngons"):
        out.append(f"{_n(count('ngons'), 'n-gon')} with more than 4 sides: they shade "
                   "and subdivide badly (divide with Max Edges 4, or remesh)")
    if rep.get("uv") is None and "uv" in rep:
        out.append("no UVs: textures cannot be placed (uvflatten, uvunwrap "
                   "or uvproject)")
    if count("uv_flipped"):
        out.append(f"{_n(count('uv_flipped'), 'polygon')} with flipped UVs: "
                   "textures show mirrored (uvflatten or uvunwrap again)")
    if count("uv_zero"):
        out.append(f"{_n(count('uv_zero'), 'polygon')} with zero UV area: textures "
                   "smear across them (uvflatten or uvunwrap)")
    if (rep.get("uv_outside") or 0) >= 0.01:
        out.append(f"{_pct(rep['uv_outside'])} of the UV area lies outside "
                   "0..1 (uvlayout)")
    if (rep.get("uv_density_spread") or 0) >= 3.0:
        out.append(f"texture detail varies {rep['uv_density_spread']:g} times across the "
                   "surface: sharp in places, blurred in others (uvlayout with Scale "
                   "Islands to Match Their Surface Areas)")
    if (rep.get("uv_stretched") or 0) >= 0.1:
        out.append(f"{_pct(rep['uv_stretched'])} of the surface has UVs stretched more "
                   f"than {UV_STRETCH:g} to 1: textures smear one way (more seams with "
                   "uvautoseam, uvflatten again, then uvrelax)")
    if (rep.get("uv_overlap") or 0) >= 0.05:
        out.append(f"about {_pct(rep['uv_overlap'])} of the UV area lies on top of other "
                   "UVs: fine for a tiling texture, wrong for a bake or a painted map "
                   "(uvlayout)")
    if count("unused_points"):
        out.append(f"{_n(count('unused_points'), 'unused point')} in no primitive "
                   "(clean with Remove Unused Points)")
    return out
