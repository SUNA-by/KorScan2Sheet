from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
from openpyxl import load_workbook

from korscan2sheet.config import RunConfig
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.ir import DocumentIR, PageIR, TableCell, TableIR, TextBlock
from korscan2sheet.postprocess.tables import MERGE_CONFLICT_CODE
from korscan2sheet.renderers import xlsx
from korscan2sheet.renderers.xlsx import (
    MAX_SHEET_NAME_LENGTH,
    XlsxRenderResult,
    render_xlsx,
    sanitize_sheet_name,
)

ValueType = Literal["text", "int", "float", "currency", "date", "percent"]


def _cell(
    row: int,
    col: int,
    text: str,
    *,
    row_span: int = 1,
    col_span: int = 1,
    value_type: ValueType = "text",
    parsed_value: str | int | float | None = None,
    confidence: float | None = None,
) -> TableCell:
    return TableCell(
        row=row,
        col=col,
        row_span=row_span,
        col_span=col_span,
        raw_text=text,
        normalized_text=text,
        value_type=value_type,
        parsed_value=parsed_value,
        confidence=confidence,
    )


def _table(
    table_id: str,
    n_rows: int,
    n_cols: int,
    cells: list[TableCell],
    *,
    header_rows: int = 0,
) -> TableIR:
    return TableIR(
        table_id=table_id,
        n_rows=n_rows,
        n_cols=n_cols,
        header_rows=header_rows,
        cells=cells,
    )


def _doc(*tables: TableIR, blocks: list[TextBlock] | None = None) -> DocumentIR:
    page = PageIR(
        page_index=0,
        width=200.0,
        height=300.0,
        bbox_unit="px",
        route="ocr",
        engine_used="mock",
        blocks=blocks or [],
        tables=list(tables),
    )
    return DocumentIR(
        run_id="r1",
        source_path_name="sample.pdf",
        source_sha256="0" * 64,
        page_count=1,
        pages=[page],
    )


def _simple_table(table_id: str) -> TableIR:
    return _table(table_id, 1, 1, [_cell(0, 0, "값")])


def test_render_xlsx_merges_cells_and_applies_styles(tmp_path: Path) -> None:
    table = _table(
        "t1",
        3,
        3,
        [
            _cell(0, 0, "항목", col_span=2),
            _cell(0, 2, "코드"),
            _cell(1, 0, "합계", row_span=2),
            _cell(1, 1, "1,234,000원", value_type="currency", parsed_value=1234000),
            _cell(1, 2, "=SUM(A1:A2)"),
            _cell(2, 1, "-3.5%", value_type="percent", parsed_value=-3.5),
            _cell(2, 2, "-10", value_type="int", parsed_value=-10),
        ],
        header_rows=1,
    )
    output = tmp_path / "out.xlsx"
    result = render_xlsx(_doc(table), output, config=RunConfig())

    assert isinstance(result, XlsxRenderResult)
    assert result.output_path == output
    assert result.sheet_count == 1
    assert result.warnings == []

    workbook = load_workbook(output)
    assert workbook.sheetnames == ["t1"]
    ws = workbook["t1"]
    assert {str(merged) for merged in ws.merged_cells.ranges} == {"A1:B1", "A2:A3"}
    assert ws["A1"].value == "항목"
    assert ws["A1"].font.name == "Malgun Gothic"
    assert ws["A1"].font.bold is True
    assert ws["A2"].font.bold is False
    assert ws["A2"].font.name == "Malgun Gothic"

    assert ws["B2"].value == 1234000
    assert isinstance(ws["B2"].value, int)
    assert ws["B2"].number_format == "#,##0"
    assert ws["C2"].value == "'=SUM(A1:A2)"
    assert ws["B3"].value == -3.5
    assert isinstance(ws["B3"].value, float)
    assert ws["B3"].number_format == '0.0"%"'
    assert ws["C3"].value == -10
    assert isinstance(ws["C3"].value, int)

    for column in ("A", "B", "C"):
        width = ws.column_dimensions[column].width
        assert width is not None
        assert 8 <= width <= 60


def test_render_xlsx_warns_on_overlapping_merge_without_overwrite(tmp_path: Path) -> None:
    table = _table(
        "conflict",
        1,
        3,
        [
            _cell(0, 0, "A", col_span=2),
            _cell(0, 1, "B", col_span=2),
        ],
    )
    output = tmp_path / "conflict.xlsx"
    result = render_xlsx(_doc(table), output, config=RunConfig())

    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code == MERGE_CONFLICT_CODE
    assert warning.code == "W_MERGE_CONFLICT"
    assert warning.context["action"] == "shrunk"

    ws = load_workbook(output)["conflict"]
    assert {str(merged) for merged in ws.merged_cells.ranges} == {"A1:B1"}
    assert ws["A1"].value == "A"
    assert ws["C1"].value == "B"


def test_render_xlsx_formula_escape_vs_negative_numbers(tmp_path: Path) -> None:
    table = _table(
        "t1",
        3,
        2,
        [
            _cell(0, 0, "=SUM(A1:A2)"),
            _cell(0, 1, "-10", value_type="int", parsed_value=-10),
            _cell(1, 0, "-3.5%", value_type="percent", parsed_value=-3.5),
            _cell(1, 1, "+cmd"),
            _cell(2, 0, "@SUM"),
            _cell(2, 1, "-12000", value_type="currency", parsed_value=-12000),
        ],
    )

    safe_output = tmp_path / "safe.xlsx"
    render_xlsx(_doc(table), safe_output, config=RunConfig(safe_formulas=True))
    ws = load_workbook(safe_output)["t1"]
    assert ws["A1"].value == "'=SUM(A1:A2)"
    assert ws["A1"].data_type == "s"
    assert ws["B1"].value == -10
    assert isinstance(ws["B1"].value, int)
    assert ws["A2"].value == -3.5
    assert isinstance(ws["A2"].value, float)
    assert ws["B2"].value == "'+cmd"
    assert ws["A3"].value == "'@SUM"
    assert ws["B3"].value == -12000
    assert isinstance(ws["B3"].value, int)

    raw_output = tmp_path / "raw.xlsx"
    render_xlsx(_doc(table), raw_output, config=RunConfig(safe_formulas=False))
    raw_ws = load_workbook(raw_output)["t1"]
    assert raw_ws["A1"].value == "=SUM(A1:A2)"
    assert raw_ws["A1"].data_type == "f"
    assert raw_ws["B2"].value == "+cmd"


