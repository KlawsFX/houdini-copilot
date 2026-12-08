"""Helpers the eval checks can use. Executed inside Houdini by run_evals.py.

A check is one Python expression, for example "points() == 400". Everything
here looks at the geometry that is displayed under /obj, the way a user would.
"""

import hou


def shown():
    """Geometry of every displayed object under /obj (cooks it)."""
    out = []
    for obj in hou.node("/obj").children():
        try:
            if not obj.isDisplayFlagSet():
                continue
            node = obj.displayNode()
            geo = node.geometry() if node is not None else None
            if geo is not None:
                out.append(geo)
        except Exception:
            pass
    return out


def points():
    return sum(g.intrinsicValue("pointcount") for g in shown())


def prims():
    return sum(g.intrinsicValue("primitivecount") for g in shown())


def _box():
    box = None
    for geo in shown():
        if geo.intrinsicValue("pointcount") == 0:
            continue
        if box is None:
            box = geo.boundingBox()
        else:
            box.enlargeToContain(geo.boundingBox())
    return box


def bbox():
    """Size of everything displayed, as [x, y, z]."""
    box = _box()
    return list(box.sizevec()) if box is not None else [0.0, 0.0, 0.0]


def centroid():
    box = _box()
    return list(box.center()) if box is not None else [0.0, 0.0, 0.0]


def attrib(name):
    for geo in shown():
        if (geo.findPointAttrib(name) or geo.findPrimAttrib(name)
                or geo.findVertexAttrib(name) or geo.findGlobalAttrib(name)):
            return True
    return False


def value_at_extreme(name, low=True):
    """A point attribute's value at the lowest (or highest) point."""
    best = None
    for geo in shown():
        found = geo.findPointAttrib(name)
        if found is None or geo.intrinsicValue("pointcount") == 0:
            continue
        heights = geo.pointFloatAttribValues("P")[1::3]
        index = heights.index(min(heights) if low else max(heights))
        size = found.size()
        values = geo.pointFloatAttribValues(name)[index * size:(index + 1) * size]
        if best is None or (heights[index] < best[0] if low else heights[index] > best[0]):
            best = (heights[index], list(values))
    if best is None:
        raise ValueError("no displayed geometry has a point attribute " + name)
    return best[1]


def types(root="/obj"):
    return {n.type().name() for n in hou.node(root).allSubChildren()}


def has(*names, root="/obj"):
    """True if a node of each type exists (any version of it)."""
    present = types(root)
    return all(any(t == n or t.startswith(n + "::") for t in present) for n in names)


def near(value, target, tolerance=0.12):
    return abs(value - target) <= tolerance * abs(target)


def at(frame):
    hou.setFrame(frame)
    return frame


def volume_max(name):
    """Largest voxel value in displayed volumes or VDBs with this name."""
    best = 0.0
    for geo in shown():
        for prim in geo.prims():
            if not isinstance(prim, (hou.Volume, hou.VDB)):
                continue
            if prim.attribValue("name") != name:
                continue
            # The intrinsic reads a volume and a float VDB alike; a vector
            # VDB reports no range, so it is skipped.
            top = prim.intrinsicValue("volumemaxvalue")
            if abs(top) < 1e30:
                best = max(best, top)
    return best


def errors():
    """Paths of nodes with errors, after cooking what is displayed."""
    shown()
    return [n.path() for n in hou.node("/obj").allSubChildren(recurse_in_locked_nodes=False)
            if n.errors()]


def snapshot():
    """Something that changes whenever the scene does."""
    paths = sorted(n.path() for n in hou.node("/").allSubChildren(recurse_in_locked_nodes=False))
    try:
        code = hash(hou.node("/obj").asCode(recurse=True))
    except Exception:
        code = 0
    return [paths, code]


# ---------------------------------------------------------------------------
# Model quality measurements. Everything displayed is merged and unpacked, then
# measured with numpy (bulk reads, no Python loops over vertices), so a 200k
# polygon model takes a second or two. Results are cached for one run_checks.
# Windings follow Houdini: the geometric normal is the negative Newell normal.

_CACHE = {}
HARD_ANGLE = 60.0

_TOPOLOGY_VEX = (
    "int pr = vertexprim(0, @vtxnum);"
    "i@__cm_pt = vertexpoint(0, @vtxnum);"
    "i@__cm_pr = pr;"
    "i@__cm_vi = vertexprimindex(0, @vtxnum);"
    "i@__cm_pl = primintrinsic(0, \"typename\", pr) == \"Poly\""
    " && primintrinsic(0, \"closed\", pr);")


def _array(raw, count, width, kind):
    import numpy as np
    if count == 0:
        return np.zeros((0, width))
    item = len(raw) // (count * width)
    dtype = {("f", 4): np.float32, ("f", 8): np.float64,
             ("i", 4): np.int32, ("i", 8): np.int64}[(kind, item)]
    return np.frombuffer(raw, dtype=dtype).reshape(count, width)


# Surface primitives a renderer tessellates; flat() turns them into polygons.
_SURFACES = ("Mesh", "NURBMesh", "BezierMesh", "Circle", "Sphere", "Tube", "PolySoup",
             "TriFan", "TriStrip", "TriBezier")

