"""Saved chats: one JSON file per conversation. Pure Python."""

from __future__ import annotations

import json
import time

from .runner import WORK_DIR

CHATS_DIR = WORK_DIR / "chats"
KEEP = 60
RESTORE_WITHIN_SECONDS = 24 * 3600


def _clean(item: dict) -> dict:
    item = {k: v for k, v in item.items() if k != "html"}
    if item.get("kind") == "tool" and item.get("state") == "running":
        item["state"] = "stopped"
    if item.get("kind") == "assistant":
        item["final"] = True
    if item.get("kind") == "revert" and item.get("state") == "available":
        # A checkpoint lives in the Houdini session that made it.
        item["state"] = "expired"
    return item


def title_of(items: list[dict]) -> str:
    for item in items:
        if item.get("kind") == "user":
            text = " ".join(item.get("text", "").split())
            return text if len(text) <= 60 else text[:59] + "…"
    return "Untitled"


def save(chat: dict) -> None:
    """chat: id, session_id, session_live, mode, hip, items."""
    if not any(item.get("kind") == "user" for item in chat["items"]):
        return
    record = dict(chat)
    record["items"] = [_clean(item) for item in chat["items"]]
    record["title"] = title_of(record["items"])
    record["updated"] = time.time()
    try:
        CHATS_DIR.mkdir(parents=True, exist_ok=True)
        path = CHATS_DIR / f"{chat['id']}.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(record), encoding="utf-8")
        temp.replace(path)
        _prune()
    except OSError:
        pass


def load(chat_id: str) -> dict | None:
    try:
        record = json.loads((CHATS_DIR / f"{chat_id}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or "items" not in record:
        return None
    record["items"] = [_clean(item) for item in record["items"]]
    return record


def recent(limit: int = 20) -> list[dict]:
    """Newest first: [{id, title, updated, hip}]."""
    out = []
    for path in CHATS_DIR.glob("*.json") if CHATS_DIR.exists() else ():
        try:
            record = json.loads(path.read_text("utf-8"))
            out.append({"id": record["id"], "title": record.get("title", "Untitled"),
                        "updated": float(record.get("updated", 0)),
                        "hip": record.get("hip", "")})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    out.sort(key=lambda r: r["updated"], reverse=True)
    return out[:limit]


def latest_to_restore() -> dict | None:
    """The newest chat, if it is recent enough to be worth reopening."""
    chats = recent(1)
    if chats and time.time() - chats[0]["updated"] < RESTORE_WITHIN_SECONDS:
        return load(chats[0]["id"])
    return None


def when(timestamp: float) -> str:
    age = time.time() - timestamp
    if age < 90:
        return "just now"
    if age < 3600:
        return f"{int(age // 60)} min ago"
    if age < 86400 and time.localtime(timestamp).tm_yday == time.localtime().tm_yday:
        return time.strftime("%H:%M", time.localtime(timestamp))
    return time.strftime("%d %b %H:%M", time.localtime(timestamp))


def _prune() -> None:
    files = sorted(CHATS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for path in files[:-KEEP]:
        try:
            path.unlink()
        except OSError:
            pass
