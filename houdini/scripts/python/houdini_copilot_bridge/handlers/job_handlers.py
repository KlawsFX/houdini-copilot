"""Start a job (houdini_copilot.jobs) from the open Houdini session.

Waiting for one needs no Houdini: the tool server reads the job's files, so
it works while Houdini is busy.
"""

from __future__ import annotations

# Built-in
import os
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

# Third-party
import hou

# Internal
from houdini_copilot import batchqueue, guard, jobs, runner, shots, turns
from houdini_copilot_bridge.dispatcher import register_handler

_EXE = ".exe" if os.name == "nt" else ""


def _python() -> str:
    """A Python for the job's supervisor, which needs no licence."""
    found = runner.find_mcp_command()
    if found:
        return found[0]
    for path in (Path(sys.prefix) / "python.exe", Path(sys.prefix) / "bin" / "python3"):
        if path.is_file():
            return str(path)
    return sys.executable


def _environment(for_houdini: bool) -> dict:
    """The environment of the work: no keys, and for a program that is not
    Houdini none of Houdini's Python setup."""
    drop = set(runner.STRIP_ENV)
    if for_houdini:
        drop -= {"PYTHONPATH"}
        drop.add("HOME")        # it would move Houdini's preference folder
    return {k: v for k, v in os.environ.items() if k.upper() not in drop}


def _expand(text: str) -> str:
    """$HIP, $HIPNAME and $JOB, leaving frame marks such as $F4 alone."""
    for name in ("HIPNAME", "HIP", "JOB"):
        value = hou.getenv(name) or ""
        text = re.sub(r"\$(\{%s\}|%s(?![A-Za-z0-9_]))" % (name, name),
                      lambda _found: value, str(text))
    return text


def _span(frames) -> list:
    if len(frames) not in (1, 2, 3):
        raise ValueError("frames is [start, end] or [start, end, step]")
    start, end = frames[0], frames[1] if len(frames) > 1 else frames[0]
    step = frames[2] if len(frames) > 2 and frames[2] > 0 else 1
    if end < start:
        raise ValueError("frames: the end is before the start")
    return [start, end, step]


def _program(argv: list, cwd: str, patterns: list) -> dict:
    name = argv[0]
    if not os.path.dirname(name):       # husk, hython ... are in $HFS/bin
        hfs = os.path.join(hou.text.expandString("$HFS"), "bin")
        argv[0] = shutil.which(name) or shutil.which(name, path=hfs) or name
    folder = jobs.create(argv, patterns, cwd=cwd, label=shlex.join(argv)[:120])
    jobs.launch(folder, _python(), _environment(False))
    return {"job": folder.name}


def _save_copy(path: str) -> None:
    """A copy of the scene as it is now, unsaved work included. `mwrite -n`
    does not rename the session or mark it saved."""
    quoted = f"'{path}'" if "'" not in path else '"%s"' % path.replace("$", "\\$")
    with guard.trusted():               # a copy elsewhere: the .hip is untouched
        _out, error = hou.hscript(f"mwrite -n {quoted}")
    if not os.path.isfile(path):
        raise RuntimeError(f"Could not save a copy of the scene. {error}".strip())


def _wants_card(node) -> bool:
    """True for a render that uses a graphics card, so it waits for one."""
    name = node.type().name().split("::")[0].lower()
    if any(word in name for word in ("redshift", "octane")):
        return True
    for parm_name in ("engine", "renderer"):
        parm = node.parm(parm_name)
        if parm is not None and "xpu" in parm.evalAsString().lower():
            return True
    if not name.startswith("usdrender"):
        return False
    try:        # the engine is in the stage's render settings
        loppath = node.parm("loppath")
        source = (hou.node(loppath.eval()) if loppath is not None and loppath.eval()
                  else next(iter(node.inputs()), None))
        for prim in source.stage().Traverse():
            engine = prim.GetAttribute("karma:global:engine")
            if engine and str(engine.Get()).lower() == "xpu":
                return True
    except (AttributeError, hou.Error):
        pass
    return False


def _renders(node) -> bool:
    """True for a node that runs husk, which takes a render slot."""
    name = node.type().name().split("::")[0].lower()
    return name.startswith("usdrender") or "karma" in name


