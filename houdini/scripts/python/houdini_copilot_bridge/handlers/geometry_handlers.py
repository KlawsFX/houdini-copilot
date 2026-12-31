"""Geometry (SOP) handlers for Houdini Copilot.

Each handler reads or modifies geometry on SOP nodes.
All functions run on the main thread via the dispatcher.
"""

from __future__ import annotations

# Built-in
import math
import random
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot_bridge.dispatcher import register_handler


###### Helpers

def _get_sop_geo(node_path: str) -> hou.Geometry:
    """Return the cooked read-only geometry for a SOP node, or what an object
    shows.

    Raises:
        hou.OperationFailed: if the node doesn't exist or has no geometry.
    """
    node = hou.node(node_path)
    if node is None:
        raise hou.OperationFailed(f"Node not found: {node_path}")
    if isinstance(node, hou.ObjNode):
        node = node.displayNode()
    geo = node.geometry() if hasattr(node, "geometry") else None
    if geo is None:
        raise hou.OperationFailed(f"Node has no geometry: {node_path}")
    return geo


def _vec_to_list(v: Any) -> Any:
    """Convert hou.Vector2/3/4, hou.Color, etc. to a plain list."""
    if isinstance(v, (hou.Vector2, hou.Vector3, hou.Vector4,
                       hou.Quaternion, hou.Color)):
        return list(v)
    if isinstance(v, hou.Matrix3):
        return [list(v.at(r, c) for c in range(3)) for r in range(3)]
    if isinstance(v, hou.Matrix4):
        return [list(v.at(r, c) for c in range(4)) for r in range(4)]
    return v


def _attrib_meta(attrib: hou.Attrib) -> dict[str, Any]:
    """Return JSON-safe metadata for an attribute."""
    return {
        "name": attrib.name(),
        "type": attrib.dataType().name(),
        "size": attrib.size(),
        "is_array": attrib.isArrayType(),
    }


def _attrib_class_obj(geo: hou.Geometry, attrib_class: str) -> Any:
    """Map a string class name to the hou.attribType enum value."""
    mapping = {
        "point": hou.attribType.Point,
        "prim": hou.attribType.Prim,
        "vertex": hou.attribType.Vertex,
        "detail": hou.attribType.Global,
        "global": hou.attribType.Global,
    }
    cls = mapping.get(attrib_class.lower())
    if cls is None:
        raise ValueError(f"Invalid attrib_class: {attrib_class!r}. "
                         f"Use one of {list(mapping.keys())}")
    return cls


###### geometry.get_geometry_info

def _get_geometry_info(*, node_path: str) -> dict[str, Any]:
    """Return summary information about a SOP node's geometry."""
    geo = _get_sop_geo(node_path)

    # Attribute lists per class
    attribs: dict[str, list[dict]] = {}
    for label, getter in [
        ("point", geo.pointAttribs),
        ("prim", geo.primAttribs),
        ("vertex", geo.vertexAttribs),
        ("detail", geo.globalAttribs),
    ]:
        attribs[label] = [_attrib_meta(a) for a in getter()]

    # Prim type breakdown — indexed access via geo.prim() so large meshes
    # never materialize the full prim tuple. Sampled when over the limit.
    total_prims = geo.intrinsicValue("primitivecount")
    _PRIM_SAMPLE_LIMIT = 2_500
    prim_types: dict[str, int] = {}
    prim_sample_note: str | None = None
    if total_prims <= _PRIM_SAMPLE_LIMIT:
        for i in range(total_prims):
            t = geo.prim(i).type().name()
            prim_types[t] = prim_types.get(t, 0) + 1
    else:
        step = total_prims / _PRIM_SAMPLE_LIMIT
        for i in range(_PRIM_SAMPLE_LIMIT):
            t = geo.prim(int(i * step)).type().name()
            prim_types[t] = prim_types.get(t, 0) + 1
        # Scale counts back up to approximate totals
        scale = total_prims / _PRIM_SAMPLE_LIMIT
        prim_types = {k: int(v * scale) for k, v in prim_types.items()}
        prim_sample_note = f"sampled {_PRIM_SAMPLE_LIMIT}/{total_prims} prims"

    bbox = geo.boundingBox()

    result: dict[str, Any] = {
        "node_path": node_path,
        "num_points": geo.intrinsicValue("pointcount"),
        "num_prims": geo.intrinsicValue("primitivecount"),
        "num_vertices": geo.intrinsicValue("vertexcount"),
        "attributes": attribs,
        "bounding_box": {
            "min": list(bbox.minvec()),
            "max": list(bbox.maxvec()),
            "size": list(bbox.sizevec()),
            "center": list(bbox.center()),
        },
        "prim_type_breakdown": prim_types,
    }
    if prim_sample_note:
        result["prim_type_breakdown_note"] = prim_sample_note
    volumes = _volume_summary(geo, total_prims)
    if volumes:
        result["volumes"] = volumes
    return result


