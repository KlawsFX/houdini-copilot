"""Learner profile: which Houdini topics the user solved alone and which needed help.

Teach projects walk a learner through a plan, one `### Step N` at a time, and
each step opens with a `Keywords:` line naming the nodes and concepts it
covers. When the mentor accepts a step (by opening the next one), the keywords
of that step are tallied here as solved unaided, with hints, or with the full
answer. `summary()` hands a short digest to the AI so the mentor can pitch the
next hint; `report()` shows the same to the user.

Everything stays on the user's computer, in `profile.json` inside the
Copilot work folder. Nothing is sent anywhere except the short `summary()`
text that goes into the user's own prompt. Pure Python.
"""

from __future__ import annotations

import json
import re
import time

from . import runner, teach

MAX_KEYWORDS = 6
MAX_KEYWORD_LEN = 40
MAX_SEEN = 2000
EMPTY_REPORT = "Nothing recorded yet. Finish a Teach project step to start your profile."

_KEYWORDS = re.compile(r"^[\s>*_#-]*keywords?\b[\s*_]*:[\s*_]*(.*)$", re.I | re.M)
_PARENS = re.compile(r"\([^)]*\)")
_FINISH = "i finished the last step"


def _path():
    return runner.WORK_DIR / "profile.json"


def keywords_of(text: str) -> list[str]:
    """Keywords on the last `Keywords:` line of a message (lowercase, max 6)."""
    match = None
    for match in _KEYWORDS.finditer(text):
        pass  # the last Keywords line wins
    if match is None:
        return []
    out: list[str] = []
    for part in _PARENS.sub("", match.group(1)).split(","):
        word = " ".join(part.replace("`", "").replace("*", "").split()).lower().strip(" .;")
        if word and len(word) <= MAX_KEYWORD_LEN and word not in out:
            out.append(word)
    return out[:MAX_KEYWORDS]


def passed_steps(items: list[dict]) -> list[dict]:
    """One entry per step the mentor accepted, in order:
    {"plan", "step", "title", "keywords", "helps", "answered"}.

    A step is accepted when a later assistant message opens a higher
    `### Step N` heading; the step that was current is then passed (steps
    skipped by a jump are not counted). The last step has no next heading, so
    it counts only when the learner sent a message starting with "I finished
    the last step" and the very next assistant message has no `### Step`
    heading and is not a new plan. A refusal that keeps the learner on the
    step therefore never counts. A new `### Plan` restarts the numbering.
    """
    out: list[dict] = []
    titles: list[str] = []
    plan = 0
    current = 0
    keywords: list[str] = []
    helps = 0
    answered = False
    finishing = False

    def close(step: int) -> None:
        out.append({"plan": plan, "step": step, "title": titles[step - 1],
                    "keywords": keywords, "helps": helps, "answered": answered})

    for item in items:
        kind, text = item.get("kind"), str(item.get("text", ""))
        if kind == "user":
            body = text.strip()
            if not titles or current > len(titles):
                continue
            if body in (teach.HELP_PROMPT, teach.HINT_PROMPT):
                helps += 1
            elif body == teach.ANSWER_PROMPT:
                answered = True
            elif body.lower().startswith(_FINISH) and current == len(titles):
                finishing = True
            continue
        if kind != "assistant":
            continue
        found = teach.parse_plan(text)
        if found:
            plan += 1
            titles, current, finishing = found, 1, False
            keywords, helps, answered = keywords_of(text), 0, False
            continue
        if not titles or current > len(titles):
            continue
        numbers = [int(n) for n in teach._STEP.findall(text)
                   if current < int(n) <= len(titles)]
        if numbers:
            close(current)
            current = max(numbers)
            keywords, helps, answered, finishing = keywords_of(text), 0, False, False
        elif finishing:
            if not teach._STEP.search(text):
                close(current)
                current = len(titles) + 1
            finishing = False
    return out


def _load() -> dict:
    empty: dict = {"topics": {}, "steps": 0, "seen": []}
    try:
        data = json.loads(_path().read_text("utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("topics"), dict):
        return empty
    topics = {k: v for k, v in data["topics"].items()
              if isinstance(k, str) and isinstance(v, dict)}
    seen = data.get("seen")
    steps = data.get("steps")
    return {"topics": topics,
            "steps": steps if isinstance(steps, int) else 0,
            "seen": [s for s in seen if isinstance(s, str)] if isinstance(seen, list) else []}


def _save(data: dict) -> None:
    try:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def _count(topic: dict, name: str) -> int:
    value = topic.get(name)
    return value if isinstance(value, int) else 0


def observe(chat_id: str, items: list[dict]) -> int:
    """Record steps passed in this chat since last time; returns how many are new."""
    try:
        passed = passed_steps(items)
        if not passed:
            return 0
        data = _load()
        seen = data["seen"]
        added = 0
        now = time.time()
        for entry in passed:
            key = f"{chat_id}:{entry['plan']}:{entry['step']}"
            if key in seen:
                continue
            seen.append(key)
            added += 1
            data["steps"] += 1
            field = ("answered" if entry["answered"]
                     else "helped" if entry["helps"] > 0 else "unaided")
            for word in entry["keywords"]:
                topic = data["topics"].setdefault(word, {})
                topic[field] = _count(topic, field) + 1
                topic["last"] = now
        if added:
            data["seen"] = seen[-MAX_SEEN:]
            _save(data)
        return added
    except Exception:  # noqa: BLE001 - the profile must never break a chat
        return 0


def _lists(data: dict) -> tuple[list[str], list[str]]:
    """(solved without help, needed help with), most recent first."""
    solid: list[tuple[float, str]] = []
    weak: list[tuple[float, str]] = []
    for word, topic in data["topics"].items():
        unaided = _count(topic, "unaided")
        needed = _count(topic, "helped") + _count(topic, "answered")
        last = topic.get("last")
        last = float(last) if isinstance(last, (int, float)) else 0.0
        if unaided >= 2 and unaided > needed:
            solid.append((last, word))
        elif needed >= 2 and needed > unaided:
            weak.append((last, word))
    order = lambda pairs: [w for _, w in sorted(pairs, key=lambda p: -p[0])]  # noqa: E731
    return order(solid), order(weak)


def summary(limit: int = 10) -> str:
    """Digest for the AI, or "" when there is nothing useful."""
    solid, weak = _lists(_load())
    lines = []
    if solid:
        lines.append("solved without help: " + ", ".join(solid[:limit]))
    if weak:
        lines.append("needed help with: " + ", ".join(weak[:limit]))
    if not lines:
        return ""
    return "[learner]\n" + "\n".join(lines) + "\n[/learner]"


def report() -> str:
    """Short plain text for a Settings dialog."""
    data = _load()
    if not data["steps"]:
        return EMPTY_REPORT
    solid, weak = _lists(data)
    lines = [f"Steps completed: {data['steps']}",
             "Strongest topics: " + (", ".join(solid[:8]) or "none yet"),
             "Topics to practise: " + (", ".join(weak[:8]) or "none yet")]
    return "\n".join(lines)


def reset() -> None:
    """Forget everything."""
    try:
        _path().unlink()
    except OSError:
        pass
