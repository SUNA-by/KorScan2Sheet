from __future__ import annotations

import pytest

from korscan2sheet.ir import TableCell
from korscan2sheet.postprocess.numeric import (
    ValueType,
    apply_numeric_parsing,
    parse_numeric,
)


@pytest.mark.parametrize(
    ("raw", "value_type", "parsed"),
    [
        ("1,234,000원", "currency", 1234000),
        ("₩50,000", "currency", 50000),
        ("￦50,000", "currency", 50000),
        ("(12,000)", "int", -12000),
        ("(50,000)", "int", -50000),
        ("-3.5%", "percent", -3.5),
        ("2026.05.01", "date", "2026-05-01"),
        ("2026-05-01", "date", "2026-05-01"),
        ("1234", "int", 1234),
        ("-10", "int", -10),
        ("3.14", "float", 3.14),
    ],
)
def test_parse_numeric_supported_patterns(
    raw: str,
    value_type: ValueType,
    parsed: str | int | float | None,
) -> None:
    result = parse_numeric(raw)
    assert result.value_type == value_type
    assert result.parsed_value == parsed
    assert result.normalized_text == raw.strip()


@pytest.mark.parametrize(
    "raw",
    [
        "26.05.01",
        "2026.5.1",
        "05/01/2026",
        "2026.05",
        "2026.02.30",
        "약 5,000원",
        "12,000원 3개",
        "010-1234-5678",
        "007",
        "1,23",
        "",
    ],
)
def test_parse_numeric_ambiguous_stays_text(raw: str) -> None:
    result = parse_numeric(raw)
    assert result.value_type == "text"
    assert result.parsed_value is None


def test_apply_numeric_parsing_preserves_raw_text_and_does_not_mutate() -> None:
    original = TableCell(row=0, col=0, raw_text="  1,234,000원  ")
    parsed = apply_numeric_parsing(original)
    assert parsed.raw_text == original.raw_text
    assert parsed.value_type == "currency"
    assert parsed.parsed_value == 1234000
    assert parsed.normalized_text == "1,234,000원"
    assert original.value_type == "text"
    assert original.parsed_value is None


def test_apply_numeric_parsing_keeps_ambiguous_as_text() -> None:
    original = TableCell(row=0, col=0, raw_text="약 5,000원")
    parsed = apply_numeric_parsing(original)
    assert parsed.raw_text == "약 5,000원"
    assert parsed.value_type == "text"
    assert parsed.parsed_value is None
