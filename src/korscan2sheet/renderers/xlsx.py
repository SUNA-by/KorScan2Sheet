from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from openpyxl import Workbook
from openpyxl.cell.cell import Cell
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from korscan2sheet.config import RunConfig
from korscan2sheet.core.security import escape_formula_cell
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import DocumentIR, TableIR, TextBlock, WarningItem
from korscan2sheet.postprocess.tables import OccupancyGrid, normalize_table
from korscan2sheet.renderers._common import CellValue, resolve_cell_value

__all__ = [
    "KOREAN_FONT_NAME",
    "LOW_CONFIDENCE_FILL",
    "XlsxRenderResult",
    "render_xlsx",
    "sanitize_sheet_name",
]

KOREAN_FONT_NAME = "Malgun Gothic"
LOW_CONFIDENCE_FILL = "FFF2CC"
MIN_COLUMN_WIDTH = 8
MAX_COLUMN_WIDTH = 60
MAX_SHEET_NAME_LENGTH = 31

# Excel rejects these characters in sheet names; control chars are not allowed either.
_INVALID_SHEET_CHARS_RE = re.compile(r"[\[\]:*?/\\]")

SheetMode = Literal["per_table", "per_page", "single"]


@dataclass(frozen=True)
class XlsxRenderResult:
    output_path: Path
    sheet_count: int
    warnings: list[WarningItem]


@dataclass(frozen=True)
class _SheetPlan:
    raw_name: str
    fallback: str
    tables: tuple[tuple[int, TableIR], ...] = ()
    blocks: tuple[TextBlock, ...] = ()
    interleave: bool = False


def sanitize_sheet_name(raw_name: str, *, fallback: str = "Sheet") -> str:
    """Replace Excel-forbidden characters and trim to the 31-char limit."""
    name = _INVALID_SHEET_CHARS_RE.sub("_", raw_name)
    name = "".join(ch for ch in name if unicodedata.category(ch) not in {"Cc", "Cf"})
    # Excel also forbids names that begin or end with an apostrophe.
    name = name.strip().strip("'").strip()
    if not name:
        name = fallback
    return name[:MAX_SHEET_NAME_LENGTH]


class _SheetNameAllocator:
    """Case-insensitive unique sheet naming with ``_2``, ``_3`` suffixes."""

    def __init__(self) -> None:
        self._used: set[str] = set()

    def allocate(self, raw_name: str, *, fallback: str) -> str:
        base = sanitize_sheet_name(raw_name, fallback=fallback)
        candidate = base
        suffix_index = 1
        while candidate.casefold() in self._used:
            suffix_index += 1
            suffix = f"_{suffix_index}"
            candidate = base[: MAX_SHEET_NAME_LENGTH - len(suffix)] + suffix
        self._used.add(candidate.casefold())
        return candidate


def render_xlsx(document: DocumentIR, output_path: Path, *, config: RunConfig) -> XlsxRenderResult:
    """Render normalized document tables (and fallback text) to an XLSX workbook."""
    output = Path(output_path)
    if config.sheet_mode not in {"per_table", "per_page", "single"}:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Unsupported sheet mode: {config.sheet_mode}",
            hint="Use per_table, per_page, or single",
            context={"sheet_mode": config.sheet_mode},
        )

    plans = _build_sheet_plans(document, config.sheet_mode)
    if not plans:
        raise AppError(
            ErrorCode.E_EMPTY_OUTPUT,
            "Document has no tables or text blocks to render to XLSX",
            context={"input": document.source_path_name},
        )

    workbook = Workbook()
    default_sheet = workbook.active
    allocator = _SheetNameAllocator()
    warnings: list[WarningItem] = []

    for index, plan in enumerate(plans):
        sheet_name = allocator.allocate(plan.raw_name, fallback=plan.fallback)
        if index == 0 and default_sheet is not None:
            ws: Worksheet = default_sheet
            ws.title = sheet_name
        else:
            ws = workbook.create_sheet(title=sheet_name)
        warnings.extend(_write_plan(ws, plan, config=config))

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        workbook.save(output)
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_OUTPUT_LOCKED,
            f"Output file is locked or not writable: {output.name}",
            hint="Close the file in Excel and retry, or choose another output path.",
            context={"output": output.name},
            cause=exc,
        ) from exc

    return XlsxRenderResult(
        output_path=output,
        sheet_count=len(workbook.sheetnames),
        warnings=warnings,
    )


