"""Read-only queries over the user's indexed course and project files.

The index (library.db plus one JSON dump per scene) is built by
tools/library/scan.py and index.py. Everything here returns short plain text
sized for a model to read: a handful of results, long values clipped.
Pure Python (sqlite3 only) so it runs in the MCP server and in tests.
"""

from __future__ import annotations

import collections
import json
import re
import sqlite3
from pathlib import Path

MAX_CODE = 1400
MAX_OUTLINE = 12000
KINDS = ("code", "notes", "transcripts")


def clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "\n... (clipped)"


def words_of(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", text)[:12]


def type_filter(name: str) -> tuple[str, list[str]]:
    """Match 'scatter', 'Sop/scatter' or 'scatter::2.0' against stored types."""
    name = name.strip()
    if "/" in name:
        return "(type = ? OR type LIKE ?)", [name, name + "::%"]
    return "(type LIKE ? OR type LIKE ?)", ["%/" + name, "%/" + name + "::%"]


class Library:
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.dumps = self.db_path.parent / "dumps"
        self.db = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)

    def _ranked(self, sql: str, words: list[str], extra: tuple, limit: int) -> list:
        """Rows matching all the words first, then rows matching any of them."""
        rows = self.db.execute(
            sql, (" AND ".join(f'"{w}"' for w in words), *extra, limit)).fetchall()
        if len(rows) >= limit or len(words) < 2:
            return rows
        # Not enough full matches: take partial ones, most distinct words first
        # (plain relevance ranking would favour one word repeated many times).
        loose = self.db.execute(
            sql, (" OR ".join(f'"{w}"' for w in words), *extra, limit * 8)).fetchall()
        lowered = [w.lower() for w in words]

        def hits(row) -> int:
            present = set(re.findall(r"[a-z0-9]+", row[0].lower()))
            return sum(w in present for w in lowered)

        loose.sort(key=hits, reverse=True)  # stable, so relevance breaks ties
        return (rows + [row for row in loose if row not in rows])[:limit]

    def search(self, query: str, kind: str = "code", topic: str = "", limit: int = 5) -> str:
        words = words_of(query)
        if not words:
            return "Give one or more words to search for."
        if kind not in KINDS:
            return f"kind must be one of: {', '.join(KINDS)}"
        limit = max(1, min(int(limit), 10))
        like = f"%{topic}%"
        out = []
        if kind == "code":
            rows = self._ranked(
                "SELECT code, lang, node_type, files, topics, example FROM snippets "
                "WHERE snippets MATCH ? AND topics LIKE ? ORDER BY rank LIMIT ?",
                words, (like,), limit)
            for index, (code, lang, node_type, files, topics, example) in enumerate(rows, 1):
                out.append(f"{index}. {lang} on {node_type}, in {files} file(s), "
                           f"topics: {topics}\n   from: {example}\n```\n"
                           f"{clip(code, MAX_CODE)}\n```")
        elif kind == "notes":
            rows = self._ranked(
                "SELECT text, topic, src, path FROM notes WHERE notes MATCH ? "
                "AND topic LIKE ? AND length(text) >= 25 ORDER BY rank LIMIT ?",
                words, (like,), limit)
            for index, (text, row_topic, src, path) in enumerate(rows, 1):
                out.append(f"{index}. note at {path} in {src}\n{clip(text, 700)}")
        else:
            rows = self._ranked(
                "SELECT snippet(docs, 0, '', '', ' ... ', 60), course, src FROM docs "
                "WHERE docs MATCH ? AND topic LIKE ? ORDER BY rank LIMIT ?",
                words, (like,), limit)
            for index, (excerpt, course, src) in enumerate(rows, 1):
                out.append(f"{index}. {course}: {src}\n{excerpt}")
        if not out:
            return f"Nothing in the library {kind} matches: {query}"
        return "\n\n".join(out)

    def find_scenes(self, node_types: list[str], text: str = "", limit: int = 8) -> str:
        names = [n for n in node_types if n.strip()][:6]
        if not names and not text:
            return "Give node types (for example ['pyrosolver', 'volumerasterizeattributes']) or text."
        clauses, params = [], []
        for name in names:
            where, values = type_filter(name)
            clauses.append(f"id IN (SELECT file_id FROM nodes WHERE {where})")
            params += values
        if text:
            clauses.append("src LIKE ?")
            params.append(f"%{text}%")
        rows = self.db.execute(
            "SELECT sha, topic, src, nodes, saved FROM files WHERE error IS NULL AND "
            + " AND ".join(clauses) + " ORDER BY nodes LIMIT ?",
            params + [max(1, min(int(limit), 15))]).fetchall()
        if not rows:
            return "No scene in the library matches."
        lines = ["Smallest scenes first. Open one with get_library_scene(scene_id)."]
        for sha, topic, src, nodes, saved in rows:
            lines.append(f"- {sha[:10]}  {nodes} nodes, Houdini {saved or '?'}, {topic}: {src}")
        return "\n".join(lines)

    def _dump(self, scene_id: str):
        row = self.db.execute("SELECT sha, src FROM files WHERE sha LIKE ? AND error IS NULL",
                              (scene_id.strip() + "%",)).fetchone()
        if row is None or len(scene_id.strip()) < 6:
            return None, None
        path = self.dumps / f"{row[0]}.json"
        if not path.exists():
            return None, row[1]
        return json.loads(path.read_text(encoding="utf-8")), row[1]

    def scene(self, scene_id: str, under: str = "") -> str:
        data, src = self._dump(scene_id)
        if data is None:
            return f"No scene with id {scene_id}. Use find_library_scenes first."
        nodes = data.get("nodes", [])
        header = (f"{src}\nsaved in Houdini {data.get('saved', '?')}, {len(nodes)} nodes"
                  + (", loaded with missing plugins or assets" if data.get("partial") else ""))
        under = under.rstrip("/")
        if under:
            picked = [n for n in nodes if n["p"] == under or n["p"].startswith(under + "/")]
            if not picked:
                return f"{header}\nNothing under {under}."
        elif len(nodes) <= 80:
            picked = nodes
        else:
            return header + "\n" + self._overview(nodes)
        lines = [header]
        for node in picked:
            depth = node["p"].count("/") - (under.count("/") if under else 1)
            pad = "  " * max(depth, 0)
            line = f"{pad}{node['p'].rsplit('/', 1)[-1]} ({node['t']})"
            if node.get("in"):
                line += " <- " + ", ".join(wire[1].rsplit("/", 1)[-1] for wire in node["in"])
            if node.get("f"):
                line += f" [{node['f']}]"
            lines.append(line)
            for name, value in list(node.get("parms", {}).items())[:12]:
                text = value if isinstance(value, str) else ", ".join(value)
                lines.append(f"{pad}    {name} = {clip(text, 160)}")
            for name, code in node.get("code", {}).items():
                body = clip(code, 900).replace("\n", f"\n{pad}      ")
                lines.append(f"{pad}    {name}:\n{pad}      {body}")
            if node.get("note"):
                lines.append(f"{pad}    note: {clip(node['note'], 200)}")
        text = "\n".join(lines)
        if len(text) > MAX_OUTLINE:
            text = (text[:MAX_OUTLINE]
                    + "\n... (clipped; pass a deeper `under` path to see the rest)")
        return text

    def _overview(self, nodes: list[dict]) -> str:
        """Too big to print: list the networks with what is inside each."""
        groups: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        kinds = {}
        for node in nodes:
            parts = node["p"].split("/")
            top = "/".join(parts[:3])
            if len(parts) == 3:
                kinds[top] = node["t"]
            else:
                groups[top][node["t"].split("/", 1)[-1]] += 1
        lines = ["Large scene. Networks (pass one as `under` to see its nodes):"]
        for top in sorted(kinds, key=lambda t: -sum(groups[t].values()))[:40]:
            inside = groups[top]
            common = ", ".join(f"{t} x{n}" if n > 1 else t for t, n in inside.most_common(8))
            lines.append(f"- {top} ({kinds[top]}), {sum(inside.values())} nodes"
                         + (f": {common}" if common else ""))
        return "\n".join(lines)

    def node_usage(self, node_type: str) -> str:
        where, params = type_filter(node_type)
        found = self.db.execute(
            f"SELECT type, nodes, files FROM types WHERE {where} ORDER BY files DESC LIMIT 1",
            params).fetchone()
        if found is None:
            return f"The library has no node of type {node_type}."
        kind, nodes, files = found
        lines = [f"{kind}: {nodes} nodes in {files} files.", "Parameters usually changed "
                 "(files; most common values):"]
        rows = self.db.execute(
            "SELECT parm, files, top_values FROM parm_stats WHERE type = ? "
            "ORDER BY files DESC LIMIT 14", (kind,)).fetchall()
        for parm, parm_files, top_values in rows:
            values = "; ".join(f"{clip(v, 70)} x{n}" for v, n in json.loads(top_values)[:3])
            lines.append(f"- {parm} ({parm_files}): {values}")
        chains = self.db.execute(
            "SELECT a, b, c, files FROM chains WHERE ? IN (a, b, c) "
            "ORDER BY files DESC LIMIT 8", (kind,)).fetchall()
        if chains:
            lines.append("Usually wired as (files):")
            lines += [f"- {a.split('/', 1)[-1]} -> {b.split('/', 1)[-1]} -> "
                      f"{c.split('/', 1)[-1]} ({n})" for a, b, c, n in chains]
        return "\n".join(lines)
