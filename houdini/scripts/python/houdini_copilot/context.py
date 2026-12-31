"""Reads what the user is looking at in Houdini and turns it into prompt text.

Everything here is read-only and safe to call without a running Houdini
(it then reports an empty scene), which keeps the panel testable.
"""

from __future__ import annotations

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

MAX_LISTED = 20
MAX_REPORT_NODES = 12
MAX_REPORT_PARMS = 40
MAX_VALUE_CHARS = 1500


def _network_path() -> str:
    try:
        editor = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        return editor.pwd().path() if editor else "/obj"
    except Exception:
        return "/obj"


def _state(node) -> str:
    try:
        if node.errors():
            return "ERROR"
        if node.warnings():
            return "warning"
    except Exception:
        pass
    return ""


def _describe(node) -> str:
    node_type = node.type()
    label = f"{node_type.category().name()} {node_type.name()}"
    state = _state(node)
    return f"{node.path()} ({label}{', ' + state if state else ''})"


def selected_nodes() -> list:
    if hou is None:
        return []
    try:
        return list(hou.selectedNodes())
    except Exception:
        return []


def summary_line() -> str:
    """Short text for the panel: where the user is and what is selected."""
    if hou is None:
        return "Houdini not attached"
    count = len(selected_nodes())
    selection = "nothing selected" if not count else (
        "1 node selected" if count == 1 else f"{count} nodes selected")
    return f"{_network_path()}  ·  {selection}"


def context_block(mode: str) -> str:
    """The [context] header that is prepended to every message."""
    lines = ["[context]", f"mode: {mode.upper()}"]
    if hou is None:
        lines.append("houdini: not attached")
    else:
        try:
            dirty = " (unsaved changes)" if hou.hipFile.hasUnsavedChanges() else ""
            lines.append(f"hip: {hou.hipFile.path()}{dirty}")
            lines.append(f"network: {_network_path()}")
            nodes = selected_nodes()
            if nodes:
                listed = ", ".join(_describe(n) for n in nodes[:MAX_LISTED])
                more = len(nodes) - MAX_LISTED
                lines.append(f"selected: {listed}"
                             + (f" and {more} more" if more > 0 else ""))
            else:
                lines.append("selected: none")
            lines.append(f"frame: {hou.frame():g}")
        except Exception as exc:
            lines.append(f"context unavailable: {exc}")
    try:        # after a crash or a restart, say what was left undone
        from . import jobs
        cut = jobs.cut_short()
    except Exception:
        cut = []
    if cut:
        lines.append("jobs cut short (start_job resume=): " + "; ".join(cut))
    lines.append("[/context]")
    return "\n".join(lines)


def _parm_text(parm) -> str:
    try:
        try:
            value = "`" + parm.expression() + "` (expression)"
        except Exception:
            value = str(parm.eval())
    except Exception:
        value = "?"
    if len(value) > MAX_VALUE_CHARS:
        value = value[:MAX_VALUE_CHARS] + "… (truncated)"
    return f"{parm.name()} = {value}"


def selection_report() -> str:
    """Detailed read-out of the selected nodes for 'Analyze selection'."""
    nodes = selected_nodes()
    if not nodes:
        return ""
    out = ["[selection]"]
    for node in nodes[:MAX_REPORT_NODES]:
        out.append(f"node: {_describe(node)}")
        try:
            inputs = [i.path() if i else "-" for i in node.inputs()]
            if inputs:
                out.append("  inputs: " + ", ".join(inputs))
            outputs = [o.path() for o in node.outputs()]
            if outputs:
                out.append("  outputs: " + ", ".join(outputs))
            for message in node.errors():
                out.append(f"  error: {message.strip()}")
            for message in node.warnings():
                out.append(f"  warning: {message.strip()}")
            changed = [p for p in node.parms() if not p.isAtDefault()]
            for parm in changed[:MAX_REPORT_PARMS]:
                out.append("  " + _parm_text(parm).replace("\n", "\n    "))
            if len(changed) > MAX_REPORT_PARMS:
                out.append(f"  ... {len(changed) - MAX_REPORT_PARMS} more "
                           "non-default parameters")
        except Exception as exc:
            out.append(f"  (could not read node: {exc})")
    if len(nodes) > MAX_REPORT_NODES:
        out.append(f"... {len(nodes) - MAX_REPORT_NODES} more selected nodes "
                   "not listed")
    out.append("[/selection]")
    return "\n".join(out)
