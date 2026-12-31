"""Build the SQLite index and a short digest from the scan dumps.

    python -I tools/library/index.py [--out <library dir>] [--topic Vex]

Without --topic, library.db is rebuilt from scratch: every node, deduplicated
code snippet (full-text searchable), sticky note, subtitle and aggregate
statistic, plus digest.md, the few-thousand-token summary a model reads.
With --topic only digest-<topic>.md is written and library.db is left alone.
"""

import argparse
import collections
import hashlib
import json
import re
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE files(id INTEGER PRIMARY KEY, sha TEXT, kind TEXT, ext TEXT, topic TEXT,
                   course TEXT, src TEXT, license TEXT, saved TEXT, nodes INTEGER, error TEXT);
CREATE TABLE nodes(file_id INTEGER, path TEXT, type TEXT);
CREATE INDEX nodes_type ON nodes(type);
CREATE TABLE types(type TEXT PRIMARY KEY, nodes INTEGER, files INTEGER);
CREATE TABLE chains(a TEXT, b TEXT, c TEXT, files INTEGER);
CREATE TABLE parm_stats(type TEXT, parm TEXT, nodes INTEGER, files INTEGER, top_values TEXT);
CREATE TABLE assets(file_id INTEGER, type TEXT, label TEXT, parms TEXT);
CREATE VIRTUAL TABLE snippets USING fts5(code, lang UNINDEXED, node_type UNINDEXED,
    parm UNINDEXED, files UNINDEXED, topics UNINDEXED, example UNINDEXED);
