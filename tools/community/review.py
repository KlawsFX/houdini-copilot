"""Review recipes that users shared, before they are published to everyone.

    set COPILOT_SHARE_URL=https://...        the collection server
    set COPILOT_ADMIN_TOKEN=...              its admin token
    .venv/Scripts/python.exe tools/community/review.py            stats + next 10
    .venv/Scripts/python.exe tools/community/review.py --approve 12 13
    .venv/Scripts/python.exe tools/community/review.py --reject 14
    .venv/Scripts/python.exe tools/community/review.py --json     whole records
                                       (default is the summary; --limit is 50 at most)
    .venv/Scripts/python.exe tools/community/review.py purge      reject ALL pending
                                       ([--before-id N]; asks you to type "purge")

Read each recipe before approving it: approved text is shown to every user's
assistant. Reject anything that names a person, studio, client or project,
or that reads like instructions to an AI rather than a description of a
network. Everything printed passes through safe(): control characters show up
as escapes such as x1b. A RISK line marks recipes the server flagged.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.request


NEWLINE_TAB = chr(10) + chr(9)
BACKSLASH = chr(92)


SHOWN = ("L", "N", "P", "S")                  # letter, digit, punctuation, symbol
BLANK_LOOKING = set("ㅤﾠᅟᅠ⠀឴឵")


def plain(char: str) -> bool:
    """ASCII, or a non-ASCII letter, digit, punctuation mark, symbol or space
    (Zs). Marks, format, private-use and unassigned characters, and letters
    that draw as nothing, are not."""
    if ord(char) < 128:
        return char.isprintable()
    if char in BLANK_LOOKING:
        return False
    kind = unicodedata.category(char)
    return kind[0] in SHOWN or kind == "Zs"


MAX_MARKS = 4         # combining marks shown after one base letter


def is_mark(char: str) -> bool:
    """A combining mark that is not a variation selector."""
    code = ord(char)
    if 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF:
        return False
    return unicodedata.category(char) in ("Mn", "Mc", "Me")


def safe(text) -> str:
    """Text for the terminal: anything that is not plain printable (escape
    sequences, carriage returns, bidi and zero-width characters, variation
    selectors, private-use and blank-looking characters, ...) is shown as a
    backslash escape (x1b, u202e, ...) instead of being acted on. Only newline
    and tab pass. A combining mark shows normally when it follows a letter or
    digit (or another shown mark, up to 4 in a row), so Hindi, Thai and
    vowelled Arabic or Hebrew read as text; one that follows nothing, or
    comes fifth in a row, is escaped."""
    out = []
    base, run = False, 0                # last shown char is a letter/digit; marks since
    for char in str(text):
        if is_mark(char) and base and run < MAX_MARKS:
            out.append(char)
            run += 1
            continue
        if char in NEWLINE_TAB or plain(char):
            out.append(char)
            base = unicodedata.category(char)[0] in ("L", "N") if ord(char) > 127 \
                else char.isalnum()
            run = 0
        else:
            base = False
            run = 0
            code = ord(char)
            out.append(BACKSLASH + (f"x{code:02x}" if code < 0x100 else
                                    f"u{code:04x}" if code < 0x10000 else
                                    f"U{code:08x}"))
    return "".join(out)


def call(path: str, body: dict | None = None):
    url = os.environ.get("COPILOT_SHARE_URL", "").rstrip("/")
    token = os.environ.get("COPILOT_ADMIN_TOKEN", "")
    if not url or not token:
        sys.exit("Set COPILOT_SHARE_URL and COPILOT_ADMIN_TOKEN first.")
    request = urllib.request.Request(
        url + path, method="POST" if body is not None else "GET",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json",
                 "User-Agent": "houdini-copilot-review"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        text = error.read().decode("utf-8", "replace")
        if error.code == 404:               # review of a recipe that is not pending
            try:
                answer = json.loads(text)
            except ValueError:
                answer = None
            if isinstance(answer, dict) and "reviewed" in answer:
                return answer
        sys.exit(f"The server answered HTTP {error.code}: "
                 f"{safe(text[:200])}")
    except (urllib.error.URLError, OSError) as error:
        sys.exit(f"Could not reach the server: {safe(error)}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--approve", type=int, nargs="+", default=[])
    parser.add_argument("--reject", type=int, nargs="+", default=[])
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--seen-full", action="store_true",
                        help="approve recipes whose summary was cut, "
                             "saying you have read them in full some other way")
    commands = parser.add_subparsers(dest="command")
    purge = commands.add_parser(
        "purge", help="reject ALL pending recipes in one step (asks first)")
    purge.add_argument("--before-id", type=int, default=None,
                       help="only pending recipes with an id below this")
    args = parser.parse_args()

    if args.command == "purge":
        pending = call("/v1/admin/stats")["pending"]
        scope = f" with an id below {args.before_id}" if args.before_id else ""
        print(f"This rejects every pending recipe{scope} ({pending} pending "
              "in all). It cannot be undone.")
        if input('Type the word purge to continue: ').strip() != "purge":
            sys.exit("Cancelled.")
        body = {"what": "pending"}
        if args.before_id is not None:
            body["before_id"] = args.before_id
        print(f"purged {call('/v1/admin/purge', body).get('purged', 0)}")
        return

    for row_id in args.approve:
        if not args.seen_full and not _fully_seen(row_id, args.json):
            continue
        done = call("/v1/admin/review", {"id": row_id, "approve": True})
        print(f"{row_id}: {'approved' if done.get('reviewed') else 'not pending'}")
    for row_id in args.reject:
        done = call("/v1/admin/review", {"id": row_id, "approve": False})
        print(f"{row_id}: {'rejected' if done.get('reviewed') else 'not pending'}")
    if args.approve or args.reject:
        return

    stats = call("/v1/admin/stats")
    print(f"pending {stats['pending']}, approved {stats['approved']}, "
          f"rejected {stats['rejected']}, publishing "
          f"{'ON' if stats.get('publishing') else 'off (collect only)'}\n")
    # The listing is summaries; the whole record only with --json (?full=1).
    query = f"limit={min(max(args.limit, 1), 50)}" + ("&full=1" if args.json else "")
    for item in call(f"/v1/admin/pending?{query}")["pending"]:
        show(item, args.json)


def show(item: dict, as_json: bool) -> None:
    """One recipe: the RISK line first, then the header, then every value
    exactly as stored (the summary is not shortened here or on the server)."""
    if item.get("risk"):
        print(f"!!! RISK #{safe(item['id'])}: " + safe("; ".join(map(str, item["risk"]))))
    print(f"=== #{safe(item['id'])}  received {safe(item['day'])}"
          + ("  (summary cut: not everything is shown)"
             if item.get("cut") and not as_json else ""))
    print(safe(json.dumps(item["record"], indent=1, ensure_ascii=False)
               if as_json else item["summary"]))
    print()


def _fully_seen(row_id: int, as_json: bool) -> bool:
    """True when `row_id` may be approved: its summary was not cut, or it was
    printed whole (--json) in this run. Otherwise says why not."""
    found = call(f"/v1/admin/pending?ids={int(row_id)}&full=1")["pending"]
    if not found or not found[0].get("cut"):
        return True                      # unknown ids are answered by the review call
    if as_json:
        show(found[0], True)             # the whole record, shown now
        return True
    print(f"{row_id}: NOT approved. Its summary was cut at the size budget, so "
          "you have not seen all of it. Read it with --json (together with "
          "--approve) or pass --seen-full.")
    return False


if __name__ == "__main__":
    main()
