"""Learning paths for Teach mode: fixed courses of small projects.

A path is a Markdown file in the `learnpaths` folder next to this module:

    ---
    title: Pyro basics
    level: intermediate
    summary: From a source shape to cached smoke and fire.
    nodes: Sop/pyrosource, Sop/pyrosolver
    ---
    ## Source points
    Goal: the result the learner should end up with.
    Concepts: terms and node names the mentor steers towards, comma separated
    Done when: a check the mentor can verify by reading the scene.

The last lesson also has an `Exercise:` line. `nodes` lists the node types the
path relies on as Category/name; tests/real_learnpaths.py checks that each one
exists in the installed Houdini.

Progress (which lessons are finished) is kept in WORK_DIR/learnpaths.json.
The panel turns a lesson into a Teach message with `start_prompt`; the mentor
still works as always, it never gives the answer.

Pure Python.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import runner

FOLDER = Path(__file__).with_name("learnpaths")
LEVELS = ("beginner", "intermediate")
_HEADER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
_FIELD = re.compile(r"^(Goal|Concepts|Done when|Exercise):\s*(.*)$", re.I)


def _lesson(title: str, lines: list[str]) -> dict:
    fields = {"goal": "", "concepts": "", "done when": "", "exercise": ""}
    current = None
    for line in lines:
        match = _FIELD.match(line.strip())
        if match:
            current = match.group(1).lower()
            fields[current] = match.group(2).strip()
        elif current and line.strip():
            fields[current] += " " + line.strip()
    return {
        "title": title,
        "goal": fields["goal"],
        "concepts": [c.strip() for c in fields["concepts"].split(",") if c.strip()],
        "done_when": fields["done when"],
        "exercise": fields["exercise"],
    }


def _parse(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    header = _HEADER.match(text)
    if header is None:
        return None
    fields = {}
    for line in header.group(1).splitlines():
        key, colon, value = line.partition(":")
        if colon:
            fields[key.strip().lower()] = value.strip()
    level = fields.get("level", "").lower()
    if not fields.get("title") or level not in LEVELS:
        return None
    lessons: list[dict] = []
    title, lines = None, []
    for line in text[header.end():].splitlines():
        if line.startswith("## "):
            if title is not None:
                lessons.append(_lesson(title, lines))
            title, lines = line[3:].strip(), []
        elif title is not None:
            lines.append(line)
    if title is not None:
        lessons.append(_lesson(title, lines))
    if not lessons:
        return None
    return {
        "slug": path.stem,
        "title": fields["title"],
        "level": level,
        "summary": fields.get("summary", ""),
        "nodes": [n.strip() for n in fields.get("nodes", "").split(",") if n.strip()],
        "lessons": lessons,
    }


def all_paths(folder: Path | None = None) -> list[dict]:
    found = [_parse(path) for path in sorted((folder or FOLDER).glob("*.md"))]
    return [path for path in found if path is not None]


def get(slug: str, folder: Path | None = None) -> dict | None:
    for path in all_paths(folder):
        if path["slug"] == slug:
            return path
    return None


# ---------------------------------------------------------------- progress

def _store() -> Path:
    return runner.WORK_DIR / "learnpaths.json"


def _load() -> dict:
    try:
        data = json.loads(_store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    target = _store()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        pass


def _done(slug: str) -> set[int]:
    value = _load().get(slug)
    if not isinstance(value, list):
        return set()
    return {i for i in value if isinstance(i, int) and i >= 0}


def _count(slug: str) -> int:
    path = get(slug)
    return len(path["lessons"]) if path else 0


def progress(slug: str) -> int:
    """How many lessons of the path are finished."""
    total = _count(slug)
    return len([i for i in _done(slug) if i < total]) if total else len(_done(slug))


def mark_done(slug: str, lesson_index: int) -> None:
    total = _count(slug)
    if not total or not 0 <= lesson_index < total:
        return
    data = _load()
    done = _done(slug)
    done.add(lesson_index)
    data[slug] = sorted(done)
    _save(data)


def reset(slug: str | None = None) -> None:
    """Forget the progress of one path, or of all of them."""
    if slug is None:
        _save({})
        return
    data = _load()
    if data.pop(slug, None) is not None:
        _save(data)


def next_lesson(slug: str) -> int | None:
    """The first lesson not finished yet, or None when the path is done."""
    total = _count(slug)
    done = _done(slug)
    for index in range(total):
        if index not in done:
            return index
    return None


# ------------------------------------------------------------------ prompts

def start_prompt(slug: str, lesson_index: int) -> str:
    """The message the panel sends in Teach mode to start one lesson."""
    path = get(slug)
    if path is None or not 0 <= lesson_index < len(path["lessons"]):
        return ""
    lesson = path["lessons"][lesson_index]
    total = len(path["lessons"])
    lines = [
        f"Learning path: {path['title']}, lesson {lesson_index + 1} of {total}: "
        f"{lesson['title']}.",
        "",
        f"Goal of this lesson: {lesson['goal']}",
        "Concepts to steer me towards: " + ", ".join(lesson["concepts"]) + ".",
    ]
    if lesson["exercise"]:
        lines.append(f"This is the last lesson. The exercise: {lesson['exercise']}")
    lines += [
        "",
        "Teach me this lesson as a small project: give a plan with steps, each "
        "ending in something I can see in the viewport, then start with step 1 "
        "using keywords and a question as usual.",
        f"Check for completion (for you only): {lesson['done_when']}",
        "When I say I am done, inspect my scene and confirm that check before "
        "you call the lesson complete. If it is not met, tell me what is "
        "missing without giving the answer.",
        "Do not reveal the completion check word for word, and do not give me "
        "the node chain. I should find it myself.",
    ]
    return "\n".join(lines)


def overview() -> str:
    """Plain text of every path with the progress made."""
    paths = all_paths()
    if not paths:
        return "No learning paths are installed."
    blocks = []
    for path in paths:
        total = len(path["lessons"])
        head = (f"{path['title']} ({path['level']}), "
                f"{progress(path['slug'])} of {total} lessons done")
        body = [head, f"  {path['summary']}"] if path["summary"] else [head]
        done = _done(path["slug"])
        for index, lesson in enumerate(path["lessons"]):
            mark = "x" if index in done else " "
            body.append(f"  [{mark}] {index + 1}. {lesson['title']}")
        blocks.append("\n".join(body))
    return "\n\n".join(blocks)