def _volume_summary(geo, total_prims: int, limit: int = 12) -> list[dict]:
    """Name, voxel count and value range of each volume or VDB, so smoke,
    dust and SDFs can be checked without code: an empty or all-zero volume
    looks the same as a full one in the counts. Reads intrinsics only."""
    if total_prims <= 20_000:
        numbers = range(total_prims)
    else:       # volumes sit at the ends of a merge; do not walk a huge mesh
        numbers = list(range(200)) + list(range(total_prims - 200, total_prims))
    found: list[dict] = []
    for number in numbers:
        prim = geo.prim(number)
        kind = prim.type().name()
        if kind not in ("Volume", "VDB"):
            continue
        entry: dict[str, Any] = {"prim": number, "kind": kind.lower()}
        try:
            entry["name"] = prim.attribValue("name")
        except hou.OperationFailed:
            pass
        try:
            if kind == "VDB":
                entry["voxels"] = prim.intrinsicValue("activevoxelcount")
            else:
                res = prim.resolution()
                entry["voxels"] = res[0] * res[1] * res[2]
            entry["voxel_size"] = round(prim.intrinsicValue("voxelsize")[0], 5)
            low = prim.intrinsicValue("volumeminvalue")
            high = prim.intrinsicValue("volumemaxvalue")
            if abs(low) < 1e30 and abs(high) < 1e30:   # a vector VDB has no range
                entry["min"], entry["max"] = round(low, 5), round(high, 5)
        except (hou.OperationFailed, KeyError, TypeError):
            pass
        found.append(entry)
        if len(found) >= limit:
            break
    return found

register_handler("geometry.get_geometry_info", _get_geometry_info)


###### geometry.get_points

def _get_points(
    *,
    node_path: str,
    attributes: list[str] | None = None,
    start: int = 0,
    count: int = 1000,
    group: str | None = None,
) -> dict[str, Any]:
    """Read point positions and attributes with pagination.

    Uses indexed access (geo.point) so the cost scales with the page
    size, never with the total point count.
    """
    geo = _get_sop_geo(node_path)

    if attributes is None:
        attributes = ["P"]

    if group:
        pt_group = geo.findPointGroup(group)
        if pt_group is None:
            raise hou.OperationFailed(f"Point group not found: {group}")
        points = pt_group.points()
        total = len(points)
        end = min(start + count, total)
        page = points[start:end]
    else:
        total = geo.intrinsicValue("pointcount")
        end = min(start + count, total)
        page = [geo.point(i) for i in range(max(start, 0), end)]

    found = {name: geo.findPointAttrib(name) is not None for name in attributes}

    rows: list[dict[str, Any]] = []
    for pt in page:
        row: dict[str, Any] = {"index": pt.number()}
        for attr_name in attributes:
            row[attr_name] = (
                _vec_to_list(pt.attribValue(attr_name))
                if found[attr_name]
                else None
            )
        rows.append(row)

    return {
        "node_path": node_path,
        "total_points": total,
        "start": start,
        "count": len(rows),
        "has_more": end < total,
        "points": rows,
    }

register_handler("geometry.get_points", _get_points)


###### geometry.get_prims

def _get_prims(
    *,
    node_path: str,
    attributes: list[str] | None = None,
    start: int = 0,
    count: int = 1000,
    group: str | None = None,
) -> dict[str, Any]:
    """Read primitive data and attributes with pagination."""
    geo = _get_sop_geo(node_path)

    if group:
        pr_group = geo.findPrimGroup(group)
        if pr_group is None:
            raise hou.OperationFailed(f"Prim group not found: {group}")
        prims = pr_group.prims()
        total = len(prims)
        end = min(start + count, total)
        page = prims[start:end]
    else:
        # Indexed access keeps the cost proportional to the page size.
        total = geo.intrinsicValue("primitivecount")
        end = min(start + count, total)
        page = [geo.prim(i) for i in range(max(start, 0), end)]

    # If no attributes specified, gather all prim attribute names
    if attributes is None:
        attributes = [a.name() for a in geo.primAttribs()]

    rows: list[dict[str, Any]] = []
    for prim in page:
        row: dict[str, Any] = {
            "index": prim.number(),
            "type": prim.type().name(),
            "num_vertices": prim.numVertices(),
        }
        for attr_name in attributes:
            attrib = geo.findPrimAttrib(attr_name)
            if attrib is None:
                row[attr_name] = None
                continue
            val = prim.attribValue(attr_name)
            row[attr_name] = _vec_to_list(val)
        rows.append(row)

    return {
        "node_path": node_path,
        "total_prims": total,
        "start": start,
        "count": len(rows),
        "has_more": end < total,
        "prims": rows,
    }

register_handler("geometry.get_prims", _get_prims)


###### geometry.get_attrib_values

