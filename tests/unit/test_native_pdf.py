from __future__ import annotations

from pathlib import Path

from korscan2sheet.io.native_pdf import (
    NATIVE_PDF_ENGINE,
    W_NATIVE_PDF_FALLBACK,
    _build_ruled_table,
    _CharBox,
    _chars_to_text,
    _detect_vector_grids,
    _LayoutLine,
    _split_segments,
    _text_from_chars,
    extract_native_pdf_page,
)
from tests.pdf_factory import write_pdf, write_positioned_pdf

_BBox = tuple[float, float, float, float]


class _FixedTextPage:
    """Minimal textpage double that returns cell text for exact regions."""

    def __init__(self, labels: dict[_BBox, str] | None = None) -> None:
        self._labels = labels or {}

    def get_text_bounded(
        self,
        *,
        left: float,
        bottom: float,
        right: float,
        top: float,
    ) -> str:
        key = (round(left, 1), round(bottom, 1), round(right, 1), round(top, 1))
        return self._labels.get(key, "")


def _glyph(text: str, left: float, *, height: float = 8.0, width: float = 8.0) -> _CharBox:
    return _CharBox(text=text, left=left, bottom=0.0, right=left + width, top=height)


def _line(chars: list[_CharBox], *, height: float = 8.0) -> _LayoutLine:
    visible = [char for char in chars if not char.is_space]
    left = min(char.left for char in visible)
    right = max(char.right for char in visible)
    return _LayoutLine(
        chars=tuple(chars),
        text="".join(char.text for char in chars),
        left=left,
        bottom=0.0,
        right=right,
        top=height,
    )


def test_extracts_text_blocks_in_reading_order_with_pt_geometry(tmp_path: Path) -> None:
    path = tmp_path / "digital.pdf"
    write_pdf(
        path,
        [["Invoice number 2026-001", "Supplier HanKook Trading"]],
        page_size=(200.0, 200.0),
    )

    result = extract_native_pdf_page(path, 0)

    assert result.warning is None
    page = result.page
    assert page is not None
    assert page.page_index == 0
    assert (page.width, page.height) == (200.0, 200.0)
    assert page.bbox_unit == "pt"
    assert page.route == "native_pdf"
    assert page.engine_used == NATIVE_PDF_ENGINE
    assert page.tables == []

    assert [block.text for block in page.blocks] == [
        "Invoice number 2026-001",
        "Supplier HanKook Trading",
    ]
    assert [block.reading_order for block in page.blocks] == [0, 1]
    assert len({block.block_id for block in page.blocks}) == 2
    assert all(block.confidence is None for block in page.blocks)
    for block in page.blocks:
        assert block.bbox is not None
        x0, y0, x1, y1 = block.bbox
        assert 0.0 <= x0 < x1 <= page.width
        assert 0.0 <= y0 < y1 <= page.height
    first, second = page.blocks
    assert first.bbox is not None and second.bbox is not None
    assert first.bbox[1] < second.bbox[1]


def test_extracts_positioned_multi_column_rows_as_table(tmp_path: Path) -> None:
    path = tmp_path / "table.pdf"
    rows = [
        [(20.0, 40.0, "Item"), (100.0, 40.0, "Qty"), (170.0, 40.0, "Amount")],
        [(20.0, 60.0, "Apple"), (100.0, 60.0, "2"), (170.0, 60.0, "1,200")],
        [(20.0, 80.0, "Banana"), (100.0, 80.0, "10"), (170.0, 80.0, "3,400")],
    ]
    positioned = [(20.0, 20.0, "Sales Report")]
    for row in rows:
        positioned.extend(row)
    write_positioned_pdf(path, [positioned], page_size=(300.0, 200.0))

    result = extract_native_pdf_page(path, 0)

    assert result.warning is None
    page = result.page
    assert page is not None
    assert page.bbox_unit == "pt"
    assert [block.text for block in page.blocks] == [
        "Sales Report",
        "Item Qty Amount",
        "Apple 2 1,200",
        "Banana 10 3,400",
    ]
    assert len(page.tables) == 1
    table = page.tables[0]
    assert table.table_id == "p1-t1"
    assert (table.n_rows, table.n_cols) == (3, 3)
    assert table.confidence is None
    assert [(cell.row, cell.col) for cell in table.cells] == [
        (0, 0),
        (0, 1),
        (0, 2),
        (1, 0),
        (1, 1),
        (1, 2),
        (2, 0),
        (2, 1),
        (2, 2),
    ]
    assert [cell.raw_text for cell in table.cells] == [
        "Item",
        "Qty",
        "Amount",
        "Apple",
        "2",
        "1,200",
        "Banana",
        "10",
        "3,400",
    ]
    assert all(cell.confidence is None for cell in table.cells)
    assert all((cell.row_span, cell.col_span) == (1, 1) for cell in table.cells)
    assert all(cell.bbox is not None for cell in table.cells)
    assert table.bbox is not None
    tx0, ty0, tx1, ty1 = table.bbox
    assert 0.0 <= tx0 < tx1 <= page.width
    assert 0.0 <= ty0 < ty1 <= page.height
    for cell in table.cells:
        assert cell.bbox is not None
        cx0, cy0, cx1, cy1 = cell.bbox
        assert tx0 <= cx0 < cx1 <= tx1
        assert ty0 <= cy0 < cy1 <= ty1


