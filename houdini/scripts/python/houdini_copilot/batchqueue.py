"""Overnight queue: run caches and renders of the open scene, one after the other.

The user lines up nodes that write something (geometry ROPs, SOP File Cache,
USD and Karma renders ...), presses Start and leaves. `QueueRunner` renders one
frame per timer tick inside this Houdini, checks free memory before every
frame, stops safely when the computer is about to run out, and writes a
Markdown report. No AI is involved. The hip file is never saved, loaded or
cleared.

Everything except `candidates()`, `run_frame()` and `QueueRunner` is plain
Python: it imports without Houdini and without Qt.
"""

from __future__ import annotations

import dataclasses
import re
import time
from datetime import datetime
from pathlib import Path

try:
    from PySide6 import QtCore
except ImportError:  # Houdini 20.5 and older
    try:
        from PySide2 import QtCore
    except ImportError:  # plain Python, for the pure parts only
        QtCore = None

from . import hardware, runner

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

STATUSES = ("waiting", "running", "done", "failed", "stopped", "skipped")

# Output parameters, read from the node types of Houdini 22. The first one a
# node has wins. `lopoutput` is left out for usdrender nodes: there it is only
# the temporary USD file, not what the render writes.
OUTPUT_PARMS = ("sopoutput", "picture", "vm_picture", "outputimage", "lopoutput",
                "copoutput", "dopoutput", "chopoutput", "outputfile", "filename",
                "file")
# Houdini 22 SOP and LOP caches (File Cache, Karma LOP ...) are wrappers; the
# node that really writes is a ROP inside them, under one of these names.
INNER_ROP_NAMES = ("render", "rop_usdrender", "rop")
# Where to look for nodes (TOP networks are out of scope).
ROOTS = ("/out", "/obj", "/stage")
_DESCEND = {"Object", "Sop", "Driver", "Lop", "Manager"}
MAX_FRAMES = 1_000_000


# ------------------------------------------------------------------- jobs

@dataclasses.dataclass
class Job:
    """One node to run, and what happened when it did."""
    path: str
    start: float
    end: float
    step: float = 1.0
    status: str = "waiting"      # one of STATUSES
    frames_done: int = 0
    seconds: float = 0.0
    output: str = ""             # the last file written (expanded), if known
    error: str = ""
    label: str = ""              # for lists: node name and type
    save_to: str = ""            # a SOP that writes nothing: cook it, save here

    def frames(self) -> list[float]:
        return frame_list(self.start, self.end, self.step)

    @property
    def total(self) -> int:
        return len(self.frames())

    def reset(self) -> None:
        self.status = "waiting"
        self.frames_done = 0
        self.seconds = 0.0
        self.output = ""
        self.error = ""


def _clean(value: float) -> float:
    """3.0 -> 3 (a frame that is a whole number prints without a decimal)."""
    return int(value) if float(value).is_integer() else float(value)


def frame_list(start: float, end: float, step: float = 1.0) -> list[float]:
    """The frames start, start+step ... up to and including end."""
    try:
        start, end, step = float(start), float(end), float(step)
    except (TypeError, ValueError):
        return []
    if step <= 0:
        step = 1.0
    frames: list[float] = []
    while len(frames) < MAX_FRAMES:
        frame = start + len(frames) * step
        if frame > end + 1e-6:
            break
        frames.append(_clean(round(frame, 6)))
    return frames


def memory_low() -> bool:
    """True when free memory is critically low (same limit as the watchdog),
    confirmed by a second reading so one blip does not stop the night."""
    try:
        for attempt in range(hardware.CONFIRM_READINGS):
            if not hardware.memory_critical(hardware.detect(fresh=True)):
                return False
            if attempt + 1 < hardware.CONFIRM_READINGS:
                time.sleep(0.3)
        return True
    except Exception:
        return False


# ------------------------------------------------------------- the scene

def _raw(node, name: str) -> str | None:
    """The unexpanded text of a string parameter, None if there is no such parm."""
    parm = node.parm(name)
    if parm is None:
        return None
    try:
        return parm.rawValue()
    except Exception:
        return ""