def _get_attrib_values(
    *,
    node_path: str,
    attrib_name: str,
    attrib_class: str = "point",
    start: int = 0,
    count: int = 200,
) -> dict[str, Any]:
    """Read attribute values as a flat array with pagination.

    Values are element-major (e.g. for a float3 attribute with tuple_size=3,
    every 3 consecutive values belong to one element).  Use start/count to
    page through large attributes without blowing the LLM context.
    """
    geo = _get_sop_geo(node_path)

    cls = attrib_class.lower()
    if cls == "point":
        attrib = geo.findPointAttrib(attrib_name)
        if attrib is None:
            raise hou.OperationFailed(
                f"Point attribute '{attrib_name}' not found on {node_path}")
        all_values = geo.pointFloatAttribValues(attrib_name) if attrib.dataType() == hou.attribData.Float \
            else geo.pointIntAttribValues(attrib_name) if attrib.dataType() == hou.attribData.Int \
            else geo.pointStringAttribValues(attrib_name)
    elif cls == "prim":
        attrib = geo.findPrimAttrib(attrib_name)
        if attrib is None:
            raise hou.OperationFailed(
                f"Prim attribute '{attrib_name}' not found on {node_path}")
        all_values = geo.primFloatAttribValues(attrib_name) if attrib.dataType() == hou.attribData.Float \
            else geo.primIntAttribValues(attrib_name) if attrib.dataType() == hou.attribData.Int \
            else geo.primStringAttribValues(attrib_name)
    elif cls == "vertex":
        attrib = geo.findVertexAttrib(attrib_name)
        if attrib is None:
            raise hou.OperationFailed(
                f"Vertex attribute '{attrib_name}' not found on {node_path}")
        all_values = geo.vertexFloatAttribValues(attrib_name) if attrib.dataType() == hou.attribData.Float \
            else geo.vertexIntAttribValues(attrib_name) if attrib.dataType() == hou.attribData.Int \
            else geo.vertexStringAttribValues(attrib_name)
    elif cls in ("detail", "global"):
        attrib = geo.findGlobalAttrib(attrib_name)
        if attrib is None:
            raise hou.OperationFailed(
                f"Detail attribute '{attrib_name}' not found on {node_path}")
        val = geo.attribValue(attrib_name)
        return {
            "node_path": node_path,
            "attrib_name": attrib_name,
            "attrib_class": attrib_class,
            "size": attrib.size(),
            "type": attrib.dataType().name(),
            "value": _vec_to_list(val),
        }
    else:
        raise ValueError(f"Invalid attrib_class: {attrib_class!r}")

    tuple_size = max(attrib.size(), 1)
    total_elements = len(all_values) // tuple_size
    # Clamp page to element boundaries
    start_elem = max(0, min(start, total_elements))
    end_elem = min(start_elem + max(1, count), total_elements)
    page = list(all_values[start_elem * tuple_size : end_elem * tuple_size])

    return {
        "node_path": node_path,
        "attrib_name": attrib_name,
        "attrib_class": attrib_class,
        "tuple_size": tuple_size,
        "type": attrib.dataType().name(),
        "total_elements": total_elements,
        "start": start_elem,
        "count": end_elem - start_elem,
        "has_more": end_elem < total_elements,
        "values": page,
    }

register_handler("geometry.get_attrib_values", _get_attrib_values)


###### geometry.set_detail_attrib

def _set_detail_attrib(
    *,
    node_path: str,
    attrib_name: str,
    value: Any,
) -> dict[str, Any]:
    """Set a detail (global) attribute via an appended Attribute Create SOP.

    SOP geometry cannot be edited in place from outside a node cook
    (hou.SopNode has no setGeometry), so this wires an attribcreate node
    after *node_path* and moves the display/render flags to it.
    """
    node = hou.node(node_path)
    if node is None:
        raise hou.OperationFailed(f"Node not found: {node_path}")
    if node.geometry() is None:
        raise hou.OperationFailed(f"Node has no geometry: {node_path}")

    attrib_node = node.parent().createNode("attribcreate", f"set_{attrib_name}")
    attrib_node.setInput(0, node)
    attrib_node.parm("numattr").set(1)
    attrib_node.parm("class1").set("detail")
    attrib_node.parm("name1").set(attrib_name)

    if isinstance(value, str):
        attrib_node.parm("type1").set("index")
        attrib_node.parm("string1").set(value)
    elif isinstance(value, bool):
        attrib_node.parm("type1").set("int")
        attrib_node.parm("value1v1").set(int(value))
    elif isinstance(value, int):
        attrib_node.parm("type1").set("int")
        attrib_node.parm("value1v1").set(value)
    elif isinstance(value, float):
        attrib_node.parm("type1").set("float")
        attrib_node.parm("value1v1").set(value)
    elif isinstance(value, (list, tuple)) and 1 <= len(value) <= 4:
        attrib_node.parm("type1").set("float")
        attrib_node.parm("size1").set(len(value))
        for index, component in enumerate(value):
            attrib_node.parm(f"value1v{index + 1}").set(float(component))
    else:
        attrib_node.destroy()
        raise ValueError(f"Unsupported value type: {type(value).__name__}")

    attrib_node.setDisplayFlag(True)
    attrib_node.setRenderFlag(True)

    # Read the value back from the cooked geometry so the result reports
    # what actually happened rather than what was requested.
    applied = attrib_node.geometry().attribValue(attrib_name)

    return {
        "node_path": node_path,
        "attrib_node_path": attrib_node.path(),
        "attrib_name": attrib_name,
        "value": _vec_to_list(applied),
        "success": True,
    }

register_handler("geometry.set_detail_attrib", _set_detail_attrib)


###### geometry.get_groups

def _get_groups(*, node_path: str) -> dict[str, Any]:
    """List all point/prim/edge groups with membership counts."""
    geo = _get_sop_geo(node_path)

    groups: dict[str, list[dict[str, Any]]] = {
        "point_groups": [],
        "prim_groups": [],
        "edge_groups": [],
    }

    for grp in geo.pointGroups():
        groups["point_groups"].append({
            "name": grp.name(),
            "count": len(grp.points()),
        })

    for grp in geo.primGroups():
        groups["prim_groups"].append({
            "name": grp.name(),
            "count": len(grp.prims()),
        })

    for grp in geo.edgeGroups():
        groups["edge_groups"].append({
            "name": grp.name(),
            "count": len(grp.edges()),
        })

    return {
        "node_path": node_path,
        **groups,
    }

register_handler("geometry.get_groups", _get_groups)


###### geometry.get_group_members

