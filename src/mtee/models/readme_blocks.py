"""The README of a plugin as blocks for the plugin page (plan 138, feedback round 1).

MTEE draws the README itself, so it looks like the rest of the app. This module reads the subset of
Markdown that READMEs use and returns a flat list of blocks; the QML of the About tab draws each
one. Qt's own Markdown is not used: its fonts, sizes and colours do not follow the theme.

Supported: ATX headings, paragraphs (lines joined with a space), bullet and numbered lists (nested
by indentation, up to level 2), fenced code blocks and horizontal rules. Images and HTML comments
are left out. Inline ``**bold**``, ``*italic*``, ``[label](url)`` and ``code`` are kept as Qt
StyledText, with the text escaped first. Only http and https links are kept; any other link shows
its label.
"""

from __future__ import annotations

import html
import re
from typing import Any

__all__ = ["readme_blocks"]

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_EMPTY_LINK = re.compile(r"\[\s*\]\([^)]*\)")
_INNER_SPACES = re.compile(r"(?<=\S) {2,}(?=\S)")
_HEADING = re.compile(r"^(#{1,6})(?:\s+(.*?))?\s*$")
_RULE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_NUMBERED = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_CODE_SPAN = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^()\s]*(?:\([^()\s]*\)[^()\s]*)*)\)")
_STRONG_STAR = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_STRONG_UNDER = re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)")
_EM_STAR = re.compile(r"(?<![*\w])\*(?=\S)([^*]+?)(?<=\S)\*(?![*\w])")
_EM_UNDER = re.compile(r"(?<![\w])_(?=\S)([^_]+?)(?<=\S)_(?![\w])")
_CODE_COLOUR = "#E4E4E7"
_MAX_LEVEL = 2


def readme_blocks(markdown: str, title: str = "") -> list[dict[str, Any]]:
    """Return the blocks of ``markdown``.

    Each block is ``{"kind", "level", "marker", "text"}``. ``kind`` is ``heading``, ``paragraph``,
    ``bullet``, ``code`` or ``rule``. For a heading ``level`` is its number of ``#``; for a bullet
    it is the nesting (0 to 2). ``text`` is Qt StyledText for the first three kinds and the raw
    text of a code block. A leading level-1 heading equal to ``title`` is dropped: the page header
    already shows the name.
    """
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    code: list[str] | None = None
    indents: list[int] = []

    for line in _COMMENT.sub("", markdown).replace("\r", "").split("\n"):
        if code is not None:
            if line.strip().startswith("```"):
                _append_code(blocks, code)
                code = None
            else:
                code.append(line)
            continue
        stripped = line.strip()
        if not stripped:
            current = None
            continue
        if stripped.startswith("```"):
            current = None
            indents.clear()
            code = []
            continue
        # Images go, and so does the empty link that a badge leaves behind.
        # The indentation stays, it sets the nesting of a list; the gaps left between words close.
        line = _INNER_SPACES.sub(" ", _EMPTY_LINK.sub("", _IMAGE.sub("", line)))
        stripped = line.strip()
        if not stripped:
            current = None
            continue
        heading = _HEADING.match(stripped)
        if heading:
            current = None
            indents.clear()
            text = (heading.group(2) or "").strip()
            if text:
                blocks.append(_block("heading", len(heading.group(1)), "", text))
            continue
        if _RULE.match(line):
            current = None
            indents.clear()
            blocks.append(_block("rule", 0, "", ""))
            continue
        bullet = _BULLET.match(line)
        numbered = _NUMBERED.match(line)
        if bullet is not None or numbered is not None:
            if bullet is not None:
                indent, text, marker = bullet.group(1), bullet.group(2), "•"
            else:
                assert numbered is not None
                indent, text, marker = numbered.group(1), numbered.group(3), f"{numbered.group(2)}."
            if not text.strip():
                current = None
                continue
            current = _block("bullet", _nesting(indents, len(indent.expandtabs(4))), marker, text)
            blocks.append(current)
            continue
        if current is not None and current["kind"] in ("paragraph", "bullet"):
            current["text"] = f"{current['text']} {stripped}"
            continue
        indents.clear()
        current = _block("paragraph", 0, "", stripped)
        blocks.append(current)

    if code is not None:
        _append_code(blocks, code)
    for block in blocks:
        if block["kind"] != "code" and block["kind"] != "rule":
            block["text"] = _inline(block["text"])
    if (
        blocks
        and blocks[0]["kind"] == "heading"
        and blocks[0]["level"] == 1
        and title.strip().casefold() == _plain(blocks[0]["text"]).casefold()
    ):
        del blocks[0]
    return blocks


def _block(kind: str, level: int, marker: str, text: str) -> dict[str, Any]:
    return {"kind": kind, "level": level, "marker": marker, "text": text}


def _append_code(blocks: list[dict[str, Any]], lines: list[str]) -> None:
    text = "\n".join(lines).strip("\n")
    if text:
        blocks.append(_block("code", 0, "", text))


def _nesting(indents: list[int], width: int) -> int:
    """Map an indentation to a nesting level: each new, deeper indentation is one level more."""
    while indents and indents[-1] > width:
        indents.pop()
    if not indents or indents[-1] < width:
        indents.append(width)
    return min(len(indents) - 1, _MAX_LEVEL)


def _inline(raw: str) -> str:
    """Turn the inline Markdown of one block into Qt StyledText; code spans keep their text."""
    parts = _CODE_SPAN.split(raw)
    out: list[str] = []
    for index, part in enumerate(parts):
        if index % 2 == 1:
            out.append(f'<font color="{_CODE_COLOUR}">{html.escape(part)}</font>')
        else:
            out.append(_markup(part))
    return "".join(out).strip()


def _markup(raw: str) -> str:
    text = html.escape(raw, quote=True)
    text = _LINK.sub(_link, text)
    text = _STRONG_STAR.sub(r"<b>\1</b>", text)
    text = _STRONG_UNDER.sub(r"<b>\1</b>", text)
    text = _EM_STAR.sub(r"<i>\1</i>", text)
    return _EM_UNDER.sub(r"<i>\1</i>", text)


def _link(match: re.Match[str]) -> str:
    label, url = match.group(1), match.group(2)
    if url.lower().startswith(("https://", "http://")):
        return f'<a href="{url}">{label}</a>'
    return label


def _plain(styled: str) -> str:
    """The text of a styled block without its tags, for the title comparison."""
    return html.unescape(re.sub(r"<[^>]+>", "", styled)).strip()
