from __future__ import annotations

from pathlib import Path

import pytest

from korscan2sheet.core.security import (
    DEFAULT_MAX_PIXELS,
    escape_formula_cell,
    validate_input_extension,
    validate_pixel_limit,
)
from korscan2sheet.errors import AppError, ErrorCode, ExitCode


@pytest.mark.parametrize(
    "payload",
    ["=SUM(A1:A2)", "+cmd", "-10", "@SUM", "\t=1", "\r=1"],
)
def test_escape_formula_cell_prefixes_dangerous_strings(payload: str) -> None:
    assert escape_formula_cell(payload) == "'" + payload


def test_escape_formula_cell_keeps_negative_numbers_numeric() -> None:
    escaped_int = escape_formula_cell(-10)
    assert escaped_int == -10
    assert isinstance(escaped_int, int)

    escaped_float = escape_formula_cell(-10.5)
    assert escaped_float == -10.5
    assert isinstance(escaped_float, float)


def test_escape_formula_cell_keeps_safe_values_and_opt_out() -> None:
    assert escape_formula_cell("plain") == "plain"
    assert escape_formula_cell("=SUM(A1:A2)", safe_formulas=False) == "=SUM(A1:A2)"
    assert escape_formula_cell(10) == 10
    assert escape_formula_cell(None) is None


def test_pixel_limit_allows_exact_default_budget() -> None:
    assert DEFAULT_MAX_PIXELS == 40_000_000
    assert validate_pixel_limit(8000, 5000) == 40_000_000


def test_pixel_limit_rejects_over_budget() -> None:
    with pytest.raises(AppError) as exc:
        validate_pixel_limit(8000, 5001)
    assert exc.value.code == ErrorCode.E_PAGE_LIMIT_EXCEEDED
    assert exc.value.exit_code == ExitCode.INPUT_ERROR
    assert exc.value.context["pixels"] == 40_008_000


def test_pixel_limit_supports_custom_budget() -> None:
    assert validate_pixel_limit(100, 100, max_pixels=10_000) == 10_000
    with pytest.raises(AppError):
        validate_pixel_limit(100, 100, max_pixels=9_999)


@pytest.mark.parametrize(
    "name",
    ["doc.pdf", "scan.PNG", "a.jpg", "a.jpeg", "a.tiff", "a.tif", "a.bmp", "a.webp"],
)
def test_supported_extensions(name: str) -> None:
    assert validate_input_extension(Path(name)) == Path(name).suffix.lower()


def test_extension_accepts_string_path_and_lowercases() -> None:
    assert validate_input_extension("SCAN.PDF") == ".pdf"


@pytest.mark.parametrize("name", ["notes.txt", "sheet.xlsx", "image.gif", "noext"])
def test_unsupported_extensions_raise(name: str) -> None:
    with pytest.raises(AppError) as exc:
        validate_input_extension(Path(name))
    assert exc.value.code == ErrorCode.E_UNSUPPORTED_FORMAT
    assert exc.value.exit_code == ExitCode.INPUT_ERROR
