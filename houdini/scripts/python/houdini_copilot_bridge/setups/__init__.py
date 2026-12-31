"""Ready-made setups for film shots, built as ordinary, editable networks.

Each module has `build(**options) -> dict`. `build(effect, options)` here runs
one inside an undo group, so a single Ctrl+Z removes it.
"""

from __future__ import annotations

import importlib
import inspect

# effect: (module, function, what it builds)
EFFECTS = {
    "metal_title": ("metal_title", "build",
                    "polished metal letters, strip lights, camera, Karma"),
    "block_flip": ("transitions", "block_flip",
                   "picture A turns into picture B block by block"),
    "dust_transition": ("transitions", "dust_transition",
                        "picture A blows away as grains, B arrives as grains"),
    "glass_burst": ("glass", "build",
                    "a glass shell that bursts and comes back together"),
    "silk_drape": ("silk", "build", "silk falling over an object, then staying"),
    "water_floor": ("water", "water_floor", "a splash on the set floor, no box edges"),
    "fire_quench": ("water", "fire_quench", "water that puts a fire out, then smoke"),
    "light_trails": ("trails", "build",
                     "streaks of air round a body, mirrored in the floor, own layer"),
    "shockwave_haze": ("comp", "shockwave_haze",
                       "a shock ring and heat haze bending the plate (Copernicus)"),
    "finish": ("comp", "finish",
               "one film finishing network with per-shot values (Copernicus)"),
    "measure_light": ("probe", "build",
                      "what a white matte ball shows at a point of the Solaris scene"),
    "steady": ("steady", "build",
               "calm the flicker of frames denoised one by one, as a job"),
    "shot_list": ("shot_list", "build",
                  "shots with approvals, locked files and the set each must hold"),
    "assemble": ("film", "build",
                 "shots and sound to a YouTube, Vimeo or LinkedIn file, as a job"),
}

# What an option does, where its name does not say it.
OPTION_NOTES = {
    "stage": "makes the camera, lights, materials and the Karma node in /stage. "
             "Leave it on: it starts no render, and without it there is no look",
    "source": "path of the user's object, empty for a stand-in",
    "floor": "water_floor: path of the user's floor, empty for a stand-in; elsewhere on or off",
    "voxel": "metres. Leave it: at twice the size the flames are a blurred, boxy blob",
    "particle_sep": "metres. Leave it: coarser water breaks up into beads",
    "plate": "the frames, with #### or $F4 for the number",
    "shots": 'assemble: [{"frames": ".../a.####.exr"}, ...] in film order, from and to '
             'only to trim; shot_list: [{"name": "fire", "from": 1, "to": 48}, ...]; '
             'finish: [{"from": 1, "to": 48, "exposure": 0.3}, ...]',
    "preset": "youtube_4k, vimeo_4k or linkedin_1080p",
}


def _builder(effect: str):
    module, function, _ = EFFECTS[effect]
    return getattr(importlib.import_module(f"{__name__}.{module}"), function)


def options_of(effect: str) -> dict:
    """The options a setup takes, with their defaults."""
    signature = inspect.signature(_builder(effect))
    return {name: parm.default for name, parm in signature.parameters.items()}


def build(effect: str, options: dict | None = None) -> dict:
    import hou

    if effect not in EFFECTS:
        raise ValueError(f"Unknown effect '{effect}'. One of: {', '.join(EFFECTS)}")
    known = options_of(effect)
    unknown = sorted(set(options or {}) - set(known))
    if unknown:
        raise ValueError(f"{effect} has no option {', '.join(unknown)}. "
                         f"It takes: {', '.join(known)}")
    with hou.undos.group(f"Copilot: {effect} setup"):
        result = _builder(effect)(**(options or {}))
    renders = result.get("render_nodes") or [result.get("render_node")]
    if renders[0]:
        first, last = result.get("frames", [1, 1])
        frame = result.pop("best_frame", (first + last) // 2)
        result["see_it"] = (
            f"Built is not seen. Render one frame of each render node: start_job "
            f"node={renders[0]} frames=[{frame}], wait_job, look_at the picture. "
            "Fix what is wrong before you answer.")
    return {"success": True, "effect": effect, **result}
