"""Faults of a simulation that a still picture hides: fields cut off by their
grid, matter stacked against a wall, velocity that flips from voxel to voxel.

numpy only; reading Houdini geometry is in realism_handlers.
"""

from __future__ import annotations

import numpy

EDGE_FILL = 0.1         # a face voxel holds something: over this share of the max
EDGE_SHARE = 0.1        # of the face, before the field counts as cut there
WALL_SLAB = 0.005       # of the box, the layer against a side
WALL_SHARE = 0.02       # of all points in that layer, before it is told
STEP = 0.02             # a change between voxels, of the fastest speed, that counts
FLIPPING = 0.25         # of the moving voxels: boxy streaks are likely


def faces(values) -> dict:
    """The six outer layers of a z, y, x array, by the side they face."""
    return {"-x": values[:, :, 0], "+x": values[:, :, -1],
            "-y": values[:, 0, :], "+y": values[:, -1, :],
            "-z": values[0, :, :], "+z": values[-1, :, :]}


def cut_faces(layers: dict, top: float) -> dict:
    """{side: share of that face} where a field still holds a lot in the
    outermost layer of its grid: it is cut there. `layers` from faces()."""
    if not top > 0:
        return {}
    found = {}
    for side, layer in layers.items():
        share = float((numpy.asarray(layer) > EDGE_FILL * top).mean())
        if share > EDGE_SHARE:
            found[side] = round(share, 2)
    return found


def walls(points) -> dict:
    """{side: share of the points} pressed flat against a side of their own
    box, as water against the wall of its domain. Top and bottom are left out:
    a floor and a calm surface are flat by nature."""
    points = numpy.asarray(points)
    if len(points) < 500:
        return {}
    low, high = points.min(axis=0), points.max(axis=0)
    found = {}
    for axis, letter in ((0, "x"), (2, "z")):
        size = high[axis] - low[axis]
        if size <= 0:
            continue
        for side, near in (("-", points[:, axis] < low[axis] + WALL_SLAB * size),
                           ("+", points[:, axis] > high[axis] - WALL_SLAB * size)):
            share = float(near.mean())
            if share > WALL_SHARE:
                found[side + letter] = round(share, 3)
    return found


def flipping(parts: list) -> float | None:
    """Of the places where a velocity (three z, y, x arrays) changes from voxel
    to voxel, the share where it turns back on the next one: near 0 in a smooth
    flow, high for the checkered noise that renders as boxy streaks. None when
    there is too little motion to say."""
    top = max((float(numpy.abs(part).max()) for part in parts if part.size), default=0.0)
    if not top > 0:
        return None
    back = moving = 0
    for part in parts:
        for axis in range(3):
            if part.shape[axis] < 3:
                continue
            change = numpy.diff(part, axis=axis)
            first = change.take(range(change.shape[axis] - 1), axis=axis)
            second = change.take(range(1, change.shape[axis]), axis=axis)
            big, next_big = numpy.abs(first) > STEP * top, numpy.abs(second) > STEP * top
            moving += int((big | next_big).sum())
            back += int((big & next_big & (first * second < 0)).sum())
    return round(back / moving, 3) if moving > 1000 else None