def _build_sheet_plans(document: DocumentIR, sheet_mode: str) -> list[_SheetPlan]:
    plans: list[_SheetPlan] = []
    all_tables: list[tuple[int, TableIR]] = []
    all_blocks: list[TextBlock] = []

    for page in document.pages:
        page_tables = [
            (page.page_index, table)
            for table in page.tables
            if table.n_rows > 0 and table.n_cols > 0
        ]
        all_tables.extend(page_tables)
        all_blocks.extend(page.blocks)

        if sheet_mode == "per_table":
            for local_index, (page_index, table) in enumerate(page_tables):
                plans.append(
                    _SheetPlan(
                        raw_name=table.table_id,
                        fallback=f"P{page_index + 1}_T{local_index + 1}",
                        tables=((page_index, table),),
                    )
                )
        elif sheet_mode == "per_page" and (page_tables or page.blocks):
            page_tables_only = [table for _, table in page_tables]
            page_blocks = tuple(
                block
                for block in page.blocks
                if not _block_covered_by_tables(block, page_tables_only)
            )
            plans.append(
                _SheetPlan(
                    raw_name=f"Page {page.page_index + 1}",
                    fallback=f"Page{page.page_index + 1}",
                    tables=tuple(page_tables),
                    blocks=page_blocks,
                    interleave=True,
                )
            )

    if sheet_mode == "single" and (all_tables or all_blocks):
        plans.append(
            _SheetPlan(
                raw_name="All",
                fallback="All",
                tables=tuple(all_tables),
                blocks=tuple(all_blocks) if not all_tables else (),
            )
        )

    # per_table mode still needs somewhere to put a text-only document.
    if sheet_mode == "per_table" and not plans and all_blocks:
        plans.append(_SheetPlan(raw_name="Text", fallback="Text", blocks=tuple(all_blocks)))

    return plans


def _write_plan(ws: Worksheet, plan: _SheetPlan, *, config: RunConfig) -> list[WarningItem]:
    warnings: list[WarningItem] = []
    widths: dict[int, int] = {}
    row = 1

    if plan.interleave and plan.blocks and plan.tables and _plan_has_consistent_bboxes(plan):
        return _write_interleaved_plan(ws, plan, config=config)

    if plan.blocks:
        row = _write_blocks_at(ws, plan.blocks, start_row=row, config=config, widths=widths)
        if plan.tables:
            row += 1

    for page_index, table in plan.tables:
        next_row, table_warnings = _write_table_at(
            ws,
            table,
            page_index=page_index,
            start_row=row,
            config=config,
            widths=widths,
        )
        warnings.extend(table_warnings)
        row = next_row + 1

    _apply_widths(ws, widths)
    return warnings


def _write_interleaved_plan(
    ws: Worksheet,
    plan: _SheetPlan,
    *,
    config: RunConfig,
) -> list[WarningItem]:
    """Lay out per-page blocks and tables in visual top-to-bottom order."""
    warnings: list[WarningItem] = []
    widths: dict[int, int] = {}
    widths.setdefault(1, 0)
    entries: list[tuple[float, float, int, int, TextBlock | TableIR, int | None]] = []
    for index, block in enumerate(plan.blocks):
        assert block.bbox is not None
        entries.append((block.bbox[1], block.bbox[0], 0, index, block, None))
    for index, (page_index, table) in enumerate(plan.tables):
        assert table.bbox is not None
        entries.append((table.bbox[1], table.bbox[0], 1, index, table, page_index))
    entries.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))

    row = 1
    for _y, _x, _kind, _index, item, entry_page in entries:
        if isinstance(item, TextBlock):
            row = _write_block_at(ws, item, row=row, config=config, widths=widths)
            continue
        assert entry_page is not None
        next_row, table_warnings = _write_table_at(
            ws,
            item,
            page_index=entry_page,
            start_row=row,
            config=config,
            widths=widths,
        )
        warnings.extend(table_warnings)
        # One blank row separates consecutive tables and any following text block.
        row = next_row + 1

    _apply_widths(ws, widths)
    return warnings


def _plan_has_consistent_bboxes(plan: _SheetPlan) -> bool:
    return all(block.bbox is not None for block in plan.blocks) and all(
        table.bbox is not None for _, table in plan.tables
    )


def _block_covered_by_tables(block: TextBlock, tables: list[TableIR]) -> bool:
    bbox = block.bbox
    if bbox is None:
        return False
    center_x = (bbox[0] + bbox[2]) / 2.0
    center_y = (bbox[1] + bbox[3]) / 2.0
    for table in tables:
        table_bbox = table.bbox
        if table_bbox is None:
            continue
        if (
            table_bbox[0] <= center_x <= table_bbox[2]
            and table_bbox[1] <= center_y <= table_bbox[3]
        ):
            return True
    return False


