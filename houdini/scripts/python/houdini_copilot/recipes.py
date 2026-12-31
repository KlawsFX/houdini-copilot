"""My recipes: the networks the user kept, searchable, and rebuilt in one click.

Every network the assistant builds and the user keeps is saved on this
computer as an anonymised recipe (sharing.keep). This module lists those,
searches them, and recreates one in the current scene by plain `hou` calls,
with no AI involved: the same recipe always builds the same network.

Rebuilding never loads, saves or clears the scene file, and happens inside one
undo group, so a single Ctrl+Z removes everything it made.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import sharing, sharing_schema

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

UNDO_LABEL = "Copilot: rebuild recipe"
MAX_WARNINGS = 60

# Where a top-level node of each category is built.
HOMES = {"Object": "/obj", "Lop": "/stage", "Driver": "/out", "Vop": "/mat"}
# Categories that need a container: (where it goes, the node type to make).
CONTAINERS = {
    "Sop": ("/obj", "geo"), "Dop": ("/obj", "dopnet"), "Top": ("/obj", "topnet"),
    "Chop": ("/obj", "chopnet"), "Cop": ("/obj", "copnet"),
    "Cop2": ("/obj", "cop2net"),
}

_ID = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
_VERSION = re.compile(r"^\d+(\.\d+)*$")


# ------------------------------------------------------------------- list

def short_type(node_type: str) -> str:
    """`Sop/scatter::2.0` -> `scatter`; `Sop/labs::boom::1.0` -> `boom`."""
    name = node_type.split("/", 1)[-1]
    parts = [p for p in name.split("::") if p]
    if len(parts) > 1 and _VERSION.match(parts[-1]):
        parts.pop()
    return parts[-1] if parts else name


def _types(record: dict) -> list[str]:
    seen = []
    for node in record["nodes"]:
        short = short_type(node["type"])
        if short not in seen:
            seen.append(short)
    return seen


def list_local() -> list[dict]:
    """The user's kept recipes, newest first. Unreadable files are skipped."""
    items = []
    for path in Path(sharing.local_dir()).glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            record = sharing_schema.validate(data["record"], local=True)
            try:
                kept = float(data.get("kept"))
            except (TypeError, ValueError):
                kept = path.stat().st_mtime
            items.append({
                "id": path.stem, "kept": kept, "request": record["request"],
                "nodes": len(record["nodes"]), "types": _types(record),
                "record": record})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    items.sort(key=lambda item: item["kept"], reverse=True)
    return items


def search(query: str, items: list[dict] | None = None) -> list[dict]:
    """The recipes in which every word of the query appears, in the request or
    anywhere in the recipe's text. An empty query matches everything."""
    items = list_local() if items is None else items
    words = (query or "").lower().split()
    if not words:
        return list(items)
    found = []
    for item in items:
        try:
            text = sharing_schema.summarize(item["record"]).lower()
        except (ValueError, KeyError, TypeError):
            text = ""
        text += "\n" + str(item.get("request", "")).lower()
        if all(word in text for word in words):
            found.append(item)
    return found


def delete(recipe_id: str) -> None:
    """Forget a recipe: remove its local copy (and withdraw it if unsent)."""
    if isinstance(recipe_id, str) and _ID.match(recipe_id):
        sharing.discard(recipe_id)


# ---------------------------------------------------------------- rebuild

