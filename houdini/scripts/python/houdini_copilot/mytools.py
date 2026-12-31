"""The user's own tools: personal HDAs the assistant may use once described.

The rule is strict. A personal tool the user has not described is never used
by the assistant; a described tool is offered together with the user's
description. The description is all the assistant sees, never the tool's
internals or source.

Stored in WORK_DIR/tools.json as
{"tools": {"<Category>/<type name>": {"label": str, "knowledge": str}}}.
Nothing here raises to the caller on I/O problems.

The pure functions need no Houdini. Functions that read the session take an
optional hou_module so tests can pass a fake.
"""

from __future__ import annotations

import json
import os
import re
import threading

from . import runner

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

MIN_KNOWLEDGE = 20          # characters, after stripping, to count as described
ITEM_CAP = 1500             # characters of one description in the prompt
LIST_CAP = 12000            # characters of the whole described list
BLOCKED_CAP = 60            # undescribed keys listed in the prompt
HELP_CAP = 600              # characters of the Help section in a draft
PARM_CAP = 25               # parameters listed in a draft

_lock = threading.Lock()
_VERSION = re.compile(r"^\d+(\.\d+)*$")


def tools_path():
    return runner.WORK_DIR / "tools.json"


# ---------------------------------------------------------------- storage

def load() -> dict:
    """{key: {"label", "knowledge"}}. Missing or corrupt file: {}."""
    try:
        data = json.loads(tools_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = data.get("tools") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    tools = {}
    for key, entry in raw.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        tools[key] = {"label": str(entry.get("label") or ""),
                      "knowledge": str(entry.get("knowledge") or "")}
    return tools


def save(tools: dict) -> None:
    """Write atomically. Never raises."""
    try:
        runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
        path = tools_path()
        tmp = path.with_name("%s.%d.%d.tmp" % (
            path.name, os.getpid(), threading.get_ident()))
        try:
            tmp.write_text(json.dumps({"tools": tools}, indent=1),
                           encoding="utf-8")
            os.replace(tmp, path)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    except (OSError, TypeError, ValueError):
        pass


def set_knowledge(key: str, label: str, knowledge: str) -> None:
    """Store the description for a tool. Empty text removes the entry."""
    key = str(key or "").strip()
    if not key:
        return
    text = str(knowledge or "").strip()
    with _lock:
        tools = load()
        if text:
            tools[key] = {"label": str(label or "").strip(), "knowledge": text}
        else:
            tools.pop(key, None)
        save(tools)


def remove(key: str) -> None:
    with _lock:
        tools = load()
        if tools.pop(str(key or "").strip(), None) is not None:
            save(tools)


def described(tools: dict | None = None) -> dict:
    """Only the tools with a real description."""
    if tools is None:
        tools = load()
    out = {}
    for key, entry in tools.items():
        if not isinstance(entry, dict):
            continue
        if len(str(entry.get("knowledge") or "").strip()) >= MIN_KNOWLEDGE:
            out[key] = entry
    return out


# ------------------------------------------------------------ the session

def _hou(hou_module):
    return hou_module if hou_module is not None else hou


def _norm(path: str) -> str:
    return str(path).replace("\\", "/").lower()


def _hfs(h) -> str:
    try:
        return _norm(h.text.expandString("$HFS")).rstrip("/")
    except Exception:
        return ""


def _is_personal(path: str, hfs: str) -> bool:
    if path == "Embedded":
        return True
    norm = _norm(path)
    if not norm:
        return False
    if "sidefx_packages" in norm:
        return False
    if hfs and (norm == hfs or norm.startswith(hfs + "/")):
        return False
    return True


def installed(hou_module=None) -> list:
    """Personal HDAs in this session, sorted by key. [] without Houdini."""
    h = _hou(hou_module)
    if h is None:
        return []
    out = []
    try:
        hfs = _hfs(h)
        categories = h.nodeTypeCategories()
        items = list(categories.items())
    except Exception:
        return []
    for cat_name, category in items:
        try:
            types = list(category.nodeTypes().items())
        except Exception:
            continue
        for type_name, node_type in types:
            try:
                definition = node_type.definition()
                if definition is None:
                    continue
                path = str(definition.libraryFilePath() or "")
                if not _is_personal(path, hfs):
                    continue
                embedded = path == "Embedded"
                label = ""
                try:
                    label = str(definition.description() or "")
                except Exception:
                    pass
                if not label:
                    label = str(node_type.description() or "")
                out.append({
                    "key": "%s/%s" % (cat_name, type_name),
                    "label": label or str(type_name),
                    "file": "" if embedded else os.path.basename(
                        path.replace("\\", "/")),
                    "embedded": embedded,
                })
            except Exception:
                continue
    out.sort(key=lambda item: item["key"])
    return out


def _type_name(parm_template) -> str:
    kind = parm_template.type()
    name = getattr(kind, "name", None)
    if callable(name):
        try:
            return str(name())
        except Exception:
            pass
    if isinstance(name, str):
        return name
    return str(kind).rsplit(".", 1)[-1]


def _parm_entries(templates, out, depth=0):
    for template in templates:
        if len(out) >= PARM_CAP:
            return
        try:
            kind = _type_name(template).lower()
            if kind in ("folder", "foldersets", "folderset"):
                if depth < 1:
                    _parm_entries(template.parmTemplates(), out, depth + 1)
                continue
            if kind in ("separator", "label"):
                continue
            label = str(template.label() or "").strip()
            name = str(template.name() or "").strip()
            if name:
                out.append("%s (%s)" % (label or name, name))
        except Exception:
            continue


def draft_knowledge(key: str, hou_module=None) -> str:
    """A starter description from the asset's public interface only."""
    h = _hou(hou_module)
    if h is None:
        return ""
    try:
        category, _, name = str(key).partition("/")
        node_type = h.nodeTypeCategories()[category].nodeTypes()[name]
        definition = node_type.definition()
        if definition is None:
            return ""
    except Exception:
        return ""

    label = ""
    try:
        label = str(definition.description() or "")
    except Exception:
        pass
    if not label:
        try:
            label = str(node_type.description() or "")
        except Exception:
            pass
    label = label or name

    head = "%s (%s)." % (label, category)
    try:
        count = int(definition.maxNumInputs())
        head += " %s." % ("No inputs" if count == 0 else
                          "1 input" if count == 1 else "%d inputs" % count)
    except Exception:
        pass
    lines = [head]

    try:
        comment = str(definition.comment() or "").strip()
        if comment:
            lines.append("Note from the author: " + comment)
    except Exception:
        pass
    try:
        section = definition.sections().get("Help")
        if section is not None:
            text = str(section.contents() or "").strip()
            if text:
                lines.append("Help: " + text[:HELP_CAP])
    except Exception:
        pass
    try:
        entries = []
        _parm_entries(definition.parmTemplateGroup().entries(), entries)
        if entries:
            lines.append("Parameters: " + ", ".join(entries[:PARM_CAP]))
    except Exception:
        pass

    lines.append("When to use it: <describe when you reach for this tool>")
    lines.append("How to set it up: <describe typical values and where it "
                 "goes in the network>")
    return "\n".join(lines)


# --------------------------------------------------------------- the prompt

def blocked(installed_tools: list, tools: dict | None = None) -> list:
    """Keys of installed personal tools that have no description."""
    ok = described(tools)
    keys = {str(t.get("key")) for t in installed_tools or []
            if isinstance(t, dict) and t.get("key")}
    return sorted(k for k in keys if k not in ok)


def _cap(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def prompt_section(installed_tools: list | None = None,
                   tools: dict | None = None) -> str:
    ok = described(tools)
    hidden = blocked(installed_tools, tools) if installed_tools else []
    if not ok and not hidden:
        return ""

    loaded = None
    if installed_tools is not None:
        loaded = {str(t.get("key")) for t in installed_tools
                  if isinstance(t, dict)}

    parts = ["## The user's own tools", ""]
    if ok:
        parts += [
            "The user has described these tools of their own. Prefer them "
            "where they fit the request, and set them up as the description "
            "says. The description is all you know about them. Do not open, "
            "inspect or edit their contents.",
            "",
        ]
        lines = []
        used = 0
        shown = 0
        for key in sorted(ok):
            entry = ok[key]
            label = str(entry.get("label") or "").strip() or short_name(key)
            line = "- `%s` (%s): %s" % (
                key, label, _cap(str(entry.get("knowledge")), ITEM_CAP))
            if loaded is not None and key not in loaded:
                line += " (not loaded in this scene)"
            if used + len(line) + 1 > LIST_CAP:
                break
            lines.append(line)
            used += len(line) + 1
            shown += 1
        parts += lines
        if shown < len(ok):
            parts.append("- and %d more described tools not listed here"
                         % (len(ok) - shown))
        parts.append("")
    if hidden:
        parts += [
            "These are the user's private tools without a description. "
            "Never create, edit or inspect them. Houdini will refuse them, "
            "so do not try, and do not put them in a plan, even when the "
            "user's notes mention them. If one would have fitted, build "
            "with standard nodes and tell the user they can describe it "
            "under Settings > My tools:",
        ]
        parts += ["- `%s`" % k for k in hidden[:BLOCKED_CAP]]
        if len(hidden) > BLOCKED_CAP:
            parts.append("- and %d more" % (len(hidden) - BLOCKED_CAP))
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


# ----------------------------------------------------------------- helpers

def short_name(key: str) -> str:
    """Type name without category, namespace and version, lowercase."""
    text = str(key or "")
    if "/" in text:
        text = text.split("/", 1)[1]
    parts = [p for p in text.split("::")]
    if len(parts) > 1 and _VERSION.match(parts[-1]):
        parts = parts[:-1]
    return (parts[-1] if parts else "").strip().lower()