def test_empty_pdf_page_returns_structured_fallback_warning(tmp_path: Path) -> None:
    path = tmp_path / "empty.pdf"
    write_pdf(path, [[]], page_size=(200.0, 200.0))

    result = extract_native_pdf_page(path, 0)

    assert result.page is None
    assert result.warning is not None
    assert result.warning.code == W_NATIVE_PDF_FALLBACK
    assert result.warning.page_index == 0
    assert result.warning.severity == "warn"
    assert result.warning.context["reason"] == "empty"
    assert result.warning.context["input"] == "empty.pdf"


def test_corrupt_pdf_returns_structured_fallback_warning(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\nnot a real pdf\n")

    result = extract_native_pdf_page(path, 0)

    assert result.page is None
    assert result.warning is not None
    assert result.warning.code == W_NATIVE_PDF_FALLBACK
    assert result.warning.page_index == 0
    assert result.warning.context["reason"] == "exception"
    assert result.warning.context["error"] == "PdfiumError"


def test_chars_to_text_inserts_spaces_only_for_word_gaps() -> None:
    first_word = [_glyph(ch, index * 8.0) for index, ch in enumerate("가상물산")]
    second_word = [_glyph(ch, 34.8 + index * 8.0) for index, ch in enumerate("주식회사")]
    text = _chars_to_text([*first_word, *second_word])
    assert text == "가상물산 주식회사"


def test_chars_to_text_keeps_punctuation_attached() -> None:
    chars = [
        _glyph("기", 0.0),
        _glyph("·", 8.3, width=3.0),
        _glyph("전", 11.8),
        _glyph("산", 19.8),
    ]
    assert _chars_to_text(chars) == "기·전산"


def test_text_from_chars_restores_spaces_per_line() -> None:
    first_line = [_glyph(ch, index * 8.0) for index, ch in enumerate("수량및단가")]
    # A second visual line shifted upward must be emitted as a separate text line.
    second_line = [
        _CharBox(
            text=ch,
            left=20.0 + index * 8.0,
            bottom=10.0,
            right=28.0 + index * 8.0,
            top=18.0,
        )
        for index, ch in enumerate("공급가액")
    ]
    text = _text_from_chars([*first_line, *second_line])
    assert text == "공급가액 수량및단가"


def test_split_segments_keeps_letter_spaced_heading_together() -> None:
    heading = [
        _glyph(ch, left, height=20.3, width=17.2)
        for ch, left in zip("거래명세서", [52.1, 82.8, 114.8, 143.2, 174.8], strict=True)
    ]
    line = _line(heading, height=20.3)

    segments = _split_segments(line, 200.0, _FixedTextPage())  # type: ignore[arg-type]

    assert len(segments) == 1
    assert segments[0].text == "거 래 명 세 서"


def test_split_segments_separates_table_columns() -> None:
    chars = [
        _glyph("단", 100.0, height=10.0),
        _glyph("위", 110.2, height=10.0),
        _glyph("수", 132.1, height=10.0),
        _glyph("량", 142.3, height=10.0),
    ]
    line = _line(chars, height=10.0)

    segments = _split_segments(line, 200.0, _FixedTextPage())  # type: ignore[arg-type]

    assert [segment.text for segment in segments] == ["단위", "수량"]


def test_detects_ruled_grid_and_merges_cells_from_rule_coverage() -> None:
    # 3x3 base grid with three merged regions: r0c0-c1, r1c2-r2c2, r2c0-c1.
    horizontal_rules = [
        (300.0, 10.0, 160.0),
        (280.0, 10.0, 160.0),
        (260.0, 10.0, 110.0),
        (240.0, 10.0, 160.0),
    ]
    vertical_rules = [
        (10.0, 240.0, 300.0),
        (160.0, 240.0, 300.0),
        (110.0, 240.0, 300.0),
        (60.0, 260.0, 280.0),
    ]

    grids = _detect_vector_grids(horizontal_rules, vertical_rules)

    assert len(grids) == 1
    grid = grids[0]
    assert grid.xs == (10.0, 60.0, 110.0, 160.0)
    assert grid.ys == (300.0, 280.0, 260.0, 240.0)

    labels: dict[_BBox, str] = {
        (10.0, 280.0, 110.0, 300.0): "헤더",
        (110.0, 280.0, 160.0, 300.0): "금액",
        (10.0, 260.0, 60.0, 280.0): "품목",
        (60.0, 260.0, 110.0, 280.0): "수량",
        (110.0, 240.0, 160.0, 280.0): "비고",
        (10.0, 240.0, 110.0, 260.0): "합계",
    }
    table = _build_ruled_table(
        grid,
        textpage=_FixedTextPage(labels),  # type: ignore[arg-type]
        chars=[],
        page_index=0,
        page_height=400.0,
        table_index=0,
    )

    assert table is not None
    assert table.table_id == "p1-t1"
    assert (table.n_rows, table.n_cols) == (3, 3)
    assert table.bbox == (10.0, 100.0, 160.0, 160.0)
    assert [
        (cell.row, cell.col, cell.row_span, cell.col_span, cell.raw_text) for cell in table.cells
    ] == [
        (0, 0, 1, 2, "헤더"),
        (0, 2, 1, 1, "금액"),
        (1, 0, 1, 1, "품목"),
        (1, 1, 1, 1, "수량"),
        (1, 2, 2, 1, "비고"),
        (2, 0, 1, 2, "합계"),
    ]
    assert [cell.bbox for cell in table.cells] == [
        (10.0, 100.0, 110.0, 120.0),
        (110.0, 100.0, 160.0, 120.0),
        (10.0, 120.0, 60.0, 140.0),
        (60.0, 120.0, 110.0, 140.0),
        (110.0, 120.0, 160.0, 160.0),
        (10.0, 140.0, 110.0, 160.0),
    ]
