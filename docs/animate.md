# Animate: text to motion

The **Animate** page turns ordered text segments into one motion clip with
NVIDIA [Kimodo](https://github.com/nv-tlabs/kimodo) and imports it as a KineFX
skeleton (`kinefx::mocapimport`, scaled to metres). Kimodo runs in its own
environment; Houdini only launches it.

Status: working. Kimodo 1.0.0 in `.venv-motion` generates on an RTX 2080 Ti
(a card NVIDIA does not list as tested): about 55 s per clip, almost all of it
loading the text encoder on the CPU; the diffusion itself takes about 2 s,
uses 1.5 GB of VRAM and briefly draws close to 300 W. Output is a 78-joint
SOMA skeleton at 30 fps that imports at the right scale (1.73 m), upright and
on the ground. `tests/motion_probe.py` runs one generation exactly as the
page does; the page itself is otherwise tested with a stand-in generator
(`tests/fake_kimodo.py`).

Install the runtime (about 3 GB for PyTorch, then about 16 GB of model
downloads on first use). Kimodo builds a small C++ extension, so it needs
Visual Studio Build Tools and CMake; installing `cmake` into the same
environment and putting it on PATH for the build is enough:

```
uv venv .venv-motion --python 3.11
uv pip install --python .venv-motion/Scripts/python.exe torch --index-url https://download.pytorch.org/whl/cu126
uv pip install --python .venv-motion/Scripts/python.exe cmake
set PATH=%CD%\.venv-motion\Scripts;%PATH%
uv pip install --python .venv-motion/Scripts/python.exe "git+https://github.com/nv-tlabs/kimodo.git"
```

Kimodo's text encoder is the gated `meta-llama/Meta-Llama-3-8B-Instruct`:
request access on its Hugging Face page, create a read token, then run
`.venv-motion\Scripts\hf.exe auth login`.

Things to know:

- The text encoder alone needs about 14 GB of VRAM, so the page runs it on the
  CPU (`TEXT_ENCODER_DEVICE=cpu`); the motion model then needs under 3 GB.
- NVIDIA lists RTX 30-series and newer as tested. Older cards are untested.
- Each segment is at most 10 s. Output is 30 fps on the SOMA skeleton.
- Code is Apache-2.0; the SOMA checkpoints are under the NVIDIA Open Model
  License. The Llama encoder has Meta's own licence.

Not built: video to motion (NVIDIA GEM-X, which writes SOMA parameters rather
than BVH, so it needs a converter) and real-time control (NVIDIA ARDY, which
is Linux-only).
