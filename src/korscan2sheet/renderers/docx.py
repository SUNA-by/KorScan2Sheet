from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from docx import Document as new_document
from docx.document import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from korscan2sheet.config import RunConfig
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import DocumentIR, PageIR, TableIR, TextBlock, WarningItem
from korscan2sheet.postprocess.tables import OccupancyGrid, normalize_table
from korscan2sheet.renderers._common import resolve_cell_value

__all__ = [
    "KOREAN_FONT_NAME",
    "DocxRenderResult",
    "render_docx",
]

KOREAN_FONT_NAME = "Malgun Gothic"

_ROLE_STYLES: dict[str, str] = {
    "heading": "Heading 1",
    "paragraph": "Normal",
    "list_item": "List Bullet",
    "header": "Header",
    "footer": "Footer",
    "caption": "Caption",
}

_STYLE_NAMES = ("Normal", "Heading 1", "List Bullet", "Header", "Footer", "Caption")

_PageItem = tuple[Literal["block", "table"], TextBlock | TableIR]


@dataclass(frozen=True)
class DocxRenderResult:
    output_path: Path
    paragraph_count: int
    table_count: int
    warnings: list[WarningItem]


def render_docx(
    document: DocumentIR,
    output_path: str | Path,
    config: RunConfig | None = None,
) -> DocxRenderResult:
    """Render normalized document blocks and tables to a DOCX file."""
    active_config = config if config is not None else RunConfig()
    output = Path(output_path)

    page_plans = [_ordered_page_items(page) for page in document.pages]
    if not any(page_plans):
        raise AppError(
            ErrorCode.E_EMPTY_OUTPUT,
            "Document has no text blocks or tables to render to DOCX",
            context={"input": document.source_path_name},
        )

    doc = new_document()
    _configure_default_fonts(doc)
    paragraph_count = 0
    table_count = 0
    warnings: list[WarningItem] = []

    for page, items in zip(document.pages, page_plans, strict=True):
        for kind, item in items:
            if kind == "block":
                assert isinstance(item, TextBlock)
                _render_block(doc, item)
                paragraph_count += 1
            else:
                assert isinstance(item, TableIR)
                table_warnings = _render_table(
                    doc,
                    page_index=page.page_index,
                    table=item,
                    config=active_config,
                )
                warnings.extend(table_warnings)
                table_count += 1

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(output))
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_OUTPUT_LOCKED,
            f"Output file is locked or not writable: {output.name}",
            hint="Close the file in Word and retry, or choose another output path.",
            context={"output": output.name},
            cause=exc,
        ) from exc

    return DocxRenderResult(
        output_path=output,
        paragraph_count=paragraph_count,
        table_count=table_count,
        warnings=warnings,
    )


def _ordered_page_items(page: PageIR) -> list[_PageItem]:
    blocks = [block for block in page.blocks if block.text.strip()]
    tables = [table for table in page.tables if table.n_rows > 0 and table.n_cols > 0]
    if not blocks and not tables:
        return []

    all_have_bbox = all(block.bbox is not None for block in blocks) and all(
        table.bbox is not None for table in tables
    )
    if all_have_bbox:
        keyed_items: list[tuple[tuple[float, float, int, int, int], _PageItem]] = []
        for index, block in enumerate(blocks):
            if block.bbox is None:
                continue
            bbox = block.bbox
            keyed_items.append(
                ((bbox[1], bbox[0], block.reading_order, 0, index), ("block", block))
            )
        for index, table in enumerate(tables):
            if table.bbox is None:
                continue
            bbox = table.bbox
            keyed_items.append(((bbox[1], bbox[0], 0, 1, index), ("table", table)))
        keyed_items.sort(key=lambda entry: entry[0])
        return [item for _, item in keyed_items]

    ordered_blocks = sorted(
        enumerate(blocks),
        key=lambda pair: (
            pair[1].reading_order,
            _bbox_y(pair[1].bbox),
            _bbox_x(pair[1].bbox),
            pair[0],
        ),
    )
    ordered_tables = sorted(
        enumerate(tables),
        key=lambda pair: (
            _bbox_y(pair[1].bbox),
            _bbox_x(pair[1].bbox),
            pair[0],
        ),
    )
    return [
        *[("block", block) for _, block in ordered_blocks],
        *[("table", table) for _, table in ordered_tables],
    ]


