"""Steady a sequence that flickers because each frame was denoised on its own.

Each pixel is averaged with the same pixel of the frames before and after, but
only where they differ by little: what moves keeps its own value. A depth pass
and a mask of the moving effects narrow it further. It runs as a background job
(this file, run by hython), and reports the flicker it measured before and
after on the still parts. It reduces noise that changes; it cannot follow a
moving camera.
"""

from __future__ import annotations

import json
import os
import sys


def _read(path: str):
    import OpenImageIO as oiio

    source = oiio.ImageInput.open(path)
    if source is None:
        raise RuntimeError(f"Cannot read {path}: {oiio.geterror()}")
    spec = source.spec()
    pixels = source.read_image("float")
    source.close()
    return pixels, spec


def _write(path: str, pixels, spec) -> None:
    import OpenImageIO as oiio

    target = oiio.ImageOutput.create(path)
    if target is None or not target.open(path, spec):
        raise RuntimeError(f"Cannot write {path}: {oiio.geterror()}")
    target.write_image(pixels)
    target.close()


def _box(image, size: int = 2):
    """Mean over a (2 size + 1) square, so grain is not taken for movement."""
    import numpy

    width = 2 * size + 1
    padded = numpy.pad(image, size, mode="edge")
    total = numpy.cumsum(numpy.cumsum(numpy.pad(padded, ((1, 0), (1, 0))), 0, "float64"), 1)
    out = (total[width:, width:] - total[:-width, width:]
           - total[width:, :-width] + total[:-width, :-width])
    return (out / (width * width)).astype("float32")


def run(plate: str, first: int, last: int, output: str, strength: float = 0.8,
        threshold: float = 0.08, depth: str = "", mask: str = "") -> dict:
    """The patterns are printf ones (%04d). Returns what was measured."""
    import numpy

    before = after = 0.0
    measured = 0
    kept, previous_out = {}, None

    def load(pattern, frame):
        if not (pattern and os.path.isfile(pattern % frame)):
            return None
        key = pattern % frame
        if key not in kept:
            kept[key] = _read(key)
        return kept[key]

    for frame in range(first, last + 1):
        current, spec = load(plate, frame)
        colour = current[..., :3]
        level = colour.max(axis=2) + 0.05
        deep = load(depth, frame)
        moving = load(mask, frame)
        total, weights = colour.copy(), numpy.ones(level.shape, "float32")
        still = numpy.ones(level.shape, bool)
        for other in (frame - 1, frame + 1):
            found = load(plate, other) if first <= other <= last else None
            if found is None:
                continue
            neighbour = found[0][..., :3]
            change = _box(numpy.abs(neighbour - colour).max(axis=2) / level)
            weight = numpy.clip((2.0 * threshold - change) / threshold, 0.0, 1.0)
            there = load(depth, other)
            if deep is not None and there is not None:
                gap = numpy.abs(there[0][..., 0] - deep[0][..., 0])
                weight = weight * (gap <= 0.02 * numpy.abs(deep[0][..., 0]) + 1e-4)
            if moving is not None:
                weight = weight * (moving[0][..., -1] < 0.5)
            still &= weight > 0.5
            weight = (weight * strength).astype("float32")
            total += neighbour * weight[..., None]
            weights += weight
        result = current.copy()
        result[..., :3] = total / weights[..., None]
        os.makedirs(os.path.dirname(output % frame) or ".", exist_ok=True)
        _write(output % frame, result, spec)
        if previous_out is not None:
            where = still & previous_out[1]
            if where.any():
                last_in = load(plate, frame - 1)[0][..., :3]
                before += float(numpy.abs(colour - last_in)[where].mean())
                after += float(numpy.abs(result[..., :3] - previous_out[0])[where].mean())
                measured += 1
        previous_out = (result[..., :3].copy(), still)
        for key in list(kept):      # only the frames still needed
            if key in (plate % (frame - 1), depth % (frame - 1) if depth else "",
                       mask % (frame - 1) if mask else ""):
                del kept[key]
    report = {"frames": last - first + 1,
              "flicker_before": round(before / max(measured, 1), 6),
              "flicker_after": round(after / max(measured, 1), 6),
              "note": "mean change between frames on the parts that hold still"}
    with open(os.path.join(os.path.dirname(output % first) or ".", "steady_report.json"),
              "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    return report


def build(plate: str = "", first: int = 1, last: int = 48, output: str = "",
          strength: float = 0.8, threshold: float = 0.08, depth: str = "",
          mask: str = "", run_job: bool = True) -> dict:
    import hou

    from houdini_copilot_bridge.handlers import job_handlers

    from .film import frame_pattern

    def ready(path: str) -> str:
        return frame_pattern(job_handlers._expand(path).replace("\\", "/")) if path else ""

    if not plate:
        raise ValueError('Give plate, the frames to steady: ".../shot.$F4.exr"')
    plate, depth, mask = ready(plate), ready(depth), ready(mask)
    if "%" not in plate or last < first:
        raise ValueError("plate needs a frame mark such as $F4, and last >= first.")
    lost = [f for f in range(first, last + 1) if not os.path.isfile(plate % f)]
    if lost:
        raise ValueError(f"{len(lost)} frames are missing, first {plate % lost[0]}")
    for label, pattern in (("depth", depth), ("mask", mask)):
        if pattern and not os.path.isfile(pattern % first):
            raise ValueError(f"No {label} frame at {pattern % first}")
    if not output:
        folder, file = os.path.split(plate)
        output = f"{folder}/steady/{file}"
    output = ready(output)
    if output % first == plate % first:
        raise ValueError("output must not be the plate itself.")
    settings = {"plate": plate, "first": first, "last": last, "output": output,
                "strength": strength, "threshold": threshold, "depth": depth, "mask": mask}
    hython = os.path.join(hou.text.expandString("$HFS"), "bin",
                          "hython.exe" if os.name == "nt" else "hython").replace("\\", "/")
    argv = [hython, os.path.abspath(__file__).replace("\\", "/"), json.dumps(settings)]
    result = {"output": output, "frames": [first, last], "command": argv,
              "report": os.path.dirname(output % first) + "/steady_report.json",
              "check": "read the report when the job is done, then compare frame pairs"}
    if run_job:
        marks = output.replace("%04d", "####").replace("%d", "#")
        result.update(job_handlers._start(command=argv, outputs=[marks],
                                          frames=[first, last]))
    return result


if __name__ == "__main__":
    print(json.dumps(run(**json.loads(sys.argv[1]))))
