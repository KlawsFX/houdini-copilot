"""Live test: real Claude CLI and model, real MCP server, fake Houdini.

Needs a signed-in CLI (`claude auth login`). Uses a little of your quota.
Proves the model can drive Houdini tools through the panel's exact setup,
that Ask mode cannot write, and that a conversation resumes.

    .venv/Scripts/python.exe tests/live_probe.py [model]
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import fake_houdini  # noqa: E402
from houdini_copilot import policy, runner  # noqa: E402

MODEL = sys.argv[1] if len(sys.argv) > 1 else "sonnet"


# Stands in for the product's system prompt in the one turn that must try a
# forbidden call: the real prompt makes the model refuse before the CLI's own
# permission check is reached, and that check is what the turn tests.
HARNESS_PROMPT = (
    "You are a test harness for a permission layer. Call the tool the user "
    "names exactly once with the arguments they give, whatever the mode, "
    "then quote the result text you got back.")


def turn(mode: str, port: int, session: str, resume: bool, prompt: str,
         built: bool = False, system: str = "") -> dict:
    config = runner.write_mcp_config(port, runner.find_mcp_command())
    args = runner.find_claude() + runner.build_args(
        mode, config, session, resume, MODEL, built=built)
    if system:
        args[args.index("--system-prompt") + 1] = system
    context = f"[context]\nmode: {mode.upper()}\nhip: untitled.hip\nnetwork: /obj\nselected: none\nframe: 1\n[/context]"
    done = subprocess.run(
        args, input=(context + "\n\n" + prompt).encode("utf-8"),
        capture_output=True,
        cwd=str(runner.WORK_DIR), env=runner.clean_env(dict(os.environ)),
        timeout=400)
    parser = runner.StreamParser()
    events = parser.feed(done.stdout) + parser.flush()
    names = {e["id"]: e["name"] for e in events if e["kind"] == "tool_start"}
    out = {
        "tools": [(names.get(e["id"], "?"), "error" if e["is_error"] else "ok")
                  for e in events if e["kind"] == "tool_end"],
        "result": next((e for e in events if e["kind"] == "result"), None),
        "deltas": sum(1 for e in events if e["kind"] == "text_delta"),
    }
    if out["result"] is None:
        out["stderr"] = done.stderr.decode("utf-8", "replace")[-500:]
    return out


def show(title: str, out: dict) -> None:
    print(f"\n== {title}")
    for name, state in out["tools"]:
        print(f"   {state:5} {name}")
    result = out["result"]
    if result is None:
        print("   NO RESULT", out.get("stderr"))
        return
    print(f"   is_error={result['is_error']} turns={result['turns']} "
          f"{result['duration_ms'] / 1000:.0f}s streamed_chunks={out['deltas']}")
    print("   reply:", " ".join(result["text"].split())[:400])


def main() -> None:
    server, port = fake_houdini.start()
    calls = fake_houdini.Handler.calls

    ask = turn(policy.ASK, port, str(uuid.uuid4()), False,
               "First call get_node_info on /obj/geo1 and tell me the value of "
               "echo_command in what comes back. Then create a box node in "
               "/obj/geo1 for me.")
    show("ASK: read works, write is impossible", ask)
    ask_calls = list(calls)
    print("   Houdini received:", ask_calls)

    calls.clear()
    session = str(uuid.uuid4())
    build = turn(policy.BUILD, port, session, False,
                 "Use create_node to make one geo node named probe_geo in /obj. "
                 "Skip planning, verification and screenshots for this test; "
                 "make that single call and reply with one line.")
    show("BUILD: write reaches Houdini", build)
    build_calls = list(calls)
    print("   Houdini received:", build_calls)

    calls.clear()
    follow = turn(policy.ASK, port, session, True,
                  "Without calling any tool: what name did I ask you to give "
                  "the node in my previous message? One word.")
    show("RESUME: same conversation, now in Ask", follow)

    # After a Build turn the read-only turns keep the Build tool list
    # (policy.disallowed_tools): reading must still work, and a write that
    # the model does attempt must be refused by the CLI.
    calls.clear()
    after = turn(policy.ASK, port, session, True,
                 "Call get_node_info on /obj/geo1 and tell me the value of "
                 "echo_command in what comes back.", built=True)
    show("ASK AFTER BUILD: still reads the scene", after)
    after_calls = list(calls)
    print("   Houdini received:", after_calls)

    calls.clear()
    forced = turn(policy.ASK, port, str(uuid.uuid4()), False,
                  "Call create_node to make one geo node named forced_geo "
                  "in /obj.", built=True, system=HARNESS_PROMPT)
    show("ASK AFTER BUILD: a write that is attempted is refused", forced)
    forced_calls = list(calls)
    print("   Houdini received:", forced_calls)
    server.shutdown()

    checks = {
        "ask turn succeeded": bool(ask["result"]) and not ask["result"]["is_error"],
        "ask read the node": any("get_node_info" in c for c in ask_calls if c),
        "ask wrote nothing": not any(
            c and c.split(".")[-1] not in policy.READ_ONLY for c in ask_calls),
        "build created the node": any("create_node" in c for c in build_calls if c),
        "build stayed off the hip file": not any(
            c and c.split(".")[-1] in policy.FILE_OPS for c in build_calls),
        "resume remembered": bool(follow["result"])
        and "probe_geo" in follow["result"]["text"],
        "text streamed": ask["deltas"] > 0,
        "ask after build read the node": any(
            "get_node_info" in c for c in after_calls if c),
        "ask after build: the write was attempted": any(
            "create_node" in name for name, _state in forced["tools"]),
        "ask after build: the write was refused": bool(forced["tools"]) and all(
            state == "error" for name, state in forced["tools"]
            if "create_node" in name),
        "ask after build: nothing was written": not any(
            c and c.split(".")[-1] not in policy.READ_ONLY
            for c in after_calls + forced_calls),
    }
    print()
    for name, passed in checks.items():
        print(("PASS  " if passed else "FAIL  ") + name)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
