"""What a scatter measures like: how dense, how evenly spaced, what sizes,
which variants, which way the copies face and lean, and how they sit on the
ground.

A report, not a verdict. A beginner's scatter is one asset, one size, evenly
spaced, upright and facing one way, and each of those shows here as a number
(playbook set-dressing). An orchard or a car park is all of that on purpose,
so the notes state what was found and the caller judges.

Pure Python: the handler (realism_handlers) reads the copies, this reads the
lists. Everything is in scene units, metres.
"""

from __future__ import annotations

import math
from collections import Counter

NEIGHBOUR_CAP = 20_000     # copies whose nearest neighbour is looked for
BAND = 2.0                 # a size band runs from s to BAND * s


def hull(flat: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The convex outline of points on the ground, counter-clockwise."""
    pts = sorted(set(flat))
    if len(pts) < 3:
        return pts

    def half(points):
        ring: list[tuple[float, float]] = []
        for p in points:
            while len(ring) >= 2 and ((ring[-1][0] - ring[-2][0]) * (p[1] - ring[-2][1])
                                      - (ring[-1][1] - ring[-2][1]) * (p[0] - ring[-2][0])) <= 0:
                ring.pop()
            ring.append(p)
        return ring[:-1]

    return half(pts) + half(pts[::-1])


def area(ring: list[tuple[float, float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(ring, ring[1:] + ring[:1]))) / 2.0


def nearest(flat: list[tuple[float, float]]) -> list[tuple[float, int]]:
    """For each point, the distance to its nearest other point and which one
    that is ((inf, -1) for a point alone)."""
    count = len(flat)
    if count < 2:
        return [(math.inf, -1)] * count
    xs, zs = [p[0] for p in flat], [p[1] for p in flat]
    wide = max(max(xs) - min(xs), max(zs) - min(zs), 1e-9)
    cell = wide / max(1.0, math.sqrt(count))
    x0, z0 = min(xs), min(zs)
    grid: dict[tuple[int, int], list[int]] = {}
    for index, (x, z) in enumerate(flat):
        grid.setdefault((int((x - x0) / cell), int((z - z0) / cell)), []).append(index)
    reach = int(wide / cell) + 2
    found = []
    for index, (x, z) in enumerate(flat):
        cx, cz = int((x - x0) / cell), int((z - z0) / cell)
        best, who, ring = math.inf, -1, 0
        # Rings of cells outward, until the best found cannot be beaten.
        while ring <= reach and (who < 0 or (ring - 1) * cell <= best):
            for i in range(cx - ring, cx + ring + 1):
                for j in range(cz - ring, cz + ring + 1):
                    if max(abs(i - cx), abs(j - cz)) != ring:
                        continue
                    for other in grid.get((i, j), ()):
                        if other != index:
                            d = math.hypot(flat[other][0] - x, flat[other][1] - z)
                            if d < best:
                                best, who = d, other
            ring += 1
        found.append((best, who))
    return found


def _quantile(ordered: list[float], share: float) -> float:
    return ordered[min(len(ordered) - 1, max(0, int(share * (len(ordered) - 1) + 0.5)))]


def _r(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def report(points, sizes=None, variants=None, yaws=None, leans=None, radii=None,
           offsets=None, size_unit: str = "m") -> dict:
    """Measure a scatter.

    points: (x, y, z) per copy. sizes: its largest extent in metres, or its
    `pscale` when the copies are bare points (`size_unit` says which).
    variants: a label per copy. yaws, leans: its turn about up and its tilt
    from up, in degrees. radii: half its footprint, in metres. offsets: how
    far its base is above the ground (below is negative), None where no
    ground lies under it. Any of the lists may be None: that part is then
    left out.

    In `ground`: `floating` and `sunk` are the shares whose base is clear of
    the ground, or under it, by more than a fiftieth of their size (5 mm at
    least); `buried` the share under it by more than a quarter."""
    count = len(points)
    rep: dict = {"count": count, "notes": []}
    notes: list[str] = rep["notes"]
    if count == 0:
        notes.append("no copies")
        return rep
    flat = [(float(p[0]), float(p[2])) for p in points]
    ring = hull(flat)
    ground = area(ring) if len(ring) >= 3 else 0.0
    if ground > 0.0:
        rep["area_m2"] = _r(ground, 2)
        rep["per_m2"] = _r(count / ground, 4)

    if count >= 2:
        near = nearest(flat[:NEIGHBOUR_CAP])
        gaps = sorted(d for d, _ in near if d < math.inf)
        if gaps:
            spacing = {"median": _r(_quantile(gaps, 0.5)), "closest": _r(gaps[0])}
            if ground > 0.0 and len(gaps) >= 10:
                # Clark and Evans: the mean gap over what a random scatter of
                # this density would give. 1 random, under 1 clumped, towards
                # 2.15 a perfect grid.
                expected = 0.5 / math.sqrt(len(gaps) / ground)
                spacing["evenness"] = _r(sum(gaps) / len(gaps) / expected, 2)
                if spacing["evenness"] >= 1.4:
                    notes.append(f"evenly spaced (evenness {spacing['evenness']:g}; 1 is "
                                 "random, under 1 clumped): natural things gather")
            rep["spacing"] = spacing
        if variants is not None and len(set(variants)) > 1:
            pairs = [(variants[i], variants[j]) for i, (_, j) in enumerate(near) if j >= 0]
            shares = Counter(variants)
            chance = sum((n / count) ** 2 for n in shares.values())
            same = sum(1 for a, b in pairs if a == b) / max(1, len(pairs))
            rep["same_variant_neighbours"] = {"share": _r(same), "by_chance": _r(chance)}
            if len(pairs) >= 30 and same > chance + 0.25:
                notes.append(f"{same:.0%} of copies stand next to the same variant "
                             f"({chance:.0%} by chance): the variants sit in blocks")
        if radii is not None:
            hits = sum(1 for i, (d, j) in enumerate(near)
                       if j >= 0 and d < 0.5 * (radii[i] + radii[j]))
            rep["overlapping"] = _r(hits / len(near))
            if hits:
                notes.append(f"{hits / len(near):.0%} of copies stand inside their nearest "
                             "neighbour (centres closer than half their two radii)")

    if sizes:
        ordered = sorted(float(s) for s in sizes)
        low, high = ordered[0], ordered[-1]
        spread = high / low if low > 0 else None
        bands: dict[str, int] = {}
        if low > 0:
            for size in ordered:
                step = int(math.log(size / low, BAND) + 1e-9)
                edge = low * BAND ** step
                key = f"{edge:.3g} to {edge * BAND:.3g}"
                bands[key] = bands.get(key, 0) + 1
        rep["sizes"] = {"unit": size_unit, "smallest": _r(low), "median": _r(_quantile(ordered, 0.5)),
                        "largest": _r(high), "spread": _r(spread, 2) if spread else None,
                        "bands": bands}
        if count >= 5 and spread is not None:
            if spread < 1.02:
                notes.append("every copy is the same size")
            elif spread < 1.5:
                notes.append(f"sizes differ by only {spread:.2g} times from smallest to "
                             "largest: one size class")

    if variants is not None:
        shares = Counter(variants)
        rep["variants"] = {"kinds": len(shares),
                           "shares": {str(k): _r(n / count) for k, n in shares.most_common(8)}}
        if len(shares) == 1 and count >= 5:
            notes.append("one variant: every copy is the same asset")

    if yaws and count >= 5:
        # The length of the mean direction: 1 when all face one way.
        sx = sum(math.cos(math.radians(y)) for y in yaws) / len(yaws)
        sz = sum(math.sin(math.radians(y)) for y in yaws) / len(yaws)
        rep["facing_one_way"] = _r(math.hypot(sx, sz), 2)
        if rep["facing_one_way"] > 0.95:
            notes.append("the copies all face the same way")
    if leans:
        ordered = sorted(float(a) for a in leans)
        upright = sum(1 for a in ordered if a < 0.5) / len(ordered)
        rep["lean"] = {"median": _r(_quantile(ordered, 0.5), 1), "most": _r(ordered[-1], 1),
                       "upright": _r(upright)}
        if upright > 0.98 and count >= 5:
            notes.append("every copy stands exactly upright")

    if offsets is not None:
        known = [(float(o), float(sizes[i]) if sizes and size_unit == "m" else 0.0)
                 for i, o in enumerate(offsets) if o is not None]
        if known:
            # Clear of the ground by more than a fiftieth of its size (5 mm
            # at least), or under it by as much.
            up = sum(1 for o, s in known if o > max(0.005, 0.02 * s)) / len(known)
            down = sum(1 for o, s in known if o < -max(0.005, 0.02 * s)) / len(known)
            deep = sum(1 for o, s in known if s > 0.0 and o < -0.25 * s) / len(known)
            heights = sorted(o for o, _ in known)
            rep["ground"] = {"measured": len(known), "floating": _r(up), "sunk": _r(down),
                             "buried": _r(deep),
                             "highest": _r(heights[-1]), "lowest": _r(heights[0]),
                             "median": _r(_quantile(heights, 0.5))}
            if up > 0.0:
                notes.append(f"{up:.0%} of copies float above the ground, the highest by "
                             f"{heights[-1]:.3g} m")
            if deep > 0.0:
                notes.append(f"{deep:.0%} of copies are buried by more than a quarter of "
                             f"their size, the deepest by {-heights[0]:.3g} m")
        else:
            notes.append("no ground lies under the copies that were tested")
    return rep