def _output_parm(node) -> str | None:
    skip = "lopoutput" if node.type().name().startswith("usdrender") else ""
    for name in OUTPUT_PARMS:
        if name != skip and node.parm(name) is not None:
            return name
    return None


def _output_text(node) -> str:
    """The output path as typed. Caches whose path is built by an expression
    (SOP File Cache) give the evaluated path instead."""
    explicit = node.parm("filemethod")
    try:
        if explicit is not None and explicit.eval() == 1 and node.parm("file"):
            return _raw(node, "file") or ""
    except Exception:
        pass
    name = _output_parm(node)
    if name is None:
        return ""
    raw = _raw(node, name) or ""
    if raw.startswith("{") or "`" in raw:      # an expression, not a path
        try:
            return str(node.parm(name).eval())
        except Exception:
            return ""
    return raw


def _inner_rop(node):
    """The ROP that really writes for a wrapper node (File Cache, Karma LOP)."""
    for name in INNER_ROP_NAMES:
        child = node.node(name)
        if child is not None and isinstance(child, hou.RopNode):
            return child
    try:
        for child in node.allSubChildren():
            if isinstance(child, hou.RopNode) and child.parent() == node:
                return child
    except Exception:
        pass
    return None


CPU_KARMA, XPU_KARMA = "BRAY_HdKarma", "BRAY_HdKarmaXPU"


def cpu_despite_xpu(rop) -> bool:
    """True for a render whose settings ask for Karma XPU although the ROP names
    the CPU renderer. Measured in Houdini 22.0.508: a Solaris Karma node set to
    XPU does this, and husk then renders on the processor without a word."""
    try:
        parm = rop.parm("renderer")
        if not rop.type().name().startswith("usdrender") or parm is None \
                or parm.eval() != CPU_KARMA:
            return False
        named = rop.parm("loppath")
        source = hou.node(named.eval()) if named is not None and named.eval() else None
        if source is None:
            source = rop if hasattr(rop, "stage") else rop.inputs()[0]
        stage = source.stage()
        chosen = rop.parm("rendersettings")
        prim = stage.GetPrimAtPath(chosen.eval()) if chosen is not None and chosen.eval() else None
        found = [prim] if prim else [p for p in stage.Traverse() if p.GetTypeName() == "RenderSettings"]
        engines = [p.GetAttribute("karma:global:engine") for p in found]
        return any(a and str(a.Get()).lower() == "xpu" for a in engines)
    except Exception:
        return False


def use_xpu(node) -> bool:
    """Name the XPU renderer on `node`'s ROP when its settings ask for XPU and
    it would not get it. Unlocks the asset, so only for a copy of the scene."""
    rop = _writer(node)
    if rop is None or not cpu_despite_xpu(rop):
        return False
    if rop.isInsideLockedHDA():
        node.allowEditingOfContents()
    rop.parm("renderer").set(XPU_KARMA)
    return True


def _writer(node):
    """The RopNode that renders `node`, or None when the queue cannot run it."""
    if isinstance(node, hou.RopNode):
        return node if _output_parm(node) else None
    if node.parm("execute") is not None and node.parm("trange") is not None:
        return _inner_rop(node)
    return None


def _frame_range(node) -> tuple:
    """(start, end, step) as the node would render it, without cooking."""
    now = _clean(hou.frame())
    try:
        mode = node.parm("trange")
        if mode is None:
            return (now, now, 1)
        items = mode.parmTemplate().menuItems()
        value = mode.eval()
        if 0 <= value < len(items) and items[value] == "off":
            return (now, now, 1)
        tup = node.parmTuple("f")
        if tup is None:
            return (now, now, 1)
        start, end, step = tup.eval()[:3]
        return (_clean(start), _clean(end), _clean(step) if step > 0 else 1)
    except Exception:
        return (now, now, 1)


def _walk(root):
    """Every node below `root`, except the insides of locked digital assets
    (a File Cache's own ROP is not something to queue separately)."""
    stack = [root]
    while stack:
        parent = stack.pop()
        for child in parent.children():
            yield child
            try:
                if child.childTypeCategory().name() not in _DESCEND:
                    continue
                if child.isLockedHDA() or _writer(child) is not None:
                    continue
                stack.append(child)
            except Exception:
                continue


