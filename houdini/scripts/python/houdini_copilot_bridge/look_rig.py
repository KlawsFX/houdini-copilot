"""The numbers behind setup_look_rig: which lens, where the camera stands,
where the light comes from. No Houdini in here, so it can be tested alone.

Everything is in metres, Y up, and a camera looks down its own -Z. The
tables follow the cinematography and lighting-scenes playbooks: a shot is
decided by the size of its subject, and the light is placed relative to the
camera, never from it.
"""

from __future__ import annotations

import math

SENSOR = 36.0               # full-frame width in mm; focal lengths below match it
ASPECT = 16.0 / 9.0
CONFUSION = 0.03            # mm, the blur a full-frame picture still shows as sharp
STOPS = (1.4, 2.0, 2.8, 4.0, 5.6, 8.0, 11.0, 16.0, 22.0)
WIDEST = 14.0               # mm, the widest lens a cramped room is given

# focal (mm), f-stop, how much of the frame the subject may fill, where the
# camera is held, and the light that suits it when none is asked for.
# height: ("eye", metres above the ground under the camera), ("subject",
# share of its height, never more than max_height metres up) or ("pitch",
# degrees the camera looks down at the subject's centre).
SHOTS = {
    "establishing": {"focal": 20.0, "fstop": 8.0, "fill": 0.80, "height": ("eye", 1.6),
                     "lighting": "afternoon"},
    "environment": {"focal": 28.0, "fstop": 5.6, "fill": 0.85, "height": ("eye", 1.6),
                    "lighting": "afternoon"},
    "medium": {"focal": 40.0, "fstop": 4.0, "fill": 0.70, "height": ("subject", 0.6),
               "max_height": 1.7, "lighting": "afternoon"},
    # Head and shoulders of a standing figure, the camera at its eyes.
    "portrait": {"focal": 85.0, "fstop": 2.2, "fill": 0.75, "height": ("subject", 0.75),
                 "lighting": "studio"},
    "product": {"focal": 90.0, "fstop": 11.0, "fill": 0.60, "height": ("pitch", 15.0),
                "lighting": "studio"},
    "huge": {"focal": 28.0, "fstop": 11.0, "fill": 0.90, "height": ("eye", 1.4),
             "lighting": "afternoon"},
    "macro": {"focal": 100.0, "fstop": 11.0, "fill": 0.70, "height": ("pitch", 20.0),
              "lighting": "studio"},
    "action": {"focal": 28.0, "fstop": 5.6, "fill": 0.75, "height": ("eye", 0.8),
               "lighting": "afternoon"},
}
# Shots whose thin focus is the point: their f-stop is not raised to get the
# whole subject sharp, and they focus on its near face, where the eyes are.
SHALLOW = ("portrait",)
HEAD_AND_SHOULDERS = 0.28   # the top share of a standing figure a portrait frames
STANDING = 1.8              # metres: no higher than this does a person hold a camera

# Sun altitude in degrees, its angle from the camera (0 is behind the
# camera, 180 faces it), how far the sky fill sits under the sun in stops,
# and whether the air carries haze. "studio" and "overcast" have no sun. The
# key comes from the camera's side of the subject, so the face the camera
# sees is lit and its form is modelled by the shadow side.
LIGHTING = {
    "midday": {"altitude": 65.0, "angle": 45.0, "fill_stops": 2.5, "haze": False},
    "afternoon": {"altitude": 28.0, "angle": 55.0, "fill_stops": 2.0, "haze": False},
    "golden_hour": {"altitude": 6.0, "angle": 70.0, "fill_stops": 2.0, "haze": True},
    "overcast": {"altitude": None, "angle": None, "fill_stops": 0.0, "haze": False},
    "night": {"altitude": 30.0, "angle": 110.0, "fill_stops": 1.5, "haze": False},
    "studio": {"altitude": None, "angle": None, "fill_stops": 1.5, "haze": False},
}


def pick_shot(size) -> str:
    """The shot that suits a subject of this size (width, height, depth)."""
    width, height, depth = size
    footprint = max(width, depth)
    largest = max(footprint, height)
    if largest < 0.15:
        return "macro"
    if largest < 1.5:
        return "product"
    if footprint >= 150.0:
        return "establishing"
    if height >= 10.0:
        return "huge"
    if footprint >= 15.0:
        return "environment"
    return "medium"


def is_flat(size) -> bool:
    """Wide and low: a floor, a road, a field, a sheet."""
    width, height, depth = size
    return height <= 0.15 * max(width, depth)


