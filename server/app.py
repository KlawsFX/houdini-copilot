"""Collection server for the Copilot shared library.

Takes anonymised recipes from Copilot panels, holds them until the maintainer
approves them, and publishes the approved ones as one downloadable pack.

    POST /v1/contributions        a recipe (JSON, sharing_schema)        public
    GET  /v1/pack                 approved recipes, one JSON per line     public
    GET  /healthz, /api/health    liveness, and the commit that is running  public
    GET  /v1/admin/pending        recipes waiting for review (?limit=, 50 max;
                                  summary + risk, add ?full=1 for the record) admin
    POST /v1/admin/review         {"id": 12, "approve": true}             admin
    GET  /v1/admin/stats                                                  admin
    POST /v1/feedback             a bug report (JSON object, 64 KB max)   public
    GET  /v1/version              {"version", "url", "sha256"} of the latest release public
    GET  /v1/admin/feedback       newest reports first (?limit=)          admin
    POST /v1/admin/feedback/delete {"ids": [..]} or {"before_day": "YYYY-MM-DD"}  admin
    POST /v1/admin/purge          {"what": "pending"[, "before_id": N]}   admin
                                  rejects every pending recipe (id < N) at once

Admin calls need "Authorization: Bearer <COPILOT_ADMIN_TOKEN>".

What it keeps: the recipe, the day it arrived and its review state. It keeps
no IP address, user agent, account or identifier, and writes no access log.
Addresses are used in memory only, to limit how fast one sender may post.

Python standard library only.  Settings (environment):
    COPILOT_ADMIN_TOKEN   required; at least 24 characters
    COPILOT_DATA          folder for the SQLite file (default ./data)
    PORT                  default 8080
    COPILOT_LATEST_VERSION, COPILOT_LATEST_SHA256, COPILOT_DOWNLOAD_URL
                          what GET /v1/version tells panels about updates; the
                          panel installs a Setup only when this SHA-256 is the
                          one GitHub lists for it
    COPILOT_BIND          address to listen on (default 0.0.0.0, for the
                          container). The port must be reachable ONLY through
                          the proxy (Cloudflare -> Traefik): never publish it
                          on the host or open it in a firewall. On a machine
                          without a proxy in front, set 127.0.0.1.
    COPILOT_TRUST_PROXY   set to 1 only when the server sits behind a proxy
                          that sets CF-Connecting-IP / X-Real-IP /
                          X-Forwarded-For itself. Default off: those headers
                          are then ignored (a sender could forge them to dodge
                          the rate limit) and the connecting address is used.
                          Even when on, they are believed only from a trusted
                          TCP peer (see COPILOT_TRUSTED_PROXIES); any other
                          peer is identified by its own socket address.
    COPILOT_TRUSTED_PROXIES
                          comma-separated IPs and/or CIDRs of the reverse
                          proxy (for example 172.18.0.0/16). With
                          COPILOT_TRUST_PROXY=1, forwarded headers are
                          believed only from peers inside these networks. An
                          invalid entry stops the server at startup. Unset:
                          every private, loopback or link-local peer is
                          trusted (the old behaviour; a warning is logged
                          at startup, because any neighbouring container
                          can then forge the headers).
    COPILOT_PUBLISH       set to 1 to publish approved recipes. Default off
                          ("collect only", the beta): recipes are uploaded
                          and reviewed, approving still stores the cleaned
                          body, but GET /v1/pack serves an EMPTY pack (200,
                          zero records, normal ETag and cache headers), so no
                          other user's assistant receives them. Switching it on
                          later loses nothing. GET /v1/admin/stats reports
                          "publishing": true/false. Read on every request.

Limits that bound the cost of one request: the request line and headers of a
connection may total 16 KB and 50 headers (the connection is closed beyond
that, while reading); a contribution body is 96 KB at most; each network
(IPv4 /24, IPv6 /48) gets 120 contribution and 60 feedback ATTEMPTS an hour,
charged before the body is read and only for what a sender's own allowance let
through; one recipe is unpacked and validated at a time, with a rest as long as
the work after it, so uploads neither fill the memory nor slow the other answers
down (the next waits up to 4 s, then gets 503 with Retry-After); any request, GETs
included, counts towards 120 a minute per sender and 600 per network (then 429;
the admin token is exempt, so a flood never locks the maintainer out); one /24
or /48 may use at most 5 % of the hourly allowance for stored recipes and for
reports, one /16 or /32 at most 20 %; every 16 KB of a body count as one more
recipe or report, and the last quarter of the allowance is kept for networks
that stored next to nothing in the hour.
"""

from __future__ import annotations

import contextlib
import functools
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import sharing_schema

REQUESTS_PER_MINUTE = 120   # requests of any kind one sender may make
NET_REQUESTS_PER_MINUTE = 600   # ... and one network (IPv4 /24, IPv6 /48)
RATE_PER_HOUR = 30          # recipes one address may post
FEEDBACK_RATE_PER_HOUR = 12  # reports one address may post (its own allowance)
MAX_PENDING = 20000         # stop taking recipes when review falls this far behind
MAX_SENDERS = 50000         # addresses remembered; the oldest are dropped first
REQUEST_TIMEOUT = 15        # seconds one socket read may stall before the connection is closed
HEADER_DEADLINE = 5         # seconds to send the request line and all headers, in total
CONNECTION_DEADLINE = 30    # seconds a whole connection may last, however it trickles
MAX_CONNECTIONS = 256       # simultaneous connections; at the cap the longest-waiting
                            # connection that has not finished its headers is closed
                            # for the new one; with none to close, the new one is refused
PREHEADER_EVICT_AGE = 0.25  # seconds a connection must have waited to be closed that way
                            # (the proxy in front sends complete headers at once)
MAX_BODY_CONNECTIONS = 128  # POSTs past their headers (reading a body); at the cap the
                            # oldest one that has read for BODY_EVICT_AGE makes room,
                            # and with none that old the new POST is refused (503)
BODY_EVICT_AGE = 1.0        # seconds a connection must have read its body to be closed so
BODY_DEADLINE = 10          # seconds a request body (256 KB / 64 KB at most) may take
                            # to arrive after the headers