def _get_group_members(
    *,
    node_path: str,
    group_name: str,
    group_type: str = "point",
    start: int = 0,
    count: int = 5000,
) -> dict[str, Any]:
    """Get element indices belonging to a group, with pagination."""
    geo = _get_sop_geo(node_path)

    gt = group_type.lower()
    if gt == "point":
        grp = geo.findPointGroup(group_name)
        if grp is None:
            raise hou.OperationFailed(
                f"Point group '{group_name}' not found on {node_path}")
        all_indices = [pt.number() for pt in grp.points()]
    elif gt == "prim":
        grp = geo.findPrimGroup(group_name)
        if grp is None:
            raise hou.OperationFailed(
                f"Prim group '{group_name}' not found on {node_path}")
        all_indices = [pr.number() for pr in grp.prims()]
    elif gt == "edge":
        grp = geo.findEdgeGroup(group_name)
        if grp is None:
            raise hou.OperationFailed(
                f"Edge group '{group_name}' not found on {node_path}")
        all_indices = [[e.points()[0].number(), e.points()[1].number()]
                       for e in grp.edges()]
    else:
        raise ValueError(f"Invalid group_type: {group_type!r}. "
                         f"Use 'point', 'prim', or 'edge'.")

    total = len(all_indices)
    end = min(start + max(1, count), total)
    page = all_indices[start:end]

    return {
        "node_path": node_path,
        "group_name": group_name,
        "group_type": group_type,
        "total_count": total,
        "start": start,
        "count": len(page),
        "has_more": end < total,
        "members": page,
    }

register_handler("geometry.get_group_members", _get_group_members)


###### geometry.get_bounding_box

def _get_bounding_box(*, node_path: str) -> dict[str, Any]:
    """Get axis-aligned bounding box for a SOP node's geometry, or for an
    object where it stands in the scene."""
    geo = _get_sop_geo(node_path)
    bbox = geo.boundingBox()
    space = {}
    node = hou.node(node_path)
    if isinstance(node, hou.ObjNode):
        low, high, world = bbox.minvec(), bbox.maxvec(), node.worldTransform()
        corners = [hou.Vector3([(low, high)[(i >> axis) & 1][axis] for axis in range(3)])
                   * world for i in range(8)]
        bbox = hou.BoundingBox(*(min(c[a] for c in corners) for a in range(3)),
                               *(max(c[a] for c in corners) for a in range(3)))
        space = {"space": "world"}

    return {
        **space,
        "node_path": node_path,
        "min": list(bbox.minvec()),
        "max": list(bbox.maxvec()),
        "size": list(bbox.sizevec()),
        "center": list(bbox.center()),
    }

register_handler("geometry.get_bounding_box", _get_bounding_box)


###### geometry.check_model

# Every vertex: its point, primitive, place in it, and whether the
# primitive is a closed polygon. Run as a verb on a copy, never a node.
_TOPOLOGY_VEX = (
    "int pr = vertexprim(0, @vtxnum);"
    "i@__cm_pt = vertexpoint(0, @vtxnum);"
    "i@__cm_pr = pr;"
    "i@__cm_vi = vertexprimindex(0, @vtxnum);"
    "i@__cm_pl = primintrinsic(0, \"typename\", pr) == \"Poly\""
    " && primintrinsic(0, \"closed\", pr);")

# Primitive type names grouped into the kinds the report names.
_PRIM_KINDS = {
    "PolySoup": "polysoup", "Volume": "volume", "VDB": "volume",
    "NURBCurve": "curve", "BezierCurve": "curve",
    "Mesh": "surface", "NURBMesh": "surface", "BezierMesh": "surface",
    "Part": "particles", "MetaBall": "metaball", "MetaSQuad": "metaball",
    "Sphere": "quadric", "Tube": "quadric", "Circle": "quadric",
    "Tetrahedron": "tet", "Hexahedron": "hex",
}


def _as_array(np, raw: bytes, count: int, width: int, kind: str):
    """A flat buffer from an ...AsString call as a (count, width) array; the
    element size (4 or 8 bytes) follows from the length."""
    if count == 0:
        return np.zeros((0, width), dtype=np.float64 if kind == "f" else np.int64)
    item = len(raw) // (count * width)
    dtype = {("f", 4): np.float32, ("f", 8): np.float64,
             ("i", 4): np.int32, ("i", 8): np.int64}[(kind, item)]
    return np.frombuffer(raw, dtype=dtype).reshape(count, width)


# Keep the closed polygons, each remembering its primitive number, for the
# self-intersection test on a triangulated copy.
_POLYS_VEX = (
    "if (primintrinsic(0, \"typename\", @primnum) != \"Poly\""
    " || !primintrinsic(0, \"closed\", @primnum))"
    " removeprim(0, @primnum, 1);"
    "i@__cm_src = @primnum;")


def _self_hits(np, geo: hou.Geometry):
    """Intersection Analysis on a triangulated copy of the closed polygons:
    the triangles at every intersection point, the primitive each triangle
    came from, and where the points are."""
    category = hou.sopNodeTypeCategory()
    polys = hou.Geometry()
    verb = category.nodeVerb("attribvop")
    verb.setParms({"vexsrc": 3, "bindclass": 1, "vexsnippet": _POLYS_VEX})
    verb.execute(polys, [hou.Geometry(geo)])
    tris = hou.Geometry()
    verb = category.nodeVerb("divide")
    verb.setParms({"convex": 1, "usemaxsides": 1, "numsides": 3})
    verb.execute(tris, [polys])
    hits = hou.Geometry()
    verb = category.nodeVerb("intersectionanalysis")
    verb.setParms({"useproxtol": 0, "useprimnumattrib": 1,
                   "useinputnumattrib": 0, "useprimuvwattrib": 0,
                   "useptnumattrib": 0, "outputsegs": 0})
    verb.execute(hits, [tris])
    found = hits.intrinsicValue("pointcount")
    if not found:
        return [], None, None
    ntris = tris.intrinsicValue("primitivecount")
    src = _as_array(np, tris.primIntAttribValuesAsString("__cm_src"),
                    ntris, 1, "i").ravel()
    where = _as_array(np, hits.pointFloatAttribValuesAsString("P"), found, 3, "f")
    return hits.pointIntListAttribValues("sourceprim"), src, where