def lies_flat(size) -> bool:
    """Flat, or land: hundreds of metres wide with hills on it."""
    width, height, depth = size
    return is_flat(size) or (max(width, depth) >= 200.0 and height <= 0.4 * max(width, depth))


def is_terrain(size, tops=None, base_y: float = 0.0, cliffs: int = 0) -> bool:
    """Ground one can stand on: at least 20 m wide both ways and low for its
    width. tops: the heights of its own top surface on a grid over its
    footprint, None where it has none there. cliffs: how many sheer steps
    that top surface has along two lines across it. With them, land is told
    from a row of houses (which has gaps), from a town in one mesh (streets
    between sheer walls) and from a building (whose top never comes down
    near its base, however flat its roof), so hills on a small plot count."""
    width, height, depth = size
    wide, narrow = max(width, depth), min(width, depth)
    if wide < 20.0 or narrow < 0.25 * wide:
        return False                        # a train, a wall, a street front
    if tops is None:
        return lies_flat(size)
    found = [top for top in tops if top is not None]
    if not tops or len(found) < 0.75 * len(tops) or cliffs >= 4:
        return False
    if height <= 1.0:
        return True                         # a slab, a road, a field
    return height <= 0.4 * narrow and min(found) <= base_y + height / 3.0


def guess_subject(boxes: dict) -> list:
    """What a shot of 'everything' is about: the things that stand on the
    ground, not the ground and not a backdrop around it all (a sky dome, a
    cyclorama). boxes: {name: (lo, hi)}. Flat things no wider than what
    stands (a table top, a rug) stay in; when everything is flat, everything
    is the subject."""
    def size(name):
        lo, hi = boxes[name]
        return tuple(hi[i] - lo[i] for i in range(3))

    # The two lowest and two highest of every axis, so "everything but this
    # one" costs nothing per name (a stage can hold thousands of prims).
    lows = [sorted((boxes[name][0][i], name) for name in boxes)[:2] for i in range(3)]
    highs = [sorted(((boxes[name][1][i], name) for name in boxes), reverse=True)[:2]
             for i in range(3)]

    def backdrop(name) -> bool:
        if len(boxes) < 2:
            return False
        lo = [next(value for value, owner in lows[i] if owner != name) for i in range(3)]
        hi = [next(value for value, owner in highs[i] if owner != name) for i in range(3)]
        mine = boxes[name]
        around = all(mine[0][i] <= lo[i] + 1e-6 and mine[1][i] >= hi[i] - 1e-6 for i in range(3))
        return around and max(size(name)) >= 5.0 * max(max(hi[i] - lo[i] for i in range(3)), 1e-6)

    inside = [name for name in boxes if lies_flat(size(name)) or not backdrop(name)]
    standing = [name for name in inside if not lies_flat(size(name))]
    if not standing:
        return sorted(inside or boxes)
    reach = max(max(boxes[name][1][i] for name in standing)
                - min(boxes[name][0][i] for name in standing) for i in (0, 2))
    return sorted(name for name in inside
                  if name in standing or max(size(name)[0], size(name)[2]) <= 1.5 * reach)


def footprint(points) -> dict:
    """The smallest upright rectangle round the points (x, z) of a subject
    seen from above. "turn": the degrees, 0 up to 90, its first side is
    turned from +X towards +Z; "centre": its middle (x, z); "size": its
    length along the first side and along the other.

    How big a subject is, and whether it is land, must not hang on which
    way it faces: the box along the world's axes of a chair turned 30
    degrees is a third wider than the chair. A rectangle along the world's
    axes that is within a hair of the smallest is taken, so a subject that
    lies along them measures as its box does."""
    points = [(float(x), float(z)) for x, z in points]

    def measure(angle: float):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        along = [x * c + z * s for x, z in points]
        across = [z * c - x * s for x, z in points]
        return ((max(along) - min(along)) * (max(across) - min(across)),
                (min(along), max(along), min(across), max(across)))

    best = min(range(90), key=lambda angle: (measure(angle)[0], angle))
    low, high = best - 1.0, best + 1.0
    for _ in range(40):                     # the smallest near the best whole degree
        a, b = low + (high - low) / 3.0, high - (high - low) / 3.0
        if measure(a)[0] <= measure(b)[0]:
            high = b
        else:
            low = a
    turn = (low + high) / 2.0
    scale = max(max(abs(x), abs(z)) for x, z in points) if points else 0.0
    if measure(0.0)[0] <= measure(turn)[0] * (1.0 + 1e-6) + 1e-12 * scale * scale:
        turn = 0.0
    turn %= 90.0
    _, (u0, u1, v0, v1) = measure(turn)
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    return {"turn": turn, "centre": (u * c - v * s, u * s + v * c), "size": (u1 - u0, v1 - v0)}


