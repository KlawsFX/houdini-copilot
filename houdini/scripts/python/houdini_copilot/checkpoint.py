"""One revertible checkpoint per Build turn.

A checkpoint remembers the undo stack and the set of nodes before the turn.
Reverting replays Houdini's own undo when the stack is exactly as the turn
left it; if the scene was edited afterwards it falls back to deleting only
the nodes the turn created, so the user's later work is never undone.
"""

from __future__ import annotations

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None


def plan_revert(before: list, after: list, now: list) -> tuple[str, int]:
    """Decide how to revert. Label lists are newest-first, as Houdini gives them.

    Returns ("undo", steps) when undoing `steps` entries restores the scene
    exactly, else ("delete", 0).
    """
    steps = len(after) - len(before)
    intact = steps >= 0 and after[steps:] == before  # nothing fell off the stack
    if intact and now == after:
        return "undo", steps
    return "delete", 0


def _all_nodes() -> list:
    return list(hou.node("/").allSubChildren(recurse_in_locked_nodes=False))


class Checkpoint:
    def __init__(self):
        self.labels_before = list(hou.undos.undoLabels())
        self.nodes_before = {node.sessionId() for node in _all_nodes()}
        self.labels_after: list | None = None
        self.created: list[str] = []  # top-most nodes the turn created
        self.reverted = False

    def close(self) -> None:
        self.labels_after = list(hou.undos.undoLabels())
        # Everything that exists when the turn ends, so a later revert can
        # tell what the user added to a node this build made.
        self.nodes_after = {node.sessionId() for node in _all_nodes()}
        self.created_ids = {
            node.sessionId() for node in _all_nodes()
            if node.sessionId() not in self.nodes_before}
        self.created = [
            node.path() for node in _all_nodes()
            if node.sessionId() not in self.nodes_before
            and node.parent().sessionId() in self.nodes_before
        ]

    @property
    def changed(self) -> bool:
        return bool(self.created) or self.labels_after != self.labels_before

    def summary(self) -> str:
        count = len(self.created)
        if count:
            return "1 new node" if count == 1 else f"{count} new nodes"
        return "edits to existing nodes"

    def revert(self) -> str:
        """Undo the turn. Returns a sentence describing what happened."""
        if self.reverted or self.labels_after is None:
            return "Nothing to revert."
        how, steps = plan_revert(
            self.labels_before, self.labels_after, list(hou.undos.undoLabels()))
        self.reverted = True
        if how == "undo" and steps == 0 and self.created:
            how = "delete"  # undo recorded nothing (it is off), so undoing would do nothing
        if how == "undo":
            for _ in range(steps):
                hou.undos.performUndo()
            return "Reverted. Redo (Ctrl+Y) brings the build back."
        removed = kept = 0
        after = getattr(self, "nodes_after", None)
        made = getattr(self, "created_ids", None)
        with hou.undos.group("Copilot: revert build"):
            for path in self.created:
                node = hou.node(path)
                if node is None:
                    continue
                if made is not None and node.sessionId() not in made:
                    kept += 1       # another node took this path since
                    continue
                if after is not None and any(
                        child.sessionId() not in after for child in
                        node.allSubChildren(recurse_in_locked_nodes=False)):
                    kept += 1       # the user built inside it afterwards
                    continue
                node.destroy()
                removed += 1
        text = (
            f"Removed the {removed} node{'s' if removed != 1 else ''} this "
            "build created. The scene was edited after the build, so changes "
            "it made to existing nodes were left as they are.")
        if kept:
            text += (f" {kept} node{'s were' if kept != 1 else ' was'} kept "
                     "because you added to or replaced "
                     f"{'them' if kept != 1 else 'it'} afterwards.")
        return text


def begin() -> Checkpoint | None:
    if hou is None:
        return None
    try:
        return Checkpoint()
    except Exception:
        return None
