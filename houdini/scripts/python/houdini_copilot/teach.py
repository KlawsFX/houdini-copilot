"""Teach projects: the plan the mentor wrote and where the learner is in it.

In Teach mode a goal ("an explosion in the woods, like this reference") is
answered with a plan under a `### Plan` heading, and each later step opens
with a `### Step N: title` heading (policy.SYSTEM_PROMPT asks for both).
The panel reads them back from the conversation to show progress and to word
the Next step button. Pure Python.
"""

from __future__ import annotations

import re

_PLAN = re.compile(r"^\s*(?:#{1,4}\s*|\*\*)\s*Plan\b[^\n]*$", re.I | re.M)
_ITEM = re.compile(r"^\s*(\d{1,2})[.)]\s+(.*\S)\s*$")
_STEP = re.compile(r"^\s*(?:#{1,4}\s*|\*\*)\s*Step\s+(\d{1,2})\b", re.I | re.M)
_TITLE = re.compile(r"^\*\*(.+?)\*\*")

MIN_STEPS, MAX_STEPS = 2, 12

HELP_PROMPT = "I'm stuck on this step. Give me a stronger hint."
HINT_PROMPT = "I'm stuck. Give me a stronger hint."
ANSWER_PROMPT = "Show me the full answer and explain why it works."


APPROVE_PROMPT = "Approved. Build it."
_READY = re.compile(r"ready to build\?[\s*_`]*$", re.I)


def awaiting_approval(items: list[dict]) -> bool:
    """Build showed its plan and asked `Ready to build?`, and the user has
    not answered yet (policy.SYSTEM_PROMPT, "Plan first on large builds")."""
    for item in reversed(items):
        if item.get("kind") == "user":
            return False
        if item.get("kind") == "assistant":
            return bool(_READY.search(item.get("text", "").strip()))
    return False


_APPROVALS = {
    "approved", "approved build it", "approve", "yes", "yes build it", "ok",
    "okay", "go", "go ahead", "build it", "do it", "looks good",
    "looks good build it", "ready", "yes please", "proceed"}


def is_approval(text: str) -> bool:
    """True only for a plain go-ahead. "No, just explain it" and any request
    to change the plan are not approvals, so the scene stays untouched."""
    words = re.sub(r"[^a-z ]", " ", text.lower()).split()
    return " ".join(words) in _APPROVALS


def parse_plan(text: str) -> list[str]:
    """Step titles of the plan in one reply, or [] when it holds none."""
    match = None
    for match in _PLAN.finditer(text):
        pass  # the last plan in the reply wins
    if match is None:
        return []
    steps: list[str] = []
    for line in text[match.end():].split("\n"):
        item = _ITEM.match(line)
        if item:
            if int(item.group(1)) != len(steps) + 1:
                break
            body = item.group(2)
            bold = _TITLE.match(body)
            title = bold.group(1) if bold else re.split(r"\s[-–—]\s|:\s", body)[0]
            steps.append(title.strip(" .:*-–—")[:70] or f"Step {len(steps) + 1}")
        elif steps and line.strip() and not line.startswith((" ", "\t")):
            break  # the list has ended
    return steps if MIN_STEPS <= len(steps) <= MAX_STEPS else []


def plan_state(items: list[dict]) -> dict | None:
    """{"steps": [...], "current": 1-based} from a chat transcript, or None.
    The mentor moves the learner on by opening `### Step N`, so a step it did
    not accept as finished stays current."""
    steps: list[str] = []
    current = 1
    for item in items:
        if item.get("kind") != "assistant":
            continue
        text = item.get("text", "")
        found = parse_plan(text)
        if found:
            steps, current = found, 1
            text = text[[m for m in _PLAN.finditer(text)][-1].end():]
        if steps:
            for number in _STEP.findall(text):
                if 1 <= int(number) <= len(steps):
                    current = max(current, int(number))
    if not steps:
        return None
    return {"steps": steps, "current": current}


def next_prompt(state: dict) -> str:
    """What the Next step button says for the learner."""
    number = state["current"]
    title = state["steps"][number - 1]
    if number >= len(state["steps"]):
        return (f"I finished the last step ({number}: {title}). Check my scene "
                "against the goal and tell me what to improve.")
    return (f"I finished step {number}: {title}. Check my scene, and if it is "
            "right, move me on to the next step.")


def summary(state: dict) -> str:
    number = state["current"]
    return f"Step {number} of {len(state['steps'])}  ·  {state['steps'][number - 1]}"


def outline(state: dict) -> str:
    """The whole plan with progress marks, for a tooltip."""
    lines = []
    for index, title in enumerate(state["steps"], 1):
        mark = "✓" if index < state["current"] else "›" if index == state["current"] else " "
        lines.append(f"{mark} {index}. {title}")
    return "\n".join(lines)
