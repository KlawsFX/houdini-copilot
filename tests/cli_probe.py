"""Runs the real Claude CLI with the panel's exact arguments and reports
which Houdini tools the model is offered in each mode.

Works even when the CLI is signed out (the tool list is announced before any
model call). Needs no Houdini.  Run: .venv/Scripts/python.exe tests/cli_probe.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import policy, runner  # noqa: E402


def probe(mode: str) -> dict:
    claude = runner.find_claude()
    config = runner.write_mcp_config(8100, runner.find_mcp_command())
    args = claude + runner.build_args(mode, config, str(uuid.uuid4()), False, "haiku")
    done = subprocess.run(
        args, input="Reply with exactly: ok", capture_output=True, text=True,
        encoding="utf-8", cwd=str(runner.WORK_DIR),
        env=runner.clean_env(dict(os.environ)), timeout=180)
    report = {"mode": mode, "exit": done.returncode}
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            tools = event.get("tools") or []
            ours = {t.split("__", 2)[2] for t in tools if t.startswith("mcp__houdini__")}
            report.update(
                mcp=event.get("mcp_servers"),
                houdini_tools=len(ours),
                other_tools=[t for t in tools if not t.startswith("mcp__houdini__")],
                plugins=len(event.get("plugins") or []),
                permission_mode=event.get("permissionMode"),
                leaked_writes=sorted(ours - policy.READ_ONLY)[:5] if mode != policy.BUILD else [],
                has_file_ops=sorted(ours & policy.FILE_OPS),
            )
        elif event.get("type") == "result":
            report["result"] = (event.get("result") or "")[:120]
            report["is_error"] = event.get("is_error")
    if done.returncode and "result" not in report:
        report["stderr"] = done.stderr[-400:]
    return report


if __name__ == "__main__":
    for mode in policy.CHAT_MODES:
        print(json.dumps(probe(mode), indent=1))
