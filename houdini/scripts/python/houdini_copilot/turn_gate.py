"""The Stop hook of a Build turn: the model may not finish a model it has not
measured, nor a film shot setup it has not seen a rendered frame of.

The system prompt says to run `check_model` after building a model and again
after each fix, and the model skips it and says so. This script is run by the
Claude CLI each time the model is about to stop (see runner.write_gate_settings).
It reads the conversation's transcript and, when a model is on the table and
the scene changed after the last `check_model`, answers with a block and the
facts, so the model continues. It states facts and does not judge the work.

It stops after two blocks in one turn, and it fails open: any error, a
missing transcript or an unknown format lets the model finish. It never exits
with 2, which would also block.

A model counts as on the table by what this turn did, or by this turn changing
a model measured or built by parts in an earlier turn. A later turn that
changes the model without naming its path (a script acting on the selection)
is not caught.

Standard library only, plus policy's own tool lists.
"""

from __future__ import annotations

import json
import re
import sys

try:
    from . import policy
    from ._tools import ALL_TOOLS
except ImportError:  # run as a script
    try:
        sys.path.insert(0, __file__.rsplit("houdini_copilot", 1)[0])
        from houdini_copilot import policy  # type: ignore
        from houdini_copilot._tools import ALL_TOOLS  # type: ignore
    except Exception:  # noqa: BLE001 - no tool lists: let every turn finish
        sys.exit(0)

CHECK_MODEL = "check_model"
CHECK_ASSEMBLY = "check_parts_assembly"
FINISH = "modeling-finish"
PARTS_TOOLS = frozenset({"build_part_standins", CHECK_ASSEMBLY, "check_parts_spec"})
SETUP = "setup_effect"
# The setups that end in a Karma node: grey or empty in the viewport, so only a
# rendered frame shows them.
PICTURED = frozenset({"metal_title", "block_flip", "dust_transition", "glass_burst",
                      "silk_drape", "water_floor", "fire_quench", "light_trails",
                      "shockwave_haze", "finish"})
MAX_BLOCKS = 2
FEEDBACK = "Stop hook feedback:"

# Tools that are not read-only in policy.READ_ONLY but leave the model as it
# was: they move the view, the selection or the playbar, lay nodes out, or
# make an image.
NOT_THE_MODEL = frozenset({
    "layout_children", "move_node", "set_node_position", "set_node_color",
    "set_selection", "set_current_network", "frame_all", "frame_selection",
    "set_viewport_camera", "set_viewport_direction", "set_viewport_display",
    "set_viewport_renderer", "set_frame", "set_frame_range",
    "set_playback_range", "playbar_control", "set_current_take",
    "render_viewport", "render_quad_view", "render_node_network",
    "start_job",
})

_HINT = re.compile(r"^\[playbooks\]\s*([^:\n]*):", re.M)


def changes_scene(name: str) -> bool:
    """A Houdini tool that can change the model: not a read, not a proxy,
    not a file operation, not a view or a layout."""
    return (name in ALL_TOOLS and name not in policy.READ_ONLY
            and name not in policy.PROXIES and name not in policy.FILE_OPS
            and name not in NOT_THE_MODEL)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "\n".join(parts)


def _real_user(row: dict) -> bool:
    """A message the user sent: not a tool result, not the CLI's own note."""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain"):
        return False
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str):
        return not content.startswith(FEEDBACK)
    if not isinstance(content, list):
        return False
    kinds = {b.get("type") for b in content if isinstance(b, dict)}
    return not (kinds & {"tool_result"}) and not _text(content).startswith(FEEDBACK)


def _feedback(row: dict) -> bool:
    if row.get("type") != "user":
        return False
    return _text((row.get("message") or {}).get("content")).startswith(FEEDBACK)


def _tool(name: str, given: dict) -> tuple[str, dict]:
    """The tool a call is, without its server prefix; a hidden tool run
    through use_tool or use_read_tool is the tool it carries."""
    name = name.split("__")[-1]
    if name in (policy.USE_TOOL, policy.USE_READ_TOOL) \
            and isinstance(given.get("name"), str) and given["name"]:
        inner = given.get("arguments")
        return given["name"].split("__")[-1], inner if isinstance(inner, dict) else {}
    return name, given


def _names(names: list[str], limit: int = 4) -> str:
    """`a`, `a` and `b`, `a`, `b` and `c`: each tool once, the latest ones."""
    seen: list[str] = []
    for name in names:
        if name in seen:
            seen.remove(name)
        seen.append(name)
    seen = [f"`{n}`" for n in seen[-limit:]]
    return seen[0] if len(seen) == 1 else ", ".join(seen[:-1]) + " and " + seen[-1]