def _attrib_class(geo: hou.Geometry, name: str) -> str | None:
    for label, find in (("vertex", geo.findVertexAttrib),
                        ("point", geo.findPointAttrib),
                        ("prim", geo.findPrimAttrib),
                        ("detail", geo.findGlobalAttrib)):
        if find(name) is not None:
            return label
    return None


def _name_overlaps(geo: hou.Geometry, overlaps) -> None:
    """Add the `name` of both primitives to each listed overlap, when the
    geometry has a string primitive attribute `name`."""
    attrib = geo.findPrimAttrib("name")
    if not overlaps or attrib is None or attrib.dataType() != hou.attribData.String:
        return
    for entry in overlaps:
        entry["names"] = [geo.prim(n).attribValue("name") for n in entry["prims"]]


# Surface primitives a renderer tessellates; check_model measures the
# polygons they convert to. The same list as the eval prelude's _SURFACES.
_SURFACES = ("Mesh", "NURBMesh", "BezierMesh", "Circle", "Sphere", "Tube",
             "PolySoup", "TriFan", "TriStrip", "TriBezier")

_SURFACE_VEX = (
    "string kinds[] = {%s};"
    "if (find(kinds, primintrinsic(0, \"typename\", @primnum)) >= 0)"
    " { setprimgroup(0, \"__cm_surface\", @primnum, 1); i@__cm_src = @primnum; }"
    " else i@__cm_src = -1;"
    % ", ".join('"%s"' % k for k in _SURFACES))


def _tessellated(geo: hou.Geometry) -> tuple[hou.Geometry, dict[str, int]]:
    """(geometry, {type: count}): a copy of `geo` whose surface primitives
    (_SURFACES) are polygons, made with the `convert` verb; the counts are of
    what was converted. `geo` itself when it holds none. Primitive numbers of
    the copy are not those of the node's own geometry; attributes (`name`)
    are carried over by the verb, and the integer attribute `__cm_src` holds
    the number of the surface each polygon came from (-1 for the others), so
    that _weld_surfaces can join what one primitive left apart."""
    found = {name: geo.countPrimType(name) for name in _SURFACES
             if name in geo.primTypeNames() and geo.countPrimType(name)}
    if not found:
        return geo, {}
    category = hou.sopNodeTypeCategory()
    marked = hou.Geometry()
    verb = category.nodeVerb("attribvop")
    verb.setParms({"vexsrc": 3, "bindclass": 1, "vexsnippet": _SURFACE_VEX})
    verb.execute(marked, [hou.Geometry(geo)])
    out = hou.Geometry()
    verb = category.nodeVerb("convert")
    verb.setParms({"group": "__cm_surface", "fromtype": 0, "totype": 0})
    verb.execute(out, [marked])
    group = out.findPrimGroup("__cm_surface")
    if group is not None:
        group.destroy()
    return out, found


def _weld_surfaces(np, geo, P, vpt, vpr, diag):
    """(P, vpt) with the points that one converted primitive left on top of
    each other joined: a primitive is one surface, but its polygons come out
    in separate pieces (a capped Tube: the body and two cap disks), which would
    read as open edges. Only points of the same source primitive within 1e-5 of
    the box diagonal join; two primitives touching point to point stay apart.
    Points no longer used are dropped, so the unused-point count is unchanged."""
    if geo.findPrimAttrib("__cm_src") is None or not len(vpt):
        return P, vpt
    nprims = geo.intrinsicValue("primitivecount")
    src = _as_array(np, geo.primIntAttribValuesAsString("__cm_src"),
                    nprims, 1, "i").ravel()[vpr]
    pick = np.flatnonzero(src >= 0)
    if not len(pick):
        return P, vpt
    tol = max(diag * 1e-5, 1e-12)
    cells = np.round(P[vpt[pick]] / tol).astype(np.int64)
    key = np.concatenate([src[pick, None], cells], axis=1)
    _u, first, group = np.unique(key, axis=0, return_index=True, return_inverse=True)
    group = np.asarray(group).ravel()
    target = np.arange(len(P))
    target[vpt[pick]] = vpt[pick][first[group]]
    merged = target != np.arange(len(P))
    if not merged.any():
        return P, vpt
    # A point used by several primitives is merged only where the cell says so;
    # a merged-away point still used by another primitive stays (not dropped).
    vpt = vpt.copy()
    vpt[pick] = target[vpt[pick]]
    still = np.zeros(len(P), dtype=bool)
    still[vpt] = True
    drop = merged & ~still
    renumber = np.cumsum(~drop) - 1
    return P[~drop], renumber[vpt]


def _geo_summary(geo: hou.Geometry) -> dict[str, Any]:
    box = geo.boundingBox()
    return {"points": geo.intrinsicValue("pointcount"),
            "prims": geo.intrinsicValue("primitivecount"),
            "bmin": list(box.minvec()), "bmax": list(box.maxvec())}


