"""A stand-in for the Claude CLI that replays a scripted stream-json turn.

Used by the panel smoke test. It records the arguments and prompt it was
given (to FAKE_CLAUDE_LOG) so the test can assert on them.

FAKE_CLAUDE_SCRIPT picks the scenario: "build" (default), "ask", "teach", "plan", "step", "ready" or "signed_out".
"""

from __future__ import annotations

import json
import os
import sys
import time


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()
    time.sleep(float(os.environ.get("FAKE_CLAUDE_DELAY", "0.02")))


def text(message: str) -> None:
    for word in message.split(" "):
        emit({"type": "stream_event", "event": {
            "type": "content_block_delta", "index": 0,
            "delta": {"type": "text_delta", "text": word + " "}}})
    emit({"type": "assistant", "message": {
        "model": "claude-test", "content": [{"type": "text", "text": message}]}})


def tool(tool_id: str, name: str, tool_input: dict, result: str,
         is_error: bool = False) -> None:
    emit({"type": "assistant", "message": {"model": "claude-test", "content": [
        {"type": "tool_use", "id": tool_id, "name": f"mcp__houdini__{name}",
         "input": tool_input}]}})
    emit({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_id, "is_error": is_error,
         "content": [{"type": "text", "text": result}]}]}})


def main() -> None:
    if "--input-format" in sys.argv:       # one message a line, left open
        raw = sys.stdin.readline()
        content = json.loads(raw)["message"]["content"]
        prompt = (raw if any(b["type"] != "text" for b in content)
                  else "\n\n".join(b["text"] for b in content))
    else:
        prompt = sys.stdin.read()
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt}) + "\n")

    scenario = os.environ.get("FAKE_CLAUDE_SCRIPT", "build")
    session = "00000000-0000-0000-0000-000000000001"
    if os.environ.get("FAKE_CLAUDE_LOSE_RESUME") and "--resume" in sys.argv:
        emit({"type": "result", "subtype": "error_during_execution",
              "is_error": True, "session_id": session,
              "result": "No conversation found with session ID: "
                        + sys.argv[sys.argv.index("--resume") + 1]})
        return
    emit({"type": "system", "subtype": "hook_started"})
    emit({"type": "system", "subtype": "init", "session_id": session,
          "tools": ["mcp__houdini__get_selection"],
          "model": os.environ.get("FAKE_CLAUDE_RAN_MODEL", ""),
          "mcp_servers": [{"name": "houdini", "status": "connected"}]})

    if os.environ.get("FAKE_CLAUDE_HEAR"):      # wait for a note, as a long turn
        heard = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"note": heard}) + "\n")

    picked = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else ""
    if os.environ.get("FAKE_CLAUDE_NO_MODELS") and picked in (
            os.environ["FAKE_CLAUDE_NO_MODELS"].split(",")):
        message = ("There's an issue with the selected model (%s). It may not "
                   "exist or you may not have access to it." % picked)
        emit({"type": "result", "subtype": "success", "is_error": True,
              "result": message, "session_id": session, "duration_ms": 40,
              "num_turns": 1, "total_cost_usd": 0})
        return

    if scenario == "signed_out":
        message = "Failed to authenticate: OAuth session expired and could not be refreshed"
        emit({"type": "assistant", "message": {"model": "<synthetic>", "content": [
            {"type": "text", "text": message}]}})
        emit({"type": "result", "subtype": "success", "is_error": True,
              "result": message, "session_id": session, "duration_ms": 90,
              "num_turns": 1, "total_cost_usd": 0})
        return

    if scenario == "ready":
        tool("t1", "get_network_overview", {"root_path": "/obj"}, "{}")
        answer = (
            "Plan: a `forest_blast` geo with a ground, six trunks, a pyro "
            "burst source and a sparse pyro solver. Draft resolution. I will "
            "not touch your existing nodes.\n\nReady to build?")
        text(answer)
        emit({"type": "result", "subtype": "success", "is_error": False,
              "result": answer, "session_id": session, "duration_ms": 4000,
              "num_turns": 2, "total_cost_usd": 0.02,
              "usage": {"input_tokens": 900, "cache_read_input_tokens": 11000,
                        "output_tokens": 500}})
        return

    if scenario in ("plan", "step"):
        tool("t1", "get_network_overview", {"root_path": "/obj"}, "{}")
        answer = (
            "The reference shows a ground burst: a fast fireball, then slow "
            "dark smoke rising between trees.\n\n"
            "### Plan\n"
            "1. **Block the scene** - a ground plane and a few tree trunks\n"
            "2. **Source the burst** - a short, fast emission at the ground\n"
            "3. **Simulate the fireball** - fire that rises and cools to smoke\n"
            "4. **Shape and light** - turbulence, colour and a key light\n\n"
            "### Step 1: Block the scene\n"
            "**Keywords:** `Grid`, `Tube`, `Copy to Points`\n\n"
            "What does the explosion need to collide with?"
        ) if scenario == "plan" else (
            "Step 1 is there: `ground` and four trunks.\n\n"
            "### Step 2: Source the burst\n"
            "**Keywords:** `Pyro Source`, `Attribute Noise`, `Volume Rasterize`\n\n"
            "How long should the emission last compared with the fireball?")
        text(answer)
        emit({"type": "result", "subtype": "success", "is_error": False,
              "result": answer, "session_id": session, "duration_ms": 5200,
              "num_turns": 2, "total_cost_usd": 0.01})
        return

    if scenario == "teach":
        tool("t1", "get_network_overview", {"root_path": "/obj/geo1"}, "{}")
        answer = (
            "You want every copy to get its own size.\n\n"
            "**Keywords:** `Copy to Points`, `@pscale`, `Attribute Randomize`\n\n"
            "Your `copytopoints1` reads its sizes from the points it copies "
            "onto. What do those points carry right now?")
        text(answer)
        emit({"type": "result", "subtype": "success", "is_error": False,
              "result": answer, "session_id": session, "duration_ms": 4100,
              "num_turns": 2, "total_cost_usd": 0.01})
        return

    if scenario == "ask":
        tool("t1", "explain_node", {"node_path": "/obj/geo1/mountain1"},
             '{"summary": "mountain"}')
        answer = (
            "`mountain1` displaces points along their normals with fractal "
            "noise.\n\n"
            "- **Height** `2.0` sets the displacement amount.\n"
            "- **Element Size** `0.6` sets the noise scale.\n\n"
            "To colour points by height, add a Point Wrangle after it:\n\n"
            "```vex\nfloat h = fit(@P.y, 0, ch(\"max\"), 0, 1);\n"
            "@Cd = chramp(\"ramp\", h);\n```")
        text(answer)
        emit({"type": "result", "subtype": "success", "is_error": False,
              "result": answer, "session_id": session, "duration_ms": 6400,
              "num_turns": 2, "total_cost_usd": 0.01})
        return

    text("Plan: a `staircase` geo with a box step copied along a spiral, "
         "driven by a CTRL null.")
    tool("t1", "get_network_overview", {"root_path": "/obj"}, "{}")
    tool("t2", "build_network", {"parent_path": "/obj/staircase",
                                 "nodes": [{}] * 7, "dry_run": True}, "{}")
    tool("t3", "build_network", {"parent_path": "/obj/staircase",
                                 "nodes": [{}] * 7},
         "Invalid parameter 'stepcount' on copytopoints", is_error=True)
    tool("t4", "build_network", {"parent_path": "/obj/staircase",
                                 "nodes": [{}] * 7}, "{}")
    tool("t5", "verify_network", {"parent_path": "/obj/staircase"}, "{}")
    answer = (
        "Built `/obj/staircase`: 24 steps, 0 errors, 192 polygons.\n\n"
        "| Control | Parameter | Default |\n|---|---|---|\n"
        "| Steps | `CTRL/steps` | 24 |\n| Height | `CTRL/height` | 4.0 |\n"
        "| Radius | `CTRL/radius` | 1.5 |")
    text(answer)
    emit({"type": "result", "subtype": "success", "is_error": False,
          "result": answer, "session_id": session, "duration_ms": 31200,
          "num_turns": 7, "total_cost_usd": 0.05})


if __name__ == "__main__":
    main()