HOUSEKEEPING_EVERY = 24 * 3600   # seconds between housekeeping passes
REJECTED_KEEP_DAYS = 30     # rejected rows (a digest only) are deleted after this
FREE_PAGES_RATIO = 0.2      # compact the database file above this share of free pages
FREE_PAGES_MIN = 16         # ... and only when at least this many pages are free
SENDER_CONCURRENCY = 8      # simultaneous requests per sender, counted once headers are read
GLOBAL_CONTRIB_PER_HOUR = 2000   # recipes accepted from everyone together
GLOBAL_FEEDBACK_PER_HOUR = 600   # reports accepted from everyone together
NET_CONTRIB_PER_HOUR = 100       # recipes accepted from one network (IPv4 /24, IPv6 /48)
NET_FEEDBACK_PER_HOUR = 30       # reports accepted from one network
NET_SHARE_PERCENT = 5            # most of the global hourly allowance one /24 or /48 may use
WIDE_SHARE_PERCENT = 20          # ... and one /16 or /32
UNIT_BYTES = 16 * 1024           # one unit of those allowances: a bigger body costs more units
NEWCOMER_PERCENT = 25            # the end of the global allowance is kept for networks that
NEWCOMER_UNITS = 3               # ... stored less than this in the hour: a few busy ones
                                 # cannot shut everybody else out
