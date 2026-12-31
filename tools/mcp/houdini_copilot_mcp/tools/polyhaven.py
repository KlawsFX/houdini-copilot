"""MCP tools for Poly Haven (polyhaven.com): free CC0 HDRIs, PBR textures and
3D models. Search the catalogue, then import one as real nodes: a dome light,
a MaterialX material, or a model at its real size in metres.
"""

from __future__ import annotations

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp.server import mcp, _get_bridge


@mcp.tool()
async def search_polyhaven(
    ctx: Context,
    kind: str,
    query: str = "",
    categories: str = "",
    limit: int = 10,
) -> dict:
    """Search Poly Haven's free CC0 assets. Returns for each match its id,
    name, categories, tags, a thumbnail URL, the largest resolution, and the
    real size in metres where it has one. Only the Poly Haven catalogue is
    contacted; nothing from the scene is sent. Import one with
    import_polyhaven.

    Args:
        kind: hdris (sky and environment lighting), textures (surface
            materials) or models (props).
        query: Words that must all appear in an asset's name, tags or text,
            for example "rusty metal", "forest", "armchair".
        categories: Comma separated Poly Haven categories, for example
            "outdoor,sunrise-sunset" (hdris), "floor,wood" (textures),
            "furniture" (models).
        limit: Matches to return, 1 to 50.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("polyhaven.search", {
        "kind": kind, "query": query, "categories": categories, "limit": limit})


@mcp.tool()
async def import_polyhaven(
    ctx: Context,
    asset_id: str,
    kind: str = "",
    resolution: str = "2k",
    target_path: str = "",
    assign_to: str = "",
    displacement_scale: float | None = None,
) -> dict:
    """Download a Poly Haven asset into a cache under $HIP/polyhaven (the
    Copilot folder while the hip is unsaved) and build it as nodes. An HDRI
    becomes a Karma dome light (domelight LOP; an envlight when target_path
    is in /obj) with the file set. A texture becomes a materiallibrary LOP
    holding a mtlxstandard_surface with diffuse (sRGB), roughness, metalness,
    AO (multiplied into the colour), OpenGL normal map through mtlxnormalmap
    and a height map through mtlxdisplacement, data maps read raw; it is at
    /materials/<asset_id>. A model becomes a reference LOP to its USD (glTF
    when no USD), turned upright and scaled so it stands in metres on the
    ground; the reply gives its size in metres. Downloads block Houdini for
    their length: ask for 1k or 2k first. The reply lists what was built,
    what was wired, and notes. Playbooks: lighting, materials, set-dressing.

    Args:
        asset_id: Id from search_polyhaven, for example "abandoned_parking".
        kind: hdris, textures or models; read from the asset when empty.
        resolution: 1k, 2k, 4k, 8k; the nearest one below is used when
            the asset lacks it.
        target_path: Network to build in: /stage (default) or a LOP network
            inside it; a LOP node there is wired after; /obj for an HDRI as an
            object light.
        assign_to: Textures only: prim path or pattern (for example
            /world/ground) to bind the material to with an assignmaterial LOP.
        displacement_scale: Textures only: height of the full 0 to 1 map in
            metres; a guess from the tile size when left out.
    """
    bridge = _get_bridge(ctx)
    return await bridge.execute("polyhaven.import_asset", {
        "asset_id": asset_id, "kind": kind, "resolution": resolution,
        "target_path": target_path, "assign_to": assign_to,
        "displacement_scale": displacement_scale})