def candidates() -> list[dict]:
    """Nodes in the scene that write something when run. Never cooks."""
    if hou is None:
        return []
    found: list[dict] = []
    for root_path in ROOTS:
        root = hou.node(root_path)
        if root is None:
            continue
        for node in _walk(root):
            try:
                if _writer(node) is None:
                    continue
                start, end, step = _frame_range(node)
                found.append({
                    "path": node.path(),
                    "type": node.type().name(),
                    "label": f"{node.name()}  ({node.type().description()})",
                    "frames": (start, end, step),
                    "output": _output_text(node),
                })
            except Exception:
                continue
    found.sort(key=lambda c: c["path"])
    return found


def selected_paths() -> list[str]:
    """Paths of the nodes selected in the scene (empty outside Houdini)."""
    try:
        return [n.path() for n in hou.selectedNodes()]
    except Exception:
        return []


def job_from_candidate(entry: dict) -> Job:
    start, end, step = entry["frames"]
    return Job(path=entry["path"], start=start, end=end, step=step,
               label=entry.get("label", ""))


def _message(exc: BaseException) -> str:
    """The useful part of a Houdini error (it starts with a stock sentence)."""
    lines = [ln.strip() for ln in str(exc).splitlines() if ln.strip()]
    lines = [ln for ln in lines if ln != "The attempted operation failed."]
    text = " ".join(lines) or type(exc).__name__
    text = re.sub(r"^Error:\s*", "", text)
    return text[:500]


def run_frame(job: Job, frame: float) -> None:
    """Run exactly one frame of one job. Raises on failure."""
    if hou is None:
        raise RuntimeError("Houdini is not available")
    node = hou.node(job.path)
    if node is None:
        raise RuntimeError(f"Node {job.path} no longer exists")
    rop = _writer(node)
    if rop is None and job.save_to and isinstance(node, hou.SopNode):
        _cook_frame(job, node, frame)
        return
    if rop is None:
        raise RuntimeError(f"{job.path} cannot be run by the queue")
    try:
        rop.render(frame_range=(frame, frame, 1))
    except hou.Error as exc:
        raise RuntimeError(_message(exc)) from exc
    try:
        name = _output_parm(node) or _output_parm(rop)
        if name:
            job.output = str((node.parm(name) or rop.parm(name)).evalAtFrame(frame))
    except Exception:
        pass


def one_file(job: Job, frames: list) -> bool:
    """True when the node writes one file for all of `frames` (Alembic, FBX,
    USD). Run a frame at a time, only the last frame would be left in it."""
    if hou is None or len(frames) < 2:
        return False
    try:
        node = hou.node(job.path)
        rop = _writer(node)
        name = _output_parm(node) or _output_parm(rop)
        parm = node.parm(name) or rop.parm(name)
        first = str(parm.evalAtFrame(frames[0]))
        return bool(first) and all(str(parm.evalAtFrame(f)) == first
                                   for f in frames[1:])
    except Exception:       # not a writer: run_frame says what is wrong
        return False


def run_range(job: Job, frames: list) -> None:
    """Render all of one job's frames in one call, into its one file."""
    node = hou.node(job.path)
    rop = _writer(node)
    try:
        rop.render(frame_range=(frames[0], frames[-1], job.step or 1))
    except hou.Error as exc:
        raise RuntimeError(_message(exc)) from exc
    name = _output_parm(node) or _output_parm(rop)
    job.output = str((node.parm(name) or rop.parm(name)).evalAtFrame(frames[0]))


def _cook_frame(job: Job, node, frame: float) -> None:
    """Cook a SOP at one frame and save its geometry."""
    try:
        hou.setFrame(frame)
        geometry = node.geometry()
        errors = node.errors()
        if errors or geometry is None:
            raise RuntimeError(" ".join(errors) or f"{job.path} has no geometry")
        path = hou.text.expandStringAtFrame(job.save_to, frame)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        geometry.saveToFile(path)
    except hou.Error as exc:
        raise RuntimeError(_message(exc)) from exc
    job.output = path


# ----------------------------------------------------------------- engine