_TESSELLATE_VEX = (
    "string kinds[] = {%s};"
    "if (find(kinds, primintrinsic(0, \"typename\", @primnum)) >= 0)"
    " { setprimgroup(0, \"__cm_surface\", @primnum, 1); i@__cm_src = @primnum; }"
    " else i@__cm_src = -1;"
    % ", ".join('"%s"' % k for k in _SURFACES))

# One point group per converted primitive ("__cm_w<number>"), holding its points.
_WELD_VEX = (
    "foreach (int pr; pointprims(0, @ptnum)) {"
    " int s = prim(0, \"__cm_src\", pr);"
    " if (s >= 0) { setpointgroup(0, sprintf(\"__cm_w%d\", s), @ptnum, 1); break; } }")


def _present(geo):
    """Names of the primitive types this geometry actually holds."""
    return [n for n in geo.primTypeNames() if geo.countPrimType(n)]


def _weld_converted(geo):
    """`geo` (converted surfaces, tagged with __cm_src) with the coincident
    points of each converted primitive welded, within that primitive only.
    `convert` tessellates a capped Tube into the body and two cap disks that
    do not share points, which would read as open edges; but a primitive is
    one surface. Polygons that were polygons already carry __cm_src -1 and are
    never welded, so a `convert` SOP's unwelded caps still read open."""
    marked = hou.Geometry()
    verb = hou.sopNodeTypeCategory().nodeVerb("attribvop")
    verb.setParms({"vexsrc": 3, "bindclass": 2, "vexsnippet": _WELD_VEX})
    verb.execute(marked, [geo])
    box = marked.boundingBox()
    tol = max((box.maxvec() - box.minvec()).length() * 1e-5, 1e-9)
    names = [g.name() for g in marked.pointGroups() if g.name().startswith("__cm_w")]
    for name in names:
        out = hou.Geometry()
        verb = hou.sopNodeTypeCategory().nodeVerb("fuse")
        verb.setParms({"group": name, "usedist": 1, "dist": tol, "tol3d": tol,
                       "deldegen": 0, "keepunusedpoints": 1})
        verb.execute(out, [marked])
        marked = out
    for name in names:
        group = marked.findPointGroup(name)
        if group is not None:
            group.destroy()
    group = marked.findPrimGroup("__cm_surface")
    if group is not None:
        group.destroy()
    return marked


def flat():
    """One geometry with everything displayed merged, packed prims unpacked and
    surface prims (meshes, NURBS, spheres, tubes, poly soups) made polygons."""
    if "flat" not in _CACHE:
        geo = hou.Geometry()
        for g in shown():
            geo.merge(g)
        for _ in range(3):
            if not any("Packed" in n or n == "AlembicRef" for n in _present(geo)):
                break
            out = hou.Geometry()
            hou.sopNodeTypeCategory().nodeVerb("unpack").execute(out, [geo])
            geo = out
        if any(n in _SURFACES for n in _present(geo)):
            marked = hou.Geometry()
            verb = hou.sopNodeTypeCategory().nodeVerb("attribvop")
            verb.setParms({"vexsrc": 3, "bindclass": 1, "vexsnippet": _TESSELLATE_VEX})
            verb.execute(marked, [geo])
            out = hou.Geometry()
            verb = hou.sopNodeTypeCategory().nodeVerb("convert")
            verb.setParms({"group": "__cm_surface", "fromtype": 0, "totype": 0})
            verb.execute(out, [marked])
            geo = _weld_converted(out)
        _CACHE["flat"] = geo
    return _CACHE["flat"]


def _components(np, n, lo, hi):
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


class _Topo:
    pass


