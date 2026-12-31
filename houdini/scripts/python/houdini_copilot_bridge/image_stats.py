"""What a picture measures like: its exposure, its colour and where the light
sits in the frame, and how two pictures differ (a reference photo and a
capture or render of the scene).

A report, not a verdict. A darker or cooler capture may be what the brief
asks for, so the notes state what stands out and the caller judges.

Pure Python: the handler (reference_handlers) reads and shrinks the files,
this reads the rows. A row is a list of (r, g, b) tuples, or None where there
is no picture (a transparent pixel); rows run from the top of the frame.
Colours are 0 to 1 and are display-referred sRGB (8-bit files) or linear
(EXR, HDR), as `linear` says. All luminance here is linear relative
luminance (Rec. 709 weights), where 1.0 is display white and 0.18 is mid grey.
"""

from __future__ import annotations

import colorsys
import math

GREY = 0.18               # mid grey, linear
BLACK = 0.0024            # linear luminance at or under which a pixel is clipped black
WHITE = 0.973             # a channel at or over this (linear) is clipped white
FLOOR = 0.001             # darkest luminance a contrast in stops is measured from
STOPS = 0.5               # a difference this size, in stops, is worth a note
BANDS = 12                # horizontal bands for the row profile
CELLS = ("top-left", "top", "top-right", "left", "middle", "right",
         "bottom-left", "bottom", "bottom-right")
WEIGHTS = (0.2126, 0.7152, 0.0722)


def to_linear(value: float) -> float:
    """sRGB encoded 0 to 1 to linear."""
    if value <= 0.04045:
        return max(value, 0.0) / 12.92
    return ((min(value, 1.0) + 0.055) / 1.055) ** 2.4


def to_srgb(value: float) -> float:
    """Linear to sRGB encoded, clamped to 0 to 1."""
    value = min(max(value, 0.0), 1.0)
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def stops(value: float, base: float = GREY) -> float:
    return math.log2(max(value, 1e-6) / base)


def percentile(sorted_values: list[float], fraction: float) -> float:
    """The value at `fraction` (0 to 1) of an ascending list."""
    if not sorted_values:
        return 0.0
    spot = fraction * (len(sorted_values) - 1)
    low = int(math.floor(spot))
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (spot - low)


def hexcode(rgb) -> str:
    return "#" + "".join(f"{round(min(max(c, 0.0), 1.0) * 255):02x}" for c in rgb)


HUES = ((0, "red"), (30, "orange"), (60, "yellow"), (120, "green"), (180, "cyan"),
        (240, "blue"), (280, "purple"), (330, "pink"), (360, "red"))


def _hue_name(degrees: float) -> str:
    return min(HUES, key=lambda h: abs(h[0] - degrees))[1]