def stands_on(gaps, height: float, base_y: float) -> str:
    """What holds the subject up. gaps: for points under it, how far below
    its base the nearest other surface is (negative when the subject is sunk
    into it), None where there is none. "ground": most of it rests on
    something. "air": it hangs above what is under it, or far above the
    world's floor. "nothing": it sits at the world's floor with nothing
    there (a prop under one corner is not a floor)."""
    found = [gap for gap in gaps if gap is not None]
    held = [gap for gap in found if gap <= max(0.05 * height, 0.02)]
    if len(held) * 2 > len(gaps):
        return "ground"
    if len(found) * 2 > len(gaps):
        return "air"
    return "nothing" if abs(base_y) <= max(height, 2.0) else "air"


def spread(frames, current: float) -> list:
    """The frames in the order to measure a moving subject at, so that
    wherever the measuring stops the ones taken are spread over the range:
    first the one farthest from the current frame, then each time the one
    farthest from all taken before it. The current frame itself is known."""
    left = [frame for frame in frames if frame != current]
    taken, order = [current], []
    while left:
        best = max(left, key=lambda frame: (min(abs(frame - one) for one in taken), -frame))
        order.append(best)
        taken.append(best)
        left.remove(best)
    return order


def key_side(view_from: float) -> str:
    """The side of the camera the key light comes from so that it crosses
    the face the camera mostly sees: a camera that has stepped to the right
    of a face is lit from its left, and the other way round."""
    off = ((view_from + 45.0) % 90.0) - 45.0
    return "left" if off >= -1e-3 else "right"      # square on to a face: from the left


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    length = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / length, a[1] / length, a[2] / length)


def _corners(lo, hi):
    return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]


def _basis(position, target):
    """The camera's forward, right and up for a level horizon."""
    forward = _unit(_sub(target, position))
    right = _cross(forward, (0.0, 1.0, 0.0))
    if _dot(right, right) < 1e-12:          # straight up or down
        right = (1.0, 0.0, 0.0)
    right = _unit(right)
    return forward, right, _cross(right, forward)


def frame_extent(position, target, lo, hi, focal: float, aspect: float = ASPECT):
    """How much of the frame the box takes, 1.0 touching an edge, and the
    nearest and farthest depth of its corners. The extent is infinite when a
    corner is behind the camera."""
    forward, right, up = _basis(position, target)
    tan_w = SENSOR / 2.0 / focal
    tan_h = tan_w / aspect
    extent, near, far = 0.0, float("inf"), 0.0
    for corner in _corners(lo, hi):
        offset = _sub(corner, position)
        depth = _dot(offset, forward)
        near, far = min(near, depth), max(far, depth)
        if depth <= 1e-9:
            return float("inf"), near, far
        extent = max(extent, abs(_dot(offset, right)) / (depth * tan_w),
                     abs(_dot(offset, up)) / (depth * tan_h))
    return extent, near, far


def depth_of_field(focal: float, fstop: float, focus: float):
    """The nearest and farthest distance (metres) that is still sharp."""
    f = focal / 1000.0
    hyperfocal = f * f / (fstop * CONFUSION / 1000.0) + f
    near = hyperfocal * focus / (hyperfocal + (focus - f))
    far = float("inf") if focus >= hyperfocal else hyperfocal * focus / (hyperfocal - (focus - f))
    return near, far


def framed_box(lo, hi, shot: str):
    """The part of the subject the shot frames, and what to call it. A
    portrait of a standing figure is its head and shoulders, not all of it."""
    height = hi[1] - lo[1]
    # A figure is tall against its narrow side: arms held out do not make it wide.
    if shot == "portrait" and height >= 1.2 and height >= 1.8 * min(hi[0] - lo[0], hi[2] - lo[2]):
        half = 0.17 * height                # shoulders, not outstretched arms
        mid = ((lo[0] + hi[0]) / 2.0, (lo[2] + hi[2]) / 2.0)
        return ((max(lo[0], mid[0] - half), hi[1] - HEAD_AND_SHOULDERS * height,
                 max(lo[2], mid[1] - half)),
                (min(hi[0], mid[0] + half), hi[1], min(hi[2], mid[1] + half)),
                "head and shoulders (the top %d%% of the subject)" % (HEAD_AND_SHOULDERS * 100))
    return tuple(lo), tuple(hi), "the whole subject"


