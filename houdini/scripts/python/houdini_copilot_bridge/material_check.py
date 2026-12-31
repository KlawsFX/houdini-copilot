"""What can be said about a material from its numbers and its wiring.

A report, not a verdict: each note states what was found and the measured
figure it was held against, and the caller decides. A stylised look breaks
every one of these on purpose.

Where the figures come from (base colours are linear Rec.709, which is what
Karma's default working space takes unchanged):

- Non-metals reflect between about 0.02 (charcoal: Unreal's Physically Based
  Materials page and the Physically Based database, physicallybased.info)
  and 0.9 (fresh snow: 0.81 Unreal, 0.85 Physically Based, 0.80 to 0.90
  Lagarde 2011). The authoring ranges of Adobe's PBR Guide and Unity's
  material validator, 50 to 240 or 243 in 8-bit sRGB, are 0.03 to 0.9.
- Clean metals reflect 0.4 to 1.0: titanium 0.41 and iron 0.51 at the dark
  end in Physically Based, silver 0.98 at the bright end. Adobe's range for
  metals is 180 to 255 sRGB, about 0.46 to 1.0.
- Metalness is 0 or 1 on a pure surface; values between belong to a mask
  that blends metal with rust, dust or paint (Unreal, Adobe).
- No source gives a measured roughness per material, so none is judged.

Pure Python: the handler (lops_handlers) reads the stage, this reads the
result.
"""

from __future__ import annotations

NONMETAL_DARK = 0.02       # charcoal
NONMETAL_BRIGHT = 0.9      # fresh snow
METAL_DARK = 0.4           # titanium, the darkest clean metal measured
DISPLACE_SHARE = 0.1       # of the smallest thing it is on
# Standard Surface's own defaults: a material still at these was not set up.
DEFAULTS = {"base_color": (0.8, 0.8, 0.8), "metalness": 0.0, "roughness": 0.2, "ior": 1.5}
COLOR_INPUTS = ("base_color", "diffuseColor", "specular_color", "coat_color", "emission_color",
                "subsurface_color", "transmission_color", "sheen_color", "emissiveColor")
DATA_INPUTS = ("specular_roughness", "roughness", "metalness", "metallic", "normal",
               "coat_normal", "coat_roughness", "displacement", "opacity", "specular_IOR",
               "transmission", "subsurface", "coat", "base", "specular")
EIGHT_BIT = (".jpg", ".jpeg", ".png", ".tga", ".bmp", ".gif")
LINEAR_SPACES = ("raw", "lin_rec709", "acescg", "lin_displayp3", "lin_srgb", "linear", "data")


def luminance(colour) -> float:
    r, g, b = (float(c) for c in colour[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _constant(found: dict, name: str):
    """A value that is one number or colour over the whole surface, or None
    when something drives it."""
    value = (found.get("values") or {}).get(name)
    return None if isinstance(value, str) or value is None else value


def notes(found: dict) -> list[str]:
    """What stands out in one material, as the handler read it:

    values: base_color, metalness, roughness, ior and transmission, each a
        number or colour, or "driven" when a texture or network feeds it.
    defaults: which of them were never set.
    varies: True when a normal map, bump or displacement is wired in.
    textures: {input, file, colorspace, colour (a colour signature),
        found (on disk; None when it cannot be told)} per file texture.
    displacement: {scale, style ("true", "bump", "off" or None), smallest
        (size of the smallest prim it is bound to, or None)} when a
        displacement shader is driven.
    without_uvs: bound geometry with no st primvar, when a file texture is
        read through UVs."""
    said = []
    values = found.get("values") or {}
    defaults = set(found.get("defaults") or ())
    colour, metal = _constant(found, "base_color"), _constant(found, "metalness")
    rough = _constant(found, "roughness")
    clear = (_constant(found, "transmission") or 0.0) > 0.0 or values.get("transmission") == "driven"

    if values and {"base_color", "roughness"} <= defaults:
        said.append("base colour and roughness were never set: the defaults, grey "
                    f"{DEFAULTS['base_color'][0]:g} and roughness {DEFAULTS['roughness']:g}")
    elif colour is not None and rough is not None and not found.get("varies") and not clear:
        said.append("one colour and one roughness, no normal map, bump or displacement: "
                    "nothing varies across the surface")
    if metal is not None and 0.01 < metal < 0.99:
        said.append(f"metalness {metal:g}: a pure surface is 0 or 1, in between only "
                    "where a mask blends metal with rust, dust or paint")
    if colour is not None and "base_color" not in defaults and not clear:
        light, top = luminance(colour), max(float(c) for c in colour[:3])
        if metal is not None and metal >= 0.99:
            if light < METAL_DARK:
                said.append(f"base colour {_rgb(colour)} on a metal: measured clean metals "
                            f"reflect {METAL_DARK:g} to 1.0 (titanium 0.41, iron 0.51, "
                            "aluminium 0.92)")
        elif metal is not None and metal <= 0.01:
            if light < NONMETAL_DARK:
                said.append(f"base colour {_rgb(colour)}: darker than charcoal, the darkest "
                            f"common non-metal measured ({NONMETAL_DARK:g})")
            elif top > NONMETAL_BRIGHT:
                said.append(f"base colour {_rgb(colour)}: brighter than fresh snow, the "
                            f"brightest non-metal measured (0.8 to {NONMETAL_BRIGHT:g})")

    for texture in found.get("textures") or ():
        name = str(texture.get("file") or "")
        short = name.replace("\\", "/").rsplit("/", 1)[-1]
        space = str(texture.get("colorspace") or "").lower()
        feeds = texture.get("input") or ""
        if texture.get("found") is False:
            said.append(f"texture not found on disk: {name} (into {feeds})")
        if texture.get("colour") and space.startswith("srgb") and feeds in DATA_INPUTS:
            said.append(f"{short} is read as sRGB colour and feeds {feeds}: roughness, "
                        "metalness, height and normal maps are data, not colour")
        if (texture.get("colour") and space in LINEAR_SPACES and feeds in COLOR_INPUTS
                and name.lower().endswith(EIGHT_BIT)):
            said.append(f"{short} is an 8-bit colour file read as {texture['colorspace']} "
                        f"into {feeds}: such files are sRGB, read as linear they wash out")

    displaced = found.get("displacement")
    if displaced:
        style, scale, smallest = (displaced.get(k) for k in ("style", "scale", "smallest"))
        if style == "bump":
            said.append("displacement renders as bump (Displacement Style on the Karma "
                        "render settings): the outline stays smooth")
        elif style == "off":
            said.append("the displacement shader is disabled in the Karma render settings")
        if scale is not None and smallest and abs(scale) > DISPLACE_SHARE * smallest:
            said.append(f"displacement scale {scale:g} on geometry {smallest:g} across: the "
                        "scale is in scene units, a map of 0 to 1 moves the surface that far")
    bare = found.get("without_uvs") or ()
    if bare:
        count = found.get("without_uvs_count") or len(bare)
        said.append(f"{count} bound prim(s) have no st primvar (UVs), such as {bare[0]}: "
                    "a file texture shows as one colour there")
    return said


def _rgb(colour) -> str:
    return "(" + ", ".join(f"{float(c):.3g}" for c in colour[:3]) + ")"