def topo():
    """Arrays for the closed polygons of everything displayed."""
    if "topo" in _CACHE:
        return _CACHE["topo"]
    import numpy as np
    geo = flat()
    t = _Topo()
    t.npts = geo.intrinsicValue("pointcount")
    nverts = geo.intrinsicValue("vertexcount")
    t.P = np.zeros((t.npts, 3))
    t.F = 0
    t.uv = None
    if nverts == 0:
        _CACHE["topo"] = t
        return t
    verb = hou.sopNodeTypeCategory().nodeVerb("attribvop")
    verb.setParms({"vexsrc": 3, "bindclass": 3, "vexsnippet": _TOPOLOGY_VEX})
    out = hou.Geometry()
    verb.execute(out, [geo])

    def ints(name):
        return _array(out.vertexIntAttribValuesAsString(name), nverts, 1, "i").ravel().astype(np.int64)

    vpt, vpr, vvi, vpoly = ints("__cm_pt"), ints("__cm_pr"), ints("__cm_vi"), ints("__cm_pl").astype(bool)
    t.P = _array(out.pointFloatAttribValuesAsString("P"), t.npts, 3, "f").astype(np.float64)
    uv = None
    for kind in ("vertex", "point"):
        find = geo.findVertexAttrib if kind == "vertex" else geo.findPointAttrib
        att = find("uv")
        if att is not None and att.dataType() == hou.attribData.Float and att.size() >= 2:
            w = att.size()
            if kind == "vertex":
                uv = _array(geo.vertexFloatAttribValuesAsString("uv"), nverts, w, "f")[:, :2]
            else:
                uv = _array(geo.pointFloatAttribValuesAsString("uv"), t.npts, w, "f")[vpt, :2]
            break
    pt, pr, vi = vpt[vpoly], vpr[vpoly], vvi[vpoly]
    order = np.lexsort((vi, pr))
    pt, pr = pt[order], pr[order]
    V = len(pt)
    t.has_uv = uv is not None
    if V == 0:
        _CACHE["topo"] = t
        return t
    uvp = np.asarray(uv, dtype=np.float64)[vpoly][order] if uv is not None else None
    new = np.empty(V, dtype=bool)
    new[0] = True
    np.not_equal(pr[1:], pr[:-1], out=new[1:])
    starts = np.flatnonzero(new)
    fid = np.cumsum(new) - 1
    F = len(starts)
    counts = np.diff(np.append(starts, V))
    nxt = np.arange(1, V + 1)
    nxt[np.append(starts[1:] - 1, V - 1)] = starts
    a, b = pt, pt[nxt]
    repeat = a == b
    Pa, Pb = t.P[a], t.P[b]
    cross = np.cross(Pa, Pb)
    A = -0.5 * np.stack([np.bincount(fid, cross[:, k], minlength=F) for k in range(3)], axis=1)
    area = np.linalg.norm(A, axis=1)
    used = np.zeros(t.npts, dtype=bool)
    used[pt] = True
    lo_b, hi_b = t.P[used].min(axis=0), t.P[used].max(axis=0)
    diag = float(np.linalg.norm(hi_b - lo_b))
    tol = max(diag * 1e-5, 1e-12)
    distinct = counts - np.bincount(fid[repeat], minlength=F)
    degen = (distinct < 3) | (area <= tol * tol)
    Nf = A / np.where(area > 0, area, 1.0)[:, None]
    C = np.stack([np.bincount(fid, Pa[:, k], minlength=F) for k in range(3)], axis=1) / counts[:, None]
    keep = ~repeat
    ea, eb, ef = a[keep], b[keep], fid[keep]
    lo, hi = np.minimum(ea, eb), np.maximum(ea, eb)
    key = lo * max(t.npts, 1) + hi
    uniq, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    per = cnt[inv]
    pair = np.flatnonzero(per == 2)
    pair = pair[np.argsort(inv[pair], kind="stable")]
    h1, h2 = pair[0::2], pair[1::2]
    f1, f2 = ef[h1], ef[h2]
    agree = ((ea[h1] < eb[h1]) != (ea[h2] < eb[h2])) | (f1 == f2)
    dot = (Nf[f1] * Nf[f2]).sum(axis=1) * np.where(agree, 1.0, -1.0)
    ulo, uhi = uniq // max(t.npts, 1), uniq % max(t.npts, 1)
    root = _components(np, t.npts, ulo, uhi)
    flabel = np.unique(root[pt[starts]], return_inverse=True)
    labels, flabel = flabel[0], np.asarray(flabel[1]).ravel()
    volume = np.bincount(flabel, (C * A).sum(axis=1) / 3.0, minlength=len(labels))
    t.__dict__.update(
        F=F, counts=counts, area=area, Nf=Nf, C=C, degen=degen, diag=diag, tol=tol,
        pt=pt, fid=fid, starts=starts, uniq=uniq, cnt=cnt, agree=agree, dot=dot,
        f1=f1, f2=f2, used=used, labels=labels, flabel=flabel, volume=volume,
        uvp=uvp, nxt=nxt, ulo=ulo, uhi=uhi, root=root, prim=pr[starts])
    _CACHE["topo"] = t
    return t


def unmeasured_prims():
    """Displayed primitives the topology checks cannot see: anything left that is not a polygon (volumes, metaballs, NURBS curves, particles)."""
    geo = flat()
    return sum(geo.countPrimType(n) for n in _present(geo) if n != "Poly")


def poly_count():
    return topo().F


def open_edges():
    t = topo()
    return int((t.cnt == 1).sum()) if t.F else 0


def nonmanifold_edges():
    t = topo()
    return int((t.cnt > 2).sum()) if t.F else 0


def degenerate_prims():
    t = topo()
    return int(t.degen.sum()) if t.F else 0


def duplicate_points():
    """Used points sitting on top of another point (within 1e-5 of the size)."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0
    cells = np.round(t.P[t.used] / t.tol).astype(np.int64)
    return int(len(cells) - len(np.unique(cells, axis=0)))


def winding_errors():
    """Edges shared by two polygons that face opposite ways."""
    t = topo()
    return int((~t.agree).sum()) if t.F else 0


def inside_out():
    """Closed pieces whose normals point inwards."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0
    leaky = np.zeros(len(t.labels), dtype=bool)
    bad = np.flatnonzero(t.cnt != 2)
    if len(bad):
        leaky[np.searchsorted(t.labels, t.root[t.ulo[bad]])] = True
    return int((~leaky & (t.volume < -(t.diag ** 3) * 1e-9)).sum())


def pieces():
    t = topo()
    return int(len(t.labels)) if t.F else 0