def sight_points(lo, hi):
    """Points inside the subject a camera should see: its centre and the
    points halfway out to each corner."""
    centre = tuple((lo[i] + hi[i]) / 2.0 for i in range(3))
    return [centre] + [tuple((centre[i] + corner[i]) / 2.0 for i in range(3))
                       for corner in _corners(lo, hi)]


def place_camera(lo, hi, shot: str, view_from: float = 25.0, aspect: float = ASPECT,
                 focal: float | None = None, fstop: float | None = None,
                 ground_at=None, scene=None, airborne: bool = False,
                 max_distance: float | None = None, base_y: float | None = None,
                 within: bool = False) -> dict:
    """Where the camera for this shot stands and how its lens is set.

    lo, hi: the subject's bounding box. view_from: the side the camera
    stands on, in degrees around the subject from its front (+Z), positive
    towards +X. The camera goes as near as the shot's fill allows with the
    framed part of the subject in view, outside the subject's footprint, at
    the height the shot calls for.

    ground_at(x, z): the height of the ground there, or None where there is
    none; without it the ground is taken to be level with the subject's base.
    scene: the (lo, hi) box of everything a render shows, which the clipping
    planes must hold. airborne: the subject hangs in the air, so the camera
    is level with it instead of at eye height. max_distance: the farthest
    the camera may stand from the subject's centre (the walls of a room);
    the lens is widened to fit, and at the widest lens the subject is cut.
    base_y: the level the subject stands on when that is above its lowest
    point (a boulder half in the ground). within: the subject is land, so
    the camera stands on it and looks back across it instead of holding all
    of it from outside; the number is how far out towards its edge it
    stands (True: 0.8 of the way).
    """
    spec = SHOTS[shot]
    wanted = float(focal or spec["focal"])
    flo, fhi, framing = framed_box(lo, hi, shot)
    centre = tuple((flo[i] + fhi[i]) / 2.0 for i in range(3))
    size = tuple(fhi[i] - flo[i] for i in range(3))
    radius = max(math.sqrt(_dot(size, size)) / 2.0, 1e-4)
    footprint = max(math.hypot(size[0], size[2]) / 2.0, radius * 0.02)
    side = math.radians(view_from)
    rule, amount = spec["height"]
    if airborne and rule == "eye":
        rule, amount = "subject", 0.5
    floor = lo[1] if base_y is None else max(lo[1], base_y)
    stands = max(flo[1], floor)             # the lowest part of it that shows

    def ground(x: float, z: float):
        return ground_at(x, z) if ground_at is not None else None

    def position(distance: float, real: bool):
        x, z = centre[0] + math.sin(side) * distance, centre[2] + math.cos(side) * distance
        under = ground(x, z) if real and rule != "pitch" else None
        if rule == "eye":
            y = (floor if under is None else under) + amount
        elif rule == "subject":
            y = stands + min(amount * (fhi[1] - stands), spec.get("max_height", float("inf")))
            if under is not None:           # held by someone standing on the ground there
                y = min(max(y, under + 0.2), under + STANDING)
        else:                               # looking down at the centre
            y = centre[1] + math.tan(math.radians(amount)) * distance
        return (x, y, z)

    def fit(lens: float) -> float:
        """The nearest distance outside the subject from which it fits."""
        def fits(distance: float, real: bool = False) -> bool:
            return frame_extent(position(distance, real), centre, flo, fhi,
                                lens, aspect)[0] <= spec["fill"]

        nearest = footprint * 1.05
        farthest = max(radius * 2.0, nearest * 2.0)
        while not fits(farthest) and farthest < radius * 1e5:
            farthest *= 2.0
        if fits(nearest):
            farthest = nearest
        else:
            for _ in range(48):
                middle = (nearest + farthest) / 2.0
                if fits(middle):
                    farthest = middle
                else:
                    nearest = middle
        if ground_at is not None and rule != "pitch":
            # The real ground can lift or drop the camera: step back until
            # the subject fits from where the camera really stands.
            for _ in range(40):
                if fits(farthest, real=True):
                    break
                farthest *= 1.1
        return farthest

    lens, cut = wanted, False
    within = 0.8 if within is True else float(within or 0.0)
    if within:
        out_x = (hi[0] - lo[0]) / 2.0 / max(abs(math.sin(side)), 1e-9)
        out_z = (hi[2] - lo[2]) / 2.0 / max(abs(math.cos(side)), 1e-9)
        distance, cut, framing = within * min(out_x, out_z), True, "the land, from a point on it"
        for _ in range(12):                 # inwards, past where it has a hole
            spot = position(distance, False)
            if ground_at is None or ground(spot[0], spot[2]) is not None:
                break
            distance *= 0.8
    else:
        distance = fit(wanted)
    if not within and max_distance is not None and distance > max_distance:
        for wider in (70.0, 50.0, 35.0, 28.0, 24.0, 20.0, 16.0, WIDEST):
            if wider >= lens:
                continue
            lens, distance = wider, fit(wider)
            if distance <= max_distance:
                break
        if distance > max_distance:
            distance, cut = max_distance, True

    where = position(distance, real=True)
    under = ground(where[0], where[2])
    if within:                              # at the land in the middle, not the box's middle
        middle = ground(centre[0], centre[2])
        centre = (centre[0], centre[1] if middle is None else middle, centre[2])
    forward = _unit(_sub(centre, where))
    to_centre = math.sqrt(_dot(_sub(centre, where), _sub(centre, where)))
    extent, near, far = frame_extent(where, centre, flo, fhi, lens, aspect)
    _, whole_near, whole_far = frame_extent(where, centre, lo, hi, lens, aspect)
    if within:                              # some of it is behind the camera
        whole_far = max(math.sqrt(_dot(_sub(corner, where), _sub(corner, where)))
                        for corner in _corners(lo, hi))
    # A thin focus sits on the near face, where the eyes are, not in the middle.
    focus = near + 0.25 * (far - near) if shot in SHALLOW else to_centre
    focus = max(focus, 1e-3)

    chosen = float(fstop or spec["fstop"])
    if fstop is None and shot not in SHALLOW and not within:
        # A big subject half out of focus reads as a miniature: stop down
        # until all of it is sharp.
        for stop in STOPS:
            if stop < chosen:
                continue
            chosen = stop
            sharp_near, sharp_far = depth_of_field(lens, stop, focus)
            if sharp_near <= max(whole_near, 1e-6) and sharp_far >= whole_far:
                break
    sharp_near, sharp_far = depth_of_field(lens, chosen, focus)

    # The planes hold the scene, not only the subject: the ground at the
    # camera's feet and whatever stands behind.
    height = None if (ground_at is not None and under is None) else (
        where[1] - (floor if under is None else under))
    clip_near = 0.5 if within else max(whole_near, 1e-3) * 0.2
    if height is not None and height > 0.02:
        clip_near = min(clip_near, height * 0.5)
    reach = max(whole_far, to_centre)
    if scene is not None:
        reach = max(reach, max(math.sqrt(_dot(_sub(corner, where), _sub(corner, where)))
                               for corner in _corners(*scene)))
    return {
        "position": where,
        "target": centre,
        # Houdini rotates X then Y: pitch up is +rx, a turn to the left is +ry.
        "rotate": (math.degrees(math.asin(max(-1.0, min(1.0, forward[1])))),
                   math.degrees(math.atan2(-forward[0], -forward[2])), 0.0),
        "forward": forward,
        # A compass bearing with north along -Z, as the physical sky counts.
        "bearing": math.degrees(math.atan2(forward[0], -forward[2])) % 360.0,
        "focal": lens, "sensor": SENSOR, "aspect": aspect, "fstop": chosen,
        "focus": focus, "distance": to_centre, "view_from": view_from,
        # None when the camera stands where there is no ground at all.
        "height_above_ground": height,
        "ground_under_camera": under if ground_at is not None else floor,
        "fills": extent, "framing": framing, "cut": cut,
        "near": max(clip_near, 1e-3), "far": max(reach * 1.5, whole_far * 4.0, 100.0),
        "sharp_from": sharp_near, "sharp_to": sharp_far,
        "radius": radius,
    }


