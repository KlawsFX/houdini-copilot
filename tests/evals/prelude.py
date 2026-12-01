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
        fog = geo
        if any(isinstance(p, hou.VDB) for p in geo.prims()):
            verb = hou.sopNodeTypeCategory().nodeVerb("convertvdb")
            verb.setParms({"conversion": "volume"})
            fog = hou.Geometry()
            verb.execute(fog, [geo])
        for prim in fog.prims():
            if isinstance(prim, hou.Volume) and prim.attribValue("name") == name:
                best = max(best, prim.volumeMax())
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


def run_checks(checks):
    out = []
    for check in checks:
        try:
            passed, detail = bool(eval(check["expr"], globals())), ""
        except Exception as exc:
            passed, detail = False, "%s: %s" % (type(exc).__name__, exc)
        out.append([check["name"], passed, detail[:200]])
    return out
