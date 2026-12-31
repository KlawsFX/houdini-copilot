"""Whose turn it is. A job starts only with memory to spare and, if it renders
on a graphics card, with a card of its own. No more than two renders run at
once, those started outside the job runner included. While it runs, the newest
job is paused when memory runs short, so the computer does not page itself to
death.

Both free memory and free "commit" (RAM plus page file not yet promised to a
program) count: Windows crashes on the second while the first still looks fine.

Plain Python: no Houdini, no Qt.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import hardware, procs

KEEP_GB = 10.0          # left free for everything else; a fifth on small PCs
SPACING = 45.0          # between two starts, so the first one's memory shows
CARD_PROGRAMS = ("husk",)       # outside renders that hold a card
MAX_RENDERS = 2         # husks at once: a third only waits, without saying so
_GB = 1024.0 ** 3


# --------------------------------------------------------------------- memory

def memory() -> tuple[float | None, float | None, float | None]:
    """(free RAM, free commit, total RAM) in GB; None for what cannot be read."""
    try:
        if sys.platform == "win32":
            import ctypes
            state = hardware._MemStatus()
            state.dwLength = ctypes.sizeof(state)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
                return (state.ullAvailPhys / _GB, state.ullAvailPageFile / _GB,
                        state.ullTotalPhys / _GB)
            return None, None, None
        total, free = hardware._read_ram()
        return free, None, total
    except Exception:
        return None, None, None


def _setting(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def keep_gb(total: float | None) -> float:
    return _setting("HOUDINI_COPILOT_KEEP_GB",
                    min(KEEP_GB, total / 5) if total else KEEP_GB)


def spacing() -> float:
    return _setting("HOUDINI_COPILOT_JOB_SPACING", SPACING)


def lowest(free: float | None, commit: float | None) -> float | None:
    known = [value for value in (free, commit) if value is not None]
    return min(known) if known else None


def describe(free, commit) -> str:
    text = f"{free:.1f} GB of memory free" if free is not None else "memory is short"
    return text + (f", {commit:.1f} GB left to commit" if commit is not None else "")


# ---------------------------------------------------------------------- cards

def _smi(*query) -> list[list[str]]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        done = subprocess.run(
            ["nvidia-smi", *query, "--format=csv,noheader"], capture_output=True,
            text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    return [[cell.strip() for cell in line.split(",", 2)]
            for line in done.stdout.splitlines() if line.strip()]


def cards() -> dict[str, int]:
    """{uuid: index} of the graphics cards."""
    return {row[1]: int(row[0]) for row in _smi("--query-gpu=index,uuid")
            if len(row) == 2 and row[0].isdigit()}


def outside_renders(found: dict[str, int], ours: set[int]) -> set[int]:
    """Cards held by a render that no job of ours started."""
    taken = set()
    for row in _smi("--query-compute-apps=gpu_uuid,pid,name"):
        if len(row) < 3 or row[0] not in found or not row[1].isdigit():
            continue
        name = row[2].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if int(row[1]) not in ours and name.startswith(CARD_PROGRAMS):
            taken.add(found[row[0]])
    return taken


def braking(card: int) -> str:
    """Says so when a card is slowing itself for heat, else ""."""
    for row in _smi("--query-gpu=index,clocks_throttle_reasons.hw_thermal_slowdown,"
                    "temperature.gpu"):
        if len(row) == 3 and row[0] == str(card) and row[1] == "Active":
            return (f"graphics card {card} is slowing itself for heat ({row[2]} C): "
                    "its frames take longer")
    return ""


def command_wants_card(command: list) -> bool:
    """husk renders on a card unless it is told to use the processor."""
    if not command:
        return False
    name = str(command[0]).replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not name.startswith("husk"):
        return False
    words = " ".join(str(part).lower() for part in command[1:])
    return "--engine cpu" not in words and "--engine=cpu" not in words


def max_renders() -> int:
    return int(_setting("HOUDINI_COPILOT_MAX_RENDERS", MAX_RENDERS))


def husks() -> set:
    """The ids of every husk running on this computer."""
    return set(procs.named("husk"))


def command_renders(command: list) -> bool:
    """True when the command is husk itself, on a card or the processor."""
    name = str(command[0] if command else "").replace("\\", "/").rsplit("/", 1)[-1]
    return name.lower().startswith("husk")


# ----------------------------------------------------------------------- turns

@contextlib.contextmanager
def lock(folder: Path, stale: float = 60.0):
    """One supervisor decides at a time, or two would take the same card."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "turn.lock"
    while True:
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - path.stat().st_mtime > stale:
                    path.unlink()
            except OSError:
                pass
            time.sleep(0.05)
    try:
        yield
    finally:
        os.close(handle)
        with contextlib.suppress(OSError):
            path.unlink()


def turn(job: dict, others: list[dict], free_cards: list[int], short: str,
         now: float, outside: int = 0) -> tuple[str, str]:
    """(what `job` waits for, in words; its kind), or ("", "") to start now.
    `others` are the unfinished jobs, `short` says memory is too low and
    `outside` counts the husks no job started."""
    if short:
        return f"waiting for memory: {short}", "memory"
    if any(o["state"] == "running" and now - o.get("started", 0) < spacing()
           for o in others):
        return "waiting: another job has only just started", "spacing"
    if job.get("wants_card") and not free_cards:
        return ("waiting for a graphics card (a render on the processor: "
                "husk --engine cpu)", "card")
    renders = outside + sum(max(o.get("husks", 0), 1 if o.get("renders") else 0)
                            for o in others if o["state"] == "running")
    full = renders >= max_renders()
    if job.get("renders") and full:
        return (f"waiting for a free render slot: {renders} renders are running "
                f"({outside} not started by the job runner)", "slot")
    for other in others:
        if (other["state"] == "waiting" and other["created"] < job["created"]
                and (free_cards or not other.get("wants_card"))
                and not (full and other.get("renders"))):
            return f"waiting: {other['job']} was first", "queue"
    return "", ""


def should_pause(job: dict, others: list[dict], free: float, keep: float) -> bool:
    """`free` is the lower of free memory and free commit. The newest job
    gives way first; a lone job is held only when memory is nearly gone."""
    older = [o for o in others if o["state"] == "running"
             and o.get("started", 0) < job.get("started", 0)]
    if job.get("paused"):
        return free < keep * 0.8 or any(o.get("paused") for o in older)
    if free < keep * 0.2:
        return True
    return free < keep * 0.4 and any(not o.get("paused") for o in older)