def _object_of(node: hou.Node) -> hou.Node | None:
    """The object node (geo) a SOP lives in, however deep."""
    while node is not None and node.type().category() != hou.objNodeTypeCategory():
        node = node.parent()
    return node


def _name_examples(geo: hou.Geometry, report: dict) -> None:
    """`example_names`: the `name` of the primitives listed in `examples`
    (not the point lists), when the geometry has a string primitive attribute
    `name`, so a fault is attributed to a part."""
    attrib = geo.findPrimAttrib("name")
    if attrib is None or attrib.dataType() != hou.attribData.String:
        return
    found = {}
    for key, numbers in (report.get("examples") or {}).items():
        if key in ("unused_points", "duplicate_points"):
            continue
        names = []
        for n in numbers:
            name = geo.prim(n).attribValue("name")
            if name and name not in names:
                names.append(name)
        if names:
            found[key] = names
    if found:
        report["example_names"] = found


def _check_model(*, node_path: str) -> dict[str, Any]:
    """Measure the quality of a SOP node's polygon model. Read-only: the
    analysis runs on a copy of the cooked geometry, through a verb.

    Surface primitives (Tube, Sphere, Mesh, NURBS...) are converted to
    polygons on that copy and measured with the rest; `converted_prims` names
    them, and primitive numbers in `examples` and `overlaps` then refer to the
    converted copy, not the node's own geometry (the `name` attribute is
    carried over). Curves, volumes and the like stay in `unmeasured_prims`.

    `node_path` may be the geo object, which means its display node. When the
    node is not the display node of its object and the display node's
    geometry differs (counts or bounding box), the report says so
    (`displayed`, and a line in `notes`): it measured less than the object
    shows."""
    import numpy as np
    from houdini_copilot_bridge import model_check

    node = hou.node(node_path)
    notes: list[str] = []
    shown_info = None
    if node is not None and node.type().category() == hou.objNodeTypeCategory():
        shown = node.displayNode() if hasattr(node, "displayNode") else None
        if shown is None:
            raise hou.OperationFailed(f"{node_path} has no display node to measure")
        notes.append(f"{node_path} is an object: its display node {shown.path()} "
                     "was measured")
        node_path = shown.path()
    elif node is not None and node.geometry() is not None:
        obj = _object_of(node)
        shown = obj.displayNode() if obj is not None and hasattr(obj, "displayNode") else None
        if shown is not None and shown.path() != node_path and shown.geometry() is not None:
            here, there = _geo_summary(node.geometry()), _geo_summary(shown.geometry())
            if not model_check.same_geometry(here, there):
                shown_info = {"path": shown.path(), "points": there["points"],
                              "prims": there["prims"]}
                notes.append(model_check.displayed_sentence(
                    node_path, shown.path(), here, there))

    geo = _get_sop_geo(node_path)
    geo, converted = _tessellated(geo)
    npts = geo.intrinsicValue("pointcount")
    nprims = geo.intrinsicValue("primitivecount")
    nverts = geo.intrinsicValue("vertexcount")

    other: dict[str, int] = {}
    unmeasured: dict[str, int] = {}      # not polygons and not packed, by type name
    for name in geo.primTypeNames():
        if name == "Poly":
            continue
        found = geo.countPrimType(name)
        if found:
            packed = name.startswith("Packed") or name == "AlembicRef"
            kind = "packed" if packed else _PRIM_KINDS.get(name, name.lower())
            other[kind] = other.get(kind, 0) + found
            if not packed:
                unmeasured[name] = found

    if nverts:
        copy = hou.Geometry(geo)
        verb = hou.sopNodeTypeCategory().nodeVerb("attribvop")
        verb.setParms({"vexsrc": 3, "bindclass": 3,
                       "vexsnippet": _TOPOLOGY_VEX})
        topo = hou.Geometry()
        verb.execute(topo, [copy])

        def ints(name):
            return _as_array(np, topo.vertexIntAttribValuesAsString(name),
                             nverts, 1, "i").ravel()

        vpt, vpr, vvi, vpoly = (ints("__cm_pt"), ints("__cm_pr"),
                                ints("__cm_vi"), ints("__cm_pl"))
        P = _as_array(np, topo.pointFloatAttribValuesAsString("P"), npts, 3, "f")
    else:
        vpt = vpr = vvi = vpoly = np.zeros(0, dtype=np.int64)
        P = np.zeros((npts, 3))
        if npts:
            P = _as_array(np, geo.pointFloatAttribValuesAsString("P"), npts, 3, "f")

    uv_class = _attrib_class(geo, "uv")
    uv = None
    if nverts and uv_class in ("vertex", "point"):
        attrib = (geo.findVertexAttrib("uv") if uv_class == "vertex"
                  else geo.findPointAttrib("uv"))
        if attrib.dataType() == hou.attribData.Float and attrib.size() >= 2:
            width = attrib.size()
            if uv_class == "vertex":
                uv = _as_array(np, geo.vertexFloatAttribValuesAsString("uv"),
                               nverts, width, "f")[:, :2]
            else:
                uv = _as_array(np, geo.pointFloatAttribValuesAsString("uv"),
                               npts, width, "f")[vpt, :2]

    if converted and len(P):
        P, vpt = _weld_surfaces(np, geo, P, vpt, vpr,
                                float(np.linalg.norm(P.max(axis=0) - P.min(axis=0))))
        npts = len(P)

    hits = hit_map = hit_points = None
    poly_verts = int(np.count_nonzero(vpoly))
    poly_count = int(np.count_nonzero(vpoly.astype(bool) & (vvi == 0)))
    # Every closed face with a fifth corner, without asking each one for its count.
    many = int(np.count_nonzero(vpoly.astype(bool) & (vvi == 4)))
    if many and geo.findVertexAttrib("N") is None and geo.findPointAttrib("N") is None:
        notes.append(f"{many} faces have more than four corners and there are no "
                     "normals: Karma can give them broken reflections on a bevel. A "
                     "Normal SOP (vertex normals) fixes it")
    triangles = poly_verts - 2 * poly_count
    if poly_count and triangles <= model_check.INTERSECT_CAP:
        hits, hit_map, hit_points = _self_hits(np, geo)

    bbox = geo.boundingBox()
    report: dict[str, Any] = {"node_path": node_path, "points": npts,
                              "prims": nprims}
    report.update(model_check.analyze(
        P, vpt, vpr, vvi, vpoly, uv=uv,
        bbox=(list(bbox.minvec()), list(bbox.maxvec())),
        hits=hits, hit_map=hit_map, hit_points=hit_points))
    if poly_count and hits is None and report["polys"] <= model_check.CAP:
        report["skipped"].append(
            f"self_intersections: over {model_check.INTERSECT_CAP:,} triangles")
    curves = int(geo.countPrimType("Poly")) - report["polys"]
    if curves:
        other["curve"] = other.get("curve", 0) + curves
    report["other"] = other
    report["unmeasured_prims"] = unmeasured
    report["converted_prims"] = converted
    if converted:
        notes.append(model_check.converted_sentence(converted))
    if shown_info:
        report["displayed"] = shown_info
    report["notes"] = notes
    if other:
        kinds = ", ".join(f"{v} {k}" for k, v in sorted(other.items()))
        report["skipped"].append(f"only polygons were checked, not {kinds}")
    _name_overlaps(geo, report.get("overlaps"))
    _name_examples(geo, report)
    report["N"] = _attrib_class(geo, "N")
    report["uv"] = uv_class
    report.update(model_check.placement(bbox.minvec(), bbox.maxvec())
                  if nprims or npts else {"size": [0, 0, 0], "min_y": 0,
                                          "origin": [0.5, 0.5, 0.5]})
    report["fracture_ready"], report["fracture_blockers"] = (
        model_check.fracture(report))
    report["issues"] = model_check.issues(report)
    report["clean"] = not report["issues"]
    return report

