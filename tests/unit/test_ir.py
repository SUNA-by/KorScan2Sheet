from __future__ import annotations

import pytest
from pydantic import ValidationError

from korscan2sheet.ir import (
    SCHEMA_VERSION,
    DocumentIR,
    PageIR,
    TableCell,
    TableIR,
)


def test_table_cell_span_validation() -> None:
    with pytest.raises(ValidationError):
        TableCell(row=0, col=0, row_span=0)


def test_table_ir_bounds_validation() -> None:
    with pytest.raises(ValueError):
        TableIR(
            table_id="t1",
            n_rows=1,
            n_cols=1,
            cells=[TableCell(row=0, col=0, row_span=2, col_span=1, raw_text="x")],
        )


def test_document_ir_schema_and_page_count() -> None:
    page = PageIR(
        page_index=0,
        width=100,
        height=100,
        bbox_unit="px",
        route="native_pdf",
        engine_used="mock",
    )
    doc = DocumentIR(
        schema_version=SCHEMA_VERSION,
        run_id="r1",
        source_path_name="sample.pdf",
        source_sha256="0" * 64,
        page_count=1,
        pages=[page],
    )
    assert doc.schema_version == "1.0"
    assert doc.page_count == 1


def test_document_ir_page_count_mismatch() -> None:
    page = PageIR(
        page_index=0,
        width=100,
        height=100,
        bbox_unit="px",
        route="ocr",
        engine_used="mock",
    )
    with pytest.raises(ValueError):
        DocumentIR(
            schema_version=SCHEMA_VERSION,
            run_id="r1",
            source_path_name="sample.pdf",
            source_sha256="0" * 64,
            page_count=2,
            pages=[page],
        )
