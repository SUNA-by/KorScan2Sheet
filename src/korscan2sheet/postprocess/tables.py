from __future__ import annotations

from dataclasses import dataclass

from korscan2sheet.ir import TableCell, TableIR, WarningItem

MERGE_CONFLICT_CODE = "W_MERGE_CONFLICT"

__all__ = ["MERGE_CONFLICT_CODE", "NormalizedTable", "OccupancyGrid", "normalize_table"]


class OccupancyGrid:
    """0-based ownership matrix for a table grid.

    Every slot records at most one owning cell. Renderers only trust tables that
    passed through this grid so merged ranges can never overlap.
    """

    def __init__(self, n_rows: int, n_cols: int) -> None:
        if n_rows < 0 or n_cols < 0:
            raise ValueError("table dimensions must be non-negative")
        self.n_rows = n_rows
        self.n_cols = n_cols
        self._owners: list[list[int | None]] = [[None] * n_cols for _ in range(n_rows)]

    def in_bounds(self, row: int, col: int, row_span: int = 1, col_span: int = 1) -> bool:
        if row < 0 or col < 0 or row_span < 1 or col_span < 1:
            return False
        return row + row_span <= self.n_rows and col + col_span <= self.n_cols

    def owner_at(self, row: int, col: int) -> int | None:
        if row < 0 or col < 0 or row >= self.n_rows or col >= self.n_cols:
            return None
        return self._owners[row][col]

    def is_free(self, row: int, col: int, row_span: int = 1, col_span: int = 1) -> bool:
        if not self.in_bounds(row, col, row_span, col_span):
            return False
        for r in range(row, row + row_span):
            for c in range(col, col + col_span):
                if self._owners[r][c] is not None:
                    return False
        return True

    def place(
        self,
        owner: int,
        row: int,
        col: int,
        row_span: int = 1,
        col_span: int = 1,
    ) -> bool:
        """Mark a rectangle as owned by ``owner`` without overwriting anything."""
        if not self.is_free(row, col, row_span, col_span):
            return False
        for r in range(row, row + row_span):
            for c in range(col, col + col_span):
                self._owners[r][c] = owner
        return True


@dataclass(frozen=True)
class NormalizedTable:
    table: TableIR
    warnings: list[WarningItem]


def normalize_table(
    table: TableIR,
    *,
    page_index: int | None = None,
) -> NormalizedTable:
    """Normalize table cells into a non-overlapping grid.

    Cells are processed in input order. Existing placements are never overwritten;
    a conflicting cell's in-bounds free area is shrunk/split into fragments and a
    ``W_MERGE_CONFLICT`` warning records the original geometry.
    """
    n_rows = max(0, table.n_rows)
    n_cols = max(0, table.n_cols)
    grid = OccupancyGrid(n_rows, n_cols)
    normalized_cells: list[TableCell] = []
    warnings: list[WarningItem] = []

    for cell_index, cell in enumerate(table.cells):
        if (
            n_rows == 0
            or n_cols == 0
            or cell.row < 0
            or cell.col < 0
            or cell.row >= n_rows
            or cell.col >= n_cols
            or cell.row_span < 1
            or cell.col_span < 1
        ):
            warnings.append(
                _build_conflict_warning(
                    table_id=table.table_id,
                    cell_index=cell_index,
                    cell=cell,
                    resolved_rects=[],
                    bounds_clipped=True,
                    overlap_resolved=False,
                    n_rows=n_rows,
                    n_cols=n_cols,
                    page_index=page_index,
                )
            )
            continue

        clipped_row_span = min(cell.row_span, n_rows - cell.row)
        clipped_col_span = min(cell.col_span, n_cols - cell.col)
        rects = _free_rectangles(
            grid,
            top=cell.row,
            left=cell.col,
            height=clipped_row_span,
            width=clipped_col_span,
        )

        for row, col, row_span, col_span in rects:
            placed = grid.place(cell_index, row, col, row_span, col_span)
            if not placed:  # Defensive: _free_rectangles only returns free slots.
                continue
            normalized_cells.append(
                cell.model_copy(
                    update={
                        "row": row,
                        "col": col,
                        "row_span": row_span,
                        "col_span": col_span,
                    }
                )
            )

        original_rect = (cell.row, cell.col, cell.row_span, cell.col_span)
        clipped_rect = (cell.row, cell.col, clipped_row_span, clipped_col_span)
        if rects != [original_rect]:
            warnings.append(
                _build_conflict_warning(
                    table_id=table.table_id,
                    cell_index=cell_index,
                    cell=cell,
                    resolved_rects=rects,
                    bounds_clipped=clipped_rect != original_rect,
                    overlap_resolved=rects != [clipped_rect],
                    n_rows=n_rows,
                    n_cols=n_cols,
                    page_index=page_index,
                )
            )

    normalized = table.model_copy(update={"cells": normalized_cells})
    return NormalizedTable(table=normalized, warnings=warnings)


