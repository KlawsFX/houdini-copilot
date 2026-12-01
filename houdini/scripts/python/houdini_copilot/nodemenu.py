"""The right-click "Copilot" menu on nodes: which nodes it acts on and what it asks."""

from __future__ import annotations

from . import policy

MAX_NODES = 8
MAX_ERROR_CHARS = 300


def _path(node) -> str:
    try:
        return str(node.path())
    except Exception:
        return ""


def targets(kwargs) -> list:
    """The clicked node, plus the other selected nodes when it is part of the selection."""
    try:
        clicked = kwargs.get("node")
    except Exception:
        return []
    if clicked is None:
        return []
    try:
        items = [i for i in (kwargs.get("items") or ())
                 if hasattr(i, "path") and hasattr(i, "errors")]
    except Exception:
        items = []
    path = _path(clicked)
    if not path or path not in {_path(i) for i in items}:
        return [clicked]
    out = [clicked]
    for item in items:
        if _path(item) != path:
            out.append(item)
    return out[:MAX_NODES]


def _error_text(node) -> str:
    """The node's error text from its last cook (never cooks)."""
    try:
        lines = [str(e).strip() for e in (node.errors() or ()) if str(e).strip()]
    except Exception:
        return ""
    text = " ".join(lines)
    if len(text) > MAX_ERROR_CHARS:
        text = text[:MAX_ERROR_CHARS - 3].rstrip() + "..."
    return text


def has_error(kwargs) -> bool:
    """True when the clicked node or one of the selected nodes has an error."""
    try:
        return any(_error_text(n) for n in targets(kwargs))
    except Exception:
        return False


def fix_text(path: str, message: str) -> str:
    """The Build message for one erroring node."""
    return (f"The node {path} has an error: {message}\n"
            "Find the cause and fix it, then check that the node cooks without errors.")


def prompt_for(action: str, nodes) -> tuple[str, str]:
    """(mode, text) for 'explain', 'fix' or 'teach' on these nodes."""
    nodes = list(nodes)[:MAX_NODES]
    paths = [_path(n) for n in nodes]
    listed = ", ".join(paths)
    many = len(paths) > 1
    if action == "explain":
        what = "these nodes" if many else "this node"
        return policy.ASK, (f"Explain {what}: {listed}. What does it do, and what are "
                            "its key settings?")
    if action == "teach":
        what = "these nodes" if many else "this node"
        return policy.TEACH, (f"Teach me {what}: {listed}. Start with what it is for "
                              "and how to use it.")
    if action == "fix":
        broken = [(p, _error_text(n)) for p, n in zip(paths, nodes)]
        broken = [(p, t) for p, t in broken if t]
        if not broken:
            broken = [(p, "(no error text was found)") for p in paths]
        if len(broken) == 1:
            return policy.BUILD, fix_text(*broken[0])
        body = "\n".join(f"- {p}: {t}" for p, t in broken)
        return policy.BUILD, ("These nodes have errors:\n" + body + "\n"
                              "Find the causes and fix them, then check that each node "
                              "cooks without errors.")
    raise ValueError(f"unknown action: {action}")


def run(kwargs, action: str) -> None:
    """Menu entry point: build the prompt and send it through the Copilot panel."""
    import hou
    try:
        mode, text = prompt_for(action, targets(kwargs))
        from . import panel
        panel.open_and_send(mode, text)
    except Exception as exc:
        try:
            hou.ui.displayMessage(
                "Copilot could not open its panel for this node.\n\n"
                f"{exc}\n\nOpen the Copilot panel from its shelf button and try again.",
                severity=hou.severityType.Warning)
        except Exception:
            pass
