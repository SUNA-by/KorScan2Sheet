from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.document import Document as DocxDocumentClass
from docx.oxml.ns import qn

from korscan2sheet.config import RunConfig
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.ir import DocumentIR, PageIR, TableCell, TableIR, TextBlock
from korscan2sheet.postprocess.tables import MERGE_CONFLICT_CODE
from korscan2sheet.renderers.docx import (
    KOREAN_FONT_NAME,
    DocxRenderResult,
    render_docx,
)


def _cell(
    row: int,
    col: int,
    text: str,
    *,
    row_span: int = 1,
    col_span: int = 1,
) -> TableCell:
    return TableCell(
        row=row,
        col=col,
        row_span=row_span,
        col_span=col_span,
        raw_text=text,
        normalized_text=text,
    )


def _table(
    table_id: str,
    n_rows: int,
    n_cols: int,
    cells: list[TableCell],
    *,
    bbox: tuple[float, float, float, float] | None = None,
    header_rows: int = 0,
) -> TableIR:
    return TableIR(
        table_id=table_id,
        n_rows=n_rows,
        n_cols=n_cols,
        cells=cells,
        bbox=bbox,
        header_rows=header_rows,
    )


def _doc(
    *,
    blocks: list[TextBlock] | None = None,
    tables: list[TableIR] | None = None,
) -> DocumentIR:
    page = PageIR(
        page_index=0,
        width=200.0,
        height=300.0,
        bbox_unit="px",
        route="ocr",
        engine_used="mock",
        blocks=blocks or [],
        tables=tables or [],
    )
    return DocumentIR(
        run_id="r1",
        source_path_name="sample.pdf",
        source_sha256="0" * 64,
        page_count=1,
        pages=[page],
    )


def _assert_east_asian_font(run_xml: str) -> None:
    assert f'w:eastAsia="{KOREAN_FONT_NAME}"' in run_xml


def test_render_docx_writes_order_blocks_merged_table_and_fonts(tmp_path: Path) -> None:
    blocks = [
        TextBlock(
            block_id="b1",
            role="heading",
            text="거래명세서",
            bbox=(0.0, 10.0, 100.0, 30.0),
            reading_order=0,
        ),
        TextBlock(
            block_id="b2",
            role="paragraph",
            text="공급자: 한국상사",
            bbox=(0.0, 110.0, 100.0, 130.0),
            reading_order=1,
        ),
    ]
    table = _table(
        "t1",
        3,
        3,
        [
            _cell(0, 0, "항목", col_span=2),
            _cell(0, 2, "코드"),
            _cell(1, 0, "합계", row_span=2),
            _cell(1, 1, "금액"),
            _cell(1, 2, "비고"),
            _cell(2, 1, "100"),
            _cell(2, 2, "=SUM(A1:A2)"),
        ],
        bbox=(0.0, 50.0, 100.0, 100.0),
        header_rows=1,
    )
    output = tmp_path / "out" / "sample.docx"

    result = render_docx(_doc(blocks=blocks, tables=[table]), output, RunConfig())

    assert isinstance(result, DocxRenderResult)
    assert result.output_path == output
    assert result.paragraph_count == 2
    assert result.table_count == 1
    assert result.warnings == []
    assert output.is_file()

    loaded = Document(str(output))
    body_tags = [child.tag.rsplit("}", 1)[-1] for child in loaded.element.body.iterchildren()]
    # Table bbox y=50 falls between the heading (y=10) and paragraph (y=110).
    assert body_tags[:3] == ["p", "tbl", "p"]
    paragraphs = loaded.paragraphs
    assert [paragraph.text for paragraph in paragraphs] == ["거래명세서", "공급자: 한국상사"]
    assert paragraphs[0].style.name == "Heading 1"
    assert paragraphs[1].style.name == "Normal"
    for paragraph in paragraphs:
        assert paragraph.runs
        _assert_east_asian_font(paragraph.runs[0]._element.xml)

    normal_rpr = loaded.styles["Normal"].element.rPr
    assert normal_rpr is not None
    assert normal_rpr.rFonts is not None
    assert normal_rpr.rFonts.get(qn("w:eastAsia")) == KOREAN_FONT_NAME

    loaded_tables = loaded.tables
    assert len(loaded_tables) == 1
    loaded_table = loaded_tables[0]
    assert len(loaded_table.rows) == 3
    assert len(loaded_table.columns) == 3
    assert loaded_table.cell(0, 0)._tc is loaded_table.cell(0, 1)._tc
    assert loaded_table.cell(1, 0)._tc is loaded_table.cell(2, 0)._tc
    assert loaded_table.cell(0, 0).text == "항목"
    assert loaded_table.cell(0, 2).text == "코드"
    assert loaded_table.cell(1, 0).text == "합계"
    assert loaded_table.cell(1, 1).text == "금액"
    assert loaded_table.cell(1, 2).text == "비고"
    assert loaded_table.cell(2, 1).text == "100"
    assert loaded_table.cell(2, 2).text == "'=SUM(A1:A2)"
    assert [cell.text for cell in loaded_table.rows[0].cells] == ["항목", "항목", "코드"]
    assert [cell.text for cell in loaded_table.columns[0].cells] == ["항목", "합계", "합계"]

    for row in loaded_table.rows:
        for cell in row.cells:
            runs = cell.paragraphs[0].runs
            assert runs
            _assert_east_asian_font(runs[0]._element.xml)
    assert loaded_table.cell(0, 0).paragraphs[0].runs[0].bold is True
    assert not loaded_table.cell(1, 1).paragraphs[0].runs[0].bold


