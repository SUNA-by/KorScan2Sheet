from __future__ import annotations

from pathlib import Path

from korscan2sheet.io.native_pdf import (
    NATIVE_PDF_ENGINE,
    W_NATIVE_PDF_FALLBACK,
    extract_native_pdf_page,
)
from tests.pdf_factory import write_pdf, write_positioned_pdf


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
