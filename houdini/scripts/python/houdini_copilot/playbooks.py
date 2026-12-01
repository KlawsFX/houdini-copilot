"""Playbooks: how to work in each area of Houdini.

Houdini is many programs in one. The assistant's tools reach all of it, but
knowing which nodes make up a FLIP tank or a set of render passes is a
different matter from having a `create_node` tool. A playbook is a short,
reviewed description of one area: the standard workflow, the nodes it is
built from, how to check the result, and the mistakes to avoid. The
assistant reads the one it needs through the `houdini_playbook` tool, so the
system prompt stays small.

Each playbook is a Markdown file in the `playbooks` folder next to this
module, with a small header:

    ---
    title: Pyro (smoke, fire, explosions)
    when: Smoke, fire, explosions and other gaseous simulations.
    nodes: Sop/pyrosolver, Sop/pyrosource, Sop/volumerasterizeattributes
    ---

`nodes` lists every node type the text relies on, as Category/name without
a version. tests/real_houdini.py checks that each one exists in the running
Houdini, so a playbook cannot quietly refer to a node that is not there.

Pure Python.
"""

from __future__ import annotations

import re
from pathlib import Path

FOLDER = Path(__file__).with_name("playbooks")
_HEADER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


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
    if not fields.get("title"):
        return None
    return {
        "slug": path.stem,
        "title": fields["title"],
        "when": fields.get("when", ""),
        "nodes": [n.strip() for n in fields.get("nodes", "").split(",") if n.strip()],
        "body": text[header.end():].strip(),
    }


def all_playbooks(folder: Path | None = None) -> list[dict]:
    found = [_parse(path) for path in sorted((folder or FOLDER).glob("*.md"))]
    return [book for book in found if book is not None]


def index(folder: Path | None = None) -> str:
    """One line per playbook: what the tool offers."""
    return "\n".join(f"- {book['slug']}: {book['when'] or book['title']}"
                     for book in all_playbooks(folder))


def get(topic: str, folder: Path | None = None) -> str:
    """The playbook for a topic, by slug or by words from its title. An
    unknown topic returns the list of what exists."""
    books = all_playbooks(folder)
    wanted = re.sub(r"[^a-z0-9]+", " ", str(topic).lower()).split()
    if not books:
        return "No playbooks are installed."
    if not wanted:
        return "Playbooks:\n" + index(folder)
    best, best_score = None, 0
    for book in books:
        slug_words = book["slug"].replace("-", " ").split()
        text = f"{book['slug']} {book['title']} {book['when']}".lower()
        score = sum(3 if w in slug_words else 1 for w in wanted if w in text)
        if " ".join(wanted) == " ".join(slug_words):
            score += 100
        if score > best_score:
            best, best_score = book, score
    if best is None:
        return (f"There is no playbook for '{topic}'. Playbooks:\n" + index(folder)
                + "\nFor anything else, use search_help.")
    return f"# {best['title']}\n\n{best['body']}"