def sun_azimuth(bearing: float, angle: float, mirrored: bool = False) -> float:
    """The compass bearing of the sun (0 towards -Z, 90 towards +X) that puts
    it `angle` degrees off the camera: 0 behind the camera, 180 facing it.
    `mirrored` puts it on the camera's other side."""
    offset = angle if not mirrored else -angle
    return (bearing + 180.0 - offset) % 360.0


def towards_sun(azimuth: float, altitude: float):
    """The unit vector from the scene to a sun at this bearing and height."""
    a, h = math.radians(azimuth), math.radians(altitude)
    return (math.sin(a) * math.cos(h), math.sin(h), -math.cos(a) * math.cos(h))


def sky_rays(turns: int = 24) -> list:
    """Directions spread over the sky, from just above the horizon to
    straight up, each with the share of the whole sky it stands for (the
    shares add up to 1). The low ones matter: light comes in under a canopy
    and along a street from the side."""
    edges = (0.0, 6.5, 15.0, 27.5, 45.0, 65.0, 82.0)
    rays = []
    for band, (low, high) in enumerate(zip(edges, edges[1:])):
        lift = math.radians((low + high) / 2.0)
        share = (math.sin(math.radians(high)) - math.sin(math.radians(low))) / turns
        for turn in range(turns):
            around = 2.0 * math.pi * (turn + 0.5 * (band % 2)) / turns
            rays.append(((math.sin(around) * math.cos(lift), math.sin(lift),
                          math.cos(around) * math.cos(lift)), share))
    rays.append(((0.0, 1.0, 0.0), 1.0 - math.sin(math.radians(edges[-1]))))
    return rays


