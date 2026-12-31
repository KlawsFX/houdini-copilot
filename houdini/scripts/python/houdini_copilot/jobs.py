"""Long work in its own process: a node's render, cache, sim or cook, or an
outside program. It goes on when the AI's turn, the panel or Houdini closes.

A job is a folder in <Copilot folder>/jobs:

    job.json       what it is and how it ended. Written by the starter, then
                   only by the job's supervisor (or, once that is gone, by
                   whoever reads it next)
    process.json   the supervisor's process id and start time
    progress.json  frames done, for node jobs (jobnode.py)
    reported.json  output files already told about as new
    stop.json      someone asked for the job to stop
    log.txt        everything the work printed

A job waits for its turn (turns.py): memory to spare and, for a render on a
graphics card, a card of its own. While it runs it is paused if memory runs out,
and its memory is followed, to warn early when it will not fit. A job cut short
can be resumed: only what it did not write is done again.

The supervisor is this file run as a script: `python jobs.py <folder>`. A
process is identified by its id AND start time, because Windows reuses ids.
A job is done when every expected output exists and is new or changed since
the work began, whatever the exit code says.

Plain Python: no Houdini, no Qt.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

try:
    from . import batchqueue, procs, runner, turns
    from .procs import alive, identity, process_start
except ImportError:  # run as a script: the supervisor
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from houdini_copilot import batchqueue, procs, runner, turns
    from houdini_copilot.procs import alive, identity, process_start

FINISHED = ("done", "failed", "never started", "stopped")  # else waiting, running
TURN_WAIT = 48 * 3600.0     # seconds a job waits for memory or a card
TURN_POLL = 10.0
CALM_POLLS = 3              # after low memory, this long without it before a start
WATCH_POLL = 5.0            # how often a running job's memory is looked at
STOP_WAIT = 20.0
LAUNCH_GRACE = 60.0     # with no process recorded after this, it never started
QUIET = 2.0             # a file still being written is not reported as new
KEEP_DAYS = 14
IDLE_AFTER = 600.0      # no processor time for this long: probably stuck
IDLE_CPU = 5.0          # seconds of processor time that count as working
# What a card says when a render went wrong and may still have written a file.
CARD_ERROR = re.compile(r"cudaError\w+|CUDA_ERROR_\w+")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_started: list = []     # supervisors launched by this process


def home() -> Path:
    return runner.WORK_DIR / "jobs"


# ---------------------------------------------------------------------- files

def _retry(action, tries: int = 100):
    """Windows refuses to replace or open a file another process has open."""
    for attempt in range(tries):
        try:
            return action()
        except PermissionError:
            if attempt + 1 == tries:
                raise
            time.sleep(0.02)


def write_json(path: Path, data) -> None:
    """Replace a file in one step, so a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    _retry(lambda: os.replace(temp, path))


