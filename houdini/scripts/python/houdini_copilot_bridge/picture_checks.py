"""Measured checks across rendered pictures: pops and flicker over a frame
sequence, and whether several shots belong together.

Pure Python on numbers already read from the files (picture_check_handlers).
A frame here is a list of COLUMNS * ROWS blocks, each (r, g, b) in the 0-255
levels a screen shows.
"""

from __future__ import annotations

import math

COLUMNS, ROWS = 48, 27
POP = 2.0               # levels of 255 worse than the approved version
POP_ALONE = 12.0        # with nothing to compare with: sparks jump by themselves
MOST = 8                # worst places listed
STOPS = 0.58            # light this far apart between shots (1.5 times) is told
BLACK_LEVELS = 3.0
CHROMA = 0.15


# ------------------------------------------------------------------- sequences

def pop(before: list, frame: list, after: list) -> list[float]:
    """Per block: how far the frame is from both neighbours, beyond the
    difference the neighbours have between themselves (that is motion)."""
    return [max(0.0, max(abs(b - (a + c) / 2) - 0.5 * abs(c - a)
                         for a, b, c in zip(first, middle, last)))
            for first, middle, last in zip(before, frame, after)]


def _pop_at(frames: dict, number: int) -> list[float] | None:
    three = [frames.get(number + step) for step in (-1, 0, 1)]
    return None if any(f is None for f in three) else pop(*three)