CONTRIB_ATTEMPTS_PER_HOUR = 120  # contribution POSTs one network (/24, /48) may make, valid or not
FEEDBACK_ATTEMPTS_PER_HOUR = 60  # feedback POSTs one network may make, valid or not
MAX_HEADER_BYTES = 16 * 1024     # request line + headers of one request, in total
MAX_HEADERS = 50                 # header lines of one request
LISTEN_BACKLOG = 128             # request_queue_size of the listening socket
VALIDATE_SLOTS = 1               # recipes validated at the same time
VALIDATE_REST = 0.25             # after each one the slot rests as long as it took, this at most
VALIDATE_WAIT = 4.0              # seconds a recipe waits for a slot before 503 + Retry-After
ADMIN_FAILS_PER_HOUR = 10       # wrong admin tokens one sender may try per hour
MIN_FREE_BYTES = 200 * 1024 * 1024   # refuse writes when the data volume has less free
MAX_PENDING_BYTES = 300 * 1024 * 1024    # refuse recipes when pending bodies take this much
MAX_FEEDBACK_BYTES = 150 * 1024 * 1024   # refuse reports when stored feedback takes this much
MAX_FEEDBACK = 20000        # stop taking feedback when this many are unread
MAX_PENDING_LISTING = 50    # most recipes one pending listing returns
FEEDBACK_BYTES = 64 * 1024  # largest feedback report
FEEDBACK_STRING = 4000      # longest string kept in a report
SECURITY_HEADERS = (        # sent on every response (JSON API, nothing to load or frame)
    ("Strict-Transport-Security", "max-age=63072000; includeSubDomains"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
)


def clean_feedback(value, depth: int = 0):
    """A feedback value with every string cleaned (control, bidi and
    zero-width characters, line ends) and scrubbed again; shapes that a report
    never has (deep nesting, huge objects) are dropped."""
    if isinstance(value, str):
        # Cut first: the scrubber's patterns are slow on very long words.
        return sharing_schema._cut_scrub(value, FEEDBACK_STRING)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if value == value and abs(value) != float("inf") else None
    if depth >= 4:
        return None
    if isinstance(value, list):
        return [clean_feedback(v, depth + 1) for v in value[:100]]
    if isinstance(value, dict):
        return {sharing_schema._cut_scrub(str(k)[:128], 64): clean_feedback(v, depth + 1)
                for k, v in list(value.items())[:60]}
    return None


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(folder / "shared.db"), check_same_thread=False)
        # Takes effect on a new file (before its first table); an older file
        # is converted once by maintain(), after the socket is open.
        self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS recipes ("
            "id INTEGER PRIMARY KEY, digest TEXT UNIQUE, day TEXT, "
            "state TEXT NOT NULL DEFAULT 'pending', body TEXT NOT NULL, "
            "clean TEXT, rules INTEGER)")
        # `clean` is the shared-form body an approved recipe was cleaned to and
        # `rules` the sharing_schema.RULES it was cleaned with. Migration for
        # databases made before: both start empty, so every approved row is
        # cleaned again once, at start.
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(recipes)")}
        for column, kind in (("clean", "TEXT"), ("rules", "INTEGER")):
            if column not in columns:
                self.db.execute(f"ALTER TABLE recipes ADD COLUMN {column} {kind}")
        self.db.execute("CREATE INDEX IF NOT EXISTS by_state ON recipes(state)")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS feedback ("
            "id INTEGER PRIMARY KEY, day TEXT, body TEXT NOT NULL)")
        self.db.commit()
        self._last_housekeeping = 0.0
        self._pack_gen = 0
        self._build_lock = threading.Lock()
        # Nothing slow here: the socket must open at once (a deploy health check
        # waits for it). Migration and re-validation are maintain().
        # Stored sizes, counted once here and kept up to date by each write.
        self.pending_bytes = self._sum("recipes", "state='pending'")
        self.feedback_bytes = self._sum("feedback")
        self._pack = None   # (etag, gzip bytes); built now, rebuilt after an approval
        self.maintained = False
        self.pack()

    def maintain(self) -> None:
        """The slow start-up work, meant for the background thread: housekeeping
        (old rejected rows, converting an old file to incremental vacuum), then
        cleaning again every approved row stored under other rules, a few at a
        time. Until it has finished the pack leaves those rows out; afterwards
        the pack is rebuilt."""
        self.housekeeping(start=True)
        self._clean_stale()
        with self.lock:
            self._pack = None
            self._pack_gen += 1
            self.maintained = True

    def _sum(self, table: str, where: str = "1") -> int:
        return self.db.execute(
            f"SELECT COALESCE(SUM(LENGTH(CAST(body AS BLOB))), 0) FROM {table} "
            f"WHERE {where}").fetchone()[0]

    def _disk_full(self) -> bool:
        try:
            return shutil.disk_usage(str(self.folder)).free < MIN_FREE_BYTES
        except OSError:
            return False

    @staticmethod
    def _dump(value) -> str:
        """Compact JSON that keeps non-ASCII text as itself (an escape would
        triple its size on disk)."""
        body = json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False)
        try:
            body.encode("utf-8")
        except UnicodeEncodeError:   # a lone surrogate: keep it as an escape
            body = json.dumps(value, sort_keys=True, separators=(",", ":"))
        return body

    def add_feedback(self, report: dict) -> str:
        body = self._dump(report)
        with self.lock:
            if self._disk_full() or self.feedback_bytes >= MAX_FEEDBACK_BYTES:
                return "full"
            count = self.db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
            if count >= MAX_FEEDBACK:
                return "full"
            self.db.execute(
                "INSERT INTO feedback (day, body) VALUES (?, ?)",
                (time.strftime("%Y-%m-%d", time.gmtime()), body))
            self.db.commit()
            self.feedback_bytes += len(body.encode("utf-8", "replace"))
        return "queued"

    def delete_feedback(self, ids=None, before_day=None) -> int:
        """Delete reports by id, or every report from a day before
        `before_day` (YYYY-MM-DD). Returns how many were removed."""
        with self.lock:
            if ids is not None:
                done = self.db.executemany(
                    "DELETE FROM feedback WHERE id=?", [(i,) for i in ids]).rowcount
            else:
                done = self.db.execute(
                    "DELETE FROM feedback WHERE day < ?", (before_day,)).rowcount
            self.db.commit()
            self.feedback_bytes = self._sum("feedback")
        return max(done, 0)

    def feedback(self, limit: int) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT id, day, body FROM feedback ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [{"id": row_id, "day": day, "report": json.loads(body)}
                for row_id, day, body in rows]

    def add(self, record: dict) -> str:
        body = self._dump(record)
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        with self.lock:
            if self._disk_full() or self.pending_bytes >= MAX_PENDING_BYTES:
                return "full"
            pending = self.db.execute(
                "SELECT COUNT(*) FROM recipes WHERE state='pending'").fetchone()[0]
            if pending >= MAX_PENDING:
                return "full"
            try:
                self.db.execute(
                    "INSERT INTO recipes (digest, day, body) VALUES (?, ?, ?)",
                    (digest, time.strftime("%Y-%m-%d", time.gmtime()), body))
                self.db.commit()
            except sqlite3.IntegrityError:
                return "duplicate"
            self.pending_bytes += len(body.encode("utf-8", "replace"))
        return "queued"

    def pending(self, limit: int, full: bool = False, ids=None) -> list[dict]:
        """Recipes waiting for review: id, day, summary, risk list and `cut`
        (the summary hit its budget: the reviewer has not seen everything); the
        whole record too when `full`. `ids` lists just those recipes."""
        with self.lock:
            if ids:
                marks = ",".join("?" * len(ids))
                rows = self.db.execute(
                    "SELECT id, day, body FROM recipes WHERE state='pending' "
                    f"AND id IN ({marks}) ORDER BY id", tuple(ids)).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT id, day, body FROM recipes WHERE state='pending' "
                    "ORDER BY id LIMIT ?", (limit,)).fetchall()
        out = []
        for row_id, day, body in rows:
            try:
                record = json.loads(body)
                summary = sharing_schema.summarize(
                    record, code_limit=sharing_schema.MAX_CODE,
                    max_chars=sharing_schema.SUMMARY_CHARS)
                risk = sharing_schema.risks(record)
            except Exception:       # a stored body the current code cannot read
                record, summary, risk = {}, "(unreadable record)", ["unreadable"]
            item = {"id": row_id, "day": day, "summary": summary, "risk": risk,
                    "cut": summary.endswith(sharing_schema.CUT_LINE)
                    or risk == ["unreadable"]}
            if full:
                item["record"] = record
            out.append(item)
        return out

    def _cleaned(self, body: str):
        """The shared-form text of a stored body, or None when the current
        rules refuse it. Slow for a large record: never call it under the lock."""
        try:
            return self._dump(sharing_schema.validate(json.loads(body)))
        except Exception:
            return None

    def review(self, row_id: int, approve: bool) -> bool:
        clean = None
        if approve:
            # Cleaned here, outside the lock, and stored with the rules it was
            # cleaned under: the pack is built from these, not validated again.
            # A body the rules refuse is approved but left out of the pack.
            with self.lock:
                found = self.db.execute(
                    "SELECT body FROM recipes WHERE id=? AND state='pending'",
                    (row_id,)).fetchone()
            if not found:
                return False
            clean = self._cleaned(found[0])
        with self.lock:
            row = self.db.execute(
                "SELECT LENGTH(CAST(body AS BLOB)) FROM recipes "
                "WHERE id=? AND state='pending'", (row_id,)).fetchone()
            done = self.db.execute(
                "UPDATE recipes SET state=?, clean=?, rules=? "
                "WHERE id=? AND state='pending'",
                ("approved" if approve else "rejected", clean,
                 sharing_schema.RULES if approve else None, row_id)).rowcount
            if not approve:  # a rejected recipe is not kept, only its digest
                self.db.execute(
                    "UPDATE recipes SET body='{}' WHERE id=? AND state='rejected'",
                    (row_id,))
            self.db.commit()
            if done and row:
                self.pending_bytes = max(self.pending_bytes - row[0], 0)
            if done and approve:
                self._pack = None   # only an approval changes the pack
                self._pack_gen += 1
        return bool(done)

    def purge(self, before_id: int | None = None) -> int:
        """Reject every pending recipe (or those with an id below `before_id`)
        in one step; bodies are wiped as for a single reject, digests stay."""
        where, args = "state='pending'", ()
        if before_id is not None:
            where, args = where + " AND id < ?", (before_id,)
        with self.lock:
            done = self.db.execute(
                f"UPDATE recipes SET state='rejected', body='{{}}' WHERE {where}",
                args).rowcount
            self.db.commit()
            self.pending_bytes = self._sum("recipes", "state='pending'")
        return max(done, 0)

    def stats(self) -> dict:
        with self.lock:
            rows = self.db.execute(
                "SELECT state, COUNT(*) FROM recipes GROUP BY state").fetchall()
        return {"pending": 0, "approved": 0, "rejected": 0, **dict(rows)}

    def _clean_stale(self) -> None:
        """Clean again every approved row whose stored rules value is not the
        current one (all of them after the rules change or the migration), a
        few at a time, with the lock held only to read and to write."""
        rules = sharing_schema.RULES
        while True:
            with self.lock:
                rows = self.db.execute(
                    "SELECT id, body FROM recipes WHERE state='approved' "
                    "AND (rules IS NULL OR rules != ?) ORDER BY id LIMIT 20",
                    (rules,)).fetchall()
            if not rows:
                return
            done = [(self._cleaned(body), rules, row_id) for row_id, body in rows]
            with self.lock:
                self.db.executemany(
                    "UPDATE recipes SET clean=?, rules=? "
                    "WHERE id=? AND state='approved'", done)
                self.db.commit()

    def pack(self) -> tuple[str, bytes]:
        """The approved recipes, one per line, gzip, from the shared-form
        bodies stored at approval. A row stored under other rules is cleaned
        again first (_clean_stale); one the current rules refuse is left out.
        Built at start and after an approval, then served from memory; the
        work happens outside the store lock. The ETag covers
        sharing_schema.RULES, so clients refetch when it changes."""
        with self.lock:
            if self._pack is not None:
                return self._pack
        with self._build_lock:
            with self.lock:
                if self._pack is not None:
                    return self._pack
                generation = self._pack_gen
            rules = sharing_schema.RULES
            with self.lock:
                rows = self.db.execute(
                    "SELECT clean FROM recipes WHERE state='approved' "
                    "AND rules=? AND clean IS NOT NULL ORDER BY id", (rules,)).fetchall()
            data = gzip.compress("".join(c + "\n" for (c,) in rows).encode(
                "utf-8", "replace"), mtime=0)
            tag = hashlib.sha256(f"{rules}:".encode() + data).hexdigest()[:32]
            built = ('"' + tag + '"', data)
            with self.lock:
                if self._pack_gen == generation:    # no approval since we began
                    self._pack = built
            return built

    @staticmethod
    def empty_pack() -> tuple[str, bytes]:
        """What GET /v1/pack serves while publishing is off: a valid pack with
        zero records. Its ETag covers the rules, like the real pack's."""
        data = gzip.compress(b"", mtime=0)
        tag = hashlib.sha256(f"{sharing_schema.RULES}:".encode() + data).hexdigest()[:32]
        return '"' + tag + '"', data

    # ---- housekeeping ------------------------------------------------------

    def _pages(self) -> tuple[int, int]:
        with self.lock:
            pages = self.db.execute("PRAGMA page_count").fetchone()[0]
            free = self.db.execute("PRAGMA freelist_count").fetchone()[0]
        return pages, free

    def housekeeping(self, start: bool = False, force: bool = False) -> dict:
        """Delete rejected rows (a digest and an empty body) older than
        REJECTED_KEEP_DAYS and give free pages back to the file. Runs at start
        and then at most once a day. Every step holds the lock for a moment
        (500 rows, 256 pages) and lets requests in between."""
        now = time.time()
        if not (start or force) and now - self._last_housekeeping < HOUSEKEEPING_EVERY:
            return {}
        self._last_housekeeping = now
        cutoff = time.strftime(
            "%Y-%m-%d", time.gmtime(now - REJECTED_KEEP_DAYS * 86400))
        deleted = 0
        while True:
            with self.lock:
                count = self.db.execute(
                    "DELETE FROM recipes WHERE id IN (SELECT id FROM recipes "
                    "WHERE state='rejected' AND day < ? LIMIT 500)", (cutoff,)).rowcount
                self.db.commit()
            deleted += max(count, 0)
            if count < 500:
                break
            time.sleep(0.01)
        compacted = False
        if start:
            # A file made before auto_vacuum was set is converted once, with a
            # full VACUUM: fine while nothing is being served yet.
            with self.lock:
                if self.db.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                    self.db.commit()
                    self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
                    self.db.execute("VACUUM")
                    compacted = True
        pages, free = self._pages()
        if free >= FREE_PAGES_MIN and free > FREE_PAGES_RATIO * pages:
            for _ in range(10000):          # 256 pages (1 MB) a step
                with self.lock:
                    self.db.execute("PRAGMA incremental_vacuum(256)").fetchall()
                    self.db.commit()
                compacted = True
                if not self._pages()[1]:
                    break
                time.sleep(0.01)
        return {"deleted": deleted, "compacted": compacted}