def _bbox_x(bbox: tuple[float, float, float, float] | None) -> float:
    return math.inf if bbox is None else bbox[0]


def _bbox_y(bbox: tuple[float, float, float, float] | None) -> float:
    return math.inf if bbox is None else bbox[1]


def _configure_default_fonts(document: Document) -> None:
    for style_name in _STYLE_NAMES:
        try:
            style = document.styles[style_name]
        except KeyError:
            continue
        style.font.name = KOREAN_FONT_NAME
        style.element.get_or_add_rPr().get_or_add_rFonts().set(
            qn("w:eastAsia"),
            KOREAN_FONT_NAME,
        )


def _render_block(document: Document, block: TextBlock) -> None:
    style_name = _ROLE_STYLES.get(block.role, "Normal")
    try:
        paragraph = document.add_paragraph(style=style_name)
    except KeyError:
        paragraph = document.add_paragraph()
    _append_styled_run(paragraph, block.text)


def _append_styled_run(paragraph: Paragraph, text: str, *, bold: bool = False) -> Run:
    run = paragraph.add_run(text)
    run.font.name = KOREAN_FONT_NAME
    run._element.get_or_add_rPr().get_or_add_rFonts().set(
        qn("w:eastAsia"),
        KOREAN_FONT_NAME,
    )
    if bold:
        run.bold = True
    return run


def _render_table(
    document: Document,
    *,
    page_index: int,
    table: TableIR,
    config: RunConfig,
) -> list[WarningItem]:
    normalized = normalize_table(table, page_index=page_index)
    norm_table = normalized.table
    warnings = list(normalized.warnings)

    # Only grids proven non-overlapping by OccupancyGrid may reach DOCX merges.
    grid = OccupancyGrid(norm_table.n_rows, norm_table.n_cols)
    for owner, cell in enumerate(norm_table.cells):
        if not grid.place(owner, cell.row, cell.col, cell.row_span, cell.col_span):
            raise AppError(
                ErrorCode.E_SCHEMA_INVALID,
                f"Table {table.table_id!r} still has overlapping cells after normalization",
                context={"table_id": table.table_id, "row": cell.row, "col": cell.col},
            )

    doc_table = document.add_table(rows=norm_table.n_rows, cols=norm_table.n_cols)
    doc_table.style = "Table Grid"

    for cell in norm_table.cells:
        if cell.row_span > 1 or cell.col_span > 1:
            try:
                doc_table.cell(cell.row, cell.col).merge(
                    doc_table.cell(
                        cell.row + cell.row_span - 1,
                        cell.col + cell.col_span - 1,
                    )
                )
            except Exception as exc:
                raise AppError(
                    ErrorCode.E_SCHEMA_INVALID,
                    f"Failed to merge cells in table {table.table_id!r}",
                    context={
                        "table_id": table.table_id,
                        "row": cell.row,
                        "col": cell.col,
                        "row_span": cell.row_span,
                        "col_span": cell.col_span,
                    },
                    cause=exc,
                ) from exc

    for cell in norm_table.cells:
        target = doc_table.cell(cell.row, cell.col)
        value = resolve_cell_value(
            cell,
            preserve_raw=config.preserve_raw,
            safe_formulas=config.safe_formulas,
        )
        text = "" if value is None else str(value)
        _append_styled_run(
            target.paragraphs[0],
            text,
            bold=cell.row < norm_table.header_rows,
        )

    return warnings
