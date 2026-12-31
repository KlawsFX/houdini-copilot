"""Run the real Kimodo generator exactly as the Animate page does.

    .venv/Scripts/python.exe tests/motion_probe.py "A person walks forward" 3 [gpu]

Prints the generator's output tail, what the page would tell the user on
failure, and the BVH facts on success. Needs .venv-motion (see docs/animate.md).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import motion, runner  # noqa: E402


def main() -> None:
    prompt = sys.argv[1] if len(sys.argv) > 1 else "A person walks forward"
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
    gpu = sys.argv[3] if len(sys.argv) > 3 else ""
    command = motion.find_generator()
    if command is None:
        raise SystemExit(motion.NOT_INSTALLED)
    stem = motion.new_output_stem(motion.clean_prompt(prompt))
    args = command + motion.build_args([(prompt, seconds)], stem, seed=7, steps=50)
    env = {**runner.clean_env(dict(os.environ)), **motion.generator_env(gpu)}
    started = time.time()
    peak: dict[str, float] = {}
    running = threading.Event()
    running.set()

    def watch_power() -> None:
        """Record each GPU's peak power draw and memory while generating."""
        while running.is_set():
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=index,power.draw,memory.used",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5).stdout
                for line in out.splitlines():
                    index, watts, used = [p.strip() for p in line.split(",")]
                    peak[f"gpu{index}_watts"] = max(peak.get(f"gpu{index}_watts", 0), float(watts))
                    peak[f"gpu{index}_mib"] = max(peak.get(f"gpu{index}_mib", 0), float(used))
            except Exception:
                pass
            time.sleep(1.0)

    threading.Thread(target=watch_power, daemon=True).start()
    done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(stem.parent))
    running.clear()
    output = (done.stdout or "") + (done.stderr or "")
    print(f"exit {done.returncode} after {time.time() - started:.0f}s")
    print("peak GPU draw and memory:", peak)
    print("--- output tail")
    print("\n".join(output.strip().splitlines()[-25:]))
    bvh = motion.find_bvh(stem.parent)
    if done.returncode != 0 or bvh is None:
        print("--- the page would say")
        print(motion.explain_failure(output, done.returncode))
        sys.exit(1)
    print("--- result")
    print(bvh, motion.bvh_info(bvh))


if __name__ == "__main__":
    main()