class QueueEngine:
    """The queue logic without Qt: `step()` runs one frame (or settles one
    job), until nothing is left. `QueueRunner` calls it from a timer."""

    def __init__(self, jobs: list[Job], progress=None):
        self.jobs = jobs
        self.reason = ""
        self.finished = False
        self.started = datetime.now()
        self.ended: datetime | None = None
        self._progress = progress or (lambda index, frame, message: None)
        self._stop = False
        self._index = 0
        self._frames: list[float] | None = None
        self._clock = 0.0
        for job in jobs:
            job.reset()

    def stop(self) -> None:
        self._stop = True

    def _say(self, index: int, frame: float, message: str) -> None:
        try:
            self._progress(index, int(round(frame)), message)
        except Exception:
            pass

    def _end(self, reason: str) -> bool:
        self.reason = reason
        self.finished = True
        self.ended = datetime.now()
        return False

    def _abort(self, why: str, reason: str) -> bool:
        """Mark the running job and every later one stopped, and finish."""
        for number, job in enumerate(self.jobs[self._index:], self._index):
            if job.status in ("waiting", "running"):
                job.status = "stopped"
                job.error = why if number == self._index else f"not started: {why}"
        return self._end(reason)

    def step(self) -> bool:
        """Do one frame, or all the frames of a job that writes one file.
        True while there is more to do."""
        if self.finished:
            return False
        if self._stop:
            return self._abort("stopped by you", "Stopped by you.")
        while self._index < len(self.jobs) and self.jobs[self._index].status != "waiting" \
                and self.jobs[self._index].status != "running":
            self._index += 1
        if self._index >= len(self.jobs):
            failed = sum(1 for j in self.jobs if j.status == "failed")
            return self._end("All jobs ran." if not failed else
                             f"All jobs ran; {failed} failed.")
        job = self.jobs[self._index]
        if self._frames is None:
            self._frames = job.frames()
            if not self._frames:
                job.status = "skipped"
                job.error = "no frames in this range"
                self._frames = None
                self._index += 1
                return True
            job.status = "running"
        if memory_low():
            return self._abort("memory: free memory ran low",
                               "Stopped: free memory ran low. Nothing was lost; "
                               "the frames already written are on disk.")
        frame = self._frames[job.frames_done]
        total = len(self._frames)
        whole = job.frames_done == 0 and one_file(job, self._frames)
        part = (f"frames {_clean(frame)}-{_clean(self._frames[-1])}" if whole
                else f"frame {_clean(frame)}")
        where = (f"Job {self._index + 1} of {len(self.jobs)}: {job.path}, " + (
            f"{part} in one render (they share a file)" if whole else
            f"{part} ({job.frames_done + 1} of {total})"))
        self._say(self._index, frame, where)
        began = time.monotonic()
        try:
            if whole:
                run_range(job, self._frames)
            else:
                run_frame(job, frame)
        except Exception as exc:
            job.seconds += time.monotonic() - began
            job.status = "failed"
            job.error = f"{part}: {_message(exc)}"
            self._say(self._index, frame, f"{job.path} failed: {job.error}")
            self._frames = None
            self._index += 1
            return True
        job.seconds += time.monotonic() - began
        job.frames_done = total if whole else job.frames_done + 1
        index = self._index
        if job.frames_done >= total:
            job.status = "done"
            self._frames = None
            self._index += 1
        self._say(index, frame, f"{job.path}: {job.frames_done} of {total} frames")
        return True