def enclosed_volume():
    """Volume of the closed polygons (outer surfaces count, inner ones subtract)."""
    t = topo()
    return abs(float(t.volume.sum())) if t.F else 0.0


def genus():
    """Handles (holes right through) summed over the pieces: pieces - chi / 2."""
    t = topo()
    if not t.F:
        return 0
    chi = int(t.used.sum()) - len(t.uniq) + t.F
    return int(round(len(t.labels) - chi / 2.0))


def _pair_angles():
    import numpy as np
    t = topo()
    ok = ~t.degen[t.f1] & ~t.degen[t.f2] & (t.f1 != t.f2)
    return np.degrees(np.arccos(np.clip(t.dot[ok], -1, 1))), len(t.uniq)


def hard_edge_share(angle=HARD_ANGLE):
    """Share of edges whose two faces meet at more than `angle` degrees: razor edges."""
    t = topo()
    if not t.F:
        return 0.0
    ang, n = _pair_angles()
    return float((ang > angle).sum()) / max(n, 1)


def edge_share(low, high):
    """Share of edges whose faces meet between `low` and `high` degrees."""
    t = topo()
    if not t.F:
        return 0.0
    ang, n = _pair_angles()
    return float(((ang >= low) & (ang < high)).sum()) / max(n, 1)


def flat_area_share(groups=4, cell=2.0):
    """Area share of the `groups` biggest sets of faces sharing one orientation
    (within about `cell` degrees): a machined part has a few; a rock or a
    smoothed blob has none."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0.0
    good = ~t.degen
    keys = np.round(t.Nf[good] * (57.3 / cell)).astype(np.int64)
    _u, group = np.unique(keys, axis=0, return_inverse=True)
    sums = np.bincount(np.asarray(group).ravel(), t.area[good])
    return float(np.sort(sums)[::-1][:groups].sum() / sums.sum())


def area_ratio():
    """Largest polygon area over the median."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0.0
    a = t.area[~t.degen]
    return float(a.max() / np.median(a)) if len(a) else 0.0


def quad_share():
    t = topo()
    return float((t.counts == 4).sum()) / t.F if t.F else 0.0


def used_points():
    t = topo()
    return t.P[t.used] if t.F else t.P


def size():
    """[x, y, z] of the polygons (all displayed geometry, packed included)."""
    return bbox()


def min_y():
    box = _box()
    return float(box.minvec()[1]) if box is not None else 0.0


def center_xz():
    box = _box()
    return [float(box.center()[0]), float(box.center()[2])] if box is not None else [0.0, 0.0]


def uv_state():
    """[has uv, share of uv area outside 0..1, summed uv area, share of faces flipped]"""
    import numpy as np
    t = topo()
    if not t.F or not t.has_uv:
        return [False, 1.0, 0.0, 0.0]
    uv = t.uvp
    ua, va = uv[:, 0], uv[:, 1]
    s = ua * va[t.nxt] - ua[t.nxt] * va
    uvarea = 0.5 * np.bincount(t.fid, s, minlength=t.F)
    cu = np.bincount(t.fid, ua, minlength=t.F) / t.counts
    cv = np.bincount(t.fid, va, minlength=t.F) / t.counts
    out = (cu < -1e-6) | (cu > 1 + 1e-6) | (cv < -1e-6) | (cv > 1 + 1e-6)
    total = float(np.abs(uvarea).sum())
    ok = ~t.degen
    return [True, float(np.abs(uvarea[out]).sum() / total) if total > 0 else 1.0, total,
            float((uvarea[ok] > 1e-12).sum()) / max(int(ok.sum()), 1)]


# --- shape descriptors -----------------------------------------------------

def radius_spread():
    """std / mean of the distance from the centre: 0 for a sphere."""
    import numpy as np
    p = used_points()
    r = np.linalg.norm(p - p.mean(axis=0), axis=1)
    return float(r.std() / r.mean())


