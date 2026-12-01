"""Text-to-motion: builds the Kimodo command and reads the BVH it writes.

Pure Python (no Qt, no hou). Kimodo runs in its own environment
(.venv-motion) because it needs PyTorch; Houdini only launches it and then
imports the resulting BVH with KineFX.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .runner import REPO_ROOT, WORK_DIR

# (label, Kimodo checkpoint name). SOMA checkpoints only: they are the ones
# that can write BVH and whose licence allows commercial use.
MODELS = (
    ("Kimodo SOMA · Rigplay", "Kimodo-SOMA-RP-v1.2"),
    ("Kimodo SOMA · SEED", "Kimodo-SOMA-SEED-v1.1"),
)

MIN_SECONDS = 0.5
MAX_SECONDS = 10.0  # per prompt; the model's own limit (300 frames at 30 fps)
DEFAULT_STEPS = 100

NOT_INSTALLED = (
    "The text-to-motion runtime is not installed. Create `.venv-motion` in "
    "the houdini-copilot folder (see **Animate** in the README), then try "
    "again."
)
_HF = REPO_ROOT / ".venv-motion" / "Scripts" / "hf.exe"
GATED_HINT = (
    "Kimodo's text encoder is the gated model "
    "`meta-llama/Meta-Llama-3-8B-Instruct`. Request access on its Hugging "
    "Face page, create a read token, then sign in from a terminal with "
    f"`\"{_HF}\" auth login`."
)


def find_generator() -> list[str] | None:
    """Command prefix that runs Kimodo's generate script, or None."""
    override = os.environ.get("HOUDINI_COPILOT_MOTION_CMD", "").strip()
    if override:
        return [str(part) for part in json.loads(override)]
    custom = os.environ.get("HOUDINI_COPILOT_MOTION_PYTHON", "").strip()
    candidates = [Path(custom)] if custom else []
    candidates += [
        REPO_ROOT / ".venv-motion" / "Scripts" / "python.exe",
        REPO_ROOT / ".venv-motion" / "bin" / "python",
    ]
    for python in candidates:
        if python.exists():
            return [str(python), "-m", "kimodo.scripts.generate"]
    return None


def clean_prompt(text: str) -> str:
    """One sentence per segment: Kimodo splits a prompt on full stops."""
    text = " ".join(text.split()).strip(" .")
    return text.replace(".", ",") + "." if text else ""


def validate(segments: list[tuple[str, float]]) -> str:
    """Return a problem description, or '' when the segments are usable."""
    if not any(clean_prompt(text) for text, _ in segments):
        return "Describe at least one action."
    for text, seconds in segments:
        if not clean_prompt(text):
            return "Every segment needs a description (or remove the empty one)."
        if not MIN_SECONDS <= seconds <= MAX_SECONDS:
            return (f"Each segment must be between {MIN_SECONDS:g} and "
                    f"{MAX_SECONDS:g} seconds.")
    return ""


def build_args(
    segments: list[tuple[str, float]],
    output_stem: Path,
    seed: int,
    steps: int = DEFAULT_STEPS,
    model: str = MODELS[0][1],
) -> list[str]:
    return [
        " ".join(clean_prompt(text) for text, _ in segments),
        "--model", model,
        "--duration", " ".join(f"{seconds:g}" for _, seconds in segments),
        "--seed", str(seed),
        "--diffusion_steps", str(steps),
        "--bvh",
        "--output", str(output_stem),
    ]


def generator_env(gpu: str = "") -> dict[str, str]:
    """Extra environment for the generator.

    The Llama-based text encoder alone needs about 14 GB of VRAM, more than
    an 11 GB card has, so it runs on the CPU; the motion model itself then
    needs under 3 GB.
    """
    env = {
        "TEXT_ENCODER_DEVICE": os.environ.get("TEXT_ENCODER_DEVICE", "cpu"),
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    if gpu != "":
        env["CUDA_VISIBLE_DEVICES"] = gpu
    return env


def new_output_stem(first_prompt: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "_", first_prompt.lower()).strip("_")[:32] or "motion"
    folder = WORK_DIR / "motion" / f"{time.strftime('%Y%m%d_%H%M%S')}_{slug}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / slug


def find_bvh(folder: Path) -> Path | None:
    """The newest BVH under folder (Kimodo decides the exact file name)."""
    files = sorted(folder.rglob("*.bvh"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def node_name(stem: Path) -> str:
    return "motion_" + stem.name


def bvh_info(path: Path) -> dict:
    """Joint count, frame count, fps, duration and rest-pose height."""
    joints = frames = 0
    frame_time = 0.0
    stack: list[tuple[float, float, float]] = []
    low = high = None
    root_name = ""
    root_children = 0
    root_at_origin = False
    channels: list[int] = []  # channel count per joint, in file order
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            words = raw.split()
            if not words:
                continue
            key = words[0]
            if key in ("ROOT", "JOINT"):
                joints += 1
                if key == "ROOT" and len(words) > 1:
                    root_name = words[1]
                elif len(stack) == 1:
                    root_children += 1
            elif key == "CHANNELS" and len(words) > 1:
                channels.append(int(words[1]))
            elif key == "{":
                stack.append(stack[-1] if stack else (0.0, 0.0, 0.0))
            elif key == "}":
                if stack:
                    stack.pop()
            elif key == "OFFSET" and stack and len(words) >= 4:
                parent = stack[-2] if len(stack) > 1 else (0.0, 0.0, 0.0)
                stack[-1] = tuple(p + float(w) for p, w in zip(parent, words[1:4]))
                if len(stack) == 1:
                    root_at_origin = all(abs(v) < 1e-9 for v in stack[-1])
                y = stack[-1][1]
                low = y if low is None else min(low, y)
                high = y if high is None else max(high, y)
            elif key == "Frames:":
                frames = int(words[1])
            elif key == "Frame" and len(words) >= 3:
                frame_time = float(words[2])
                break
    return {
        "joints": joints,
        "frames": frames,
        "fps": round(1.0 / frame_time, 3) if frame_time else 0.0,
        "seconds": round(frames * frame_time, 3),
        "height": round(high - low, 3) if high is not None else 0.0,
        # A placeholder root parked at the origin whose only child carries the
        # real translation (Kimodo writes "Root" above "Hips" like this). It
        # shows up as a long bone from the origin to the character.
        "static_root": root_name if (
            root_at_origin and root_children == 1
            and len(channels) > 1 and channels[1] == 6) else "",
    }


def suggest_scale(height: float) -> float:
    """BVH files are often in centimetres; Houdini works in metres."""
    return 0.01 if height > 10.0 else 1.0


def explain_failure(output: str, exit_code: int) -> str:
    lowered = output.lower()
    if "no module named" in lowered and "kimodo" in lowered:
        return NOT_INSTALLED
    if any(marker in lowered for marker in (
            "gated repo", "meta-llama", "401 client error", "access to model",
            "hf auth login", "huggingface-cli login")):
        return GATED_HINT
    if "out of memory" in lowered:
        return ("The GPU ran out of memory. Close other GPU applications or "
                "pick the other GPU, then try again.")
    tail = "\n".join(output.strip().splitlines()[-12:])
    return (f"The motion generator failed (exit code {exit_code})."
            + (f"\n\n```\n{tail}\n```" if tail else ""))
