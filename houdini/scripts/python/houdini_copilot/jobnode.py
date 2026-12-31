"""A node job: render, cache or cook one node of a copy of the scene.

    hython jobnode.py <job folder>

Started by the job's supervisor (jobs.py). It loads the copy that was taken
when the job was made, gives it the original scene's name so $HIP and $HIPNAME
point where they did, and runs the node's frames through the render queue's
engine (batchqueue.py). Nothing is ever saved over the scene.
"""

from __future__ import annotations

import os
import re
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _layers_of(path: str) -> list:
    """The layers of a picture, so a missing one is noticed; [] when not one."""
    try:
        from houdini_copilot_bridge import sheets
        return list(sheets.Picture(path).parts)[:24]
    except Exception:
        return []


def runs(frames: list, step: float) -> list:
    """[(start, end)] of the unbroken stretches of these frame numbers."""
    found: list = []
    for frame in frames:
        if found and abs(frame - found[-1][1] - step) < 1e-6:
            found[-1][1] = frame
        else:
            found.append([frame, frame])
    return [(start, end) for start, end in found]


def _engine_of(path: str) -> str:
    """"xpu" or "cpu" as a Karma picture itself says, else ""."""
    try:
        import OpenImageIO as oiio
        source = oiio.ImageInput.open(path)
        if source is None:
            return ""
        try:
            stats = source.spec().getattribute("husk:render_stats") or ""
        finally:
            source.close()
        found = re.search(r'"engine"\s*:\s*"(\w+)"', str(stats))
        return found.group(1) if found else ""
    except Exception:
        return ""


def main(folder: Path) -> int:
    import hou

    from houdini_copilot import batchqueue, jobs

    spec = jobs.read_json(folder / "job.json")["node"]
    start, end, step = spec["frames"]
    # A resumed job gives `only` the frames that are still to do.
    queue = [batchqueue.Job(path=spec["path"], start=first, end=last, step=step,
                            save_to=spec.get("save_to", ""))
             for first, last in (runs(spec["only"], step) if spec.get("only")
                                 else [(start, end)])]
    progress = {"done": 0, "total": sum(job.total for job in queue)}
    log = folder / "log.txt"
    read = [log.stat().st_size if log.is_file() else 0]

    def card_error() -> str:
        """What the card reported since the last look, or ""."""
        sys.stdout.flush()
        found = jobs._card_error(folder, read[0])
        read[0] = log.stat().st_size if log.is_file() else 0
        return found

    def save():
        jobs.write_json(folder / "progress.json", progress)

    try:
        try:
            hou.hipFile.load(spec["scene"], suppress_save_prompt=True,
                             ignore_load_warnings=True)
        except hou.LoadWarning as warning:
            print(warning)
        hou.hipFile.setName(spec["hip"])
        here = hou.getenv("HIP")
        if here and os.path.isdir(here):
            os.chdir(here)          # relative output paths, as in the session
        node = hou.node(spec["path"])
        if node is None:
            raise RuntimeError(f"Node {spec['path']} is not in the scene copy")
        if spec.get("save_to", "") == "" and batchqueue.use_xpu(node):
            print("The settings ask for Karma XPU but the node names the CPU "
                  "renderer: rendering this copy with XPU.", flush=True)
        progress["rendering"] = True
        save()

        def say(_index, _frame, message):
            print(message, flush=True)

        engine = batchqueue.QueueEngine(queue, say)
        more = True
        while more:
            job = next((j for j in queue if j.status in ("waiting", "running")), None)
            done = job.frames_done if job else 0
            more = engine.step()
            if job and job.frames_done > done:
                frame = job.frames()[done]
                error = card_error()
                if error:       # the card may have written a black picture
                    print(f"The card reported {error} on frame {frame:g}: once more.",
                          flush=True)
                    if batchqueue.one_file(job, job.frames()):
                        batchqueue.run_range(job, job.frames())
                    else:
                        batchqueue.run_frame(job, frame)
                    if card_error():
                        progress.setdefault("suspect", []).append(frame)
                if job.output and "layers" not in progress:
                    progress["engine"] = _engine_of(job.output)
                    progress["layers"] = _layers_of(job.output)
            progress["done"] = sum(j.frames_done for j in queue)
            save()
        failed = next((j for j in queue if j.status != "done"), None)
        if failed:
            progress["error"] = failed.error or engine.reason
    except Exception as exc:
        traceback.print_exc()
        progress["error"] = batchqueue._message(exc)
    save()
    return 1 if progress.get("error") else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