register_handler("geometry.check_model", _check_model)


###### geometry.get_attribute_info

def _get_attribute_info(
    *,
    node_path: str,
    attrib_name: str,
    attrib_class: str = "point",
) -> dict[str, Any]:
    """Detailed attribute info: type, size, default value."""
    geo = _get_sop_geo(node_path)

    cls = attrib_class.lower()
    finders = {
        "point": geo.findPointAttrib,
        "prim": geo.findPrimAttrib,
        "vertex": geo.findVertexAttrib,
        "detail": geo.findGlobalAttrib,
        "global": geo.findGlobalAttrib,
    }
    finder = finders.get(cls)
    if finder is None:
        raise ValueError(f"Invalid attrib_class: {attrib_class!r}")

    attrib = finder(attrib_name)
    if attrib is None:
        raise hou.OperationFailed(
            f"{attrib_class.title()} attribute '{attrib_name}' "
            f"not found on {node_path}")

    default = attrib.defaultValue()

    return {
        "node_path": node_path,
        "attrib_name": attrib_name,
        "attrib_class": attrib_class,
        "type": attrib.dataType().name(),
        "size": attrib.size(),
        "is_array": attrib.isArrayType(),
        "default_value": _vec_to_list(default),
        "qualifier": attrib.qualifier() if hasattr(attrib, "qualifier") else None,
        "type_name": attrib.dataType().name(),
    }

register_handler("geometry.get_attribute_info", _get_attribute_info)


###### geometry.sample_geometry

def _sample_geometry(
    *,
    node_path: str,
    sample_count: int = 100,
    seed: int = 0,
) -> dict[str, Any]:
    """Smart sampling: get N evenly distributed points from geometry."""
    geo = _get_sop_geo(node_path)

    total = geo.intrinsicValue("pointcount")

    if total == 0:
        return {
            "node_path": node_path,
            "total_points": 0,
            "sample_count": 0,
            "points": [],
        }

    # Determine indices to sample
    actual_count = min(sample_count, total)

    if actual_count >= total:
        # Return all points
        sampled_indices = list(range(total))
    else:
        # Evenly spaced sampling with optional seed for reproducibility
        rng = random.Random(seed)
        step = total / actual_count
        # Start with evenly spaced, then jitter slightly for variety
        sampled_indices = sorted(set(
            min(int(i * step + rng.uniform(0, step * 0.5)), total - 1)
            for i in range(actual_count)
        ))

    # Gather attributes — indexed access keeps the cost O(sample_count)
    point_attrib_names = [a.name() for a in geo.pointAttribs()]

    rows: list[dict[str, Any]] = []
    for idx in sampled_indices:
        pt = geo.point(idx)
        row: dict[str, Any] = {"index": pt.number()}
        for attr_name in point_attrib_names:
            val = pt.attribValue(attr_name)
            row[attr_name] = _vec_to_list(val)
        rows.append(row)

    return {
        "node_path": node_path,
        "total_points": total,
        "sample_count": len(rows),
        "seed": seed,
        "attributes": point_attrib_names,
        "points": rows,
    }

