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

# focal (mm), f-stop, how much of the frame the subject may fill, where the
# camera is held, and the light that suits it when none is asked for.
# height: ("eye", metres above the ground), ("subject", share of its height)
# or ("pitch", degrees the camera looks down at the subject's centre).
SHOTS = {
    "establishing": {"focal": 20.0, "fstop": 8.0, "fill": 0.80, "height": ("eye", 1.6),
                     "lighting": "afternoon"},
    "environment": {"focal": 28.0, "fstop": 5.6, "fill": 0.85, "height": ("eye", 1.6),
                    "lighting": "afternoon"},
    "medium": {"focal": 40.0, "fstop": 4.0, "fill": 0.70, "height": ("subject", 0.6),
               "lighting": "afternoon"},
    "portrait": {"focal": 85.0, "fstop": 2.2, "fill": 0.75, "height": ("subject", 0.85),
                 "lighting": "studio"},
    "product": {"focal": 90.0, "fstop": 11.0, "fill": 0.60, "height": ("pitch", 15.0),
                "lighting": "studio"},
    "huge": {"focal": 28.0, "fstop": 11.0, "fill": 0.90, "height": ("eye", 1.4),
             "lighting": "afternoon"},
    "macro": {"focal": 100.0, "fstop": 4.0, "fill": 0.70, "height": ("subject", 0.5),
              "lighting": "studio"},
    "action": {"focal": 28.0, "fstop": 5.6, "fill": 0.75, "height": ("eye", 0.8),
               "lighting": "afternoon"},
}
# Shots whose thin focus is the point: their f-stop is not raised to get
# the whole subject sharp.
SHALLOW = ("portrait", "macro")