def measure(rows: list[list], linear: bool = False) -> dict:
    """The numbers for one picture."""
    height = len(rows)
    width = max((len(r) for r in rows), default=0)
    pixels = []                  # (row, col, linear rgb, luminance)
    for y, row in enumerate(rows):
        for x, px in enumerate(row):
            if px is None:
                continue
            rgb = tuple(px) if linear else tuple(to_linear(c) for c in px)
            pixels.append((y, x, rgb, sum(w * c for w, c in zip(WEIGHTS, rgb))))
    total = height * width
    if not pixels:
        return {"covered": 0.0, "notes": ["no pixels to measure"]}
    count = len(pixels)
    lums = sorted(p[3] for p in pixels)
    p1, p5, p50, p95, p99 = (percentile(lums, f) for f in (0.01, 0.05, 0.5, 0.95, 0.99))
    mean = sum(lums) / count
    mean_rgb = tuple(sum(p[2][i] for p in pixels) / count for i in range(3))
    black = sum(1 for v in lums if v <= BLACK) / count
    white = sum(1 for p in pixels if max(p[2]) >= WHITE) / count

    # colour, read in the encoded space the eye sees
    encoded = [tuple(to_srgb(c) for c in p[2]) for p in pixels]
    sat_sum = sat_n = 0
    vx = vy = 0.0
    for rgb in encoded:
        h, s, v = colorsys.rgb_to_hsv(*rgb)
        if v > 0.04:
            sat_sum += s
            sat_n += 1
            vx += math.cos(h * math.tau) * s * v
            vy += math.sin(h * math.tau) * s * v
    saturation = sat_sum / sat_n if sat_n else 0.0
    hue = math.degrees(math.atan2(vy, vx)) % 360 if (vx or vy) else None
    bins: dict[tuple, list] = {}
    for rgb in encoded:
        bins.setdefault(tuple(min(int(c * 4), 3) for c in rgb), []).append(rgb)
    colours = []
    for members in sorted(bins.values(), key=len, reverse=True)[:4]:
        mid = tuple(sum(m[i] for m in members) / len(members) for i in range(3))
        colours.append({"hex": hexcode(mid), "share": round(len(members) / count, 3)})

    # where the light sits
    cells = [[0.0, 0] for _ in range(9)]
    rows3 = [[], [], []]
    bands = [[0.0, 0] for _ in range(BANDS)]
    for y, x, _, lum in pixels:
        r3, c3 = min(y * 3 // height, 2), min(x * 3 // width, 2)
        cells[r3 * 3 + c3][0] += lum
        cells[r3 * 3 + c3][1] += 1
        rows3[r3].append(lum)
        band = min(y * BANDS // height, BANDS - 1)
        bands[band][0] += lum
        bands[band][1] += 1
    best = max(range(9), key=lambda i: cells[i][0])
    thirds = []
    for part in rows3:
        part.sort()
        thirds.append({
            "mean": round(sum(part) / len(part), 4) if part else None,
            "range_stops": round(math.log2(max(percentile(part, 0.95), FLOOR)
                                           / max(percentile(part, 0.05), FLOOR)), 1)
            if part else None})
    steps = []
    levels = [stops(b[0] / b[1], 1.0) if b[1] else None for b in bands]
    for i in range(BANDS - 1):
        if levels[i] is not None and levels[i + 1] is not None:
            steps.append((levels[i + 1] - levels[i], i))
    out = {
        "covered": round(count / total, 3),
        "luminance": {"mean": round(mean, 4), "p1": round(p1, 4), "p50": round(p50, 4),
                      "p99": round(p99, 4)},
        "key_stops": round(stops(p50), 2),
        "contrast_stops": round(math.log2(max(p99, FLOOR) / max(p1, FLOOR)), 1),
        "clipped": {"black": round(black, 3), "white": round(white, 3)},
        "colour": {"mean": hexcode(tuple(to_srgb(c) for c in mean_rgb)),
                   "saturation": round(saturation, 3),
                   "hue": round(hue) if hue is not None else None,
                   "warmth_stops": round(math.log2(max(mean_rgb[0], 1e-6)
                                                   / max(mean_rgb[2], 1e-6)), 2),
                   "dominant": colours},
        "layout": {"brightest": CELLS[best],
                   "brightest_share": round(cells[best][0] / max(sum(c[0] for c in cells), 1e-9), 3),
                   "thirds": dict(zip(("top", "middle", "bottom"), thirds))},
    }
    if steps:
        big = max(steps, key=lambda s: abs(s[0]))
        if abs(big[0]) >= 1.0:
            out["layout"]["biggest_row_step"] = {
                "at": round((big[1] + 1) / BANDS, 2), "stops": round(big[0], 1)}
    out["notes"] = _notes(out)
    return out


def _notes(one: dict) -> list[str]:
    said = []
    clip = one["clipped"]
    if clip["white"] >= 0.02:
        said.append(f"{clip['white']:.0%} of pixels are clipped white")
    if clip["black"] >= 0.02:
        said.append(f"{clip['black']:.0%} of pixels are clipped black")
    key = one["key_stops"]
    if abs(key) >= 2.0:
        said.append(f"the median sits {abs(key):.1f} stops {'above' if key > 0 else 'below'} 18% grey")
    if one["contrast_stops"] < 4.0:
        said.append(f"p1 to p99 spans only {one['contrast_stops']} stops")
    if one["covered"] < 0.98:
        said.append(f"only {one['covered']:.0%} of the frame is covered (the rest is transparent "
                    "and left out)")
    return said


def _mean_hue_gap(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return (b - a + 180) % 360 - 180


def compare(ref: dict, other: dict) -> dict:
    """How `other` differs from `ref`, as numbers (other minus ref) and notes."""
    if "luminance" not in ref or "luminance" not in other:
        return {"notes": ["one of the pictures has no pixels to compare"]}
    la, lb = ref["luminance"], other["luminance"]
    ca, cb = ref["colour"], other["colour"]
    ya, yb = ref["layout"], other["layout"]
    diff = {
        "median_stops": round(stops(lb["p50"], max(la["p50"], 1e-6)), 2),
        "mean_stops": round(stops(lb["mean"], max(la["mean"], 1e-6)), 2),
        "p1_stops": round(stops(max(lb["p1"], FLOOR), max(la["p1"], FLOOR)), 2),
        "p99_stops": round(stops(lb["p99"], max(la["p99"], 1e-6)), 2),
        "contrast_stops": round(other["contrast_stops"] - ref["contrast_stops"], 1),
        "clipped_white": round(other["clipped"]["white"] - ref["clipped"]["white"], 3),
        "clipped_black": round(other["clipped"]["black"] - ref["clipped"]["black"], 3),
        "saturation": round(cb["saturation"] - ca["saturation"], 3),
        "warmth_stops": round(cb["warmth_stops"] - ca["warmth_stops"], 2),
        "hue_degrees": None if _mean_hue_gap(ca["hue"], cb["hue"]) is None
        else round(_mean_hue_gap(ca["hue"], cb["hue"])),
        "thirds_stops": {k: None if not (ya["thirds"][k]["mean"] and yb["thirds"][k]["mean"])
                         else round(stops(yb["thirds"][k]["mean"], ya["thirds"][k]["mean"]), 2)
                         for k in ("top", "middle", "bottom")},
        "brightest": [ya["brightest"], yb["brightest"]],
    }
    said = []
    m = diff["median_stops"]
    if abs(m) >= STOPS:
        said.append(f"the other picture is {abs(m):.1f} stops {'brighter' if m > 0 else 'darker'} "
                    "than the reference (median)")
    if abs(diff["p99_stops"]) >= 1.0 and abs(diff["p99_stops"] - m) >= STOPS:
        said.append(f"its highlights (p99) are {abs(diff['p99_stops']):.1f} stops "
                    f"{'brighter' if diff['p99_stops'] > 0 else 'darker'}")
    if abs(diff["contrast_stops"]) >= 1.0:
        said.append(f"its p1 to p99 range is {abs(diff['contrast_stops']):.1f} stops "
                    f"{'wider' if diff['contrast_stops'] > 0 else 'narrower'}")
    for name in ("white", "black"):
        if abs(diff[f"clipped_{name}"]) >= 0.03:
            said.append(f"clipped {name} is {other['clipped'][name]:.0%} against "
                        f"{ref['clipped'][name]:.0%}")
    w = diff["warmth_stops"]
    if abs(w) >= 0.15:
        said.append(f"it is {'warmer' if w > 0 else 'cooler'} by {abs(w):.2f} stops of "
                    "red against blue")
    if abs(diff["saturation"]) >= 0.08:
        said.append(f"mean saturation is {cb['saturation']:.2f} against {ca['saturation']:.2f}")
    gap = diff["hue_degrees"]
    if gap is not None and abs(gap) >= 25 and min(ca["saturation"], cb["saturation"]) >= 0.1:
        said.append(f"the mean hue turns by {abs(gap)} degrees "
                    f"({_hue_name(ca['hue'])} to {_hue_name(cb['hue'])})")
    for k, v in diff["thirds_stops"].items():
        if v is not None and abs(v - m) >= 1.0:
            said.append(f"the {k} third is {abs(v):.1f} stops "
                        f"{'brighter' if v > 0 else 'darker'}, against {abs(m):.1f} for the "
                        "frame")
    if ya["brightest"] != yb["brightest"]:
        said.append(f"the brightest part is {ya['brightest']} in the reference and "
                    f"{yb['brightest']} in the other")
    diff["notes"] = said
    return diff


def report(ref_rows: list[list], ref_linear: bool = False,
           other_rows: list[list] | None = None, other_linear: bool = False) -> dict:
    """The reference's numbers and, given a second picture, its numbers and
    the differences."""
    out = {"reference": measure(ref_rows, ref_linear)}
    notes = []
    if other_rows is not None:
        out["other"] = measure(other_rows, other_linear)
        out["difference"] = compare(out["reference"], out["other"])
        notes.append("differences are other minus reference")
        notes.extend(out["difference"].pop("notes"))
    if "luminance" in out["reference"]:
        notes[:0] = [f"reference: {n}" for n in out["reference"].pop("notes")]
        if "other" in out and "notes" in out["other"]:
            notes.extend(f"other: {n}" for n in out["other"].pop("notes"))
    return {**out, "notes": notes}