def roughness():
    """How bumpy the surface is at the scale of its own polygons: the mean
    angle between neighbouring faces (radians) over the angle a smooth sphere
    of the same size and polygon size would show (edge length over radius).
    About 1 for a smooth blob; several for pores, cracks and grain."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0.0
    ang, _n = _pair_angles()
    length = np.linalg.norm(t.P[t.ulo] - t.P[t.uhi], axis=1).mean()
    s = bbox()
    return float(np.radians(ang).mean() / (length / (0.5 * max(s)))) if length > 0 else 0.0


def asymmetry():
    """How different the shape is from its mirror image: the mean difference
    of the radius (from the centre of its box, over 12 x 24 directions)
    between the model and the model mirrored across the x or the z plane,
    over the mean radius, whichever mirror fits better. 0 is symmetric."""
    import numpy as np
    p = used_points()
    c = (p.min(axis=0) + p.max(axis=0)) / 2.0
    d = p - c
    best = None
    for axis in (0, 2):
        m = d.copy()
        m[:, axis] = -m[:, axis]
        maps = []
        for q in (d, m):
            r = np.linalg.norm(q, axis=1)
            th = np.arccos(np.clip(q[:, 1] / np.maximum(r, 1e-12), -1, 1))
            ph = np.arctan2(q[:, 2], q[:, 0]) + np.pi
            k = np.minimum((th / np.pi * 12).astype(int), 11) * 24 + np.minimum((ph / (2 * np.pi) * 24).astype(int), 23)
            cnt = np.bincount(k, minlength=288)
            maps.append((cnt, np.bincount(k, r, minlength=288) / np.maximum(cnt, 1)))
        both = (maps[0][0] > 0) & (maps[1][0] > 0)
        value = float(np.abs(maps[0][1][both] - maps[1][1][both]).mean() / np.linalg.norm(d, axis=1).mean())
        best = value if best is None else min(best, value)
    return best


def ring_divisions():
    """Median number of points sharing one height and one distance from the
    Y axis: the divisions of a surface of revolution."""
    import numpy as np
    p = used_points()
    r = np.hypot(p[:, 0], p[:, 2])
    keep = r > 0.005
    key = np.stack([np.round(p[keep, 1], 4), np.round(r[keep], 4)], axis=1)
    _u, counts = np.unique(key, axis=0, return_counts=True)
    return float(np.median(counts)) if len(counts) else 0.0


def revolve_error():
    """Largest spread of the radius within one ring, over the radius: 0 for a
    perfect surface of revolution about the Y axis.

    Rings are found by what a true ring is: points at one height whose radii
    agree to float noise (1e-4 of the radius, far above float32 error and far
    below any real step), at least 8 of them. A height can hold several such
    rings (the inner and outer wall of a lip) and they stay apart however close
    they are, down to 1e-4 of the radius. A squashed or off-centre ring has no
    such clusters, its radii spreading smoothly; those loose points of a height
    are taken as one ring and their spread is the error. Limits: rings closer
    than 1e-4 of their radius read as one (harmless, both are round); two
    irregular rings at one height read as one (the error is overstated, never
    hidden); a ring of fewer than 8 divisions is loose, so it reads as an error
    when it shares its height with another."""
    import numpy as np
    p = used_points()
    r = np.hypot(p[:, 0], p[:, 2])
    keep = r > 0.005
    y = np.round(p[keep, 1], 4)
    rr = r[keep]
    worst = 0.0

    def spread(group):
        return float((group.max() - group.min()) / max(group.mean(), 1e-9))

    for v in np.unique(y)[:400]:
        sel = np.sort(rr[y == v])
        gaps = np.flatnonzero(np.diff(sel) > 1e-4 * sel[1:])
        loose = []
        for grp in np.split(sel, gaps + 1):
            if len(grp) >= 8:
                worst = max(worst, spread(grp))
            else:
                loose.extend(grp.tolist())
        if len(loose) > 1:
            worst = max(worst, spread(np.array(loose)))
    return worst


def hull_ratio():
    """Enclosed volume over the volume of the solid of revolution that wraps
    the model (largest radius at each height): a solid is near 1, a thin
    walled shell is far below."""
    import numpy as np
    p = used_points()
    r = np.hypot(p[:, 0], p[:, 2])
    lo, hi = p[:, 1].min(), p[:, 1].max()
    n = 100
    bins = np.minimum(((p[:, 1] - lo) / max(hi - lo, 1e-9) * n).astype(int), n - 1)
    top = np.zeros(n)
    np.maximum.at(top, bins, r)
    seen = np.flatnonzero(np.bincount(bins, minlength=n) > 0)
    top = np.interp(np.arange(n), seen, top[seen])
    hull = float((np.pi * top ** 2).sum() * (hi - lo) / n)
    return enclosed_volume() / hull if hull > 0 else 0.0


def box_fill():
    """Enclosed volume over the volume of the bounding box."""
    s = bbox()
    return enclosed_volume() / max(s[0] * s[1] * s[2], 1e-12)


def roof_area(above):
    """Area of up-facing slanted faces (15 to 75 degrees off vertical) whose
    centre is higher than `above`."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0.0
    sel = ~t.degen & (t.Nf[:, 1] > 0.26) & (t.Nf[:, 1] < 0.97) & (t.C[:, 1] > above)
    return float(t.area[sel].sum())


def packed_count():
    return sum(g.countPrimType("PackedGeometry") + g.countPrimType("PackedDisk") for g in shown())


def openings():
    """Windows and doors: handles through the walls, or packed modules."""
    return max(genus(), packed_count())



# --- pieces, intersections and the fracture proof --------------------------

def _piece_arrays():
    """Per connected piece: bounding box lows and highs, whether it is closed,
    and its volume."""
    if "pieces" not in _CACHE:
        import numpy as np
        t = topo()
        k = len(t.labels)
        lab = t.flabel[t.fid]
        pv = t.P[t.pt]
        lo = np.full((k, 3), 1e30)
        hi = np.full((k, 3), -1e30)
        for axis in range(3):
            np.minimum.at(lo[:, axis], lab, pv[:, axis])
            np.maximum.at(hi[:, axis], lab, pv[:, axis])
        leaky = np.zeros(k, dtype=bool)
        bad = np.flatnonzero(t.cnt != 2)
        if len(bad):
            leaky[np.searchsorted(t.labels, t.root[t.ulo[bad]])] = True
        _CACHE["pieces"] = (lo, hi, ~leaky, t.volume, lab)
    return _CACHE["pieces"]