def pops(frames: dict, approved: dict | None = None) -> dict:
    """The worst one-frame jumps as [levels, frame, column, row]. With an
    approved version only what is worse than in it counts."""
    worst, means, others = [], [], []
    for number in sorted(frames):
        mine = _pop_at(frames, number)
        if mine is None:
            continue
        level = mine
        if approved is not None:
            theirs = _pop_at(approved, number)
            if theirs is None:
                continue
            level = [a - b for a, b in zip(mine, theirs)]
            others.append(sum(theirs) / len(theirs))
        means.append(sum(mine) / len(mine))
        block = max(range(len(level)), key=level.__getitem__)
        if level[block] >= (POP if approved is not None else POP_ALONE):
            worst.append([round(level[block], 1), number,
                          block % COLUMNS, block // COLUMNS])
    report = {"compared": len(means),
              "pops": sorted(worst, reverse=True)[:MOST],
              "frames_with_pops": len(worst),
              "mean_pop": round(sum(means) / len(means), 3) if means else 0.0}
    if others:
        report["approved_mean_pop"] = round(sum(others) / len(others), 3)
    return report


def oddities(frames: dict, wanted: list[int]) -> dict:
    """Missing, black and repeated frames."""
    found = {
        "missing": [n for n in wanted if n not in frames],
        "black": [n for n, blocks in sorted(frames.items())
                  if max(max(block) for block in blocks) < 2.0],
        "same_as_the_one_before": [n for n in sorted(frames)
                                   if frames.get(n - 1) == frames[n]],
    }
    return {key: value[:20] for key, value in found.items() if value}


def steps(frames: dict, approved: dict | None = None) -> list:
    """Changes that happen in one frame and stay, far beyond the motion on both
    sides: a jump at a join, a light or an object switched on or off. As
    [levels, frame, share of the picture, column, row], the largest first."""
    def jump(source, number):
        four = [source.get(number + step) for step in (-2, -1, 0, 1)]
        if any(frame is None for frame in four):
            return None
        moved = [[max(abs(a - b) for a, b in zip(x, y)) for x, y in zip(first, second)]
                 for first, second in zip(four, four[1:])]
        return [max(0.0, now - 2 * max(before, after))
                for before, now, after in zip(*moved)]

    found = []
    for number in sorted(frames):
        level = jump(frames, number)
        theirs = jump(approved, number) if approved is not None else None
        if level is None or (approved is not None and theirs is None):
            continue
        if theirs is not None:
            level = [a - b for a, b in zip(level, theirs)]
        high = [index for index, value in enumerate(level) if value >= POP_ALONE]
        if high:
            block = max(high, key=level.__getitem__)
            found.append([round(level[block], 1), number, round(len(high) / len(level), 3),
                          block % COLUMNS, block // COLUMNS])
    return sorted(found, reverse=True)[:MOST]


def over_time(numbers: list[int], colours: list, white: list, points: int = 12) -> dict | None:
    """Brightness and colour at points along a run, a few frames averaged at
    each so that flicker does not show: does a fire cool, does a shot drift.
    `colours` are the frames' mean linear (r, g, b), `white` their share of
    pixels clipped to white."""
    count = min(points, len(numbers) // 2)
    if count < 2:
        return None
    out: dict = {"frames": [], "brightness": [], "red_over_green": [], "blue_over_green": []}
    clipped = []
    for part in range(count):
        first, last = part * len(numbers) // count, (part + 1) * len(numbers) // count
        red, green, blue = (sum(c[i] for c in colours[first:last]) / (last - first)
                            for i in range(3))
        out["frames"].append(numbers[(first + last - 1) // 2])
        out["brightness"].append(round(0.2126 * red + 0.7152 * green + 0.0722 * blue, 4))
        out["red_over_green"].append(round(red / green, 2) if green > 1e-4 else None)
        out["blue_over_green"].append(round(blue / green, 2) if green > 1e-4 else None)
        clipped.append(round(100 * sum(white[first:last]) / (last - first), 2))
    if max(clipped) > 0.1:
        out["white_percent"] = clipped
    return out


def rhythm(values: list[float], fps: float = 24.0) -> dict | None:
    """How fast and how much a brightness flickers. Slow changes (a fade, a
    cooling fire) are taken out first. None when the run is too short."""
    half = max(2, min(int(fps / 4), len(values) // 4))
    # Only frames with half a window on each side: the ends would read a fade
    # as flicker.
    fast = [values[i] - sum(values[i - half:i + half + 1]) / (2 * half + 1)
            for i in range(half, len(values) - half)]
    count = len(fast)
    mean = sum(values) / len(values) if values else 0.0
    if count < 8 or mean <= 0:
        return None
    swing = math.sqrt(sum(v * v for v in fast) / count) / mean
    best, hertz = 0.0, 0.0
    for k in range(1, count // 2 + 1):
        turn = 2 * math.pi * k / count
        real = sum(v * math.cos(turn * i) for i, v in enumerate(fast))
        imaginary = sum(v * math.sin(turn * i) for i, v in enumerate(fast))
        power = real * real + imaginary * imaginary
        if power > best:
            best, hertz = power, k * fps / count
    return {"flickers_per_second": round(hertz, 1) if swing > 0.002 else 0.0,
            "swing_percent": round(swing * 100, 1)}


# ----------------------------------------------------------------------- shots

def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return (ordered[middle] if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2)


def match(shots: list[dict]) -> dict:
    """`shots` carry name, light, black (level of 255), shadow_rg, shadow_bg
    and, when measured, surface and light_on_surface. Returns them as a table
    with a note wherever one stands apart from the rest."""
    notes = []
    for key, words in (("light_on_surface", "light on the surface"),
                       ("surface", "the surface's brightness"),
                       ("light", "the overall light level")):
        if all(shot.get(key) for shot in shots):
            break
    middle = _median([shot[key] for shot in shots])
    for shot in shots:
        times = shot[key] / middle if middle else 1.0
        shot["times_middle"] = round(times, 2)
        if times > 0 and abs(math.log2(times)) > STOPS:
            notes.append(f"{shot['name']}: {words} is {times:.2f} times the middle "
                         f"({shot[key]:.3g} against {middle:.3g})")
    black = _median([shot["black"] for shot in shots])
    for shot in shots:
        if abs(shot["black"] - black) > BLACK_LEVELS:
            notes.append(f"{shot['name']}: black level {shot['black']:.0f} of 255, "
                         f"the others sit near {black:.0f}")
    for channel, words in (("shadow_rg", "red against green"),
                           ("shadow_bg", "blue against green")):
        usual = _median([shot[channel] for shot in shots])
        for shot in shots:
            if abs(shot[channel] - usual) > CHROMA:
                notes.append(f"{shot['name']}: shadows differ, {words} "
                             f"{shot[channel]:.2f} against {usual:.2f}")
    return {"compared_by": key, "shots": shots,
            "notes": notes or ["no shot stands apart from the others"]}