def _write_block_at(
    ws: Worksheet,
    block: TextBlock,
    *,
    row: int,
    config: RunConfig,
    widths: dict[int, int],
) -> int:
    widths.setdefault(1, 0)
    value = escape_formula_cell(block.text, safe_formulas=config.safe_formulas)
    target = ws.cell(row=row, column=1)
    target.value = value
    target.font = Font(name=KOREAN_FONT_NAME, size=10, bold=block.role == "heading")
    widths[1] = max(widths[1], _display_width(value) + 2)
    return row + 1


def _write_blocks_at(
    ws: Worksheet,
    blocks: tuple[TextBlock, ...],
    *,
    start_row: int,
    config: RunConfig,
    widths: dict[int, int],
) -> int:
    row = start_row
    for block in blocks:
        row = _write_block_at(ws, block, row=row, config=config, widths=widths)
    return row


def _write_table_at(
    ws: Worksheet,
    table: TableIR,
    *,
    page_index: int,
    start_row: int,
    config: RunConfig,
    widths: dict[int, int],
) -> tuple[int, list[WarningItem]]:
    normalized = normalize_table(table, page_index=page_index)
    norm_table = normalized.table
    warnings = list(normalized.warnings)

    for col_offset in range(norm_table.n_cols):
        widths.setdefault(col_offset + 1, 0)

    # Only grids proven non-overlapping by OccupancyGrid may reach merge_cells.
    grid = OccupancyGrid(norm_table.n_rows, norm_table.n_cols)
    for owner, cell in enumerate(norm_table.cells):
        if not grid.place(owner, cell.row, cell.col, cell.row_span, cell.col_span):
            raise AppError(
                ErrorCode.E_SCHEMA_INVALID,
                f"Table {table.table_id!r} still has overlapping cells after normalization",
                context={"table_id": table.table_id, "row": cell.row, "col": cell.col},
            )

    for cell in norm_table.cells:
        row = start_row + cell.row
        col = 1 + cell.col
        target = ws.cell(row=row, column=col)
        value: CellValue = resolve_cell_value(
            cell,
            preserve_raw=config.preserve_raw,
            safe_formulas=config.safe_formulas,
        )
        target.value = value
        is_header = cell.row < norm_table.header_rows
        target.font = Font(name=KOREAN_FONT_NAME, size=10, bold=is_header)
        _apply_number_format(target, value, cell.value_type)

        if cell.confidence is not None and cell.confidence < config.conf_threshold:
            target.fill = PatternFill(
                start_color=LOW_CONFIDENCE_FILL,
                end_color=LOW_CONFIDENCE_FILL,
                fill_type="solid",
            )
            target.comment = Comment(
                f"저신뢰 셀: confidence={cell.confidence:.2f} "
                f"< {config.conf_threshold:.2f}\n원문: {cell.raw_text}",
                "KorScan2Sheet",
            )

        widths[col] = max(widths.get(col, 0), _display_width(value) + 2)

        if cell.row_span > 1 or cell.col_span > 1:
            try:
                ws.merge_cells(
                    start_row=row,
                    start_column=col,
                    end_row=row + cell.row_span - 1,
                    end_column=col + cell.col_span - 1,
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

    return start_row + norm_table.n_rows, warnings


def _apply_number_format(target: Cell, value: CellValue, value_type: str) -> None:
    # Percent values are percentage points (ADR-0003); a literal % keeps -3.5 as -3.5.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return
    if value_type == "percent":
        target.number_format = '0.0"%"' if isinstance(value, float) else '0"%"'
    elif isinstance(value, int) or float(value).is_integer():
        target.number_format = "#,##0"
    else:
        target.number_format = "#,##0.##"


def _apply_widths(ws: Worksheet, widths: dict[int, int]) -> None:
    for col, width in widths.items():
        clamped = max(MIN_COLUMN_WIDTH, min(MAX_COLUMN_WIDTH, width))
        ws.column_dimensions[get_column_letter(col)].width = clamped


def _display_width(value: CellValue) -> int:
    if value is None:
        return 0
    lines = str(value).split("\n")
    return max((_text_width(line) for line in lines), default=0)


def _text_width(text: str) -> int:
    # East Asian wide glyphs take roughly two Latin character cells in Excel.
    return sum(2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1 for ch in text)
