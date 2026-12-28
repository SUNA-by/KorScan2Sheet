from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from korscan2sheet.ir import TableCell

ValueType = Literal["text", "int", "float", "currency", "date", "percent"]

__all__ = [
    "NumericParse",
    "ValueType",
    "apply_numeric_parsing",
    "parse_numeric",
]

_DATE_RE = re.compile(r"^(\d{4})([.-])(\d{2})\2(\d{2})$")
_PARTIAL_YEAR_MONTH_RE = re.compile(r"^(\d{4})\.(\d{1,2})$")
_PERCENT_RE = re.compile(r"^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*%$")
_PAREN_RE = re.compile(r"^\(((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\)$")
_WON_SUFFIX_RE = re.compile(r"^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*원$")
_WON_PREFIX_RE = re.compile(r"^([+-])?\s*[₩￦]\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)$")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")


@dataclass(frozen=True)
class NumericParse:
    value_type: ValueType
    parsed_value: str | int | float | None
    normalized_text: str


def parse_numeric(text: str) -> NumericParse:
    """Conservatively parse numeric/date text per ADR-0003.

    Only whole-string matches from a small whitelist are converted. Ambiguous
    formats (locale-ambiguous dates, identifiers with leading zeros, mixed text)
    stay ``value_type="text"`` with ``parsed_value=None``. ``normalized_text``
    keeps the trimmed source so callers never need to reconstruct the raw value.
    """
    cleaned = text.strip()
    if not cleaned:
        return NumericParse("text", None, cleaned)

    date_match = _DATE_RE.fullmatch(cleaned)
    if date_match:
        year, _sep, month, day = date_match.groups()
        iso = _to_iso_date(int(year), int(month), int(day))
        if iso is not None:
            return NumericParse("date", iso, cleaned)
        return NumericParse("text", None, cleaned)

    # "2026.05" could be a year.month date or a decimal; ADR-0003 keeps it text.
    partial_date_match = _PARTIAL_YEAR_MONTH_RE.fullmatch(cleaned)
    if partial_date_match and 1 <= int(partial_date_match.group(2)) <= 12:
        return NumericParse("text", None, cleaned)

    percent_match = _PERCENT_RE.fullmatch(cleaned)
    if percent_match:
        token = percent_match.group(1)
        if _is_valid_number_token(token):
            value = _to_float(token)
            if value is not None:
                return NumericParse("percent", value, cleaned)

    paren_match = _PAREN_RE.fullmatch(cleaned)
    if paren_match:
        token = paren_match.group(1)
        if _is_valid_number_token(token):
            value = _to_number(token)
            if value is not None:
                return NumericParse(_number_type(token), -value, cleaned)

    won_suffix_match = _WON_SUFFIX_RE.fullmatch(cleaned)
    if won_suffix_match:
        token = won_suffix_match.group(1)
        if _is_valid_number_token(token):
            value = _to_number(token)
            if value is not None:
                return NumericParse("currency", value, cleaned)

    won_prefix_match = _WON_PREFIX_RE.fullmatch(cleaned)
    if won_prefix_match:
        sign = won_prefix_match.group(1) or ""
        token = sign + won_prefix_match.group(2)
        if _is_valid_number_token(token):
            value = _to_number(token)
            if value is not None:
                return NumericParse("currency", value, cleaned)

    if _NUMBER_RE.fullmatch(cleaned) and _is_valid_number_token(cleaned):
        value = _to_number(cleaned)
        if value is not None:
            return NumericParse(_number_type(cleaned), value, cleaned)

    return NumericParse("text", None, cleaned)


def apply_numeric_parsing(cell: TableCell) -> TableCell:
    """Return a copy of ``cell`` with conservative numeric fields populated.

    ``raw_text`` is copied verbatim; parsing only fills ``value_type``,
    ``parsed_value``, and ``normalized_text``.
    """
    # Prefer prior text_ko normalization (line-joined text) over raw line breaks so
    # wrapped amounts like "1,234,000\n원" still parse; raw_text stays untouched.
    source = cell.normalized_text if cell.normalized_text.strip() else cell.raw_text
    parsed = parse_numeric(source)
    normalized_text = cell.normalized_text if cell.normalized_text else parsed.normalized_text
    return cell.model_copy(
        update={
            "raw_text": cell.raw_text,
            "normalized_text": normalized_text,
            "value_type": parsed.value_type,
            "parsed_value": parsed.parsed_value,
        }
    )


def _to_iso_date(year: int, month: int, day: int) -> str | None:
    try:
        parsed = date(year, month, day)
    except ValueError:
        return None
    return parsed.isoformat()


def _is_valid_number_token(token: str) -> bool:
    unsigned = token[1:] if token[:1] in {"+", "-"} else token
    int_part = unsigned.split(".", 1)[0]
    int_digits = int_part.replace(",", "")
    if not int_digits:
        return False
    # Leading zeros usually mark codes/identifiers (e.g. "007"), not quantities.
    if len(int_digits) > 1 and int_digits.startswith("0"):
        return False
    return True


def _number_type(token: str) -> ValueType:
    return "float" if "." in token else "int"


def _to_number(token: str) -> int | float | None:
    cleaned = token.replace(",", "")
    if "." in cleaned:
        return _to_float(token)
    try:
        return int(cleaned)
    except ValueError:
        return None


def _to_float(token: str) -> float | None:
    try:
        value = float(token.replace(",", ""))
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value