def address_key(address: str) -> str:
    """What a sender is counted as. An IPv6 address is counted by its /64 (one
    subscriber gets that many addresses to rotate through); an IPv4-mapped IPv6
    address as the IPv4 one. Anything else is used as it is."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((int(ip) >> 64 << 64, 64)))
    return str(ip)


def _prefix_key(address: str, v4_bits: int, v6_bits: int) -> str:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        else:
            shift = 128 - v6_bits
            return str(ipaddress.ip_network((int(ip) >> shift << shift, v6_bits)))
    shift = 32 - v4_bits
    return str(ipaddress.ip_network((int(ip) >> shift << shift, v4_bits)))


def network_key(address: str) -> str:
    """The wider bucket a sender belongs to: its IPv4 /24 or IPv6 /48 (an
    IPv4-mapped IPv6 address counts as the IPv4 one). Anything else is used
    as it is."""
    return _prefix_key(address, 24, 48)


def wide_network_key(address: str) -> str:
    """The widest bucket: IPv4 /16 or IPv6 /32."""
    return _prefix_key(address, 16, 32)


@functools.lru_cache(maxsize=8)
def parse_trusted_proxies(raw: str) -> tuple:
    """COPILOT_TRUSTED_PROXIES: comma-separated IPs and/or CIDRs. Returns the
    networks, or None when the setting is empty (the legacy "any private peer"
    behaviour). An invalid entry raises ValueError naming it."""
    entries = [part.strip() for part in raw.split(",") if part.strip()]
    if not entries:
        return None
    networks = []
    for entry in entries:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            raise ValueError(
                f"COPILOT_TRUSTED_PROXIES: {entry!r} is not an IP address or CIDR") from None
    return tuple(networks)


def check_proxy_config() -> None:
    """Called at startup: fail on an invalid COPILOT_TRUSTED_PROXIES, and warn
    once when proxy headers are trusted from every private peer."""
    raw = os.environ.get("COPILOT_TRUSTED_PROXIES", "")
    try:
        networks = parse_trusted_proxies(raw)
    except ValueError as error:
        raise SystemExit(str(error))
    if os.environ.get("COPILOT_TRUST_PROXY") != "1":
        if networks:
            print("WARNING: COPILOT_TRUSTED_PROXIES is set but COPILOT_TRUST_PROXY "
                  "is not 1; forwarded headers are ignored.", file=sys.stderr, flush=True)
        return
    if networks is None:
        print("WARNING: COPILOT_TRUST_PROXY=1 without COPILOT_TRUSTED_PROXIES: "
              "forwarded client-address headers are believed from EVERY private, "
              "loopback or link-local peer, so any container on the same network "
              "can forge them and dodge the rate limits. Set COPILOT_TRUSTED_PROXIES "
              "to the proxy's IP or network (for example 172.18.0.0/16).",
              file=sys.stderr, flush=True)


def trusted_peer(address: str) -> bool:
    """True when the TCP peer is the reverse proxy, so its forwarded headers are
    believed. With COPILOT_TRUSTED_PROXIES set: only a peer inside one of those
    networks. Unset (legacy): any private, loopback or link-local peer."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    try:
        networks = parse_trusted_proxies(os.environ.get("COPILOT_TRUSTED_PROXIES", ""))
    except ValueError:
        return False                    # invalid list: trust nobody (serve() refuses to start)
    if networks is not None:
        return any(ip.version == net.version and ip in net for net in networks)
    return ip.is_private or ip.is_loopback or ip.is_link_local


def publishing() -> bool:
    """COPILOT_PUBLISH=1: approved recipes go into the pack. Default off."""
    return os.environ.get("COPILOT_PUBLISH") == "1"


