"""What the assistant costs when it is billed per use (an API key).

Prices are USD per 1 million tokens, typed by the user in Settings and kept in
the provider's options. Nothing is built in: provider prices change, and a
wrong built-in number is worse than none. No Qt and no Houdini in here.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import providers, runner

SUBSCRIPTION = "claude"     # the plain Claude account: a flat plan, never a price
MAX_LINES = 20000
KEEP_LINES = 18000          # when the cap is hit, drop the oldest down to this


def _ledger():
    return runner.WORK_DIR / "usage.jsonl"


def _number(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number > 0 and number == number and number != float("inf") else 0.0


def prices(engine_id: str, config: dict | None = None) -> tuple[float, float]:
    """(input, output) USD per 1M tokens the user entered. (0, 0) when unset."""
    if engine_id == SUBSCRIPTION:
        return 0.0, 0.0
    try:
        config = providers.load() if config is None else config
        saved = (config.get("providers") or {}).get(engine_id) or {}
        return _number(saved.get("price_in")), _number(saved.get("price_out"))
    except Exception:
        return 0.0, 0.0


def cost(engine_id: str, tokens_in: int, tokens_out: int,
         reported: float = 0.0, config: dict | None = None) -> float:
    """USD for one turn: the engine's own figure if it gave one, else tokens
    times the user's prices. A Claude account is a subscription: always 0."""
    if engine_id == SUBSCRIPTION:
        return 0.0
    if _number(reported) > 0:
        return float(reported)
    price_in, price_out = prices(engine_id, config)
    return (max(0, int(tokens_in or 0)) * price_in
            + max(0, int(tokens_out or 0)) * price_out) / 1_000_000.0


# ---------------------------------------------------------------- ledger

def _stamp(when) -> float:
    if when is None:
        return datetime.now().timestamp()
    if isinstance(when, datetime):
        return when.timestamp()
    return float(when)


def record(engine_id: str, model: str, tokens_in: int, tokens_out: int,
           cost: float, when=None) -> None:
    """Append one API-billed turn to the ledger. Never raises."""
    try:
        if engine_id == SUBSCRIPTION:
            return
        row = {"t": _stamp(when), "engine": str(engine_id), "model": str(model or ""),
               "in": int(tokens_in or 0), "out": int(tokens_out or 0),
               "cost": round(float(cost or 0.0), 6)}
        path = _ledger()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        _trim(path)
    except Exception:
        pass


def _trim(path) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) > MAX_LINES:
        path.write_text("\n".join(lines[-KEEP_LINES:]) + "\n", encoding="utf-8")


def _rows() -> list[dict]:
    try:
        text = _ledger().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
            rows.append({"t": float(row["t"]), "engine": str(row.get("engine", "")),
                         "in": int(row.get("in", 0)), "out": int(row.get("out", 0)),
                         "cost": float(row.get("cost", 0.0))})
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return rows


def clear() -> None:
    try:
        _ledger().unlink(missing_ok=True)
    except OSError:
        pass


def _sum(rows) -> dict:
    return {"tokens_in": sum(r["in"] for r in rows),
            "tokens_out": sum(r["out"] for r in rows),
            "cost": sum(r["cost"] for r in rows)}


def totals(now=None) -> dict:
    """{"today", "week", "month", "all": {tokens_in, tokens_out, cost},
    "engines": {engine_id: {...}}} with engines for this month only."""
    now_dt = datetime.fromtimestamp(_stamp(now))
    midnight = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = midnight.replace(day=1)
    rows = [r for r in _rows() if r["t"] <= now_dt.timestamp()]
    in_month = [r for r in rows if r["t"] >= month_start.timestamp()]
    engines: dict[str, list] = {}
    for row in in_month:
        engines.setdefault(row["engine"], []).append(row)
    return {
        "today": _sum([r for r in rows if r["t"] >= midnight.timestamp()]),
        "week": _sum([r for r in rows
                      if r["t"] >= (now_dt - timedelta(days=7)).timestamp()]),
        "month": _sum(in_month),
        "all": _sum(rows),
        "engines": {key: _sum(value) for key, value in sorted(engines.items())},
    }


def _tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 1000:
        return f"{count / 1000:.1f}k"
    return str(count)


def _line(label: str, part: dict, width: int = 18) -> str:
    return (f"{label:<{width}}{_tokens(part['tokens_in']):>10}"
            f"{_tokens(part['tokens_out']):>10}  ${part['cost']:>9.2f}")


def report(now=None) -> str:
    """A plain-text table of the totals, for a dialog."""
    data = totals(now)
    head = f"{'':<18}{'In':>10}{'Out':>10}  {'Cost':>10}"
    lines = ["What you spent through an API key (tokens in, tokens out, cost).",
             "", head]
    for label, key in (("Today", "today"), ("Last 7 days", "week"),
                       ("This month", "month"), ("All time", "all")):
        lines.append(_line(label, data[key]))
    lines += ["", "This month, by AI", head]
    if data["engines"]:
        for engine_id, part in data["engines"].items():
            preset = providers.BY_ID.get(engine_id)
            name = preset["label"].split("  (")[0] if preset else engine_id
            lines.append(_line(name[:17], part))
    else:
        lines.append("Nothing yet.")
    lines += ["", "Prices are the ones you entered in Settings. Your provider's "
              "invoice is the real figure."]
    return "\n".join(lines)
