"""A stand-in for Kimodo's generate script: same arguments, writes a BVH.

The motion is a crude procedural walk (not a model output); it exists so the
Animate page and the KineFX import can be tested without PyTorch, model
downloads or a GPU. Records its arguments and environment to FAKE_KIMODO_LOG.

FAKE_KIMODO_FAIL=gated makes it fail the way a missing Hugging Face grant does.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

# name, parent index, offset in centimetres (like mocap BVH files)
JOINTS = [
    ("Hips", -1, (0, 95, 0)),
    ("Spine", 0, (0, 20, 0)), ("Chest", 1, (0, 25, 0)), ("Head", 2, (0, 30, 0)),
    ("LeftArm", 2, (18, 20, 0)), ("LeftForeArm", 4, (28, 0, 0)), ("LeftHand", 5, (26, 0, 0)),
    ("RightArm", 2, (-18, 20, 0)), ("RightForeArm", 7, (-28, 0, 0)), ("RightHand", 8, (-26, 0, 0)),
    ("LeftUpLeg", 0, (10, 0, 0)), ("LeftLeg", 10, (0, -45, 0)), ("LeftFoot", 11, (0, -45, 0)),
    ("RightUpLeg", 0, (-10, 0, 0)), ("RightLeg", 13, (0, -45, 0)), ("RightFoot", 14, (0, -45, 0)),
]
FPS = 30


def hierarchy() -> str:
    children = {i: [j for j, (_n, p, _o) in enumerate(JOINTS) if p == i]
                for i in range(len(JOINTS))}
    lines = ["HIERARCHY"]

    def emit(index: int, depth: int) -> None:
        name, parent, offset = JOINTS[index]
        pad = "  " * depth
        lines.append(f"{pad}{'ROOT' if parent < 0 else 'JOINT'} {name}")
        lines.append(pad + "{")
        lines.append(f"{pad}  OFFSET {offset[0]} {offset[1]} {offset[2]}")
        channels = ("6 Xposition Yposition Zposition " if parent < 0 else "3 ")
        lines.append(f"{pad}  CHANNELS {channels}Zrotation Xrotation Yrotation")
        for child in children[index]:
            emit(child, depth + 1)
        if not children[index]:
            lines.extend([f"{pad}  End Site", pad + "  {",
                          f"{pad}    OFFSET 0 -8 0", pad + "  }"])
        lines.append(pad + "}")

    emit(0, 0)
    return "\n".join(lines)


def frame(t: float) -> str:
    swing = 30 * math.sin(t * 2 * math.pi * 1.6)
    values = []
    for name, parent, _offset in JOINTS:
        if parent < 0:
            values += [0, 95 + 2 * math.sin(t * 2 * math.pi * 3.2), 110 * t]
        x = {"LeftUpLeg": swing, "RightUpLeg": -swing,
             "LeftLeg": max(0.0, -swing), "RightLeg": max(0.0, swing),
             "LeftArm": -swing * 0.6, "RightArm": swing * 0.6}.get(name, 0.0)
        values += [0, x, 0]
    return " ".join(f"{v:.4f}" for v in values)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("prompt")
    parser.add_argument("--model")
    parser.add_argument("--duration", default="5.0")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--diffusion_steps", type=int, default=100)
    parser.add_argument("--bvh", action="store_true")
    parser.add_argument("--output", default="output")
    args = parser.parse_args()

    log = os.environ.get("FAKE_KIMODO_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "args": vars(args),
                "env": {k: os.environ.get(k) for k in (
                    "TEXT_ENCODER_DEVICE", "CUDA_VISIBLE_DEVICES", "PYTHONHOME")},
            }) + "\n")

    if os.environ.get("FAKE_KIMODO_FAIL") == "gated":
        print("OSError: You are trying to access a gated repo. Access to model "
              "meta-llama/Meta-Llama-3-8B-Instruct is restricted.", file=sys.stderr)
        sys.exit(1)

    seconds = sum(float(part) for part in args.duration.split())
    frames = int(round(seconds * FPS))
    for step in range(0, 101, 25):
        print(f"denoising {step}%", flush=True)
        time.sleep(float(os.environ.get("FAKE_KIMODO_DELAY", "0.05")))
    body = "\n".join(frame(i / FPS) for i in range(frames))
    with open(args.output + ".bvh", "w", encoding="utf-8") as handle:
        handle.write(f"{hierarchy()}\nMOTION\nFrames: {frames}\n"
                     f"Frame Time: {1 / FPS:.6f}\n{body}\n")
    print("saved", args.output + ".bvh")


if __name__ == "__main__":
    main()