class Limiter:
    """A sliding hour per sender. Addresses are salted, hashed and kept in
    memory only; a restart forgets them. Memory is bounded twice: senders
    whose last post is over an hour old are dropped, and past `max_senders`
    the least recently seen go first. `key` turns an address into what is
    counted (default address_key: IPv4 address or IPv6 /64)."""

    def __init__(self, max_senders: int | None = None, rate: int | None = None,
                 key=None):
        self.rate = RATE_PER_HOUR if rate is None else rate
        self.salt = os.urandom(16)
        self.max_senders = MAX_SENDERS if max_senders is None else max_senders
        self.seen: dict[bytes, list[float]] = {}   # least recently seen first
        self.lock = threading.Lock()
        self.key_of = key or address_key

    def _key(self, address: str) -> bytes:
        return hashlib.sha256(
            self.salt + self.key_of(address).encode("utf-8", "replace")).digest()

    def count(self, address: str) -> int:
        """How many of this sender's hits fall in the last hour (no charge)."""
        key, now = self._key(address), time.time()
        with self.lock:
            return sum(1 for t in self.seen.get(key, ()) if now - t < 3600)

    def refund(self, address: str, units: int = 1) -> None:
        """Give back the latest hits of this sender."""
        key = self._key(address)
        with self.lock:
            times = self.seen.get(key)
            if times:
                del times[-units:]

    def allow(self, address: str, units: int = 1) -> bool:
        key = self._key(address)
        now = time.time()
        with self.lock:
            recent = [t for t in self.seen.pop(key, ()) if now - t < 3600]
            allowed = len(recent) + units <= self.rate
            if allowed:
                recent.extend([now] * units)
            self.seen[key] = recent        # re-inserted last: most recent
            while len(self.seen) > self.max_senders:
                del self.seen[next(iter(self.seen))]   # evict the oldest only
            while self.seen:               # drop senders idle for an hour
                oldest = next(iter(self.seen))
                times = self.seen[oldest]
                if times and now - times[-1] < 3600:
                    break
                del self.seen[oldest]
        return allowed


class Throttle:
    """How many requests one sender may make in a minute, whatever they are.
    One small counter per sender (a fixed window), unlike Limiter's list of
    times, so a flood from many addresses stays cheap to count. Addresses are
    salted, hashed, in memory only, and at most MAX_SENDERS are remembered."""

    def __init__(self, rate: int, key=None, window: float = 60.0):
        self.rate, self.window = rate, window
        self.key_of = key or address_key
        self.salt = os.urandom(16)
        self.seen: dict[bytes, list] = {}      # key -> [window start, count], oldest first
        self.lock = threading.Lock()

    def allow(self, address: str) -> bool:
        key = hashlib.sha256(
            self.salt + self.key_of(address).encode("utf-8", "replace")).digest()
        now = time.monotonic()
        with self.lock:
            entry = self.seen.get(key)
            if entry is None or now - entry[0] >= self.window:
                self.seen.pop(key, None)
                self.seen[key] = entry = [now, 0]      # re-inserted last: newest
                while len(self.seen) > MAX_SENDERS:
                    del self.seen[next(iter(self.seen))]
            entry[1] += 1
            return entry[1] <= self.rate


class HeaderTooLarge(OSError):
    """The request line and headers went over their byte or line budget."""


class HeaderBudget:
    """Wraps a handler's rfile. While armed (from the request line to the end
    of the headers) it counts the bytes and lines handed to the parser and
    raises HeaderTooLarge past MAX_HEADER_BYTES or MAX_HEADERS: it never reads
    more than the budget from the socket, so memory per connection is bounded
    before anything is parsed. Disarmed, it passes everything through (the
    body). Only this server's handlers use it: http.client is untouched."""

    def __init__(self, raw, max_bytes: int | None = None, max_headers: int | None = None):
        self._raw = raw
        self._max_bytes = MAX_HEADER_BYTES if max_bytes is None else max_bytes
        self._max_lines = (MAX_HEADERS if max_headers is None else max_headers) + 2
        self._left = None          # None: not armed
        self._lines = 0
        self.consumed = 0          # bytes handed out while armed (last request)

    def arm(self) -> None:
        self._left, self._lines, self.consumed = self._max_bytes, 0, 0

    def disarm(self) -> None:
        self._left = None

    def readline(self, size=-1):
        if self._left is None:
            return self._raw.readline(size)
        self._lines += 1           # request line + headers + the blank line
        if self._lines > self._max_lines:
            raise HeaderTooLarge("too many header lines")
        cap = self._left + 1
        data = self._raw.readline(cap if size is None or size < 0 else min(size, cap))
        self._left -= len(data)
        self.consumed += len(data)
        if self._left < 0:
            raise HeaderTooLarge("headers too large")
        return data

    def read(self, size=-1):
        if self._left is None:
            return self._raw.read(size)
        raise HeaderTooLarge("body read before the headers ended")

    def __getattr__(self, name):
        return getattr(self._raw, name)