def aim(direction):
    """The rotation (rx, ry, rz) that points a light's or camera's -Z along
    `direction`."""
    forward = _unit(direction)
    return (math.degrees(math.asin(max(-1.0, min(1.0, forward[1])))),
            math.degrees(math.atan2(-forward[0], -forward[2])), 0.0)


def sun_colour(altitude: float):
    """A sun's colour by its height: red at the horizon, near white overhead."""
    low, mid, high = (1.0, 0.55, 0.25), (1.0, 0.88, 0.74), (1.0, 0.97, 0.92)
    if altitude <= 5.0:
        return low
    if altitude <= 30.0:
        t = (altitude - 5.0) / 25.0
        return tuple(low[i] + (mid[i] - low[i]) * t for i in range(3))
    t = min((altitude - 30.0) / 35.0, 1.0)
    return tuple(mid[i] + (high[i] - mid[i]) * t for i in range(3))


def studio_lights(camera: dict, side: str = "left") -> list[dict]:
    """A soft key on `side` of the camera, a fill on the other side and a rim
    behind the subject opposite the key, each a rectangle aimed at the
    subject from outside it. Angles are from the camera, seen from above;
    exposure is in stops against the key."""
    centre, radius = camera["target"], camera["radius"]
    distance = radius * 2.5
    to_camera = _unit(_sub(camera["position"], centre))
    around = math.atan2(to_camera[0], to_camera[2])
    # Seen from above, a turn towards +X from a camera at +Z is to its right.
    sign = -1.0 if side == "left" else 1.0
    lights = []
    for name, turn, lift, stops, scale in (("key", 45.0, 40.0, 0.0, 1.6),
                                           ("fill", -60.0, 15.0, -1.5, 2.4),
                                           ("rim", -150.0, 35.0, 0.5, 1.0)):
        a, h = around + math.radians(turn * sign), math.radians(lift)
        towards = (math.sin(a) * math.cos(h), math.sin(h), math.cos(a) * math.cos(h))
        lights.append(move_light({"name": name, "towards": towards, "centre": centre,
                                  "size": radius * scale, "stops": stops,
                                  "angle_from_camera": abs(turn)}, distance))
    return lights


def move_light(light: dict, distance: float) -> dict:
    """The light at this distance from the subject, still aimed at it."""
    centre, towards = light["centre"], light["towards"]
    position = tuple(centre[i] + towards[i] * distance for i in range(3))
    return dict(light, position=position, distance=distance, rotate=aim(_sub(centre, position)))


def haze_density(distance: float, span: float | None = None) -> float:
    """Fog per metre that takes about a tenth of the light between the
    camera and its subject: enough to separate distance, not a white-out.
    span: how far the fog reaches (the box it fills). Across all of that it
    may take no more than about 40% of the light, so a near subject in a
    wide set gets thin air, as it would, and the sun still gets through."""
    density = 0.11 / max(distance, 1e-3)
    if span is not None:
        density = min(density, 0.5 / max(span, 1e-3))
    return density


def screen_side(camera: dict, towards) -> float:
    """Where a direction points across the picture: negative to the camera's
    left, positive to its right."""
    return _dot(_basis(camera["position"], camera["target"])[1], towards)
