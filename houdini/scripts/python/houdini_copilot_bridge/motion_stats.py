"""What motion measures like: speed, acceleration against gravity, how it
starts and stops, where it meets the ground, and what a simulation does
frame by frame.

A report, not a verdict. Weight shows in numbers: a thing that falls at a
third of 9.81 m/s2 reads as slow motion or as a miniature, one that starts at
full speed reads as weightless, a foot that travels while it is down skates.
A stylised move breaks these on purpose, so the notes state what was found
and the caller judges.

Pure Python: the handler (realism_handlers) samples the scene, this reads
the samples. Scene units are taken as metres.
"""

from __future__ import annotations

import math

GRAVITY = 9.81
STILL = 1e-4               # metres a step: below this nothing moved


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _len(v) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def _r(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def kinematics(samples, fps: float, ground: float | None = None, lowest=None) -> dict:
    """How one thing moves.

    samples: (frame, (x, y, z)) in frame order, the frames evenly spaced.
    lowest: its lowest point's height at each sample (None: the position's
    own height). ground: the height of the ground under it, when known."""
    rep: dict = {"notes": []}
    notes: list[str] = rep["notes"]
    if len(samples) < 3:
        notes.append("fewer than three frames: nothing to measure")
        return rep
    frames = [float(f) for f, _ in samples]
    places = [tuple(float(c) for c in p) for _, p in samples]
    low = [float(v) for v in lowest] if lowest is not None else [p[1] for p in places]
    step = (frames[1] - frames[0]) / float(fps)
    moves = [_sub(b, a) for a, b in zip(places, places[1:])]
    speeds = [_len(m) / step for m in moves]
    velocities = [(m[0] / step, m[1] / step, m[2] / step) for m in moves]
    accels = [_sub(b, a) for a, b in zip(velocities, velocities[1:])]
    accels = [(a[0] / step, a[1] / step, a[2] / step) for a in accels]
    travel = sum(_len(m) for m in moves)
    peak = max(speeds)
    rep.update(frames=[frames[0], frames[-1]], seconds=_r(frames[-1] / fps - frames[0] / fps),
               travel=_r(travel), moved=_r(_len(_sub(places[-1], places[0]))))
    if travel < STILL:
        notes.append("it does not move over these frames")
        return rep
    moving = [i for i, m in enumerate(moves) if _len(m) > STILL]
    rep["speed"] = {"peak": _r(peak), "mean_moving": _r(sum(speeds[i] for i in moving) / len(moving)),
                    "peak_frame": frames[speeds.index(peak) + 1]}
    hardest = max(_len(a) for a in accels)
    rep["acceleration"] = {"peak": _r(hardest, 2), "peak_g": _r(hardest / GRAVITY, 2)}

    # How it starts and stops: the speed of its first and last moving step
    # against its top speed. A weighty thing builds up and runs down.
    first, last = moving[0], moving[-1]
    starts = speeds[first] / peak
    stops = speeds[last] / peak
    rep["start_speed_share"] = _r(starts, 2)
    rep["stop_speed_share"] = _r(stops, 2) if last < len(moves) - 1 else None
    steady = sum(1 for i in moving[:-1] if i + 1 in moving
                 and _len(_sub(velocities[i + 1], velocities[i])) < 0.02 * peak)
    rep["constant_velocity_share"] = _r(steady / max(1, len(moving) - 1), 2)
    if len(moving) >= 4:
        if rep["constant_velocity_share"] > 0.9:
            notes.append("constant velocity nearly throughout: no ease in or out, the motion "
                         "of a mechanism")
        elif starts > 0.8:
            notes.append(f"it starts at {starts:.0%} of its top speed in one frame: "
                         "nothing with mass does")
        if rep["stop_speed_share"] is not None and stops > 0.8 and rep["constant_velocity_share"] <= 0.9:
            notes.append(f"it stops from {stops:.0%} of its top speed in one frame: "
                         "no settle, no overshoot")

    # Falling: steps where it moves down faster than the step before and is
    # clear of the ground.
    drops = []
    for i, a in enumerate(accels):
        clear = ground is None or min(low[i], low[i + 1], low[i + 2]) > ground + 1e-3
        if clear and velocities[i + 1][1] < -STILL / step and a[1] < 0.0:
            drops.append(-a[1])
    if len(drops) >= 3:
        fall = _median(drops)
        rep["fall"] = {"acceleration": _r(fall, 2), "of_gravity": _r(fall / GRAVITY, 2),
                       "steps": len(drops)}
        if fall < 0.5 * GRAVITY:
            notes.append(f"it falls at {fall:.2f} m/s2, {fall / GRAVITY:.0%} of gravity "
                         "(9.81): slow motion, or the scene is not in metres")
        elif fall > 2.0 * GRAVITY:
            notes.append(f"it falls at {fall:.1f} m/s2, {fall / GRAVITY:.1f} times gravity "
                         "(9.81): pushed down, or the scene is not in metres")

    if ground is not None:
        gaps = [v - ground for v in low]
        under = [g for g in gaps if g < -1e-3]
        rep["ground"] = {"height": _r(ground), "closest": _r(min(gaps)),
                         "frames_below": len(under),
                         "deepest": _r(-min(gaps)) if under else 0.0}
        if under:
            notes.append(f"it goes {-min(gaps):.3g} m below the ground on {len(under)} "
                         "frame(s)")
        elif min(gaps) > 0.01:
            notes.append(f"it never touches the ground: closest {min(gaps):.3g} m above it")
        # Landings: coming down onto the ground, and what is left of the
        # speed on the step after.
        landings = []
        for i in range(1, len(moves) - 1):
            if gaps[i + 1] <= 1e-3 < gaps[i] and velocities[i][1] < 0.0:
                landings.append({"frame": frames[i + 1], "speed_in": _r(speeds[i]),
                                 "speed_after": _r(speeds[i + 1])})
        if landings:
            rep["landings"] = landings[:8]
            dead = [hit for hit in landings if hit["speed_in"] > 1.0
                    and hit["speed_after"] < 0.05 * hit["speed_in"]]
            if dead:
                notes.append(f"it lands at {dead[0]['speed_in']:.3g} m/s on frame "
                             f"{dead[0]['frame']:g} and is still the next frame: no bounce, "
                             "no settle")
    return rep


def contacts(samples, ground: float, height: float, fps: float) -> dict:
    """How far a point travels over the ground while it is down: a foot
    that slides. samples: (frame, (x, y, z)). Down means within `height` of
    `ground`."""
    down = [p[1] - ground <= height for _, p in samples]
    runs, slide, worst = 0, 0.0, 0.0
    for i in range(1, len(samples)):
        if down[i] and down[i - 1]:
            a, b = samples[i - 1][1], samples[i][1]
            moved = math.hypot(b[0] - a[0], b[2] - a[2])
            slide += moved
            worst = max(worst, moved)
        if down[i] and not down[i - 1]:
            runs += 1
    step = (samples[1][0] - samples[0][0]) / float(fps) if len(samples) > 1 else 1.0
    return {"frames_down": sum(down), "touchdowns": runs + (1 if down and down[0] else 0),
            "slide": _r(slide), "fastest_slide": _r(worst / step)}


def simulation(frames: list[dict], fps: float) -> dict:
    """What a simulation does over the frames that were read.

    frames: per frame {frame, points, size (x, y, z of its box), centre,
    speed_max, speed_median, volumes: {name: {voxels, voxel_size, max}}}."""
    rep: dict = {"frames_read": [f["frame"] for f in frames], "notes": []}
    notes: list[str] = rep["notes"]
    if len(frames) < 2:
        notes.append("fewer than two frames were read: nothing to compare")
        return rep
    first, last = frames[0], frames[-1]

    def state(f):
        volumes = sorted((n, v.get("voxels"), v.get("max")) for n, v in (f.get("volumes") or {}).items())
        return (f.get("points"), tuple(round(c, 5) for c in f.get("size") or ()),
                tuple(round(c, 5) for c in f.get("centre") or ()), tuple(volumes))

    changed = [f["frame"] for a, f in zip(frames, frames[1:]) if state(a) != state(f)]
    rep["changes"] = bool(changed)
    if not changed:
        notes.append(f"nothing changes between frames {first['frame']:g} and "
                     f"{last['frame']:g}: it is not simulating, or this node is not its output")
        return rep
    rep["first_change"] = changed[0]
    counts = [f.get("points") or 0 for f in frames]
    rep["points"] = {"first": counts[0], "most": max(counts), "last": counts[-1]}
    if max(counts) >= 1000 and 0 < counts[-1] < 0.7 * max(counts):
        notes.append(f"{1 - counts[-1] / max(counts):.0%} of the most points are gone by the "
                     "last frame read: matter leaving the domain, or dying early")
    if max(counts) > 0 and counts[-1] == 0:
        notes.append("no points are left on the last frame read")
    sizes = [max(f.get("size") or (0.0,)) for f in frames]
    widest = max(sizes)
    rep["size"] = {"largest": _r(widest), "frame": frames[sizes.index(widest)]["frame"],
                   "first": _r(sizes[0]), "last": _r(sizes[-1])}
    fastest = max((f.get("speed_max") or 0.0) for f in frames)
    if fastest > 0.0:
        at = next(f for f in frames if (f.get("speed_max") or 0.0) == fastest)
        speed = {"fastest": _r(fastest, 2), "frame": at["frame"],
                 "per_frame": _r(fastest / fps)}
        if widest > 0.0:
            # How many of its own sizes the fastest part crosses in a second:
            # the same number for a real event and its miniature only when
            # the speeds were scaled with it.
            speed["own_sizes_per_second"] = _r(fastest / widest, 2)
        rep["speed"] = speed

    names = sorted({name for f in frames for name in (f.get("volumes") or {})})
    if names:
        rep["volumes"] = {}
        finest = None
        for name in names:
            rows = [(f["frame"], (f.get("volumes") or {}).get(name)) for f in frames]
            held = [(frame, v) for frame, v in rows if v]
            voxels = [v.get("voxels") or 0 for _, v in held]
            tops = [v.get("max") for _, v in held if v.get("max") is not None]
            empty = [frame for frame, v in rows if not v or not (v.get("voxels") or 0)
                     or (v.get("max") is not None and v["max"] <= 0.0)]
            size = min((v["voxel_size"] for _, v in held if v.get("voxel_size")), default=None)
            rep["volumes"][name] = {"voxels_most": max(voxels, default=0),
                                    "voxels_last": voxels[-1] if voxels else 0,
                                    "max": _r(max(tops), 4) if tops else None,
                                    "voxel_size": size, "empty_frames": len(empty)}
            if size and name in ("density", "vel", "vel.x", "surface", "temperature", "flame"):
                finest = size if finest is None else min(finest, size)
            if name in ("density", "flame", "temperature") and len(empty) == len(rows):
                notes.append(f"the {name} volume is empty on every frame read")
        if finest and fastest > 0.0:
            crossed = fastest / fps / finest
            rep["speed"]["voxels_per_frame"] = _r(crossed, 1)

    if names and all((row.get("max") or 0.0) <= 0.0 for row in rep["volumes"].values()):
        notes.append("every field is empty: an empty collision input makes the whole box "
                     "solid, and a source given as three scalar volumes instead of one "
                     "vector is ignored")
    # Scale, as time: how long a thing as tall as this takes to fall its own
    # height. A 100 m tower takes 4.5 s to come down, its 1 m model 0.45 s.
    tall = max((f.get("size") or (0.0, 0.0, 0.0))[1] for f in frames)
    if tall > 0.0:
        rep["own_height_fall_seconds"] = _r(math.sqrt(2.0 * tall / GRAVITY), 2)
    # What its points do from one frame to the next where they speed up
    # downward: free fall is 9.81 m/s2 whatever the size of the scene.
    falls = [f["fall"] for f in frames if f.get("fall")]
    if falls:
        fall = _median([f["acceleration"] for f in falls])
        rep["fall"] = {"acceleration": _r(fall, 2), "of_gravity": _r(fall / GRAVITY, 2),
                       "share_of_points": _r(_median([f["share"] for f in falls]), 2)}
        if fall < 0.5 * GRAVITY:
            notes.append(f"its falling points speed up by {fall:.2f} m/s2, {fall / GRAVITY:.0%} "
                         "of gravity (9.81): drag, slow motion, or a changed gravity")
        elif fall > 2.0 * GRAVITY:
            notes.append(f"its falling points speed up by {fall:.1f} m/s2, "
                         f"{fall / GRAVITY:.1f} times gravity (9.81)")
    return rep