def _node(path: str, frames, outputs) -> dict:
    node = hou.node(path)
    if isinstance(node, hou.ObjNode) and node.displayNode() is not None \
            and batchqueue._writer(node) is None:
        node = node.displayNode()
    if node is None:
        raise ValueError(f"Node not found: {path}")
    writer = batchqueue._writer(node)
    if writer is None and not isinstance(node, hou.SopNode):
        raise ValueError(
            f"{path} is not a render, cache or SOP node" + (
                ". To render the stage, add a karma node after it and start that"
                if isinstance(node, hou.LopNode) else ""))

    if frames:
        span = _span(frames)
    elif writer is not None:
        span = list(batchqueue._frame_range(node))
    else:
        span = [hou.frame(), hou.frame(), 1]
    numbers = batchqueue.frame_list(*span)
    hip = hou.getenv("HIP") or ""
    job_id = jobs.new_id()
    folder = jobs.folder_of(job_id)

    save_to = ""
    if writer is None:      # a plain SOP: its geometry is the output
        mark = ".$F4" if len(numbers) > 1 else ""
        save_to = f"{folder.as_posix()}/out/{node.name()}{mark}.bgeo.sc"
        patterns = [hou.text.expandStringAtFrame(save_to, f) for f in numbers]
    else:
        name = batchqueue._output_parm(node) or batchqueue._output_parm(writer)
        parm = (node.parm(name) or writer.parm(name)) if name else None
        written = [parm.evalAtFrame(f) for f in numbers] if parm is not None else []
        if outputs:
            patterns = jobs.expand_outputs([_expand(o) for o in outputs], span, hip)
        elif not written or any(p.strip() in ("", "ip", "md") or p.startswith("op:")
                                for p in written):
            raise ValueError(f"Cannot tell which files {path} writes: pass `outputs`.")
        else:
            patterns = jobs.expand_outputs(written, None, hip)

    if writer is not None:
        shots.refuse(patterns, hip)
    hython = os.path.join(hou.text.expandString("$HFS"), "bin", "hython" + _EXE)
    suffix = Path(hou.hipFile.basename()).suffix or ".hip"
    scene = (folder / ("scene" + suffix)).as_posix()
    spec = {"path": node.path(), "frames": span, "scene": scene,
            "hip": hou.hipFile.path(), "save_to": save_to}
    worker = Path(jobs.__file__).with_name("jobnode.py")
    label = node.path() + ("" if len(numbers) < 2 else
                           f" frames {numbers[0]}-{numbers[-1]}")
    jobs.create([hython, str(worker), str(folder)], patterns, label=label,
                job_id=job_id, node=spec,
                wants_card=writer is not None and (_wants_card(node) or _wants_card(writer)),
                renders=writer is not None and (_renders(node) or _renders(writer)))
    try:
        _save_copy(scene)
        jobs.launch(folder, _python(), _environment(True))
    except Exception as exc:
        jobs.never_started(folder, str(exc))
        raise
    result = {"job": job_id, "frames": len(numbers)}
    if len(numbers) > 1:        # [1, 49] is often meant as two frames
        result["renders"] = f"{numbers[0]} to {numbers[-1]}"
    if save_to:
        result["saves"] = save_to
    peak = jobs.last_peak(node.path(), hou.hipFile.path())
    free, commit, total = turns.memory()
    low = turns.lowest(free, commit)
    if peak and low is not None and peak > low - turns.keep_gb(total):
        result["note"] = (f"The last run of this node held up to {peak:.0f} GB; "
                          f"{max(0.0, low - turns.keep_gb(total)):.0f} GB can be had now.")
    return result


def _resume(job_id: str) -> dict:
    folder = jobs.resume(job_id)
    job = jobs.read_json(folder / "job.json")
    jobs.launch(folder, _python(), _environment(bool(job.get("node"))))
    result = {"job": folder.name, "files": len(job["outputs"])}
    if job.get("node"):
        result["note"] = ("It uses the scene as it was for that job. A simulation "
                          "cooks again from its first frame.")
    return result


def _start(*, node: str = "", frames: list | None = None, command: list | None = None,
           outputs: list | None = None, resume: str = "", **_: Any) -> dict[str, Any]:
    if sum(map(bool, (node, command, resume))) != 1:
        raise ValueError("Give one of `node`, `command` or `resume`.")
    if resume:
        return _resume(resume)
    if node:
        return _node(node, frames, outputs)
    hip = hou.getenv("HIP") or ""
    cwd = hip if os.path.isdir(hip) else str(Path.home())
    patterns = jobs.expand_outputs([_expand(o) for o in outputs or ()],
                                   _span(frames) if frames else None, cwd)
    shots.refuse(patterns, hip)
    return _program([_expand(a) for a in command], cwd, patterns)


register_handler("jobs.start", _start)