class Allowance:
    """An hourly allowance for everybody together, with a share per network:
    one IPv4 /24 or IPv6 /48 may use at most NET_SHARE_PERCENT of it (and at
    most `net_cap`, the absolute cap), one /16 or /32 at most
    WIDE_SHARE_PERCENT. The last NEWCOMER_PERCENT of it is for networks that
    used less than NEWCOMER_UNITS. charge() takes the units (cost()) from every
    tier or from none."""

    def __init__(self, total: int, net_cap: int):
        net = max(1, min(net_cap, total * NET_SHARE_PERCENT // 100))
        wide = max(1, total * WIDE_SHARE_PERCENT // 100)
        self.tiers = [(Limiter(rate=net, key=network_key), False),
                      (Limiter(rate=wide, key=wide_network_key), False),
                      (Limiter(rate=total), True)]
        self.open_to_all = total - total * NEWCOMER_PERCENT // 100

    @staticmethod
    def cost(size: int) -> int:
        """The units of a body of this many bytes."""
        return 1 + size // UNIT_BYTES

    def charge(self, address: str, units: int = 1) -> bool:
        if self.tiers[2][0].count("*") + units > self.open_to_all \
                and self.tiers[0][0].count(address) >= NEWCOMER_UNITS:
            return False
        done = []
        for limiter, everyone in self.tiers:
            who = "*" if everyone else address
            if not limiter.allow(who, units):
                for earlier, name in done:
                    earlier.refund(name, units)
                return False
            done.append((limiter, who))
        return True

    def refund(self, address: str, units: int = 1) -> None:
        for limiter, everyone in self.tiers:
            limiter.refund("*" if everyone else address, units)


class Busy(Exception):
    """No turn came free in time."""


@contextlib.contextmanager
def turn(slots):
    """An upload is unpacked and checked in here, one at a time: unpacked, a
    small body can take thirty times its size in memory. The work keeps every
    other thread waiting (Python runs one at a time), so afterwards the slot
    rests as long as the work took."""
    if not slots.acquire(timeout=VALIDATE_WAIT):
        raise Busy
    began = time.monotonic()
    try:
        yield
    finally:
        time.sleep(min(time.monotonic() - began, VALIDATE_REST))
        slots.release()


class HubServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that refuses to run more than MAX_CONNECTIONS
    handler threads at once (a connection over the cap is closed unanswered)."""

    request_queue_size = LISTEN_BACKLOG    # listen() backlog; socketserver's default is 5

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_connections = MAX_CONNECTIONS
        self._active = 0
        self._active_lock = threading.Lock()
        # Handlers still waiting for the end of the request headers, with the
        # time each started. Behind a proxy every peer address is the proxy, so
        # nothing can be limited per peer here; instead, at the cap, the one
        # that has waited longest makes room for the new connection.
        self._waiting: dict = {}
        self._waiting_lock = threading.Lock()
        # POSTs past their headers, still reading the body, with their start.
        # Slow bodies from many senders could otherwise hold every slot.
        self._bodies: dict = {}
        self.max_body_connections = MAX_BODY_CONNECTIONS
        self.body_evict_age = BODY_EVICT_AGE
        self.preheader_evict_age = PREHEADER_EVICT_AGE

    def track_waiting(self, handler):
        with self._waiting_lock:
            self._waiting[handler] = time.monotonic()

    def untrack_waiting(self, handler):
        with self._waiting_lock:
            self._waiting.pop(handler, None)

    def track_body(self, handler) -> bool:
        """Count a POST that has sent its headers. At the cap the one that has
        been reading its body longest is closed, when it has read for at least
        body_evict_age; with none that old this one is refused (False)."""
        with self._waiting_lock:
            victim = None
            if len(self._bodies) >= self.max_body_connections:
                victim = min(self._bodies, key=self._bodies.get)
                if time.monotonic() - self._bodies[victim] < self.body_evict_age:
                    return False
                del self._bodies[victim]
            self._bodies[handler] = time.monotonic()
        if victim is not None:
            victim._abort()
        return True

    def untrack_body(self, handler):
        with self._waiting_lock:
            self._bodies.pop(handler, None)

    def _evict_longest_waiting(self) -> bool:
        """Make room at the connection cap: close the connection that has
        waited longest for the end of its headers (if it has waited at least
        preheader_evict_age), else the one that has read a body longest (if
        at least body_evict_age)."""
        now = time.monotonic()
        with self._waiting_lock:
            for pool, age in ((self._waiting, self.preheader_evict_age),
                              (self._bodies, self.body_evict_age)):
                if pool:
                    oldest = min(pool, key=pool.get)
                    if now - pool[oldest] >= age:
                        del pool[oldest]
                        break
            else:
                return False
        oldest._abort()
        return True

    def handle_error(self, request, client_address):
        pass   # dropped or reset connections are routine here; log nothing

    def process_request(self, request, client_address):
        with self._active_lock:
            if self._active >= self.max_connections \
                    and not self._evict_longest_waiting():
                self.shutdown_request(request)
                return
            self._active += 1
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._active_lock:
                self._active -= 1


def make_handler(store: Store, limiter: Limiter, token: str,
                 feedback_limiter: Limiter | None = None,
                 contribution_attempts: Limiter | None = None,
                 feedback_attempts: Limiter | None = None,
                 requests_per_minute: int | None = None,
                 net_requests_per_minute: int | None = None):
    if feedback_limiter is None:
        feedback_limiter = Limiter(rate=FEEDBACK_RATE_PER_HOUR)
    # Per-network ATTEMPT limits (IPv4 /24, IPv6 /48), charged for every POST
    # before its body is read, valid or not: a cheap way to refuse a network
    # that keeps sending work.
    if contribution_attempts is None:
        contribution_attempts = Limiter(rate=CONTRIB_ATTEMPTS_PER_HOUR, key=network_key)
    if feedback_attempts is None:
        feedback_attempts = Limiter(rate=FEEDBACK_ATTEMPTS_PER_HOUR, key=network_key)
    # Every request, GETs included, before any work is done for it.
    throttles = (
        Throttle(REQUESTS_PER_MINUTE if requests_per_minute is None
                 else requests_per_minute),
        Throttle(NET_REQUESTS_PER_MINUTE if net_requests_per_minute is None
                 else net_requests_per_minute, key=network_key))
    # What may be STORED: one allowance for everybody together, a share per
    # network (/24, /48: 5 % of it, and the absolute NET_* cap) and a larger
    # share per /16 or /32 (20 %), all behind the per-sender ones. Charged only
    # when a recipe or report is actually stored, so invalid requests cannot
    # use them up.
    contributions = Allowance(GLOBAL_CONTRIB_PER_HOUR, NET_CONTRIB_PER_HOUR)
    reports = Allowance(GLOBAL_FEEDBACK_PER_HOUR, NET_FEEDBACK_PER_HOUR)
    validate_slots = threading.BoundedSemaphore(VALIDATE_SLOTS)
    report_slots = threading.BoundedSemaphore(VALIDATE_SLOTS)
    admin_failures = Limiter(rate=ADMIN_FAILS_PER_HOUR)
    inflight: dict[str, int] = {}
    inflight_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "copilot-shared"
        sys_version = ""
        timeout = REQUEST_TIMEOUT   # per-read socket timeout
        header_deadline = HEADER_DEADLINE   # request line + headers, in total
        deadline = CONNECTION_DEADLINE   # whole-connection limit (slow-loris)
        body_deadline = BODY_DEADLINE    # a POST body must arrive this soon after the headers
        _reaper = None
        _slot = None

        def setup(self):
            super().setup()
            self.rfile = HeaderBudget(self.rfile)   # bounds request line + headers
            # The read timeout alone lets a client send one byte every few
            # seconds forever. The headers must be complete within
            # `header_deadline`; the whole connection ends after `deadline`.
            self._started = time.monotonic()
            self._arm(min(self.header_deadline, self.deadline))
            track = getattr(self.server, "track_waiting", None)
            if track:
                track(self)

        def _arm(self, seconds: float):
            if self._reaper is not None:
                self._reaper.cancel()
            self._reaper = threading.Timer(seconds, self._abort)
            self._reaper.daemon = True
            self._reaper.start()

        def _abort(self):
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def handle_one_request(self):
            self.rfile.arm()          # a keep-alive connection gets a fresh budget per request
            super().handle_one_request()

        def parse_request(self):
            try:
                ok = super().parse_request()
            finally:
                self.rfile.disarm()
                untrack = getattr(self.server, "untrack_waiting", None)
                if untrack:
                    untrack(self)
            remaining = max(self.deadline - (time.monotonic() - self._started), 0.05)
            if ok and self.command == "POST":
                # Bodies are small (256 KB, 64 KB): they must arrive soon.
                remaining = min(remaining, self.body_deadline)
            self._arm(remaining)
            if not ok:
                return False
            # Headers are in: now the sender is known (behind a proxy the
            # connecting peer is only the proxy, so this cannot be done sooner).
            address = self._address()
            if not self._has_token() and not all(
                    [t.allow(address) for t in throttles]):
                self.close_connection = True
                self._send(429, {"error": "slow down"}, headers={"Retry-After": "60"})
                return False
            key = address_key(address)
            with inflight_lock:
                busy = inflight.get(key, 0) >= SENDER_CONCURRENCY
                if not busy:
                    inflight[key] = inflight.get(key, 0) + 1
                    self._slot = key
            if busy:
                self.close_connection = True
                self._send(429, {"error": "slow down"})
                return False
            if self.command == "POST":
                track = getattr(self.server, "track_body", None)
                if track and not track(self):
                    self.close_connection = True
                    self._send(503, {"error": "busy"})
                    return False
            return True

        def _body_done(self):
            """The body is in (or will not be read): back to the whole-connection
            deadline, and no longer counted as reading a body."""
            untrack = getattr(self.server, "untrack_body", None)
            if untrack:
                untrack(self)
            self._arm(max(self.deadline - (time.monotonic() - self._started), 0.05))

        def finish(self):
            if self._reaper is not None:
                self._reaper.cancel()
            if self._slot is not None:
                with inflight_lock:
                    left = inflight.get(self._slot, 1) - 1
                    if left > 0:
                        inflight[self._slot] = left
                    else:
                        inflight.pop(self._slot, None)
                self._slot = None
            for name in ("untrack_waiting", "untrack_body"):
                untrack = getattr(self.server, name, None)
                if untrack:
                    untrack(self)
            super().finish()

        def log_message(self, *_args):   # no access log, by design
            pass

        def end_headers(self):
            # On every response, send_error's included. The hub answers JSON
            # only and is never framed, so the CSP allows nothing at all.
            for key, value in SECURITY_HEADERS:
                self.send_header(key, value)
            super().end_headers()

        def _send(self, status: int, payload=None, headers=None, raw=None,
                  cacheable=False, content_type="application/json"):
            body = raw if raw is not None else json.dumps(payload or {}).encode("utf-8")
            extra = dict(headers or {})
            untrack = getattr(self.server, "untrack_body", None)
            if untrack:
                untrack(self)               # answering: no longer reading a body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            if not cacheable and "Cache-Control" not in extra:
                self.send_header("Cache-Control", "no-store")
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _address(self) -> str:
            """The sender: the connecting peer, or with COPILOT_TRUST_PROXY=1 the
            first of CF-Connecting-IP, X-Real-IP, X-Forwarded-For (its first
            entry) that is present, when it parses as an IP address, AND the
            TCP peer is trusted (inside COPILOT_TRUSTED_PROXIES, or with that
            unset a private, loopback or link-local address); any other
            peer's headers are ignored. A value that does
            not parse falls back to the peer, never to its own sender."""
            if os.environ.get("COPILOT_TRUST_PROXY") == "1" \
                    and trusted_peer(self.client_address[0]):
                value = self.headers.get("CF-Connecting-IP", "").strip() \
                    or self.headers.get("X-Real-IP", "").strip() \
                    or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                if value:
                    try:
                        return str(ipaddress.ip_address(value))
                    except ValueError:
                        pass
            return self.client_address[0]

        def _has_token(self) -> bool:
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), ("Bearer " + token).encode())

        def _admin(self) -> bool:
            # The token is compared first: the right one always passes, so a
            # flood of wrong ones from a shared address (every visitor behind
            # one proxy or NAT) can never lock the maintainer out. Only
            # failures are counted, and only a failure over the limit is 429.
            address = self._address()
            if self._has_token():
                return True
            if admin_failures.count(address) >= admin_failures.rate:
                self._send(429, {"error": "too many failed attempts"})
                return False
            admin_failures.allow(address)
            self._send(401, {"error": "admin token required"})
            return False

        def _is_json(self) -> bool:
            """Browsers send "simple" cross-site POSTs (forms, text/plain)
            without a preflight; only a JSON content type is accepted."""
            kind = self.headers.get("Content-Type", "").split(";", 1)[0]
            if kind.strip().lower() == "application/json":
                return True
            self.close_connection = True
            self._send(415, {"error": "application/json required"})
            return False

        def _raw_body(self, limit: int = sharing_schema.MAX_BYTES):
            """The body as it came, or None when the answer has been sent."""
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(411, {"error": "Content-Length required"})
                return None
            if not 0 < length <= limit:
                # Read a modestly oversized body away, so the sender gets the
                # answer instead of a reset connection; drop anything larger.
                if 0 < length <= 4 * limit:
                    while length > 0:
                        part = self.rfile.read(min(length, 16384))
                        if not part:
                            break
                        length -= len(part)
                else:
                    self.close_connection = True
                self._body_done()
                self._send(413, {"error": "too large"})
                return None
            raw = self.rfile.read(length)
            self._body_done()
            return raw

        def _body(self, limit: int = sharing_schema.MAX_BYTES):
            raw = self._raw_body(limit)
            if raw is None:
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:   # bad JSON or encoding, RecursionError, ...
                self._send(400, {"error": "not JSON"})
                return None

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/healthz", "/api/health"):
                # `commit` lets the deploy pipeline prove which build is live.
                self._send(200, {"ok": True, "status": "ok",
                                 "commit": os.environ.get("BUILD_COMMIT") or None})
            elif url.path == "/":
                self._send(200, {"service": "Houdini Copilot shared library"})
            elif url.path == "/v1/pack":
                # Collect-only beta: an empty pack unless COPILOT_PUBLISH=1.
                tag, data = store.pack() if publishing() else store.empty_pack()
                headers = {"ETag": tag, "Cache-Control": "public, max-age=3600"}
                kind = "application/x-ndjson"
                if self.headers.get("If-None-Match") == tag:
                    self._send(304, raw=b"", headers=headers, content_type=kind)
                else:
                    self._send(200, raw=data, content_type=kind, headers={
                        **headers, "Content-Encoding": "gzip"})
            elif url.path == "/v1/admin/pending":
                if self._admin():
                    query = parse_qs(url.query)
                    try:
                        limit = int(query.get("limit", ["20"])[0])
                    except ValueError:
                        limit = 20
                    # Summary and risk list only; the whole record on ?full=1.
                    full = query.get("full", ["0"])[0] == "1"
                    ids = None
                    if "ids" in query:       # ?ids=12,13: just those (50 at most)
                        try:
                            ids = [int(i) for i in query["ids"][0].split(",") if i][
                                :MAX_PENDING_LISTING]
                        except ValueError:
                            ids = []
                        if not ids:
                            self._send(422, {"error": "ids must be integers"})
                            return
                    self._send(200, {"pending": store.pending(
                        max(1, min(limit, MAX_PENDING_LISTING)), full=full, ids=ids)})
            elif url.path == "/v1/admin/stats":
                if self._admin():
                    self._send(200, {**store.stats(), "publishing": publishing()})
            elif url.path == "/v1/version":
                self._send(200, {
                    "version": os.environ.get("COPILOT_LATEST_VERSION", ""),
                    "url": os.environ.get("COPILOT_DOWNLOAD_URL", ""),
                    "sha256": os.environ.get("COPILOT_LATEST_SHA256", "").strip().lower()},
                    headers={"Cache-Control": "public, max-age=3600"},
                    cacheable=True)
            elif url.path == "/v1/admin/feedback":
                if self._admin():
                    try:
                        limit = int(parse_qs(url.query).get("limit", ["50"])[0])
                    except ValueError:
                        limit = 50
                    self._send(200, {"feedback": store.feedback(max(1, min(limit, 200)))})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/v1/contributions":
                if not self._is_json():          # before anything is charged
                    return
                address = self._address()
                # The sender's own allowance first: what it sends beyond that
                # must not use up the attempts of its neighbours.
                if not limiter.allow(address) \
                        or not contribution_attempts.allow(address):
                    self._send(429, {"error": "slow down"})
                    return
                raw = self._raw_body()
                if raw is None:
                    return
                try:
                    with turn(validate_slots):
                        try:
                            record = json.loads(raw.decode("utf-8"))
                        except Exception:   # bad JSON or encoding, RecursionError
                            self._send(400, {"error": "not JSON"})
                            return
                        try:
                            clean = sharing_schema.validate(record)
                        except ValueError as exc:
                            self._send(422, {"error": str(exc)})
                            return
                        except Exception:   # never drop the connection on a bad shape
                            self._send(400, {"error": "bad request"})
                            return
                        finally:
                            record = None
                except Busy:
                    limiter.refund(address)       # not the sender's doing
                    self._send(503, {"error": "busy"}, headers={"Retry-After": "5"})
                    return
                # The network and global allowances are charged only for a
                # recipe that is valid and goes in.
                units = contributions.cost(len(raw))
                if not contributions.charge(address, units):
                    self._send(429, {"error": "slow down"})
                    return
                state = store.add(clean)
                if state != "queued":
                    contributions.refund(address, units)
                self._send(503 if state == "full" else 202, {"status": state})
            elif path == "/v1/feedback":
                if not self._is_json():
                    return
                address = self._address()
                if not feedback_limiter.allow(address) \
                        or not feedback_attempts.allow(address):
                    self._send(429, {"error": "slow down"})
                    return
                raw = self._raw_body(FEEDBACK_BYTES)
                if raw is None:
                    return
                try:
                    with turn(report_slots):
                        try:
                            report = json.loads(raw.decode("utf-8"))
                        except Exception:
                            self._send(400, {"error": "not JSON"})
                            return
                        if not isinstance(report, dict):
                            self._send(422, {"error": "a report must be an object"})
                            return
                        report = clean_feedback(report)
                except Busy:
                    feedback_limiter.refund(address)
                    self._send(503, {"error": "busy"}, headers={"Retry-After": "5"})
                    return
                units = reports.cost(len(raw))
                if not reports.charge(address, units):
                    self._send(429, {"error": "slow down"})
                    return
                state = store.add_feedback(report)
                if state != "queued":
                    reports.refund(address, units)
                self._send(503 if state == "full" else 202, {"status": state})
            elif path == "/v1/admin/review":
                if not self._admin():
                    return
                body = self._body()
                if body is None:
                    return
                if not isinstance(body, dict) or not isinstance(body.get("id"), int) \
                        or not isinstance(body.get("approve"), bool):
                    self._send(422, {"error": 'expected {"id": int, "approve": bool}'})
                    return
                found = store.review(body["id"], body["approve"])
                self._send(200 if found else 404, {"reviewed": found})
            elif path == "/v1/admin/purge":
                if not self._admin():
                    return
                body = self._body()
                if body is None:
                    return
                before = body.get("before_id") if isinstance(body, dict) else None
                if not isinstance(body, dict) or body.get("what") != "pending" \
                        or set(body) - {"what", "before_id"} or (
                        before is not None and (not isinstance(before, int)
                                                or isinstance(before, bool))):
                    self._send(422, {"error": 'expected {"what": "pending"'
                                              '[, "before_id": int]}'})
                    return
                self._send(200, {"purged": store.purge(before)})
            elif path == "/v1/admin/feedback/delete":
                if not self._admin():
                    return
                body = self._body()
                if body is None:
                    return
                ids = body.get("ids") if isinstance(body, dict) else None
                day = body.get("before_day") if isinstance(body, dict) else None
                ids_ok = (isinstance(ids, list) and len(ids) <= 1000 and all(
                    isinstance(i, int) and not isinstance(i, bool) for i in ids))
                day_ok = (isinstance(day, str) and len(day) == 10
                          and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) is not None)
                if (ids is None) == (day is None) or (
                        ids is not None and not ids_ok) or (
                        day is not None and not day_ok):
                    self._send(422, {"error": 'expected {"ids": [int, ...]} '
                                              'or {"before_day": "YYYY-MM-DD"}'})
                    return
                deleted = store.delete_feedback(
                    ids=ids if ids is not None else None, before_day=day)
                self._send(200, {"deleted": deleted})
            else:
                self._send(404, {"error": "not found"})

    return Handler


def _housekeeper(store: Store) -> None:
    try:
        store.maintain()                # migration and re-validation, in small steps
    except Exception:
        pass
    while True:
        time.sleep(3600)
        try:
            store.housekeeping()        # does nothing until a day has passed
        except Exception:
            pass


def serve(port: int, data: Path, token: str, bind: str | None = None) -> ThreadingHTTPServer:
    """`bind` (default COPILOT_BIND, else 0.0.0.0 for the container) is the
    address to listen on; the port must only be reachable through the proxy."""
    if len(token) < 24:
        raise SystemExit("COPILOT_ADMIN_TOKEN must be set, 24 characters or more")
    check_proxy_config()
    store = Store(data)
    server = HubServer(
        (bind or os.environ.get("COPILOT_BIND") or "0.0.0.0", port),
        make_handler(store, Limiter(), token))
    server.daemon_threads = True
    threading.Thread(target=_housekeeper, args=(store,), daemon=True).start()
    return server


if __name__ == "__main__":
    serve(int(os.environ.get("PORT", "8080")),
          Path(os.environ.get("COPILOT_DATA", "data")),
          os.environ.get("COPILOT_ADMIN_TOKEN", "")).serve_forever()
