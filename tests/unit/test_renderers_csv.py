from __future__ import annotations

import codecs
import csv
from pathlib import Path
from typing import Literal

import pytest

from korscan2sheet.config import RunConfig
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.ir import DocumentIR, PageIR, TableCell, TableIR
from korscan2sheet.postprocess.tables import MERGE_CONFLICT_CODE
from korscan2sheet.renderers.csv_writer import (
    CSV_ENCODING,
    CsvRenderResult,
    render_csv,
    sanitize_file_stem,
)

ValueType = Literal["text", "int", "float", "currency", "date", "percent"]


def _cell(
    row: int,
    col: int,
    text: str,
    *,
    col_span: int = 1,
    value_type: ValueType = "text",
    parsed_value: str | int | float | None = None,
) -> TableCell:
    return TableCell(
        row=row,
        col=col,
        col_span=col_span,
        raw_text=text,
        normalized_text=text,
        value_type=value_type,
        parsed_value=parsed_value,
    )


def _table(table_id: str, n_rows: int, n_cols: int, cells: list[TableCell]) -> TableIR:
    return TableIR(table_id=table_id, n_rows=n_rows, n_cols=n_cols, cells=cells)


def _doc(*tables: TableIR) -> DocumentIR:
    page = PageIR(
        page_index=0,
        width=100.0,
        height=100.0,
        bbox_unit="px",
        route="ocr",
        engine_used="mock",
        tables=list(tables),
    )
    return DocumentIR(
        run_id="r1",
        source_path_name="sample.pdf",
        source_sha256="0" * 64,
        page_count=1,
        pages=[page],
    )


def _read_csv(path: Path) -> list[list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def test_render_csv_uses_utf8_sig_and_splits_per_table(tmp_path: Path) -> None:
    table1 = _table(
        "t1",
        2,
        2,
        [
            _cell(0, 0, "항목"),
            _cell(0, 1, "금액"),
            _cell(1, 0, "합계"),
            _cell(1, 1, "1,234,000원", value_type="currency", parsed_value=1234000),
        ],
    )
    table2 = _table(
        "t2",
        1,
        2,
        [
            _cell(0, 0, "=SUM(A1:A2)"),
            _cell(0, 1, "-10", value_type="int", parsed_value=-10),
        ],
    )
    result = render_csv(_doc(table1, table2), tmp_path, config=RunConfig(), file_stem="sample")

    assert isinstance(result, CsvRenderResult)
    assert result.warnings == []
    assert [path.name for path in result.files] == ["sample_p1_t1.csv", "sample_p1_t2.csv"]
    assert CSV_ENCODING == "utf-8-sig"
    for path in result.files:
        assert path.read_bytes().startswith(codecs.BOM_UTF8)

    assert _read_csv(result.files[0]) == [["항목", "금액"], ["합계", "1234000"]]
    assert _read_csv(result.files[1]) == [["'=SUM(A1:A2)", "-10"]]


def test_render_csv_formula_defense_keeps_negative_numbers(tmp_path: Path) -> None:
    table = _table(
        "t1",
        2,
        4,
        [
            _cell(0, 0, "=1+1"),
            _cell(0, 1, "+1"),
            _cell(0, 2, "-지출"),
            _cell(0, 3, "@cmd"),
            _cell(1, 0, "-12000", value_type="currency", parsed_value=-12000),
            _cell(1, 1, "-3.5", value_type="float", parsed_value=-3.5),
        ],
    )
    result = render_csv(_doc(table), tmp_path, config=RunConfig(safe_formulas=True))
    rows = _read_csv(result.files[0])
    assert rows[0] == ["'=1+1", "'+1", "'-지출", "'@cmd"]
    assert rows[1] == ["-12000", "-3.5", "", ""]

    raw_dir = tmp_path / "raw"
    raw_result = render_csv(
        _doc(table),
        raw_dir,
        config=RunConfig(safe_formulas=False),
    )
    raw_rows = _read_csv(raw_result.files[0])
    assert raw_rows[0] == ["=1+1", "+1", "-지출", "@cmd"]


def test_render_csv_warns_on_overlapping_merge(tmp_path: Path) -> None:
    table = _table(
        "conflict",
        1,
        3,
        [
            _cell(0, 0, "A", col_span=2),
            _cell(0, 1, "B", col_span=2),
        ],
    )
    result = render_csv(_doc(table), tmp_path, config=RunConfig())
    assert len(result.warnings) == 1
    assert result.warnings[0].code == MERGE_CONFLICT_CODE
    assert result.warnings[0].context["action"] == "shrunk"
    assert _read_csv(result.files[0]) == [["A", "", "B"]]


def test_render_csv_sanitizes_file_stem(tmp_path: Path) -> None:
    table = _table("t1", 1, 1, [_cell(0, 0, "값")])
    result = render_csv(_doc(table), tmp_path, config=RunConfig(), file_stem="a/b:c*?")
    assert result.files[0].name == "a_b_c___p1_t1.csv"
    assert sanitize_file_stem("...") == "output"
    assert sanitize_file_stem("") == "output"


def test_render_csv_without_tables_raises_empty_output(tmp_path: Path) -> None:
    with pytest.raises(AppError) as exc:
        render_csv(_doc(), tmp_path, config=RunConfig())
    assert exc.value.code == ErrorCode.E_EMPTY_OUTPUT
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR


def test_render_csv_permission_error_maps_to_output_locked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _locked_open(self: Path, *args: object, **kwargs: object) -> object:
        raise PermissionError("file is locked")

    monkeypatch.setattr(Path, "open", _locked_open)
    table = _table("t1", 1, 1, [_cell(0, 0, "값")])
    with pytest.raises(AppError) as exc:
        render_csv(_doc(table), tmp_path, config=RunConfig())
    assert exc.value.code == ErrorCode.E_OUTPUT_LOCKED
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert isinstance(exc.value.__cause__, PermissionError)