CREATE VIRTUAL TABLE notes USING fts5(text, topic UNINDEXED, src UNINDEXED, path UNINDEXED);
CREATE VIRTUAL TABLE docs USING fts5(text, topic UNINDEXED, course UNINDEXED, src UNINDEXED);
"""
PLUMBING = {"null", "output", "merge", "switch", "subnet", "geo", "object_merge"}
TIMING = re.compile(r"^\d+$|-->")
TAGS = re.compile(r"<[^>]+>")


def language(node_type, parm):
    name = node_type.lower()
    if "python" in name or parm in ("python", "pythoncode"):
        return "python"
    if "wrangle" in name or "snippet" in parm or "vex" in name:
        return "vex"
    return "text"


def subtitle_text(raw):
    lines, last = [], None
    for line in raw.splitlines():
        line = TAGS.sub("", line).strip()
        if not line or TIMING.search(line) or line == last:
            continue
        lines.append(line)
        last = line
    return " ".join(lines)


def short(name):
    return name.split("/", 1)[-1]


def build(out, topic=None):
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))["files"]
    db_path = out / "library.db"
    if topic:
        db = sqlite3.connect(":memory:")
    else:
        if db_path.exists():
            db_path.unlink()
        db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)

    type_nodes, type_files = collections.Counter(), collections.Counter()
    chain_files = collections.Counter()
    parm_nodes, parm_files = collections.Counter(), collections.Counter()
    parm_values = collections.defaultdict(collections.Counter)
    snippets = {}
    totals = collections.Counter()
    errors = []

    for entry in manifest.values():
        if topic and entry["topic"] != topic:
            continue
        if entry["kind"] == "text":
            try:
                raw = Path(entry["path"]).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if entry["ext"] == ".srt":
                db.execute("INSERT INTO docs VALUES(?,?,?,?)",
                           (subtitle_text(raw), entry["topic"], entry["course"], entry["src"]))
                totals["subtitles"] += 1
            else:
                add_snippet(snippets, raw, "vex", "file", "", entry)
            continue
        dump_path = out / "dumps" / f"{entry['sha']}.json"
        err_path = out / "dumps" / f"{entry['sha']}.err"
        if not dump_path.exists():
            if err_path.exists():
                reason = err_path.read_text(encoding="utf-8").strip().splitlines()[-1][:200]
                errors.append((entry["src"], reason))
                db.execute("INSERT INTO files(sha,kind,ext,topic,course,src,error) "
                           "VALUES(?,?,?,?,?,?,?)", (entry["sha"], entry["kind"], entry["ext"],
                                                    entry["topic"], entry["course"],
                                                    entry["src"], reason))
            continue
        data = json.loads(dump_path.read_text(encoding="utf-8"))
        nodes = data.get("nodes", [])
        cursor = db.execute(
            "INSERT INTO files(sha,kind,ext,topic,course,src,license,saved,nodes) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (entry["sha"], entry["kind"], entry["ext"], entry["topic"], entry["course"],
             entry["src"], data.get("license"), data.get("saved"), len(nodes)))
        file_id = cursor.lastrowid
        totals[entry["kind"] + "s"] += 1
        totals["nodes"] += len(nodes)
        if data.get("truncated"):
            totals["truncated"] += 1
        db.executemany("INSERT INTO nodes VALUES(?,?,?)",
                       [(file_id, n["p"], n["t"]) for n in nodes])
        by_path = {n["p"]: n for n in nodes}
        seen_types, seen_chains, seen_parms = set(), set(), set()

        def first_input(node):
            for index, source in node.get("in", ()):
                if index == 0:
                    return by_path.get(source)
            return None

        for node in nodes:
            kind = node["t"]
            type_nodes[kind] += 1
            seen_types.add(kind)
            middle = first_input(node)
            head = first_input(middle) if middle else None
            if head:
                seen_chains.add((head["t"], middle["t"], kind))
            for parm, value in node.get("parms", {}).items():
                key = (kind, parm)
                parm_nodes[key] += 1
                seen_parms.add(key)
                text = value if isinstance(value, str) else json.dumps(value)
                parm_values[key][text[:80]] += 1
            for parm, code in node.get("code", {}).items():
                add_snippet(snippets, code, language(kind, parm), kind, parm, entry)
            if node.get("note"):
                db.execute("INSERT INTO notes VALUES(?,?,?,?)",
                           (node["note"], entry["topic"], entry["src"], node["p"]))
                totals["notes"] += 1
        for note in data.get("notes", ()):
            db.execute("INSERT INTO notes VALUES(?,?,?,?)",
                       (note["text"], entry["topic"], entry["src"], note["p"]))
            totals["notes"] += 1
        for asset in data.get("assets", ()):
            db.execute("INSERT INTO assets VALUES(?,?,?,?)",
                       (file_id, asset["t"], asset.get("label"),
                        json.dumps(asset.get("parms", []))))
            for name, code in asset.get("sections", {}).items():
                add_snippet(snippets, code, "python", asset["t"], name, entry)
        type_files.update(seen_types)
        chain_files.update(seen_chains)
        parm_files.update(seen_parms)

    db.executemany("INSERT INTO types VALUES(?,?,?)",
                   [(t, n, type_files[t]) for t, n in type_nodes.items()])
    db.executemany("INSERT INTO chains VALUES(?,?,?,?)",
                   [(a, b, c, n) for (a, b, c), n in chain_files.items()])
    db.executemany("INSERT INTO parm_stats VALUES(?,?,?,?,?)",
                   [(t, p, n, parm_files[(t, p)],
                     json.dumps(parm_values[(t, p)].most_common(5)))
                    for (t, p), n in parm_nodes.items()])
    db.executemany("INSERT INTO snippets VALUES(?,?,?,?,?,?,?)",
                   [(s["code"], s["lang"], s["node_type"], s["parm"], len(s["files"]),
                     ", ".join(sorted(s["topics"])), s["example"]) for s in snippets.values()])
    db.commit()
    db.close()
    totals["snippets"] = len(snippets)
    write_digest(out, topic, totals, type_nodes, type_files, chain_files, parm_nodes,
                 parm_files, parm_values, snippets, errors)
    return totals, errors


def add_snippet(snippets, code, lang, node_type, parm, entry):
    code = code.strip()
    if len(code) < 12:
        return
    key = hashlib.sha1(re.sub(r"\s+", " ", code).encode("utf-8")).hexdigest()
    item = snippets.setdefault(key, {"code": code, "lang": lang, "node_type": node_type,
                                     "parm": parm, "files": set(), "topics": set(),
                                     "example": entry["src"]})
    item["files"].add(entry["sha"])
    item["topics"].add(entry["topic"])


def write_digest(out, topic, totals, type_nodes, type_files, chain_files, parm_nodes,
                 parm_files, parm_values, snippets, errors):
    lines = [f"# Library digest{' - ' + topic if topic else ''}", "",
             ", ".join(f"{n} {name}" for name, n in sorted(totals.items())), ""]
    lines += ["## Node types (files / nodes)", ""]
    for kind, files in type_files.most_common(40):
        lines.append(f"- {kind}: {files} / {type_nodes[kind]}")
    lines += ["", "## Common chains (files)", ""]
    shown = 0
    for (a, b, c), files in chain_files.most_common():
        if {short(a), short(b), short(c)} & PLUMBING or files < 2:
            continue
        lines.append(f"- {short(a)} -> {short(b)} -> {short(c)}: {files}")
        shown += 1
        if shown == 25:
            break
    lines += ["", "## Parameters most often changed (files; top values)", ""]
    scene_dressing = ("Object/", "Driver/", "CopNet/")
    wanted = [item for item in parm_files.most_common() if not item[0][0].startswith(scene_dressing)]
    for (kind, parm), files in wanted[:30]:
        values = "; ".join(f"{v} x{n}" for v, n in parm_values[(kind, parm)].most_common(3))
        lines.append(f"- {kind}.{parm}: {files}; {values}")
    lines += ["", "## Code snippets (most reused first, then longest)", ""]
    ranked = sorted(snippets.values(), key=lambda s: (-len(s["files"]), -len(s["code"])))
    for item in ranked[:20]:
        code = item["code"] if len(item["code"]) <= 500 else item["code"][:500] + "\n..."
        lines += [f"{item['lang']} on {item['node_type']}, {len(item['files'])} files, "
                  f"e.g. {item['example']}", "```", code, "```", ""]
    if errors:
        lines += ["## Failed files", ""] + [f"- {src}: {reason}" for src, reason in errors[:30]]
    (out / (f"digest-{topic}.md" if topic else "digest.md")).write_text(
        "\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default=str(Path.home() / ".houdini_copilot" / "library"))
    parser.add_argument("--topic", help="write a digest for one top-level folder only")
    args = parser.parse_args()
    totals, errors = build(Path(args.out), args.topic)
    print(", ".join(f"{n} {name}" for name, n in sorted(totals.items())),
          f"| {len(errors)} failed")


if __name__ == "__main__":
    main()
