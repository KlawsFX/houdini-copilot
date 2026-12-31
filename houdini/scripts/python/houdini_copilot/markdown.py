"""A small Markdown to HTML converter aimed at Qt's rich-text subset.

Covers what an assistant reply actually uses: paragraphs, headings, fenced
code, inline code, bold, italic, links, nested lists and pipe tables. It is
tolerant of half-finished input because replies are rendered while they
stream in.
"""

from __future__ import annotations

import html
import re

MONO = "Consolas, 'DejaVu Sans Mono', 'Courier New', monospace"

_FENCE = re.compile(r"^\s*```")
_HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s\"\x00]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_STAR = re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])")
_ITALIC_UNDER = re.compile(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)")
_SPAN = re.compile("\x00(\\d+)\x00")


def _inline(text: str, colors: dict) -> str:
    """Format one line of prose. Code spans are left untouched."""
    parts = text.replace("\x00", "").split("`")
    spans: list[str] = []
    prose = []
    for index, part in enumerate(parts):
        # The quote too: a link's address goes into href="...", and a quote in
        # it would end the address and start another one (file://, a program).
        escaped = html.escape(part, quote=False).replace('"', "&quot;")
        # An odd part is code only if a closing backtick follows it.
        if index % 2 == 1 and index < len(parts) - 1:
            spans.append(
                f'<span style="font-family:{MONO}; '
                f'background-color:{colors["code_bg"]};">&nbsp;{escaped}&nbsp;</span>'
            )
            # Stand-in, so emphasis can wrap a code span (**`steps`**).
            prose.append(f"\x00{len(spans) - 1}\x00")
        elif index % 2 == 1:
            prose.append("`" + escaped)  # unmatched backtick: keep it literal
        else:
            prose.append(escaped)
    line = "".join(prose)
    line = _LINK.sub(r'<a href="\2">\1</a>', line)
    line = _BOLD.sub(r"<b>\1</b>", line)
    line = _ITALIC_STAR.sub(r"<i>\1</i>", line)
    line = _ITALIC_UNDER.sub(r"<i>\1</i>", line)
    return _SPAN.sub(lambda match: spans[int(match.group(1))], line)


def code_block(code: str, colors: dict) -> str:
    return (
        '<table width="100%" cellspacing="0" cellpadding="8" '
        f'style="margin-top:6px; margin-bottom:6px; '
        f'background-color:{colors["code_bg"]};"><tr><td>'
        f'<pre style="margin:0; white-space:pre-wrap; font-family:{MONO};">'
        f"{html.escape(code, quote=False)}</pre></td></tr></table>"
    )


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table(rows: list[str], colors: dict) -> str:
    head, body = _cells(rows[0]), [_cells(r) for r in rows[2:]]
    border = colors["border"]
    out = [f'<table cellspacing="0" cellpadding="5" border="1" '
           f'style="margin-top:6px; margin-bottom:6px; border-color:{border};">']
    out.append("<tr>" + "".join(
        f"<th align=\"left\">{_inline(c, colors)}</th>" for c in head) + "</tr>")
    for row in body:
        out.append("<tr>" + "".join(
            f"<td>{_inline(c, colors)}</td>" for c in row) + "</tr>")
    out.append("</table>")
    return "".join(out)


def to_html(text: str, colors: dict) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    lists: list[tuple[int, str]] = []  # (indent, tag) of open lists

    def close_paragraph() -> None:
        if paragraph:
            body = "<br>".join(_inline(l, colors) for l in paragraph)
            out.append('<p style="margin-top:0; margin-bottom:8px; '
                       f'line-height:135%;">{body}</p>')
            paragraph.clear()

    def close_lists(to_indent: int = -1) -> None:
        while lists and lists[-1][0] > to_indent:
            out.append(f"</{lists.pop()[1]}>")

    i = 0
    while i < len(lines):
        line = lines[i]

        if _FENCE.match(line):
            close_paragraph()
            close_lists()
            i += 1
            code = []
            while i < len(lines) and not _FENCE.match(lines[i]):
                code.append(lines[i])
                i += 1
            i += 1  # closing fence (absent while streaming: fine)
            out.append(code_block("\n".join(code), colors))
            continue

        if (line.lstrip().startswith("|") and i + 1 < len(lines)
                and _TABLE_RULE.match(lines[i + 1]) and "|" in lines[i + 1]):
            close_paragraph()
            close_lists()
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows, colors))
            continue

        heading = _HEADING.match(line)
        if heading:
            close_paragraph()
            close_lists()
            size = {1: "large", 2: "large", 3: "medium", 4: "medium"}[
                len(heading.group(1))]
            out.append(
                f'<p style="margin-top:10px; margin-bottom:5px; '
                f'font-size:{size}; font-weight:600;">'
                f"{_inline(heading.group(2), colors)}</p>")
            i += 1
            continue

        item = _ITEM.match(line)
        if item:
            close_paragraph()
            indent = len(item.group(1).expandtabs(4))
            tag = "ul" if item.group(2) in "-*+" else "ol"
            close_lists(indent)
            if not lists or lists[-1][0] < indent:
                lists.append((indent, tag))
                out.append(f'<{tag} style="margin-top:0; margin-bottom:7px;">')
            out.append(f"<li>{_inline(item.group(3), colors)}</li>")
            i += 1
            continue

        if not line.strip():
            close_paragraph()
            close_lists()
        elif lists and line.startswith(" "):
            # continuation of the previous list item
            out[-1] = out[-1][:-5] + " " + _inline(line.strip(), colors) + "</li>"
        else:
            close_lists()
            paragraph.append(line)
        i += 1

    close_paragraph()
    close_lists()
    return "".join(out)
