from __future__ import annotations

import re
import unicodedata

__all__ = [
    "normalize_control_chars",
    "normalize_text_ko",
    "normalize_whitespace",
    "restore_korean_linebreaks",
]

_INLINE_WS_RE = re.compile(r"[^\S\n]+")
_LIST_PREFIX_RE = re.compile(r"^(?:[-*•·▪◦]|\d{1,2}[.)])\s+")
_PRESERVE_NEWLINE_ENDINGS = frozenset(".!?。！？:：;；")
_CLOSING_PUNCTUATION = frozenset(".,;:!?)]}》」』〉")
_OPENING_PUNCTUATION = frozenset("([{《「『〈")


def normalize_control_chars(text: str) -> str:
    """Normalize newlines and strip control/format characters.

    Newlines are kept for the line-join heuristic; tabs and other whitespace
    controls become spaces, while invisible format chars (zero-width/BOM) vanish.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for ch in text:
        if ch == "\n":
            out.append(ch)
        elif ch in "\t\v\f\u00a0\u3000":
            out.append(" ")
        elif unicodedata.category(ch) in {"Cc", "Cf"}:
            continue
        else:
            out.append(ch)
    return "".join(out)


def normalize_whitespace(text: str) -> str:
    """Collapse inline whitespace runs, trim lines, and cap blank runs at one.

    Line breaks are preserved here so callers can decide whether they are soft
    wraps (restored) or intentional paragraph boundaries.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_INLINE_WS_RE.sub(" ", line).strip() for line in text.split("\n")]
    result: list[str] = []
    for line in lines:
        if line:
            result.append(line)
        elif result and result[-1] != "":
            result.append("")
    while result and result[-1] == "":
        result.pop()
    return "\n".join(result)


def restore_korean_linebreaks(text: str) -> str:
    """Join soft-wrapped lines using Korean/Latin adjacency heuristics."""
    cleaned = normalize_whitespace(normalize_control_chars(text))
    return _join_normalized_lines(cleaned)


def normalize_text_ko(text: str) -> str:
    """Full deterministic normalization: controls -> whitespace -> line joins."""
    cleaned = normalize_whitespace(normalize_control_chars(text))
    return _join_normalized_lines(cleaned)


def _join_normalized_lines(cleaned: str) -> str:
    if "\n" not in cleaned:
        return cleaned
    paragraphs = cleaned.split("\n\n")
    merged_paragraphs: list[str] = []
    for paragraph in paragraphs:
        lines = paragraph.split("\n")
        merged = lines[0]
        for line in lines[1:]:
            merged = merged + _line_separator(merged, line) + line
        merged_paragraphs.append(merged)
    return "\n\n".join(merged_paragraphs)


def _line_separator(left: str, right: str) -> str:
    last = left[-1]
    first = right[0]
    if last in _PRESERVE_NEWLINE_ENDINGS or _LIST_PREFIX_RE.match(right):
        return "\n"
    if first in _CLOSING_PUNCTUATION or last in _OPENING_PUNCTUATION:
        return ""
    # Korean words split across lines are reattached without inventing a space.
    if _is_hangul(last) and _is_hangul(first):
        return ""
    # Counters/units split after digits (e.g. "100\n원") also stay attached.
    if last.isdigit() and _is_hangul(first):
        return ""
    # Latin word boundaries and mixed-script boundaries need a space.
    return " "


def _is_hangul(ch: str) -> bool:
    code = ord(ch)
    return (
        0xAC00 <= code <= 0xD7A3  # Hangul syllables
        or 0x1100 <= code <= 0x11FF  # Hangul Jamo
        or 0x3130 <= code <= 0x318F  # Compatibility Jamo
    )