def test_render_docx_maps_all_text_block_roles(tmp_path: Path) -> None:
    roles = [
        ("heading", "제목", "Heading 1"),
        ("paragraph", "본문", "Normal"),
        ("list_item", "목록", "List Bullet"),
        ("header", "머리말", "Header"),
        ("footer", "꼬리말", "Footer"),
        ("caption", "표 설명", "Caption"),
    ]
    blocks = [
        TextBlock(block_id=f"b{index}", role=role, text=text, reading_order=index)
        for index, (role, text, _) in enumerate(roles)
    ]
    output = tmp_path / "roles.docx"

    result = render_docx(_doc(blocks=blocks), output, config=RunConfig())

    assert result.paragraph_count == len(roles)
    assert result.table_count == 0
    loaded = Document(str(output))
    assert [paragraph.text for paragraph in loaded.paragraphs] == [text for _, text, _ in roles]
    assert [paragraph.style.name for paragraph in loaded.paragraphs] == [
        style for _, _, style in roles
    ]
    for paragraph in loaded.paragraphs:
        _assert_east_asian_font(paragraph.runs[0]._element.xml)


def test_render_docx_resolves_overlapping_merges_without_overwrite(tmp_path: Path) -> None:
    table = _table(
        "conflict",
        1,
        3,
        [
            _cell(0, 0, "A", col_span=2),
            _cell(0, 1, "B", col_span=2),
        ],
    )
    output = tmp_path / "conflict.docx"

    result = render_docx(_doc(tables=[table]), output, config=RunConfig())

    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code == MERGE_CONFLICT_CODE
    assert warning.code == "W_MERGE_CONFLICT"
    assert warning.context["action"] == "shrunk"
    assert warning.context["table_id"] == "conflict"

    loaded_table = Document(str(output)).tables[0]
    assert loaded_table.cell(0, 0)._tc is loaded_table.cell(0, 1)._tc
    assert loaded_table.cell(0, 0)._tc is not loaded_table.cell(0, 2)._tc
    assert loaded_table.cell(0, 0).text == "A"
    assert loaded_table.cell(0, 2).text == "B"
    assert [cell.text for cell in loaded_table.rows[0].cells] == ["A", "A", "B"]


def test_render_docx_empty_document_raises_empty_output(tmp_path: Path) -> None:
    empty_documents = [
        DocumentIR(
            run_id="r1",
            source_path_name="empty.pdf",
            source_sha256="0" * 64,
            page_count=0,
            pages=[],
        ),
        _doc(blocks=[TextBlock(block_id="blank", role="paragraph", text="   ")]),
    ]

    for index, document in enumerate(empty_documents):
        output = tmp_path / f"empty_{index}.docx"
        with pytest.raises(AppError) as exc:
            render_docx(document, output, config=RunConfig())
        assert exc.value.code == ErrorCode.E_EMPTY_OUTPUT
        assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
        assert not output.exists()


def test_render_docx_permission_error_maps_to_output_locked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _locked_save(self: object, filename: object) -> None:
        raise PermissionError("file is locked")

    monkeypatch.setattr(DocxDocumentClass, "save", _locked_save)
    output = tmp_path / "locked.docx"
    table = _table("t1", 1, 1, [_cell(0, 0, "값")])

    with pytest.raises(AppError) as exc:
        render_docx(_doc(tables=[table]), output, config=RunConfig())

    assert exc.value.code == ErrorCode.E_OUTPUT_LOCKED
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert isinstance(exc.value.__cause__, PermissionError)
