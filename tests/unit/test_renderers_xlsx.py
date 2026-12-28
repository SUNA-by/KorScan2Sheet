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
    bbox: tuple[float, float, float, float] | None = None,
) -> TableIR:
    return TableIR(
        table_id=table_id,
        n_rows=n_rows,
        n_cols=n_cols,
        header_rows=header_rows,
        cells=cells,
        bbox=bbox,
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
    result = render_xlsx(_doc(table), output, config=RunConfig(sheet_mode="per_table"))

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
    result = render_xlsx(_doc(table), output, config=RunConfig(sheet_mode="per_table"))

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
    render_xlsx(
        _doc(table),
        safe_output,
        config=RunConfig(sheet_mode="per_table", safe_formulas=True),
    )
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
    render_xlsx(
        _doc(table),
        raw_output,
        config=RunConfig(sheet_mode="per_table", safe_formulas=False),
    )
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
    render_xlsx(
        _doc(table),
        output,
        config=RunConfig(sheet_mode="per_table", conf_threshold=0.5),
    )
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


def _statement_document() -> DocumentIR:
    title = _table(
        "p1-t1",
        2,
        2,
        [
            _cell(0, 0, "거 래 명 세 서"),
            _cell(0, 1, "문서번호: K2S-SAMPLE-0001"),
            _cell(1, 0, "KorScan2Sheet 테스트용 가상 문서 (공급받는자 보관용)"),
            _cell(1, 1, "발행일자: 2026-12-28"),
        ],
        bbox=(51.717, 55.922, 543.817, 94.994),
    )
    party = _table(
        "p1-t2",
        6,
        4,
        [
            _cell(0, 0, "공급자 (Seller)", col_span=2),
            _cell(0, 2, "공급받는자 (Buyer)", col_span=2),
            _cell(1, 0, "등록번호"),
            _cell(1, 1, "000-00-00000"),
            _cell(1, 2, "등록번호"),
            _cell(1, 3, "111-11-11111"),
            _cell(2, 0, "상호(법인명)"),
            _cell(2, 1, "가상물산 주식회사"),
            _cell(2, 2, "상호(법인명)"),
            _cell(2, 3, "테스트상사 주식회사"),
            _cell(3, 0, "성명(대표자)"),
            _cell(3, 1, "홍길동"),
            _cell(3, 2, "성명(대표자)"),
            _cell(3, 3, "김영희"),
            _cell(4, 0, "사업장 주소"),
            _cell(4, 1, "가상시 테스트구 샘플로 10"),
            _cell(4, 2, "사업장 주소"),
            _cell(4, 3, "가상시 확인구 예시대로 25"),
            _cell(5, 0, "업태 / 종목"),
            _cell(5, 1, "도소매 / 사무기기·전산소모품"),
            _cell(5, 2, "업태 / 종목"),
            _cell(5, 3, "서비스 / 소프트웨어 개발"),
        ],
        bbox=(51.422, 142.875, 544.125, 280.875),
    )
    item_rows = [
        ("1", "A4 복사지 80g (2,500매)", "BOX", "5", "22,000", "110,000", "11,000"),
        ("2", "레이저 프린터 토너 (검정)", "EA", "2", "65,000", "130,000", "13,000"),
        ("3", "USB-C 멀티허브 (7포트)", "EA", "3", "45,000", "135,000", "13,500"),
        ("4", "무선 키보드·마우스 세트", "SET", "2", "38,000", "76,000", "7,600"),
        ("5", "모니터 받침대 (알루미늄)", "EA", "1", "49,000", "49,000", "4,900"),
    ]
    item_cells = [
        _cell(0, 0, "순 번", row_span=2),
        _cell(0, 1, "품목 및 규격", row_span=2),
        _cell(0, 2, "수량 및 단가", col_span=3),
        _cell(0, 5, "금액 (원)", col_span=2),
        _cell(1, 2, "단위"),
        _cell(1, 3, "수량"),
        _cell(1, 4, "단가"),
        _cell(1, 5, "공급가액"),
        _cell(1, 6, "세액"),
    ]
    numeric_columns = {0, 3, 4, 5, 6}
    for row_offset, row_values in enumerate(item_rows, start=2):
        for col_offset, value in enumerate(row_values):
            if col_offset in numeric_columns:
                item_cells.append(
                    _cell(
                        row_offset,
                        col_offset,
                        value,
                        value_type="int",
                        parsed_value=int(value.replace(",", "")),
                    )
                )
            else:
                item_cells.append(_cell(row_offset, col_offset, value))
    item_cells.extend(
        [
            _cell(7, 0, "소 계", col_span=3),
            _cell(7, 3, "13", value_type="int", parsed_value=13),
            _cell(7, 4, "-"),
            _cell(7, 5, "500,000", value_type="currency", parsed_value=500000),
            _cell(7, 6, "50,000", value_type="currency", parsed_value=50000),
            _cell(8, 0, "합 계 금 액 (공급가액 + 세액)", col_span=5),
            _cell(
                8,
                5,
                "550,000 원",
                col_span=2,
                value_type="currency",
                parsed_value=550000,
            ),
        ]
    )
    items = _table(
        "p1-t3",
        9,
        7,
        item_cells,
        bbox=(51.422, 318.375, 544.125, 529.125),
    )
    # Includes blocks that duplicate table-contained lines; per-page layout must drop them.
    block_specs = [
        ("거 래 명 세 서 문서번호: K2S-SAMPLE-0001", (51.7, 55.9, 543.8, 78.0)),
        ("1. 거래 당사자 정보", (52.0, 128.0, 154.3, 141.0)),
        ("공급자 (Seller) 공급받는자 (Buyer)", (146.6, 142.9, 466.1, 156.0)),
        ("2. 거래 품목 내역", (51.3, 304.0, 153.5, 317.0)),
        (
            "1 A4 복사지 80g (2,500매) BOX 5 22,000 110,000 11,000",
            (62.0, 349.0, 522.0, 362.0),
        ),
        ("비고 및 안내사항", (63.0, 548.0, 160.0, 561.0)),
        (
            "• 본 문서는 KorScan2Sheet의 표 구조 복원, 병합 셀(rowspan/colspan) 처리 및 "
            "엑셀/CSV/DOCX 변환 테스",
            (62.8, 565.0, 520.0, 578.0),
        ),
        ("트를 위해 생성된 100% 가상 데이터입니다.", (63.0, 579.0, 280.0, 592.0)),
        (
            "• 실제 사업자등록번호, 상호, 거래 내역과는 무관합니다.",
            (62.8, 595.0, 290.0, 608.0),
        ),
        (
            "KorScan2Sheet Test Sample (Virtual Data Only) Page 1 of 1",
            (51.6, 800.0, 400.0, 813.0),
        ),
    ]
    blocks = [
        TextBlock(
            block_id=f"p1-b{index + 1}",
            role="paragraph",
            text=text,
            bbox=bbox,
            reading_order=index,
        )
        for index, (text, bbox) in enumerate(block_specs)
    ]
    page = PageIR(
        page_index=0,
        width=594.96,
        height=841.92,
        bbox_unit="pt",
        route="native_pdf",
        engine_used="native_pdf",
        blocks=blocks,
        tables=[title, party, items],
    )
    return DocumentIR(
        run_id="r1",
        source_path_name="statement.pdf",
        source_sha256="0" * 64,
        page_count=1,
        pages=[page],
    )


def test_render_xlsx_default_per_page_statement_structure(tmp_path: Path) -> None:
    output = tmp_path / "statement.xlsx"
    result = render_xlsx(_statement_document(), output, config=RunConfig())

    assert result.sheet_count == 1
    assert result.warnings == []
    workbook = load_workbook(output)
    assert workbook.sheetnames == ["Page 1"]
    ws = workbook["Page 1"]
    assert ws.max_row == 27
    assert ws.max_column == 7
    assert {str(merged) for merged in ws.merged_cells.ranges} == {
        "A5:B5",
        "C5:D5",
        "A13:A14",
        "B13:B14",
        "C13:E13",
        "F13:G13",
        "A20:C20",
        "A21:E21",
        "F21:G21",
    }

    # Three tables and the surrounding page text share one sheet in visual order.
    assert ws["A1"].value == "거 래 명 세 서"
    assert ws["B1"].value == "문서번호: K2S-SAMPLE-0001"
    assert ws["A4"].value == "1. 거래 당사자 정보"
    assert ws["A7"].value == "상호(법인명)"
    assert ws["B7"].value == "가상물산 주식회사"
    assert ws["D7"].value == "테스트상사 주식회사"
    assert ws["A12"].value == "2. 거래 품목 내역"
    assert ws["A13"].value == "순 번"
    assert ws["B13"].value == "품목 및 규격"
    assert ws["C13"].value == "수량 및 단가"
    assert ws["F13"].value == "금액 (원)"
    assert ws["A14"].value is None
    assert ws["C14"].value == "단위"
    assert [ws.cell(row=row, column=2).value for row in range(15, 20)] == [
        "A4 복사지 80g (2,500매)",
        "레이저 프린터 토너 (검정)",
        "USB-C 멀티허브 (7포트)",
        "무선 키보드·마우스 세트",
        "모니터 받침대 (알루미늄)",
    ]
    assert [ws.cell(row=row, column=1).value for row in range(15, 20)] == [1, 2, 3, 4, 5]
    assert [ws.cell(row=15, column=col).value for col in range(3, 8)] == [
        "BOX",
        5,
        22000,
        110000,
        11000,
    ]
    assert ws["A20"].value == "소 계"
    assert ws["D20"].value == 13
    assert ws["F20"].value == 500000
    assert ws["G20"].value == 50000
    assert ws["A21"].value == "합 계 금 액 (공급가액 + 세액)"
    assert ws["F21"].value == 550000
    assert ws["A3"].value is None
    assert ws["A11"].value is None
    assert ws["A22"].value is None
    assert ws["A23"].value == "비고 및 안내사항"
    assert ws["A27"].value == "KorScan2Sheet Test Sample (Virtual Data Only) Page 1 of 1"


def test_render_xlsx_per_page_without_block_bboxes_keeps_tables_in_order(tmp_path: Path) -> None:
    document = _doc(
        _simple_table("t1"),
        _simple_table("t2"),
        blocks=[TextBlock(block_id="b1", role="heading", text="제목", reading_order=0)],
    )
    output = tmp_path / "no_bbox.xlsx"
    result = render_xlsx(document, output, config=RunConfig())

    assert result.sheet_count == 1
    ws = load_workbook(output)["Page 1"]
    assert ws["A1"].value == "제목"
    assert ws["A3"].value == "값"
    assert ws["A5"].value == "값"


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