class QueueRunner(QtCore.QObject if QtCore else object):
    """Runs a list of jobs inside this Houdini, one frame per timer tick, so
    the window stays alive between frames and Stop works."""

    if QtCore:
        progress = QtCore.Signal(int, int, str)     # job index, frame, message
        finished = QtCore.Signal(str)               # path of the report

    def __init__(self, parent=None, interval_ms: int = 25):
        super().__init__(parent)
        self._engine: QueueEngine | None = None
        self._busy = False
        self.report_path = ""
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._tick)

    def running(self) -> bool:
        return self._engine is not None and not self._engine.finished

    @property
    def reason(self) -> str:
        return self._engine.reason if self._engine else ""

    def start(self, jobs: list[Job]) -> None:
        if self.running():
            return
        self.report_path = ""
        self._engine = QueueEngine(list(jobs), self.progress.emit)
        self._timer.start()

    def stop(self) -> None:
        """Finish the frame being rendered, then stop; the rest are 'stopped'."""
        if not self.running():
            return
        self._engine.stop()
        if not self._busy:
            self._tick()

    def _tick(self) -> None:
        engine = self._engine
        if engine is None or self._busy:
            return
        self._busy = True
        try:
            try:
                more = engine.step()
            except Exception as exc:       # a bug must not leave the queue hanging
                for job in engine.jobs:
                    if job.status in ("waiting", "running"):
                        job.status = "stopped"
                        job.error = f"queue error: {exc}"
                engine._end(f"The queue stopped on an internal error: {exc}")
                more = False
        finally:
            self._busy = False
        if not more:
            self._timer.stop()
            path = ""
            try:
                path = str(write_report(engine.jobs, engine.started,
                                        engine.ended or datetime.now(), engine.reason))
            except Exception:
                pass
            self.report_path = path
            self.finished.emit(path)


# ----------------------------------------------------------------- report

def _as_datetime(value) -> datetime:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromtimestamp(float(value))
    except (TypeError, ValueError, OSError):
        return datetime.now()


def format_seconds(seconds: float) -> str:
    seconds = int(round(max(0.0, seconds)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("|", "/").strip()


def _folder(output: str) -> str:
    if not output:
        return ""
    return str(Path(output).parent).replace("\\", "/")


def queue_dir() -> Path:
    return runner.WORK_DIR / "queue"


def write_report(jobs: list[Job], started, ended, reason: str = "") -> Path:
    """Write the Markdown report of a queue run and return its path."""
    start, end = _as_datetime(started), _as_datetime(ended)
    folder = queue_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"queue-{start:%Y-%m-%d-%H%M%S}.md"
    number = 2
    while path.exists():
        path = folder / f"queue-{start:%Y-%m-%d-%H%M%S}-{number}.md"
        number += 1

    counts = {s: sum(1 for j in jobs if j.status == s) for s in STATUSES}
    frames_done = sum(j.frames_done for j in jobs)
    frames_all = sum(j.total for j in jobs)
    busy = sum(j.seconds for j in jobs)
    lines = [
        "# Overnight queue report", "",
        f"- Started: {start:%Y-%m-%d %H:%M:%S}",
        f"- Ended: {end:%Y-%m-%d %H:%M:%S}",
        f"- Why it ended: {reason or 'The queue ended.'}", "",
        "| Node | Frames | Time | Status | Output folder | Error |",
        "|---|---|---|---|---|---|",
    ]
    for job in jobs:
        lines.append("| " + " | ".join([
            _cell(job.path), f"{job.frames_done} of {job.total}",
            format_seconds(job.seconds), job.status,
            _cell(_folder(job.output)), _cell(job.error)]) + " |")
    lines += [
        "", "## Totals", "",
        f"- Jobs: {len(jobs)} ({counts['done']} done, {counts['failed']} failed, "
        f"{counts['stopped']} stopped, {counts['skipped']} skipped)",
        f"- Frames: {frames_done} of {frames_all}",
        f"- Render time: {format_seconds(busy)}",
        f"- Total time: {format_seconds((end - start).total_seconds())}", "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def latest_report() -> Path | None:
    """The newest report, or None when there is none."""
    try:
        reports = sorted(queue_dir().glob("queue-*.md"),
                         key=lambda p: (p.stat().st_mtime, p.name))
    except OSError:
        return None
    return reports[-1] if reports else None


def estimate_left(jobs: list[Job]) -> float | None:
    """Seconds left, once the running job has two frames done; else None.
    The running job uses its own pace, later jobs the pace so far."""
    current = next((j for j in jobs if j.status == "running"), None)
    if current is None or current.frames_done < 2 or current.seconds <= 0:
        return None
    left = (current.total - current.frames_done) * current.seconds / current.frames_done
    spent = sum(j.seconds for j in jobs if j.frames_done)
    made = sum(j.frames_done for j in jobs)
    pace = spent / made if made else 0.0
    for job in jobs:
        if job.status == "waiting":
            left += job.total * pace
    return left