def read_json(path: Path, default=None):
    try:
        return json.loads(_retry(lambda: path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return default


# -------------------------------------------------------------------- outputs

_FRAME = re.compile(r"\$\{F(\d?)\}|\$F(\d?)(?![A-Za-z])|%0?(\d*)d|#+")


def _with_frame(text: str, frame) -> str:
    def fill(found):
        width = next((g for g in found.groups() if g), "")
        if found.group(0).startswith("#"):
            width = len(found.group(0))
        number = int(frame) if float(frame).is_integer() else frame
        return str(number).zfill(int(width or 0))
    return _FRAME.sub(fill, text)


def expand_outputs(outputs, frames=None, cwd: str = "") -> list[str]:
    """Absolute paths a job must write. A frame mark (####, $F4, %04d) gives
    one path per frame of `frames` [start, end, step]; without `frames` it
    becomes a wildcard: at least one such file."""
    span = batchqueue.frame_list(*frames[:3]) if frames else []
    found: list[str] = []
    for output in outputs or ():
        text = os.path.expanduser(str(output).strip())
        if not text:
            continue
        if _FRAME.search(text) and span:
            paths = [_with_frame(text, frame) for frame in span]
        else:
            paths = [_FRAME.sub("*", text)]
        for path in paths:
            path = os.path.normpath(os.path.join(cwd or os.getcwd(), path))
            path = path.replace("\\", "/")
            if path not in found:
                found.append(path)
    return found


def matches(pattern: str) -> list[str]:
    """The files that are one expected output (a path, or with * or ?)."""
    if "*" in pattern or "?" in pattern:
        return sorted(p.replace("\\", "/") for p in
                      glob.glob(pattern.replace("[", "[[]")) if os.path.isfile(p))
    return [pattern] if os.path.isfile(pattern) else []


def signature(path: str) -> list[int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return [stat.st_mtime_ns, stat.st_size]


def snapshot(patterns) -> dict:
    """What is there before the work begins, so old files do not count."""
    return {path: signature(path) for p in patterns for path in matches(p)}


def written(job: dict) -> tuple[list[str], list[str]]:
    """(files written since the job began, expected outputs still missing).
    An empty file does not count."""
    before = job.get("before")
    if before is None:
        return [], list(job["outputs"])
    new, missing = [], []
    for pattern in job["outputs"]:
        found = []
        for path in matches(pattern):
            now = signature(path)
            if now and now[1] > 0 and now != before.get(path):
                found.append(path)
        new += found
        if not found:
            missing.append(pattern)
    return new, missing


def _blank(path: str) -> bool:
    """True for a file of nothing but zeros, as a hard stop of the computer
    leaves behind."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
            handle.seek(max(0, os.path.getsize(path) - 4096))
            tail = handle.read(4096)
    except OSError:
        return True
    return not head.strip(b"\0") and not tail.strip(b"\0")


def left(job: dict) -> list[str]:
    """The expected outputs a job did not write, or may not have finished."""
    new, missing = written(job)
    redo = set(missing)
    if job.get("interrupted") and new:
        redo.update(path for path in new if _blank(path))
        redo.add(max(new, key=lambda path: (signature(path) or [0])[0]))   # half written?
    return [output for output in job["outputs"] if output in redo]


# ------------------------------------------------------------------- the jobs

def new_id() -> str:
    return "job-" + uuid.uuid4().hex[:8]


def folder_of(job_id: str) -> Path:
    if not re.fullmatch(r"job-[0-9a-f]+", str(job_id)):
        raise ValueError(f"{job_id!r} is not a job id.")
    return home() / job_id


def writing(outputs) -> str:
    """The id of an unfinished job that already writes one of these, or ""."""
    wanted = {os.path.normcase(p) for p in outputs}
    for folder in home().glob("job-*"):
        job = read_json(folder / "job.json")
        if (job and job["state"] not in FINISHED
                and wanted & {os.path.normcase(p) for p in job["outputs"]}
                and status(folder.name)["state"] not in FINISHED):
            return folder.name
    return ""


def create(command, outputs, *, cwd: str = "", label: str = "",
           job_id: str = "", **extra) -> Path:
    """Write a waiting job and return its folder. `outputs` come from
    expand_outputs; `extra` is kept in job.json."""
    if not outputs:
        raise ValueError("A job needs `outputs`: the files that show it worked.")
    other = writing(outputs)
    if other:
        raise ValueError(f"{other} is still writing these files. Wait for it "
                         "with wait_job instead of starting it again.")
    prune()
    folder = folder_of(job_id or new_id())
    folder.mkdir(parents=True, exist_ok=True)
    command = [str(part) for part in command]
    extra.setdefault("wants_card", turns.command_wants_card(command))
    extra.setdefault("renders", turns.command_renders(command))
    write_json(folder / "job.json", {
        "job": folder.name, "state": "waiting", "reason": "",
        "label": label or " ".join(command)[:120], "command": command,
        "cwd": cwd or str(folder), "outputs": list(outputs),
        "created": time.time(), **extra})
    return folder


def launch(folder: Path, python: str = "", env: dict | None = None):
    """Start the job's supervisor on its own, so it outlives whoever asked."""
    command = [python or sys.executable, str(Path(__file__).resolve()), str(folder)]
    env = dict(os.environ if env is None else env)
    env["PYTHONUNBUFFERED"] = "1"          # the log is read while the job runs
    with open(folder / "log.txt", "ab") as log:
        options = dict(stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                       env=env, cwd=str(folder), close_fds=True)
        try:
            if os.name != "nt":
                process = subprocess.Popen(command, start_new_session=True, **options)
            else:
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | _NO_WINDOW
                try:    # out of any job object, which would end it with us
                    process = subprocess.Popen(
                        command, creationflags=flags | 0x01000000, **options)
                except OSError:
                    process = subprocess.Popen(command, creationflags=flags, **options)
        except OSError as exc:
            never_started(folder, f"the job's process could not start: {exc}")
            raise
    write_json(folder / "process.json", identity(process.pid))
    _started.append(process)
    return process


def _end(folder: Path, job: dict, state: str, reason: str) -> None:
    job.update(state=state, reason=reason, ended=time.time())
    write_json(folder / "job.json", job)


def never_started(folder: Path, reason: str) -> None:
    _end(folder, read_json(folder / "job.json"), "never started", reason)


def settle(folder: Path, job: dict, interrupted: bool = False) -> None:
    """Decide how a job ended, from what it wrote."""
    progress = read_json(folder / "progress.json", {})
    new, missing = written(job)
    error = progress.get("error", "")
    code = job.get("returncode")
    stopped = (folder / "stop.json").exists()
    job.pop("paused", None)
    job.pop("stuck", None)
    if interrupted and not stopped:
        job["interrupted"] = True
        new = [path for path in new if not _blank(path)]
        missing += [o for o in job["outputs"] if o not in missing
                    and not any(path in new for path in matches(o))]
    if stopped and (missing or error):
        _end(folder, job, "stopped", "stopped with stop_job"
             + (f"; {len(new)} files were written and are kept" if new else ""))
        return
    if not missing and not error:
        state, reason = "done", ""
        if interrupted:
            reason = "its process was stopped, but every output had been written"
        elif code:
            reason = f"exit code {code}, but every output was written"
    else:
        # A node job that never got to its first frame never started.
        begun = not job.get("node") or progress.get("rendering") or new
        state = "failed" if begun else "never started"
        why = []
        if interrupted:
            why.append("the process ended before it finished "
                       "(killed, or the computer restarted)")
        elif code is not None:
            why.append(f"exit code {code}")
        if error:
            why.append(error)
        if missing:
            why.append(f"{len(missing)} of {len(job['outputs'])} outputs not written, "
                       f"e.g. {', '.join(missing[:3])}")
        reason = "; ".join(why)
    if job.get("card_error") and not job.get("node"):
        reason = "; ".join(filter(None, (reason, (
            f"the log reports {job['card_error']}: some pictures may be black, "
            "look at them"))))
    scene = (job.get("node") or {}).get("scene")
    if state == "done" and scene:          # the copy of the scene is not needed
        Path(scene).unlink(missing_ok=True)
    _end(folder, job, state, reason)


def _others(folder: Path) -> list[dict]:
    """The other jobs that are not over and still have a process."""
    found = []
    for other in home().glob("job-*"):
        if other == folder:
            continue
        job = read_json(other / "job.json")
        if (job and job["state"] not in FINISHED
                and (alive(read_json(other / "process.json"))
                     or alive(job.get("child")))):
            found.append(job)
    return found


def _our_processes(others: list[dict]) -> set:
    ours = set()
    for other in others:
        if other.get("child") and os.name == "nt":
            ours.update(procs.tree(other["child"]))
    return ours


def _count_husks(others: list[dict]) -> int:
    """Note on each job how many husks it runs; return how many run outside."""
    running = turns.husks()
    for other in others:
        mine = running & _our_processes([other])
        other["husks"] = len(mine)
    return len(running - _our_processes(others))


def _free_cards(job: dict, others: list[dict]) -> list[int]:
    if not job.get("wants_card"):
        return []
    found = turns.cards()
    if not found:
        return [-1]              # no card to share out: nothing to wait for
    taken = ({o.get("card") for o in others}
             | turns.outside_renders(found, _our_processes(others)))
    return sorted(set(found.values()) - taken)


def _wait_for_turn(folder: Path, job: dict) -> bool:
    """Block until the job may start, then mark it running."""
    give_up = time.time() + TURN_WAIT
    seen_low, low_at = "", 0.0
    while True:
        if (folder / "stop.json").exists():
            _end(folder, job, "stopped", "stopped with stop_job before it began")
            return False
        free, commit, total = turns.memory()
        low = turns.lowest(free, commit)
        # Renders free and take gigabytes between frames: one good reading
        # after a low one is not enough.
        if low is not None and low < turns.keep_gb(total):
            seen_low, low_at = turns.describe(free, commit), time.time()
        short = seen_low if time.time() - low_at < CALM_POLLS * TURN_POLL else ""
        with turns.lock(home()):
            others = _others(folder)
            cards = _free_cards(job, others)
            outside = _count_husks(others)
            why, kind = turns.turn(job, others, cards, short, time.time(), outside)
            if not why:
                job.update(state="running", reason="", blocked="",
                           before=snapshot(job["outputs"]), started=time.time(),
                           card=cards[0] if cards and cards[0] >= 0 else None)
                write_json(folder / "job.json", job)
                return True
        if time.time() > give_up:
            _end(folder, job, "never started", why)
            return False
        if job["reason"] != why:
            job.update(reason=why, blocked=kind)
            write_json(folder / "job.json", job)
        time.sleep(TURN_POLL)


def _card_environment(card) -> dict:
    env = dict(os.environ)
    if card is not None and "CUDA_VISIBLE_DEVICES" not in env:
        env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"      # the order nvidia-smi counts
        env["CUDA_VISIBLE_DEVICES"] = str(card)
    return env


def _progress(folder: Path, job: dict) -> tuple[int, int]:
    """(done, all) in frames for a node job, else in files."""
    progress = read_json(folder / "progress.json", {})
    if progress.get("total"):
        return progress.get("done", 0), progress["total"]
    return len(written(job)[0]), len(job["outputs"])


def expected_peak(samples: list, total: int) -> float | None:
    """GB the work will hold at its end if it goes on growing as it has, from
    [(done, GB)]; None while it is not clearly growing."""
    if len(samples) < 4 or total <= samples[-1][0]:
        return None
    middle = sum(done for done, _ in samples) / len(samples)
    usual = sum(held for _, held in samples) / len(samples)
    spread = sum((done - middle) ** 2 for done, _ in samples)
    slope = sum((done - middle) * (held - usual) for done, held in samples) / spread
    more = slope * (total - samples[-1][0])
    return samples[-1][1] + more if more > 1.0 else None


class Follower:
    """What a running job holds and does, for the warnings in its report."""

    def __init__(self, folder: Path, job: dict):
        self.folder, self.job = folder, job
        self.samples: list = []
        self.since, self.cpu = time.time(), 0.0

    def look(self, held: float, cpu: float, low: float | None, keep: float,
             now: float) -> None:
        job = self.job
        job["memory_gb"] = round(held, 1)
        job["peak_gb"] = round(max(held, job.get("peak_gb", 0.0)), 1)
        done, total = _progress(self.folder, job)
        if done and (not self.samples or done != self.samples[-1][0]):
            self.samples.append((done, held))
        most = expected_peak(self.samples[-8:], total)
        if most and low is not None and most > held + low - keep:
            job.setdefault("warning", (
                f"memory: {held:.0f} GB now and growing, about {most:.0f} GB by the "
                f"end, but only {max(0.0, held + low - keep):.0f} GB can be had. It "
                "will be paused when memory runs out: stop it and lower the "
                "resolution or take fewer frames at a time."))
        if job.get("paused") or cpu > self.cpu + IDLE_CPU or cpu < self.cpu:
            self.since, self.cpu = now, cpu
            job.pop("stuck", None)
        elif now - self.since > IDLE_AFTER:
            job["stuck"] = (f"no processor time used for {IDLE_AFTER / 60:.0f} "
                            "minutes: it is probably stuck (see the log)")


def _watch(folder: Path, job: dict, child) -> int:
    """Wait for the work to end: pause it while memory is nearly gone, and note
    what it holds."""
    follower, noted = Follower(folder, job), None
    while True:
        try:
            return child.wait(timeout=WATCH_POLL)
        except subprocess.TimeoutExpired:
            pass
        if (folder / "stop.json").exists():
            procs.kill_tree(job["child"])
            continue
        free, commit, total = turns.memory()
        low = turns.lowest(free, commit)
        keep = turns.keep_gb(total)
        if low is not None:
            pause = turns.should_pause(job, _others(folder), low, keep)
            if pause != bool(job.get("paused")):
                procs.pause_tree(job["child"], pause)
                job["paused"] = pause
                job["reason"] = (
                    f"paused so the computer does not run out of memory "
                    f"({turns.describe(free, commit)}). It goes on when memory is "
                    "free again; stop_job ends it." if pause else "")
                print(job["reason"] or "memory is free again: going on", flush=True)
        used = procs.usage(job["child"])
        if used:
            follower.look(*used, low, keep, time.time())
        now = (round(job.get("peak_gb", 0.0)), job.get("warning"), job.get("stuck"),
               bool(job.get("paused")))
        if now != noted:
            noted = now
            write_json(folder / "job.json", job)


def _card_error(folder: Path, start: int) -> str:
    """The card error the log reports after byte `start`, or ""."""
    try:
        with open(folder / "log.txt", "rb") as handle:
            handle.seek(start)
            found = CARD_ERROR.search(handle.read().decode("utf-8", "replace"))
    except OSError:
        return ""
    return found.group(0) if found else ""


def supervise(folder: Path) -> int:
    """Run one job to its end (in its own process)."""
    job = read_json(folder / "job.json")
    if not job or job["state"] != "waiting":
        return 1
    if not _wait_for_turn(folder, job):
        return 1
    # A node job looks after its own frames (jobnode.py); a render command
    # that the card let down is run once more.
    for again in (False, True):
        try:
            with open(folder / "log.txt", "ab") as log:
                began = log.tell()
                child = subprocess.Popen(
                    job["command"], cwd=job["cwd"], stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW,
                    env=_card_environment(job.get("card")),
                    start_new_session=os.name != "nt")
        except (OSError, ValueError) as exc:
            _end(folder, job, "never started", f"the program could not be started: {exc}")
            return 1
        job["child"] = identity(child.pid)
        write_json(folder / "job.json", job)
        job["returncode"] = _watch(folder, job, child)
        if job.get("node") or not job.get("renders") or (folder / "stop.json").exists():
            break
        job["card_error"] = _card_error(folder, began)
        if again or not job["card_error"]:
            break
        print(f"The log reports {job['card_error']}: running the render again.", flush=True)
        job.update(card_error="", before=snapshot(job["outputs"]))
    settle(folder, job)
    return 0


def resume(job_id: str) -> Path:
    """A new waiting job that does only what `job_id` did not."""
    old = status(job_id)
    if old["state"] not in FINISHED:
        raise ValueError(f"{job_id} is still {old['state']}: wait for it with wait_job.")
    todo = left(old)
    if not todo:
        raise ValueError(f"{job_id} wrote every file: there is nothing to resume.")
    new = new_id()
    command, cwd = list(old["command"]), old.get("cwd", "")
    extra = {key: old[key] for key in ("wants_card", "renders") if key in old}
    if old.get("node"):
        spec = dict(old["node"])
        if not os.path.isfile(spec["scene"]):
            raise ValueError(f"The copy of the scene that {job_id} used is gone: "
                             "start the node again.")
        frames = spec.get("only") or batchqueue.frame_list(*spec["frames"])
        if len(frames) == len(old["outputs"]):      # a file a frame
            spec["only"] = [f for f, path in zip(frames, old["outputs"]) if path in todo]
        else:
            todo = list(old["outputs"])
        command[-1], cwd = str(folder_of(new)), ""  # jobnode.py's job folder
        extra["node"] = spec
    label = old.get("label", "").split(" (rest of")[0] + f" (rest of {job_id})"
    return create(command, todo, cwd=cwd, label=label, job_id=new, resumes=job_id, **extra)


def cut_short(days: float = 3.0) -> list[str]:
    """One line for each recent job that a crash or a restart cut short and
    that nothing has taken up since."""
    jobs = {folder.name: read_json(folder / "job.json") for folder in home().glob("job-*")}
    jobs = {name: job for name, job in jobs.items() if job}
    for name, job in list(jobs.items()):
        if job["state"] not in FINISHED:
            jobs[name] = status(name)
    newest = sorted(jobs, key=lambda name: jobs[name].get("created", 0), reverse=True)
    taken, found = set(), []
    for name in newest:
        job = jobs[name]
        outputs = set(job["outputs"])
        if (job.get("interrupted") and job["state"] != "done" and not outputs & taken
                and time.time() - job.get("ended", 0) < days * 86400):
            found.append(f"{name} {job.get('label', '')} ({len(left(job))} of "
                         f"{len(outputs)} files not written)")
        taken |= outputs        # a later job writes them: this one is taken up
    return found[:3]


def last_peak(node: str, hip: str) -> float:
    """The most GB the newest earlier job of this node held, or 0."""
    best, peak = 0.0, 0.0
    for folder in home().glob("job-*"):
        job = read_json(folder / "job.json") or {}
        spec = job.get("node") or {}
        if (spec.get("path") == node and spec.get("hip") == hip
                and job.get("peak_gb") and job.get("created", 0) > best):
            best, peak = job["created"], job["peak_gb"]
    return peak


def stop(job_id: str) -> dict:
    """End a job and everything it started. Files already written are kept."""
    job = status(job_id)
    if job["state"] in FINISHED:
        return job
    folder = folder_of(job_id)
    write_json(folder / "stop.json", {"at": time.time()})
    if job.get("child"):
        procs.kill_tree(job["child"])
    end = time.time() + STOP_WAIT
    while time.time() < end:
        job = status(job_id)
        if job["state"] in FINISHED:
            break
        time.sleep(0.2)
    return job


def status(job_id: str) -> dict:
    """The job as it is now. A job whose process is gone is settled here,
    which is how a restart of the computer is noticed."""
    folder = folder_of(job_id)
    job = read_json(folder / "job.json")
    if job is None:
        raise ValueError(f"There is no job {job_id}. wait_job without a job lists them.")
    if job["state"] in FINISHED:
        return job
    boss = read_json(folder / "process.json")
    if boss is None:
        if time.time() - job["created"] > LAUNCH_GRACE:
            _end(folder, job, "never started", "no process was started for it")
        return job
    if alive(boss):
        return job
    job = read_json(folder / "job.json")     # it may have ended between the reads
    if job["state"] in FINISHED:
        return job
    if job["state"] == "waiting":
        job["interrupted"] = True
        _end(folder, job, "never started", "the job's process ended before the work began")
    elif not alive(job.get("child")):        # else: the work goes on without it
        settle(folder, job, interrupted=True)
    elif job.get("paused"):                  # nobody is left to let it go on
        procs.pause_tree(job["child"], False)
        job.update(paused=False, reason="")
        write_json(folder / "job.json", job)
    return job


def _tail(path: Path, lines: int = 12, limit: int = 1500) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, os.path.getsize(path) - 8000))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return "\n".join(text.strip().splitlines()[-lines:])[-limit:]


def poll(job_id: str, until_done: bool = False) -> tuple[dict, bool, list[str]]:
    """(report, worth returning now, the new files it names). It is worth
    returning when the job has ended or, unless `until_done`, wrote a file that
    has not been reported. Call mark_reported with the files once told."""
    job = status(job_id)
    folder = folder_of(job_id)
    finished = job["state"] in FINISHED
    new, missing = written(job)
    told = set(read_json(folder / "reported.json", []))
    quiet = time.time() - QUIET
    fresh = [p for p in new if p not in told
             and (finished or (signature(p) or [0])[0] / 1e9 <= quiet)]
    report = {"job": job_id, "state": job["state"], "what": job.get("label", "")}
    if job.get("card") is not None:
        report["card"] = job["card"]
    if job.get("reason"):
        report["reason"] = job["reason"]
    if job.get("started"):
        report["elapsed"] = batchqueue.format_seconds(
            (job.get("ended") or time.time()) - job["started"])
    progress = read_json(folder / "progress.json", {})
    if progress.get("total"):
        report["frames"] = f"{progress.get('done', 0)} of {progress['total']}"
    if progress.get("engine"):
        report["engine"] = progress["engine"]       # what the picture says
    if progress.get("layers"):
        report["layers"] = progress["layers"]
    if job.get("peak_gb"):
        report["memory"] = ("" if finished else f"{job['memory_gb']} GB now, ") + (
            f"{job['peak_gb']} GB at most")
    warnings = {} if finished else {k: job[k] for k in ("warning", "stuck") if job.get(k)}
    if not finished and job.get("card") is not None and job["state"] == "running":
        braking = turns.braking(job["card"])
        if braking:
            warnings["braking"] = braking
    if progress.get("suspect"):
        warnings["suspect"] = (f"the card failed twice on frames {progress['suspect'][:12]}: "
                               "they may be black, look at them")
    if warnings:
        report["warning"] = "; ".join(warnings.values())
    # Told once, a memory or stuck warning ends the wait even with until_done.
    news = [key for key in ("warning", "stuck") if key in warnings and key not in told]
    total = len(job["outputs"])
    report["outputs"] = f"{total - len(missing)} of {total} written"
    if fresh:
        report["new_files"] = fresh[-3:]
    elif finished and new:
        report["files"] = new[:1] + new[1:][-1:]
    if job["state"] != "done":
        report["log"] = str(folder / "log.txt").replace("\\", "/")
        if finished:
            report["log_tail"] = _tail(folder / "log.txt")
    return report, finished or bool(news) or bool(fresh and not until_done), fresh + news


def mark_reported(job_id: str, files: list[str]) -> None:
    if files:
        path = folder_of(job_id) / "reported.json"
        write_json(path, sorted(set(read_json(path, [])) | set(files)))


def recent(limit: int = 10) -> list[dict]:
    """The newest jobs, running or ended, also after a restart."""
    def made(folder):
        return (read_json(folder / "job.json") or {}).get("created", 0)

    found = []
    for folder in sorted(home().glob("job-*"), key=made, reverse=True)[:limit]:
        try:
            job = status(folder.name)
        except (ValueError, KeyError, OSError):
            continue
        entry = {"job": folder.name, "state": job["state"], "what": job.get("label", ""),
                 "started": time.strftime("%m-%d %H:%M", time.localtime(job["created"]))}
        if job.get("reason"):
            entry["reason"] = job["reason"][:200]
        if job["state"] in ("failed", "stopped") and job.get("started"):
            entry["left"] = f"{len(left(job))} of {len(job['outputs'])} files"
        found.append(entry)
    return found


def prune() -> None:
    """Forget old ended jobs. A folder that holds outputs is kept."""
    old = time.time() - KEEP_DAYS * 86400
    for folder in home().glob("job-*"):
        job = read_json(folder / "job.json")
        if (job and job["state"] in FINISHED and job.get("ended", old) < old
                and not (folder / "out").exists()):
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(supervise(Path(sys.argv[1])))
