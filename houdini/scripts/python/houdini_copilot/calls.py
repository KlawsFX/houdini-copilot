"""Tool calls that outlast the client's patience.

Houdini goes on working after the tool server stops waiting. Every bridge call
has a record in <Copilot folder>/calls while it runs; a slow one keeps it, with
the result, until it is collected (wait_job). So the answer is not lost when
the AI's turn ends, and the same call is not run twice.

Written by the Houdini side (dispatcher.py) and the tool server (bridge.py).
A call id is "call-<port>-<random>". Plain Python: no Houdini, no Qt.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from . import jobs, runner

SLOW = 30.0      # a call that ran this long is kept until collected
FRESH = 600.0    # how long an uncollected result answers the same call again
KEEP = 86400.0

_me: dict = {}


def home() -> Path:
    return runner.WORK_DIR / "calls"


def _identity() -> dict:
    if _me.get("pid") != os.getpid():
        _me.update(jobs.identity(os.getpid()))
    return dict(_me)


def key(command: str, params: dict) -> str:
    text = json.dumps([command, params], sort_keys=True, default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _path(call_id: str) -> Path:
    if not re.fullmatch(r"call-[0-9A-Za-z-]+", str(call_id)):
        raise ValueError(f"{call_id!r} is not a call id.")
    return home() / f"{call_id}.json"


def _record(call_id: str, command: str, params: dict) -> dict:
    """The record there is, or a new one for this call."""
    return jobs.read_json(_path(call_id)) or {
        "id": call_id, "command": command, "key": key(command, params),
        "started": time.time(), "state": "running"}


def begin(call_id: str, command: str, params: dict) -> None:
    """Houdini takes the call."""
    record = _record(call_id, command, params)
    record["houdini"] = _identity()
    jobs.write_json(_path(call_id), record)


def finish(call_id: str, reply: dict) -> None:
    """Houdini is done: keep the reply of a slow call, forget a quick one."""
    record = jobs.read_json(_path(call_id))
    if record is None:
        return
    if time.time() - record["started"] < SLOW and not record.get("handed"):
        drop(call_id)
        return
    record.update(state="done", reply=reply, ended=time.time())
    jobs.write_json(_path(call_id), record)


def hand_over(call_id: str, command: str, params: dict) -> None:
    """The tool server stops waiting: from here the record is how the result
    is collected."""
    record = _record(call_id, command, params)
    record.update(handed=True, client=_identity())
    jobs.write_json(_path(call_id), record)


def settle(call_id: str, reply: dict) -> None:
    """The reply reached the tool server after it had stopped waiting."""
    record = jobs.read_json(_path(call_id))
    if record is not None and record["state"] != "done":
        record.update(state="done", reply=reply, ended=time.time())
        jobs.write_json(_path(call_id), record)


def load(call_id: str) -> dict | None:
    """The record; its state is "lost" when whoever was to answer is gone."""
    record = jobs.read_json(_path(call_id))
    if record and record["state"] == "running":
        owner = record.get("houdini") or record.get("client")
        if owner and not jobs.alive(owner):
            record["state"] = "lost"
    return record


def drop(call_id: str) -> None:
    try:
        jobs._retry(lambda: _path(call_id).unlink(missing_ok=True))
    except OSError:
        pass


def _all(port) -> list[dict]:
    found = []
    for path in home().glob(f"call-{port}-*.json"):
        record = load(path.stem)
        if record:
            found.append(record)
    return found


def find(port, command: str, params: dict) -> dict | None:
    """An identical slow call: still running, or done and not yet collected."""
    wanted, now = key(command, params), time.time()
    for record in _all(port):
        if record["key"] != wanted:
            continue
        if record["state"] == "running" and (
                record.get("handed") or now - record["started"] >= SLOW):
            return record
        if record["state"] == "done" and now - record["ended"] < FRESH:
            return record
    return None


def slow(port) -> list[dict]:
    """The calls to collect: handed over, or running long."""
    now = time.time()
    return [r for r in _all(port)
            if r.get("handed") or now - r["started"] >= SLOW]


def prune() -> None:
    old = time.time() - KEEP
    for path in home().glob("call-*.json*"):
        try:
            if path.stat().st_mtime < old:
                path.unlink(missing_ok=True)
        except OSError:
            pass