def _free_rectangles(
    grid: OccupancyGrid,
    *,
    top: int,
    left: int,
    height: int,
    width: int,
) -> list[tuple[int, int, int, int]]:
    """Greedily decompose free slots in a rectangle into non-overlapping rects.

    Deterministic scan order (top-left to bottom-right) keeps conflict resolution
    reproducible across runs and platforms.
    """
    if height <= 0 or width <= 0:
        return []
    covered = [[False] * width for _ in range(height)]
    rects: list[tuple[int, int, int, int]] = []

    for r in range(height):
        for c in range(width):
            if covered[r][c] or not grid.is_free(top + r, left + c):
                continue
            span_w = 1
            while (
                c + span_w < width
                and not covered[r][c + span_w]
                and grid.is_free(top + r, left + c + span_w)
            ):
                span_w += 1
            span_h = 1
            while r + span_h < height:
                row_ok = True
                for cc in range(c, c + span_w):
                    if covered[r + span_h][cc] or not grid.is_free(top + r + span_h, left + cc):
                        row_ok = False
                        break
                if not row_ok:
                    break
                span_h += 1
            for rr in range(r, r + span_h):
                for cc in range(c, c + span_w):
                    covered[rr][cc] = True
            rects.append((top + r, left + c, span_h, span_w))
    return rects


def _build_conflict_warning(
    *,
    table_id: str,
    cell_index: int,
    cell: TableCell,
    resolved_rects: list[tuple[int, int, int, int]],
    bounds_clipped: bool,
    overlap_resolved: bool,
    n_rows: int,
    n_cols: int,
    page_index: int | None,
) -> WarningItem:
    if not resolved_rects:
        action = "dropped"
    elif len(resolved_rects) == 1:
        action = "shrunk"
    else:
        action = "split"

    reasons: list[str] = []
    if bounds_clipped:
        reasons.append("out_of_bounds")
    if overlap_resolved:
        reasons.append("overlap")
    if not reasons:
        reasons.append("merge_conflict")

    message = (
        f"Merge conflict in table {table_id!r}: cell ({cell.row},{cell.col}) "
        f"span {cell.row_span}x{cell.col_span} resolved as {action}"
    )
    context: dict[str, object] = {
        "table_id": table_id,
        "cell_index": cell_index,
        "row": cell.row,
        "col": cell.col,
        "row_span": cell.row_span,
        "col_span": cell.col_span,
        "raw_text": cell.raw_text,
        "resolved_rects": [
            {"row": r, "col": c, "row_span": rs, "col_span": cs} for r, c, rs, cs in resolved_rects
        ],
        "action": action,
        "reasons": reasons,
        "table_n_rows": n_rows,
        "table_n_cols": n_cols,
    }
    return WarningItem(
        code=MERGE_CONFLICT_CODE,
        message=message,
        page_index=page_index,
        severity="warn",
        context=context,
    )