def piece_duplicates():
    """Points that sit on another point of the SAME piece (touching pieces
    may share positions)."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0
    lo, hi, closed, vol, lab = _piece_arrays()
    used = np.flatnonzero(t.used)
    owner = np.zeros(t.npts, dtype=np.int64)
    owner[t.pt] = t.flabel[t.fid]
    cells = np.round(t.P[used] / t.tol).astype(np.int64)
    keyed = np.concatenate([cells, owner[used][:, None]], axis=1)
    return int(len(keyed) - len(np.unique(keyed, axis=0)))


def closed_piece_share():
    t = topo()
    if not t.F:
        return 0.0
    closed = _piece_arrays()[2]
    return float(closed.sum()) / len(closed)


def intersections(tol=0.0005):
    """[polygons crossing inside one piece, crossings between different pieces].
    Every piece is first pulled in by `tol` along its normals, so pieces that
    only touch (flush faces, bricks in a bond) do not count."""
    key = ("isect", tol)
    if key in _CACHE:
        return _CACHE[key]
    import numpy as np
    t = topo()
    if not t.F:
        return [0, 0]
    pn = np.stack([np.bincount(t.pt, t.Nf[t.fid, k] * t.area[t.fid], minlength=t.npts) for k in range(3)], axis=1)
    length = np.linalg.norm(pn, axis=1)
    pn = pn / np.where(length > 0, length, 1.0)[:, None]
    shrunk = hou.Geometry(flat())
    raw = shrunk.pointFloatAttribValuesAsString("P")
    item = len(raw) // (t.npts * 3)
    dtype = np.float32 if item == 4 else np.float64
    shrunk.setPointFloatAttribValuesFromString("P", (t.P - pn * tol).astype(dtype).tobytes())
    verb = hou.sopNodeTypeCategory().nodeVerb("intersectionanalysis")
    verb.setParms({"useproxtol": 0})
    out = hou.Geometry()
    verb.execute(out, [shrunk])
    count = out.intrinsicValue("pointcount")
    result = [0, 0]
    if count:
        pts = _array(out.pointFloatAttribValuesAsString("P"), count, 3, "f").astype(np.float64)
        lo, hi, _closed, _vol, _lab = _piece_arrays()
        for i in range(0, count, 400):
            p = pts[i:i + 400]
            inside = ((p[:, None, :] >= lo[None] - 1e-6) & (p[:, None, :] <= hi[None] + 1e-6)).all(axis=2).sum(axis=1)
            result[1] += int((inside >= 2).sum())
            result[0] += int((inside < 2).sum())
    _CACHE[key] = result
    return result


def piece_names():
    """The `name` primitive attribute of every connected piece, in the order of
    `_piece_arrays()`. "" when the attribute is missing, or when the piece's
    primitives carry more than one distinct name."""
    if "piece_names" not in _CACHE:
        t = topo()
        names = [""] * len(t.labels)
        values = _prim_strings("name")
        if t.F and values:
            seen = [set() for _ in names]
            for f in range(t.F):
                seen[t.flabel[f]].add(values[t.prim[f]])
            names = [next(iter(v)) if len(v) == 1 else "" for v in seen]
        _CACHE["piece_names"] = names
    return _CACHE["piece_names"]


def unnamed_pieces():
    """How many connected pieces have no usable `name` (see piece_names)."""
    return sum(1 for n in piece_names() if not n)


def _winding_inside(np, t, piece, pts):
    """Per point: is it inside the closed piece (generalised winding number
    over the piece's triangles, fanned from each polygon's first vertex)?"""
    faces = np.flatnonzero(t.flabel == piece)
    tri = []
    for f in faces:
        v = t.pt[t.starts[f]:t.starts[f] + t.counts[f]]
        tri += [(v[0], v[i], v[i + 1]) for i in range(1, len(v) - 1)]
    tri = np.asarray(tri, dtype=np.int64)
    a, b, c = (t.P[tri[:, k]] for k in range(3))
    wn = np.zeros(len(pts))
    for i in range(0, len(pts), 64):
        p = pts[i:i + 64, None, :]
        ra, rb, rc = a[None] - p, b[None] - p, c[None] - p
        la, lb, lc = (np.linalg.norm(r, axis=2) for r in (ra, rb, rc))
        num = (ra * np.cross(rb, rc)).sum(axis=2)
        den = la * lb * lc + (ra * rb).sum(axis=2) * lc + (rb * rc).sum(axis=2) * la + (rc * ra).sum(axis=2) * lb
        wn[i:i + 64] = (2.0 * np.arctan2(num, den)).sum(axis=1) / (4.0 * np.pi)
    return np.abs(wn) > 0.5


def unjoined_crossings(joints, tol=0.0005):
    """Sorted name pairs ("blade2 x ring") of pieces whose surfaces cross and
    that are not joined. `joints` is "base-column, hub-blade": a piece is of a
    kind when its name contains that word (case-insensitive); an unnamed piece
    or one of no listed kind is joined to nothing, and two pieces of one kind
    are joined only if the string says so ("blade-blade"). Pieces with the
    very same name are one part (a strut made of two bars). A crossing that
    lies wholly inside a third piece joined to both does not count.
    The shrunk surface is triangulated, each triangle keeps its piece, and each
    point where surfaces meet lists the triangles meeting there
    (intersectionanalysis `sourceprim`); their pieces are the crossing pair.
    Each piece is pulled in by `tol` first, as in intersections()."""
    key = ("unjoined", joints, tol)
    if key in _CACHE:
        return _CACHE[key]
    import numpy as np
    t = topo()
    result = []
    if t.F:
        pairs = {tuple(sorted(x.strip().lower() for x in j.split("-", 1)))
                 for j in joints.split(",") if "-" in j}
        kinds = {w for pair in pairs for w in pair}
        names = piece_names()
        mine = [{w for w in kinds if n and w in n.lower()} for n in names]

        def joined(i, j):
            if names[i] and names[i] == names[j]:
                return True
            return any(tuple(sorted((x, y))) in pairs for x in mine[i] for y in mine[j])

        pn = np.stack([np.bincount(t.pt, t.Nf[t.fid, k] * t.area[t.fid], minlength=t.npts) for k in range(3)], axis=1)
        length = np.linalg.norm(pn, axis=1)
        pn = pn / np.where(length > 0, length, 1.0)[:, None]
        shrunk = hou.Geometry(flat())
        raw = shrunk.pointFloatAttribValuesAsString("P")
        dtype = np.float32 if len(raw) // (t.npts * 3) == 4 else np.float64
        shrunk.setPointFloatAttribValuesFromString("P", (t.P - pn * tol).astype(dtype).tobytes())
        owner = np.full(flat().intrinsicValue("primitivecount"), -1, dtype=np.int64)
        owner[t.prim] = t.flabel
        shrunk.addAttrib(hou.attribType.Prim, "__piece", -1)
        shrunk.setPrimIntAttribValues("__piece", owner.tolist())
        tris = hou.Geometry()   # the analysis numbers its triangles, so triangulate first
        divide = hou.sopNodeTypeCategory().nodeVerb("divide")
        divide.setParms({"convex": 1, "usemaxsides": 1, "numsides": 3})
        divide.execute(tris, [shrunk])
        piece_of = list(tris.primIntAttribValues("__piece"))
        verb = hou.sopNodeTypeCategory().nodeVerb("intersectionanalysis")
        verb.setParms({"useproxtol": 0, "useprimnumattrib": 1})
        out = hou.Geometry()
        verb.execute(out, [tris])
        found = {}
        for point in out.points():
            ids = sorted({piece_of[p] for p in point.attribValue("sourceprim") if p < len(piece_of)} - {-1})
            for x in range(len(ids)):
                for y in range(x + 1, len(ids)):
                    found.setdefault((ids[x], ids[y]), []).append(point.position())
        shown_names = {}
        for (i, j), where in found.items():
            if joined(i, j):
                continue
            pts = np.asarray([tuple(w) for w in where])
            if any(c not in (i, j) and joined(c, i) and joined(c, j) and _winding_inside(np, t, c, pts).all()
                   for c in range(len(names))):
                continue
            label = sorted(names[k] or "piece%d" % k for k in (i, j))
            shown_names[" x ".join(label)] = 1
        result = sorted(shown_names)
    _CACHE[key] = result
    return result


def self_intersections():
    return intersections()[0]


def interpenetrations():
    return intersections()[1]


def thin_solids(low=0.002, high=0.02):
    """Closed pieces whose smallest dimension is between `low` and `high` metres."""
    t = topo()
    if not t.F:
        return 0
    lo, hi, closed, vol, _lab = _piece_arrays()
    thin = (hi - lo).min(axis=1)
    return int((closed & (thin >= low) & (thin <= high) & (vol > 0)).sum())


def _prim_strings(name):
    geo = flat()
    if geo.findPrimAttrib(name) is None or geo.findPrimAttrib(name).dataType() != hou.attribData.String:
        return []
    return list(geo.primStringAttribValues(name))


def labelled_parts():
    """Distinct values of the `name`, `shop_materialpath` or `material` primitive
    attribute, whichever tells most parts apart."""
    return max(len(set(_prim_strings("name"))), len(set(_prim_strings("shop_materialpath"))),
               len(set(_prim_strings("material"))))


def parts():
    """Distinct parts the model tells apart: labelled parts or displayed objects."""
    return max(labelled_parts(), len(shown()))


def looks_fractured():
    """True if it already looks like fracture output: the names a fracture
    gives its pieces (piece0, wall-0-3) or says outright. A wall laid from
    hundreds of named bricks is a model, not a fracture, so counts say nothing."""
    import re
    names = set(_prim_strings("name"))
    return any(re.search(r"frag|chunk|shard|fracture|piece_?\d|-\d+-\d+$", n, re.I)
               for n in names)


def fracture_proof():
    """Run a real concrete fracture on everything displayed, in a scratch
    object that is deleted afterwards, and measure it.
    Returns [pieces before, pieces after, share of the new pieces that are
    closed, volume after over volume before]."""
    import os
    import tempfile
    t = topo()
    if not t.F:
        return [0, 0, 0.0, 0.0]
    before = [pieces(), enclosed_volume()]
    path = os.path.join(tempfile.gettempdir(), "copilot_fracture_proof.bgeo")
    flat().saveToFile(path)
    scratch = hou.node("/obj").createNode("geo", "__fracture_proof")
    try:
        src = scratch.createNode("file")
        src.parm("file").set(path)
        node = scratch.createNode("rbdmaterialfracture")
        node.setInput(0, src)
        out = node.geometry()
        packed = sum(out.countPrimType(n) for n in ("PackedGeometry", "PackedFragment"))
        saved = dict(_CACHE)
        try:
            _CACHE.clear()
            geo = hou.Geometry()
            hou.sopNodeTypeCategory().nodeVerb("unpack").execute(geo, [out])
            _CACHE["flat"] = geo
            after = pieces()
            share = closed_piece_share()
            volume = enclosed_volume()
        finally:
            _CACHE.clear()
            _CACHE.update(saved)
    finally:
        scratch.destroy()
        try:
            os.remove(path)
        except OSError:
            pass
    return [before[0], max(packed, after), share, volume / before[1] if before[1] else 0.0]


def held_up(gap=0.002):
    """Share of pieces held up: on the floor (lowest point at the scene's
    bottom) or touching, box to box, a piece that is. 1.0 when nothing floats."""
    import numpy as np
    t = topo()
    if not t.F:
        return 0.0
    lo, hi, _closed, _vol, _lab = _piece_arrays()
    k = len(lo)
    held = lo[:, 1] <= lo[:, 1].min() + gap
    near = ((lo[:, None, :] <= hi[None] + gap) & (lo[None] <= hi[:, None, :] + gap)).all(axis=2)
    while True:
        grown = held | (near & held[None]).any(axis=1)
        if (grown == held).all():
            break
        held = grown
    return float(held.sum()) / k


def part_sections(standins=False):
    """Section subnets of the parts-file layout (a geo with MERGE_SECTIONS and OUT):
    their names, or with standins=True only those still showing an untouched stand-in box."""
    import json
    names = []
    for obj in hou.node("/obj").children():
        if obj.type().name() != "geo" or not (obj.node("MERGE_SECTIONS") and obj.node("OUT")):
            continue
        for sub in obj.children():
            if sub.type().name() != "subnet":
                continue
            if standins:
                outs = [c for c in sub.children() if c.type().name() == "output"]
                src = outs[0].input(0) if outs else sub.displayNode()
                raw = src.userData("houdini_copilot_parts_standin") if src else ""
                try:
                    want = json.loads(raw)
                    if not all(abs(a - b) <= 1e-6 for k in ("size", "t")
                               for a, b in zip(src.parmTuple(k).eval(), want[k])):
                        continue
                except Exception:
                    continue
            names.append(sub.name())
    return names


def texel_spread():
    """p90 / p10 of sqrt(uv area / surface area) over the faces: 1.0 when every
    face gets the same texture density, large when some are stretched."""
    import numpy as np
    t = topo()
    if not t.F or not t.has_uv:
        return 1e9
    ua, va = t.uvp[:, 0], t.uvp[:, 1]
    s = ua * va[t.nxt] - ua[t.nxt] * va
    uvarea = np.abs(0.5 * np.bincount(t.fid, s, minlength=t.F))
    ok = (~t.degen) & (t.area > 1e-10) & (uvarea > 1e-14)
    if not ok.any():
        return 1e9
    d = np.sqrt(uvarea[ok] / t.area[ok])
    lo, hi = np.percentile(d, [10, 90])
    return float(hi / lo) if lo > 0 else 1e9


def material_colour():
    """[base colour of the first assigned material, whether a node drives it],
    from shop_materialpath; None when nothing is assigned."""
    paths = [p for p in _prim_strings("shop_materialpath") if p]
    node = hou.node(paths[0]) if paths else None
    if node is None:
        return None
    candidates = [node] + list(node.allSubChildren())
    for n in candidates:
        for name in ("basecolor", "base_color"):
            pt = n.parmTuple(name)
            if pt is not None and len(pt) == 3:
                driven = False
                for i, inp in enumerate(n.inputNames() if hasattr(n, "inputNames") else []):
                    if inp in (name, "base_color", "basecolor") and n.input(i) is not None:
                        driven = True
                return [list(pt.eval()), driven]
    return None


def luminance(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def run_checks(checks):
    _CACHE.clear()
    out = []
    for check in checks:
        try:
            passed, detail = bool(eval(check["expr"], globals())), ""
        except Exception as exc:
            passed, detail = False, "%s: %s" % (type(exc).__name__, exc)
        if not passed and not detail and " == " in check["expr"]:
            # The measured value, when the left of the first " == " is one. An
            # expression that defines its own helpers has " == " inside them:
            # that half does not parse, and the check stays a plain fail.
            try:
                detail = "got %r" % (eval(check["expr"].split(" == ")[0], globals()),)
            except Exception:
                detail = ""
        out.append([check["name"], passed, detail[:200]])
    return out