register_handler("geometry.sample_geometry", _sample_geometry)


###### geometry.get_prim_intrinsics

def _get_prim_intrinsics(
    *,
    node_path: str,
    prim_index: int | None = None,
) -> dict[str, Any]:
    """Get intrinsic values for primitives.

    If prim_index is None, return a summary across all primitives.
    Otherwise return intrinsics for the specified primitive.
    """
    geo = _get_sop_geo(node_path)
    total_prims = geo.intrinsicValue("primitivecount")

    if prim_index is not None:
        if prim_index < 0 or prim_index >= total_prims:
            raise hou.OperationFailed(
                f"Prim index {prim_index} out of range "
                f"(0..{total_prims - 1}) on {node_path}")
        prim = geo.prim(prim_index)
        intrinsic_names = prim.intrinsicNames()
        intrinsics: dict[str, Any] = {}
        for name in intrinsic_names:
            val = prim.intrinsicValue(name)
            intrinsics[name] = _vec_to_list(val)

        return {
            "node_path": node_path,
            "prim_index": prim_index,
            "prim_type": prim.type().name(),
            "intrinsics": intrinsics,
        }

    # Summary mode: aggregate intrinsics across (a sample of) the prims.
    # Reading every intrinsic of every prim is O(names * prims) HOM calls
    # — 14+ seconds on a 250k-prim mesh — so cap the statistics sample.
    if total_prims == 0:
        return {
            "node_path": node_path,
            "total_prims": 0,
            "summary": {},
        }

    _SUMMARY_SAMPLE_LIMIT = 1_000
    if total_prims <= _SUMMARY_SAMPLE_LIMIT:
        sample_prims = [geo.prim(i) for i in range(total_prims)]
        sample_note = None
    else:
        step = total_prims / _SUMMARY_SAMPLE_LIMIT
        sample_prims = [
            geo.prim(int(i * step)) for i in range(_SUMMARY_SAMPLE_LIMIT)
        ]
        sample_note = (
            f"statistics sampled from {_SUMMARY_SAMPLE_LIMIT}/{total_prims} prims"
        )

    sample_prim = sample_prims[0]
    intrinsic_names = sample_prim.intrinsicNames()

    summary: dict[str, Any] = {}
    for name in intrinsic_names:
        try:
            first_val = sample_prim.intrinsicValue(name)
            if isinstance(first_val, (int, float)):
                # Compute min/max/avg for numeric intrinsics
                vals = [p.intrinsicValue(name) for p in sample_prims]
                summary[name] = {
                    "min": min(vals),
                    "max": max(vals),
                    "avg": sum(vals) / len(vals),
                    "sample": first_val,
                }
            elif isinstance(first_val, str):
                # Collect unique string values
                unique = set()
                for p in sample_prims:
                    unique.add(p.intrinsicValue(name))
                    if len(unique) > 20:
                        break
                summary[name] = {
                    "unique_values": sorted(unique)[:20],
                    "sample": first_val,
                }
            else:
                summary[name] = {
                    "sample": _vec_to_list(first_val),
                }
        except Exception:
            summary[name] = {"sample": None, "error": "Could not read"}

    result = {
        "node_path": node_path,
        "total_prims": total_prims,
        "intrinsic_names": list(intrinsic_names),
        "summary": summary,
    }
    if sample_note:
        result["summary_note"] = sample_note
    return result

register_handler("geometry.get_prim_intrinsics", _get_prim_intrinsics)


###### geometry.find_nearest_point

def _find_nearest_point(
    *,
    node_path: str,
    position: list[float],
    max_results: int = 1,
) -> dict[str, Any]:
    """Find nearest point(s) to a given position."""
    geo = _get_sop_geo(node_path)

    if len(position) != 3:
        raise ValueError("position must be a list of 3 floats [x, y, z]")

    total = geo.intrinsicValue("pointcount")
    if total == 0:
        return {
            "node_path": node_path,
            "position": position,
            "results": [],
        }

    k = max(max_results, 1)
    flat = geo.pointFloatAttribValues("P")

    try:
        import numpy as np

        coords = np.array(flat, dtype=np.float64).reshape(-1, 3)
        squared = ((coords - np.array(position)) ** 2).sum(axis=1)
        if k >= len(squared):
            top_indices = np.argsort(squared)
        else:
            top_indices = np.argpartition(squared, k)[:k]
            top_indices = top_indices[np.argsort(squared[top_indices])]
        top = [(float(squared[i]) ** 0.5, int(i)) for i in top_indices[:k]]
    except ImportError:
        px, py, pz = position
        distances: list[tuple[float, int]] = []
        for i in range(total):
            dx = flat[i * 3] - px
            dy = flat[i * 3 + 1] - py
            dz = flat[i * 3 + 2] - pz
            distances.append((dx * dx + dy * dy + dz * dz, i))
        distances.sort(key=lambda x: x[0])
        top = [(d**0.5, i) for d, i in distances[:k]]

    results: list[dict[str, Any]] = []
    for dist, idx in top:
        results.append({
            "index": idx,
            "position": list(flat[idx * 3 : idx * 3 + 3]),
            "distance": dist,
        })

    return {
        "node_path": node_path,
        "query_position": position,
        "max_results": max_results,
        "results": results,
    }

register_handler("geometry.find_nearest_point", _find_nearest_point)
