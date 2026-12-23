"""Plain-Python helpers for importing a 3D Gaussian splat .ply: read the
header, pick the rotation that stands the scene up, and find where the
ground is. No Houdini needed, so they are tested without it.
"""

from __future__ import annotations

# Built-in
from pathlib import Path

# What a trained 3DGS .ply holds; Houdini's Bake GSplats SOP reads these.
POSITION = ("x", "y", "z")
SPLAT_PROPS = {
    "opacity": ("opacity",),
    "scale": ("scale_0", "scale_1", "scale_2"),
    "rotation": ("rot_0", "rot_1", "rot_2", "rot_3"),
    "colour": ("f_dc_0", "f_dc_1", "f_dc_2"),
}
# Rotation about x, in degrees, that takes each up axis to +y.
UP_ROTATION = {"y": 0.0, "-y": 180.0, "z": -90.0, "-z": 90.0}


def read_ply_header(path: str, max_bytes: int = 65536) -> dict:
    """Format, vertex count and property names of a .ply, from its header only."""
    with open(path, "rb") as handle:
        head = handle.read(max_bytes)
    end = head.find(b"end_header")
    if not head.startswith(b"ply") or end < 0:
        raise ValueError(f"{Path(path).name} is not a .ply file (no ply header)")
    fmt, vertices, props, element = "", 0, [], ""
    for line in head[:end].decode("ascii", "replace").splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "format" and len(words) > 1:
            fmt = words[1]
        elif words[0] == "element" and len(words) > 2:
            element = words[1]
            if element == "vertex":
                vertices = int(words[2])
        elif words[0] == "property" and element == "vertex" and len(words) > 2:
            props.append(words[-1])
    return {"format": fmt, "vertices": vertices, "properties": props}


def describe_splat(header: dict) -> dict:
    """Is this a trained splat, and what is missing from it."""
    have = set(header["properties"])
    missing_position = [p for p in POSITION if p not in have]
    found = {kind: all(p in have for p in names) for kind, names in SPLAT_PROPS.items()}
    sh_rest = sum(1 for p in header["properties"] if p.startswith("f_rest_"))
    return {"has_position": not missing_position, "is_gsplat": not missing_position
            and found["scale"] and found["rotation"] and found["opacity"],
            "parts": found, "sh_coefficients": sh_rest,
            "missing": [kind for kind, ok in found.items() if not ok]}


def up_rotation(up_axis: str) -> float:
    key = str(up_axis).strip().lower().replace("+", "")
    if key not in UP_ROTATION:
        raise ValueError(f"up_axis must be one of {sorted(UP_ROTATION)}, got {up_axis!r}")
    return UP_ROTATION[key]


def _percentile(sorted_values: list[float], percent: float) -> float:
    if not sorted_values:
        return 0.0
    rank = max(0.0, min(100.0, percent)) / 100.0 * (len(sorted_values) - 1)
    low = int(rank)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (rank - low)


def placement(xs, ys, zs, ground_percentile: float = 1.0, center: bool = True) -> dict:
    """The shift that puts the ground at y = 0 and the middle at x = z = 0.

    The ground is a low percentile of the heights, not the lowest splat: a
    trained splat always carries stray floaters under the floor. The middle
    is the median, which stray splats also do not pull.
    """
    if not len(ys):
        return {"shift": [0.0, 0.0, 0.0], "ground": 0.0, "centre": [0.0, 0.0]}
    ground = _percentile(sorted(ys), ground_percentile)
    cx = _percentile(sorted(xs), 50.0) if center else 0.0
    cz = _percentile(sorted(zs), 50.0) if center else 0.0
    return {"shift": [-cx, -ground, -cz], "ground": ground, "centre": [cx, cz]}


def size_notes(size, scale_given: bool) -> list[str]:
    """Plain remarks when the extent does not look like metres."""
    notes = []
    longest = max(size) if size else 0.0
    if longest <= 0:
        return ["The splat has no extent."]
    if not scale_given and (longest > 200 or longest < 0.5):
        notes.append(
            f"The longest side is {longest:.2f} m. A reconstruction has no true size; "
            "set `scale` (metres per splat unit) from something you know, such as a door "
            "at 2.0 m, and import again.")
    return notes