def test_render_xlsx_low_confidence_cell_gets_fill_and_comment(tmp_path: Path) -> None:
    table = _table(
        "t1",
        3,
        2,
        [
            _cell(0, 0, "저신뢰", confidence=0.2),
            _cell(0, 1, "정상", confidence=0.9),
            _cell(1, 0, "신뢰도없음"),
            _cell(2, 1, "임계값동일", confidence=0.5),
        ],
    )
    output = tmp_path / "lowconf.xlsx"
    render_xlsx(_doc(table), output, config=RunConfig(conf_threshold=0.5))
    ws = load_workbook(output)["t1"]

    low = ws["A1"]
    assert low.fill.fill_type == "solid"
    assert str(low.fill.fgColor.rgb).endswith("FFF2CC")
    assert low.comment is not None
    assert "0.20" in low.comment.text
    assert "저신뢰" in low.comment.text

    high = ws["B1"]
    assert high.fill.fill_type is None
    assert high.comment is None
    assert ws["A2"].fill.fill_type is None
    assert ws["B3"].fill.fill_type is None
    assert ws["B3"].comment is None


def test_sheet_names_are_sanitized_truncated_and_deduplicated(tmp_path: Path) -> None:
    long_name = "매출[2026]:*?/\\" + "가" * 40
    document = _doc(
        _simple_table(long_name),
        _simple_table(long_name),
        _simple_table(long_name),
    )
    output = tmp_path / "names.xlsx"
    render_xlsx(document, output, config=RunConfig(sheet_mode="per_table"))

    names = load_workbook(output).sheetnames
    assert len(names) == 3
    for name in names:
        assert len(name) <= MAX_SHEET_NAME_LENGTH
        assert not any(ch in name for ch in "[]:*?/\\")
    assert names[1] == names[0][:29] + "_2"
    assert names[2] == names[0][:29] + "_3"

    assert sanitize_sheet_name("") == "Sheet"
    assert sanitize_sheet_name("  'quoted'  ") == "quoted"
    assert sanitize_sheet_name("A/B") == "A_B"

    dup_output = tmp_path / "case.xlsx"
    render_xlsx(
        _doc(_simple_table("Data"), _simple_table("data")),
        dup_output,
        config=RunConfig(sheet_mode="per_table"),
    )
    assert load_workbook(dup_output).sheetnames == ["Data", "data_2"]


def test_sheet_modes_per_page_and_single(tmp_path: Path) -> None:
    def multi_page_doc() -> DocumentIR:
        pages = [
            PageIR(
                page_index=index,
                width=100.0,
                height=100.0,
                bbox_unit="px",
                route="ocr",
                engine_used="mock",
                tables=[_simple_table(f"t{index + 1}")],
            )
            for index in range(2)
        ]
        return DocumentIR(
            run_id="r1",
            source_path_name="sample.pdf",
            source_sha256="0" * 64,
            page_count=2,
            pages=pages,
        )

    per_page_output = tmp_path / "per_page.xlsx"
    per_page_result = render_xlsx(
        multi_page_doc(), per_page_output, config=RunConfig(sheet_mode="per_page")
    )
    assert per_page_result.sheet_count == 2
    assert load_workbook(per_page_output).sheetnames == ["Page 1", "Page 2"]

    single_output = tmp_path / "single.xlsx"
    single_result = render_xlsx(
        multi_page_doc(), single_output, config=RunConfig(sheet_mode="single")
    )
    assert single_result.sheet_count == 1
    single_ws = load_workbook(single_output)["All"]
    assert single_ws["A1"].value == "값"
    # Second table starts after the first table's row plus one blank separator row.
    assert single_ws["A3"].value == "값"


def test_render_xlsx_text_only_document_uses_text_sheet(tmp_path: Path) -> None:
    blocks = [TextBlock(block_id="b1", role="heading", text="=제목", reading_order=0)]
    output = tmp_path / "text.xlsx"
    render_xlsx(_doc(blocks=blocks), output, config=RunConfig(sheet_mode="per_table"))
    ws = load_workbook(output)["Text"]
    assert ws["A1"].value == "'=제목"


def test_render_xlsx_empty_document_raises_empty_output(tmp_path: Path) -> None:
    empty = _doc()
    with pytest.raises(AppError) as exc:
        render_xlsx(empty, tmp_path / "empty.xlsx", config=RunConfig())
    assert exc.value.code == ErrorCode.E_EMPTY_OUTPUT
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert not (tmp_path / "empty.xlsx").exists()


def test_render_xlsx_permission_error_maps_to_output_locked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _locked_save(self: object, filename: object) -> None:
        raise PermissionError("file is locked")

    monkeypatch.setattr(xlsx.Workbook, "save", _locked_save)
    with pytest.raises(AppError) as exc:
        render_xlsx(_doc(_simple_table("t1")), tmp_path / "locked.xlsx", config=RunConfig())
    assert exc.value.code == ErrorCode.E_OUTPUT_LOCKED
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert isinstance(exc.value.__cause__, PermissionError)
