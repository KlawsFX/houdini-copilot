"""The shot list of a project: $HIP/shots.json.

{"shots": [{"name": "s01", "from": 1, "to": 48, "approved": true,
            "files": ["render/s01.$F4.exr"], "set": ["/obj/floor"]}],
 "locked": ["render/final/*"]}

An approved shot's files and everything in "locked" may not be written again:
renders, caches and jobs check `refuse` before they start. It guards against an
accident, not against someone who edits the list.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re

FILE = "shots.json"


def load(folder: str) -> dict:
    path = os.path.join(folder or ".", FILE)
    if not os.path.isfile(path):
        return {"shots": [], "locked": []}
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return {"shots": data.get("shots") or [], "locked": data.get("locked") or []}


def save(folder: str, data: dict) -> str:
    path = os.path.join(folder or ".", FILE)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1)
    return path


def _plain(path: str, folder: str) -> str:
    """One spelling of a path or pattern: frames as *, absolute, forward slashes."""
    path = str(path).replace("\\", "/")
    path = re.sub(r"\$\{?HIP\}?(?![A-Za-z0-9_])", folder.replace("\\", "/"), path)
    path = re.sub(r"\$\{?F\d?\}?|%\d*d|#+", "*", path)
    if not os.path.isabs(path):
        path = os.path.join(folder, path)
    return os.path.normcase(os.path.normpath(path))


def locks(data: dict) -> list:
    """(pattern, why) for everything that may not be written."""
    found = [(pattern, "locked in shots.json") for pattern in data.get("locked", ())]
    for shot in data.get("shots", ()):
        if shot.get("approved"):
            why = f"shot {shot.get('name', '?')} is approved"
            found += [(pattern, why) for pattern in shot.get("files", ())]
    return found


def hits(paths: list, folder: str, data: dict | None = None) -> list:
    """(path, why) for each path that a lock covers."""
    data = load(folder) if data is None else data
    patterns = [(_plain(pattern, folder), why) for pattern, why in locks(data)]
    found = []
    for path in paths:
        plain = _plain(path, folder)
        for pattern, why in patterns:
            # Both ways: an output pattern may itself hold a locked frame.
            if fnmatch.fnmatchcase(plain, pattern) or fnmatch.fnmatchcase(pattern, plain):
                found.append((str(path), why))
                break
    return found


def refuse(paths: list, folder: str) -> None:
    found = hits(paths, folder)
    if found:
        path, why = found[0]
        more = f" and {len(found) - 1} more" if len(found) > 1 else ""
        raise ValueError(f"Not written: {path}{more} is locked ({why}). Write to another "
                         "name, or unlock it in the shot list if the artist says so.")


def refuse_node(node, frame_range=None) -> None:
    """`refuse` for the files a render or cache node would write."""
    import hou

    from . import batchqueue

    folder = hou.getenv("HIP") or ""
    data = load(folder)
    if not locks(data):
        return
    name = batchqueue._output_parm(node)
    if not name:
        return
    span = list(frame_range) if frame_range else list(batchqueue._frame_range(node))
    parm = node.parm(name)
    paths = [parm.evalAtFrame(f) for f in batchqueue.frame_list(*span[:3])] \
        if len(span) > 1 else [parm.evalAtFrame(span[0])]
    refuse(paths, folder)
