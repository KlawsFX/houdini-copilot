"""Write and check the shot list: frame ranges, approvals, locked files and the
set pieces every shot must hold."""

from __future__ import annotations

import os

import hou

from houdini_copilot import shots as shot_file


def _present(piece: str, frame: float) -> bool:
    """A node that is displayed, or a prim that is active in the /stage scene."""
    node = hou.node(piece)
    if node is not None:
        if isinstance(node, hou.ObjNode):
            return bool(node.isDisplayFlagSet())
        return True
    shown = hou.node("/stage").displayNode()
    if shown is None:
        return False
    from pxr import Usd, UsdGeom

    prim = shown.stage().GetPrimAtPath(piece)
    if not prim or not prim.IsActive():
        return False
    image = UsdGeom.Imageable(prim)
    return not image or image.ComputeVisibility(Usd.TimeCode(frame)) != UsdGeom.Tokens.invisible


def build(shots: list = None, locked: list = None, unlock: list = ()) -> dict:
    folder = hou.getenv("HIP") or ""
    old = shot_file.load(folder)
    new = {"shots": old["shots"] if shots is None else list(shots),
           "locked": old["locked"] if locked is None else list(locked)}
    new["shots"] = [{{"start": "from", "end": "to"}.get(key, key): value
                     for key, value in shot.items()} for shot in new["shots"]]
    for shot in new["shots"]:
        if not {"name", "from", "to"} <= set(shot):
            raise ValueError('Every shot needs name, from and to: [{"name": "fire", "from": 1, "to": 48}]')
    # A lock leaves only when it is named: retyping the list must not drop one.
    kept = {pattern for pattern, _ in shot_file.locks(new)}
    dropped = [(pattern, why) for pattern, why in shot_file.locks(old)
               if pattern not in kept]
    for pattern, why in dropped:
        names = {pattern} | {w for w in unlock if f"shot {w} " in why}
        if not names & set(unlock):
            raise ValueError(f"That would unlock {pattern} ({why}). Name it (or the "
                             "shot) in unlock, only when the artist says so.")
    changed = shots is not None or locked is not None
    if changed:
        shot_file.save(folder, new)

    ordered = sorted(new["shots"], key=lambda s: s["from"])
    notes = []
    for before, after in zip(ordered, ordered[1:]):
        if after["from"] <= before["to"]:
            notes.append(f"{before['name']} and {after['name']} overlap")
        elif after["from"] > before["to"] + 1:
            notes.append(f"gap: frames {before['to'] + 1}-{after['from'] - 1} "
                         "belong to no shot")
    for shot in ordered:
        middle = (shot["from"] + shot["to"]) // 2
        missing = [piece for piece in shot.get("set", ()) if not _present(piece, middle)]
        if missing:
            notes.append(f"{shot['name']}: set pieces missing or hidden: "
                         + ", ".join(missing))
    return {"file": os.path.join(folder, shot_file.FILE).replace("\\", "/"),
            "written": changed, "shots": ordered, "locked": new["locked"],
            "notes": notes,
            "check": "locked files are refused by renders, caches and jobs"}