def reason(rows: list[dict]) -> str | None:
    """The text to send back to the model, or None to let it finish. `rows`
    are the transcript's parsed lines."""
    answered: dict[str, bool] = {}   # tool_use_id -> the call succeeded
    for row in rows:
        content = (row.get("message") or {}).get("content")
        if row.get("type") == "user" and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    answered[block.get("tool_use_id")] = not block.get("is_error")

    calls: list[dict] = []   # in order, each with the turn it belongs to
    turn, blocks, last_user = 0, 0, ""
    for row in rows:
        if row.get("isSidechain"):
            continue
        if _real_user(row):
            turn, blocks = turn + 1, 0
            last_user = _text((row.get("message") or {}).get("content"))
        elif _feedback(row):
            blocks += 1
        elif row.get("type") == "assistant":
            content = (row.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    given = block.get("input")
                    name, given = _tool(str(block.get("name") or ""),
                                        given if isinstance(given, dict) else {})
                    calls.append({"name": name, "input": given, "turn": turn,
                                  "ok": answered.get(block.get("id"), False)})
    if turn == 0 or blocks >= MAX_BLOCKS:
        return None

    unseen = _unseen_setup([c for c in calls if c["turn"] == turn])
    if unseen:
        return (f"No rendered frame of `{unseen}` has been looked at since it was built. "
                "Render one telling frame of its render node with `start_job` (it "
                "simulates up to that frame by itself, no cache needed), `wait_job`, open "
                "the picture with `look_at`, and fix what is wrong or name it. If a "
                "render cannot run here or the user asked for none, say so and finish.")

    hinted = [t.strip() for m in _HINT.finditer(last_user) for t in m.group(1).split(",")]
    now = [c for c in calls if c["turn"] == turn]
    # A signal from this turn puts a model on the table. One from an earlier
    # turn does so only for the calls that touch a model measured or built by
    # parts before.
    this_turn = (
        any(t.startswith("modeling") for t in hinted)
        or any(c["name"] in (CHECK_MODEL, *PARTS_TOOLS) or _modeling_playbook(c)
               for c in now))
    if this_turn:
        scope = now
    elif any(c["name"] in (CHECK_MODEL, *PARTS_TOOLS) or _modeling_playbook(c)
             for c in calls):
        models = _models(calls)
        scope = [c for c in now if _touches(c, models)]
    else:
        return None

    since = _since(scope, CHECK_MODEL)
    # The finishing rules (a model stands on y = 0, and the rest) are in the
    # `modeling-finish` playbook; a model built without reading it has not
    # had them applied.
    unread = (this_turn and any(c["ok"] and changes_scene(c["name"]) for c in now)
              and not any(c["ok"] and c["name"] == policy.PLAYBOOK_TOOL
                          and c["input"].get("topic") == FINISH for c in calls))
    if not since and not unread:
        return None
    facts = []
    if since:
        facts.append(f"`check_model` has not measured the model since {_names(since)} "
                     "changed the scene.")
        if any(c["name"] in PARTS_TOOLS for c in calls):
            stale = _since(scope, CHECK_ASSEMBLY)
            if stale:
                facts[0] += (f" `{CHECK_ASSEMBLY}` has not run since {_names(stale)} "
                             "changed the scene either.")
    if unread:
        facts.append(f"The `{FINISH}` playbook has not been read in this conversation.")
    step = ("Read it with `houdini_playbook` and apply it to the model, then run "
            if unread else "Run ")
    return (" ".join(facts) + " " + step + "`check_model` on the model's output "
            "node, fix what it reports or name what you leave and why, and only "
            "then finish. If this turn did not change a model, finish: say so in "
            "one line after your answer.")


def _unseen_setup(now: list[dict]) -> str:
    """The setup of this turn whose render nobody opened; "" when it was seen or
    a render was tried and refused."""
    built = ""
    for call in now:
        if call["name"] == SETUP and call["ok"]:
            options = call["input"].get("options")
            wanted = not (isinstance(options, dict) and options.get("stage") is False)
            if call["input"].get("effect") in PICTURED and wanted:
                built = call["input"]["effect"]
        elif call["name"] == "look_at" and call["ok"]:
            built = ""
        elif call["name"] == "start_job" and not call["ok"]:
            built = ""
    return built


def _modeling_playbook(call: dict) -> bool:
    return (call["name"] == policy.PLAYBOOK_TOOL
            and str(call["input"].get("topic") or "").startswith("modeling"))


def _models(calls: list[dict]) -> list[str]:
    """The objects (`/obj/chair`) that `check_model`, `check_parts_assembly`
    and `build_part_standins` were given a path in."""
    found: list[str] = []
    for c in calls:
        if c["name"] in (CHECK_MODEL, CHECK_ASSEMBLY, "build_part_standins"):
            for key in ("node_path", "geo_path"):
                value = c["input"].get(key)
                match = re.match(r"/[^/]+/[^/]+", value) if isinstance(value, str) else None
                if match and match.group(0) not in found:
                    found.append(match.group(0))
    return found


def _touches(call: dict, models: list[str]) -> bool:
    """A scene-changing call whose input names one of the models: the path
    ends there or goes on with `/`, so `/obj/chair` is not `/obj/chair_light`."""
    if not changes_scene(call["name"]):
        return False
    text = json.dumps(call["input"], default=str)
    return any(re.search(re.escape(m) + r"(?![\w.-])", text) for m in models)


def _since(calls: list[dict], check: str) -> list[str]:
    """Names of the scene-changing calls that succeeded after the last
    successful `check` in this turn's calls (all of them when there is none)."""
    last = max((i for i, c in enumerate(calls) if c["name"] == check and c["ok"]),
               default=-1)
    return [c["name"] for c in calls[last + 1:] if c["ok"] and changes_scene(c["name"])]


def main() -> int:
    try:
        hook = json.load(sys.stdin)
        rows = []
        with open(hook["transcript_path"], encoding="utf-8") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
        text = reason(rows)
        if text:
            sys.stdout.write(json.dumps({"decision": "block", "reason": text}))
            sys.stdout.flush()
    except Exception:  # noqa: BLE001 - the gate must never stop a turn by failing
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
