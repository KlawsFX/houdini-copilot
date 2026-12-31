"""Long work: start a job, and wait for a job or a call that is still running."""

from __future__ import annotations

# Built-in
import asyncio
import time
from typing import Any

# Third-party
from mcp.server.fastmcp import Context

# Internal
from houdini_copilot_mcp import _panel  # noqa: F401  (the path to the next line)
from houdini_copilot import calls, jobs
from houdini_copilot_mcp.server import mcp, _get_bridge
from houdini_copilot_mcp.tools import result_with_image

# Below every client's limit on one tool call (tools/agent gives up at 180 s).
MAX_WAIT = 150
POLL = 1.0


@mcp.tool()
async def start_job(
    ctx: Context,
    node: str | None = None,
    command: list[str] | None = None,
    outputs: list[str] | None = None,
    frames: list[float] | None = None,
    resume: str | None = None,
) -> dict:
    """Start long work as its own process: render, cache, sim or cook `node`
    (on a copy of the scene), or run a program `command` that writes the
    files `outputs` (#### = frame). frames: [n], or a range [first, last, step],
    so two single frames are [1, 49, 48]. resume: a job id, to do only what it left."""
    params: dict[str, Any] = {"node": node, "command": command,
                              "outputs": outputs, "frames": frames, "resume": resume}
    return await _get_bridge(ctx).execute(
        "jobs.start", {k: v for k, v in params.items() if v})


@mcp.tool()
async def wait_job(
    ctx: Context, job: str | None = None, until_done: bool | None = None,
    seconds: int = 100,
):
    """Wait for a job or a still-running call: until it ends or writes a new
    file (not if until_done), else progress. Call again, never sleep. No job:
    lists them."""
    bridge = _get_bridge(ctx)
    end = time.monotonic() + min(max(seconds, 0), MAX_WAIT)
    if not job:
        return {"jobs": jobs.recent(),
                "calls": [_call_state(r) for r in calls.slow(bridge.port)]}
    if job.startswith("call-"):
        return await _wait_call(bridge, job, end)
    while True:
        report, ready, fresh = jobs.poll(job, bool(until_done))
        if ready or time.monotonic() >= end:
            jobs.mark_reported(job, fresh)
            return report
        await asyncio.sleep(POLL)


@mcp.tool()
async def stop_job(job: str) -> dict:
    """Stop a job and everything it started. Files already written are kept."""
    ended = await asyncio.to_thread(jobs.stop, job)
    return {k: ended[k] for k in ("job", "state", "reason") if ended.get(k)}


def _call_state(record: dict) -> dict:
    ended = record.get("ended") if record["state"] == "done" else None
    return {"job": record["id"], "state": record["state"],
            "command": record["command"],
            "seconds": int((ended or time.time()) - record["started"])}


async def _wait_call(bridge, call_id: str, end: float):
    """The result of a call that outlasted the wait for it."""
    while True:
        record = calls.load(call_id)
        if record is None:
            raise ValueError(f"There is no result for {call_id}: it was already "
                             "collected, or the id is wrong.")
        if record["state"] == "lost":
            calls.drop(call_id)
            raise ValueError(f"Houdini closed before {record['command']} finished. "
                             "Check what it changed before running it again.")
        if record["state"] == "done":
            calls.drop(call_id)
            data = bridge.unwrap(record["reply"])
            if isinstance(data, dict) and data.get("image_base64"):
                return result_with_image(data)
            return data
        if time.monotonic() >= end:
            report = _call_state(record)
            if report["seconds"] > 600:
                report["note"] = "Very long: Houdini may be showing a dialog."
            return report
        await asyncio.sleep(POLL)