class _Build:
    """One rebuild: the nodes made so far and what went wrong."""

    def __init__(self, record: dict, parent_path):
        self.nodes = record["nodes"]
        self.kind = record["kind"]
        self.parent_path = parent_path
        self.built: dict[int, object] = {}     # record index -> live node
        self.fresh: set[int] = set()           # session ids of nodes made here
        self.containers: dict[str, object] = {}
        self.created: list[object] = []        # top-level nodes
        self.parents: list[object] = []        # nodes that now hold children
        self.warnings: list[str] = []
        self.categories = hou.nodeTypeCategories()

    def warn(self, text: str) -> None:
        self.warnings.append(text)

    # --- where things go

    def _home(self, category: str, name: str):
        """The network a top-level node of this category is built in."""
        if self.parent_path:
            target = hou.node(self.parent_path)
            if target is not None and target.childTypeCategory().name() == category:
                return target
        if category in HOMES:
            home = hou.node(HOMES[category])
            if home is None:
                self.warn(f"Skipped {name}: {HOMES[category]} does not exist.")
            return home
        if category in CONTAINERS:
            if category not in self.containers:
                where, kind = CONTAINERS[category]
                parent = hou.node(where)
                if parent is None:
                    self.warn(f"Skipped {name}: {where} does not exist.")
                    return None
                try:
                    container = parent.createNode(kind)
                except hou.Error as exc:
                    self.warn(f"Skipped {name}: could not make a {kind} to hold it "
                              f"({_short(exc)}).")
                    return None
                self.containers[category] = container
                self.fresh.add(container.sessionId())
                self.created.append(container)
            return self.containers[category]
        self.warn(f"Skipped {name}: there is no place to build {category} nodes.")
        return None

    def _reuse(self, parent, name: str, type_name: str):
        """A default child of a container made here that matches, not yet used."""
        if parent.sessionId() not in self.fresh:
            return None
        taken = {node.sessionId() for node in self.built.values()}
        for child in parent.children():
            if (child.name() == name and child.type().name() == type_name
                    and child.sessionId() not in taken):
                return child
        return None

    # --- the four passes

    def create(self) -> None:
        for index, record in enumerate(self.nodes):
            category, _, type_name = record["type"].partition("/")
            name = record["name"]
            kind = self.categories.get(category)
            if kind is None or hou.nodeType(kind, type_name) is None:
                self.warn(f"Skipped {name}: this Houdini has no {record['type']} node.")
                continue
            top = record["parent"] < 0
            if top:
                parent = self._home(category, name)
            else:
                parent = self.built.get(record["parent"])
                if parent is None:
                    self.warn(f"Skipped {name}: the node it sits in was not built.")
                    continue
            if parent is None:
                continue
            node = self._reuse(parent, name, type_name)
            if node is None:
                try:
                    node = parent.createNode(type_name, name)
                except hou.Error as exc:
                    self.warn(f"Skipped {name} ({record['type']}): {_short(exc)}")
                    continue
                self.fresh.add(node.sessionId())
            self.built[index] = node
            if top:
                self.created.append(node)
            elif parent not in self.parents:
                self.parents.append(parent)
        for container in self.containers.values():
            if container not in self.parents:
                self.parents.append(container)

    def wire(self) -> None:
        for index, record in enumerate(self.nodes):
            node = self.built.get(index)
            if node is None:
                continue
            for input_index, source, output in record["inputs"]:
                other = self.built.get(source)
                if other is None:
                    self.warn(f"{node.path()}: a connection from "
                              f"{self.nodes[source]['name']} was skipped, that "
                              "node was not built.")
                    continue
                try:
                    node.setInput(input_index, other, output)
                except hou.Error as exc:
                    self.warn(f"{node.path()}: could not connect input "
                              f"{input_index} to {other.name()}: {_short(exc)}")

    def set_parms(self) -> None:
        pending = []
        for index, record in enumerate(self.nodes):
            node = self.built.get(index)
            if node is not None:
                pending += [(node, key, value) for key, value in record["parms"].items()]
        # A parameter can appear only after another one is set (a multiparm
        # count), so what fails is tried again while that makes progress.
        failures: list[tuple] = []
        for _round in range(4):
            failures = []
            for node, key, value in pending:
                problem = _set_parm(node, key, value)
                if problem:
                    failures.append((node, key, value, problem))
            if not failures or len(failures) == len(pending):
                break
            pending = [(n, k, v) for n, k, v, _p in failures]
        for node, key, _value, problem in failures:
            self.warn(f"{node.path()}: {key}: {problem}")

    def set_flags(self) -> None:
        for index, record in enumerate(self.nodes):
            node = self.built.get(index)
            if node is None:
                continue
            wanted = set(record["flags"])
            for flag, read, write in _FLAGS:
                getter, setter = getattr(node, read, None), getattr(node, write, None)
                if getter is None or setter is None:
                    if flag in wanted:
                        self.warn(f"{node.path()}: this node has no {flag} flag.")
                    continue
                try:
                    now = bool(getter())
                    # A recipe from a Build lists every flag that was on, so
                    # one that is not listed is turned off. Other recipes may
                    # not record flags, so they only turn them on.
                    want = flag in wanted if self.kind == "build" else (
                        now or flag in wanted)
                    if now != want:
                        setter(want)
                except hou.Error as exc:
                    self.warn(f"{node.path()}: could not set the {flag} flag "
                              f"({_short(exc)}).")

    def lay_out(self) -> None:
        for node in self.created:
            try:
                node.moveToGoodPosition()
            except Exception:
                pass
        for node in self.parents:
            try:
                node.layoutChildren()
            except Exception:
                pass


_FLAGS = (("display", "isDisplayFlagSet", "setDisplayFlag"),
          ("render", "isRenderFlagSet", "setRenderFlag"),
          ("bypass", "isBypassed", "bypass"),
          ("template", "isTemplateFlagSet", "setTemplateFlag"))


def _short(exc) -> str:
    lines = str(exc).strip().splitlines()
    return (lines[0] if lines else type(exc).__name__)[:160]


def _set_parm(node, name: str, value) -> str:
    """Set one parameter. Returns what went wrong, or an empty string."""
    try:
        if isinstance(value, dict):
            parm = node.parm(name)
            if parm is None:
                return "no such parameter"
            language = (hou.exprLanguage.Python if value.get("python")
                        else hou.exprLanguage.Hscript)
            parm.setExpression(value["expr"], language)
        elif isinstance(value, list):
            parm_tuple = node.parmTuple(name)
            if parm_tuple is None:
                return "no such parameter"
            parm_tuple.set(value)
        else:
            parm = node.parm(name)
            if parm is None:
                return "no such parameter"
            parm.set(int(value) if isinstance(value, bool) else value)
    except Exception as exc:
        return _short(exc)
    return ""


def rebuild(record: dict, parent_path: str | None = None) -> dict:
    """Recreate a recipe's network in the current scene.

    Returns {"created": [paths of the top-level nodes], "containers": [paths
    of the containers made to hold loose nodes], "count": nodes built,
    "warnings": [text]}. Anything that cannot be built becomes a warning."""
    result = {"created": [], "containers": [], "count": 0, "warnings": []}
    if hou is None:
        result["warnings"].append("Houdini is not running, so nothing was built.")
        return result
    try:
        record = sharing_schema.validate(record, local=True)
    except ValueError as exc:
        result["warnings"].append(f"This is not a valid recipe: {exc}")
        return result
    build = _Build(record, parent_path)
    with hou.undos.group(UNDO_LABEL):
        for step in (build.create, build.wire, build.set_parms,
                     build.set_flags, build.lay_out):
            try:
                step()
            except Exception as exc:
                build.warn(f"Stopped early in {step.__name__}: {_short(exc)}")
                break
    made = {node.sessionId() for node in build.containers.values()}
    result["created"] = [n.path() for n in build.created if n.sessionId() not in made]
    result["containers"] = [n.path() for n in build.containers.values()]
    result["count"] = len(build.built)
    result["warnings"] = build.warnings[:MAX_WARNINGS]
    return result