# Sun altitude in degrees, its angle from the camera (0 is behind the
# camera, 180 faces it), how far the sky fill sits under the sun in stops,
# and whether the air carries haze. "studio" and "overcast" have no sun.
LIGHTING = {
    "midday": {"altitude": 65.0, "angle": 90.0, "fill_stops": 2.5, "haze": False},
    "afternoon": {"altitude": 28.0, "angle": 115.0, "fill_stops": 2.0, "haze": False},
    "golden_hour": {"altitude": 5.0, "angle": 135.0, "fill_stops": 2.0, "haze": True},
    "overcast": {"altitude": None, "angle": None, "fill_stops": 0.0, "haze": False},
    "night": {"altitude": 30.0, "angle": 135.0, "fill_stops": 2.0, "haze": False},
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


def place_camera(lo, hi, shot: str, view_from: float = 25.0, aspect: float = ASPECT,
                 focal: float | None = None, fstop: float | None = None,
                 ground_y: float | None = None) -> dict:
    """Where the camera for this shot stands and how its lens is set.

    lo, hi: the subject's bounding box. view_from: the side the camera
    stands on, in degrees around the subject from its front (+Z), positive
    towards +X. The camera goes as near as the shot's fill allows with the
    whole subject in frame, at the height the shot calls for. ground_y: the
    height of the ground where the camera stands, when it is not the
    subject's base (a camera on a hillside).
    """
    spec = SHOTS[shot]
    focal = float(focal or spec["focal"])
    centre = tuple((lo[i] + hi[i]) / 2.0 for i in range(3))
    size = tuple(hi[i] - lo[i] for i in range(3))
    radius = max(math.sqrt(_dot(size, size)) / 2.0, 1e-4)
    side = math.radians(view_from)
    rule, amount = spec["height"]

    def position(distance: float):
        if rule == "eye":
            y = (lo[1] if ground_y is None else ground_y) + amount
        elif rule == "subject":
            y = lo[1] + amount * size[1]
        else:                               # looking down at the centre
            y = centre[1] + math.tan(math.radians(amount)) * distance
        return (centre[0] + math.sin(side) * distance, y, centre[2] + math.cos(side) * distance)

    def fits(distance: float) -> bool:
        return frame_extent(position(distance), centre, lo, hi, focal, aspect)[0] <= spec["fill"]

    near_limit, far_limit = radius * 0.02, radius * 2.0
    while not fits(far_limit) and far_limit < radius * 1e5:
        far_limit *= 2.0
    for _ in range(60):                     # the nearest distance that fits
        middle = (near_limit + far_limit) / 2.0
        if fits(middle):
            far_limit = middle
        else:
            near_limit = middle
    where = position(far_limit)
    forward = _unit(_sub(centre, where))
    focus = math.sqrt(_dot(_sub(centre, where), _sub(centre, where)))
    extent, near, far = frame_extent(where, centre, lo, hi, focal, aspect)

    chosen = float(fstop or spec["fstop"])
    if fstop is None and shot not in SHALLOW:
        # A big subject half out of focus reads as a miniature: stop down
        # until all of it is sharp.
        for stop in STOPS:
            if stop < chosen:
                continue
            chosen = stop
            sharp_near, sharp_far = depth_of_field(focal, stop, focus)
            if sharp_near <= max(near, 1e-6) and sharp_far >= far:
                break
    sharp_near, sharp_far = depth_of_field(focal, chosen, focus)
    return {
        "position": where,
        "target": centre,
        # Houdini rotates X then Y: pitch up is +rx, a turn to the left is +ry.
        "rotate": (math.degrees(math.asin(max(-1.0, min(1.0, forward[1])))),
                   math.degrees(math.atan2(-forward[0], -forward[2])), 0.0),
        "forward": forward,
        # A compass bearing with north along -Z, as the physical sky counts.
        "bearing": math.degrees(math.atan2(forward[0], -forward[2])) % 360.0,
        "focal": focal, "sensor": SENSOR, "aspect": aspect, "fstop": chosen,
        "focus": focus, "distance": focus,
        "height_above_ground": where[1] - (lo[1] if ground_y is None or rule != "eye"
                                           else ground_y),
        "fills": extent,
        "near": max(near * 0.2, 1e-3), "far": max(far * 50.0, focus * 100.0),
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


def studio_lights(camera: dict) -> list[dict]:
    """A soft key to one side of the camera, a fill on the other and a rim
    behind, each a rectangle aimed at the subject. Angles are from the camera,
    seen from above; exposure is in stops against the key."""
    centre, radius = camera["target"], camera["radius"]
    distance = radius * 2.5
    to_camera = _unit(_sub(camera["position"], centre))
    around = math.atan2(to_camera[0], to_camera[2])
    lights = []
    for name, turn, lift, stops, scale in (("key", 45.0, 40.0, 0.0, 1.6),
                                           ("fill", -60.0, 15.0, -1.5, 2.4),
                                           ("rim", 150.0, 35.0, 0.5, 1.0)):
        a, h = around + math.radians(turn), math.radians(lift)
        offset = (math.sin(a) * math.cos(h) * distance, math.sin(h) * distance,
                  math.cos(a) * math.cos(h) * distance)
        position = tuple(centre[i] + offset[i] for i in range(3))
        lights.append({"name": name, "position": position, "rotate": aim(_sub(centre, position)),
                       "size": radius * scale, "stops": stops, "distance": distance,
                       "angle_from_camera": abs(turn)})
    return lights


def needs_ground(subject_lo, subject_hi, scene_lo, scene_hi) -> bool:
    """True when nothing in the scene can be the ground the subject stands
    on: the scene is hardly wider than the subject, or stops above its base.
    A subject that is itself wide and flat (a terrain) is its own ground."""
    width = max(subject_hi[0] - subject_lo[0], subject_hi[2] - subject_lo[2], 1e-6)
    height = subject_hi[1] - subject_lo[1]
    scene_width = min(scene_hi[0] - scene_lo[0], scene_hi[2] - scene_lo[2])
    if scene_width >= 3.0 * width and scene_lo[1] <= subject_lo[1] + 0.05 * max(height, 1e-6):
        return False
    return not (width >= 20.0 and height <= 0.25 * width)


def haze_density(distance: float) -> float:
    """Fog per metre that takes about a tenth of the light between the
    camera and its subject: enough to separate distance, not a white-out."""
    return 0.11 / max(distance, 1e-3)
