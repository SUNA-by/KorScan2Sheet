from __future__ import annotations

from korscan2sheet.ir import TableCell, TableIR
from korscan2sheet.postprocess.tables import (
    MERGE_CONFLICT_CODE,
    OccupancyGrid,
    normalize_table,
)


def _cell(
    row: int,
    col: int,
    text: str,
    row_span: int = 1,
    col_span: int = 1,
) -> TableCell:
    return TableCell(
        row=row,
        col=col,
        row_span=row_span,
        col_span=col_span,
        raw_text=text,
    )


def _table(n_rows: int, n_cols: int, cells: list[TableCell]) -> TableIR:
    return TableIR(table_id="t1", n_rows=n_rows, n_cols=n_cols, cells=cells)


def _geometry(table: TableIR) -> list[tuple[int, int, int, int]]:
    return [(c.row, c.col, c.row_span, c.col_span) for c in table.cells]


def _assert_non_overlapping(table: TableIR) -> None:
    grid = OccupancyGrid(table.n_rows, table.n_cols)
    for index, cell in enumerate(table.cells):
        assert grid.place(index, cell.row, cell.col, cell.row_span, cell.col_span)


def test_occupancy_grid_prevents_overwrite() -> None:
    grid = OccupancyGrid(2, 2)
    assert grid.is_free(0, 0, 2, 2) is True
    assert grid.place(owner=0, row=0, col=0, row_span=2, col_span=2) is True
    assert grid.is_free(1, 1) is False
    assert grid.place(owner=1, row=0, col=0, row_span=1, col_span=1) is False
    assert grid.owner_at(1, 1) == 0
    assert grid.owner_at(5, 5) is None


def test_single_cell_unchanged() -> None:
    result = normalize_table(_table(1, 1, [_cell(0, 0, "A")]))
    assert result.warnings == []
    assert _geometry(result.table) == [(0, 0, 1, 1)]
    _assert_non_overlapping(result.table)


def test_horizontal_merge_unchanged() -> None:
    table = _table(1, 3, [_cell(0, 0, "A", col_span=2), _cell(0, 2, "B")])
    result = normalize_table(table)
    assert result.warnings == []
    assert _geometry(result.table) == [(0, 0, 1, 2), (0, 2, 1, 1)]
    _assert_non_overlapping(result.table)


def test_vertical_merge_unchanged() -> None:
    table = _table(
        2,
        2,
        [
            _cell(0, 0, "A", row_span=2),
            _cell(0, 1, "B"),
            _cell(1, 1, "C"),
        ],
    )
    result = normalize_table(table)
    assert result.warnings == []
    assert _geometry(result.table) == [(0, 0, 2, 1), (0, 1, 1, 1), (1, 1, 1, 1)]
    _assert_non_overlapping(result.table)


def test_2x2_merge_unchanged() -> None:
    table = _table(
        3,
        3,
        [
            _cell(0, 0, "MERGED", row_span=2, col_span=2),
            _cell(0, 2, "B"),
            _cell(2, 0, "C", col_span=3),
        ],
    )
    result = normalize_table(table)
    assert result.warnings == []
    assert _geometry(result.table) == [(0, 0, 2, 2), (0, 2, 1, 1), (2, 0, 1, 3)]
    _assert_non_overlapping(result.table)


def test_overlapping_merge_shrinks_without_overwrite_and_warns() -> None:
    table = _table(
        1,
        3,
        [_cell(0, 0, "A", col_span=2), _cell(0, 1, "B", col_span=2)],
    )
    result = normalize_table(table, page_index=2)
    assert _geometry(result.table) == [(0, 0, 1, 2), (0, 2, 1, 1)]
    assert [c.raw_text for c in result.table.cells] == ["A", "B"]
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code == MERGE_CONFLICT_CODE
    assert warning.code == "W_MERGE_CONFLICT"
    assert warning.page_index == 2
    assert warning.context["action"] == "shrunk"
    assert "overlap" in warning.context["reasons"]
    _assert_non_overlapping(result.table)


def test_overlapping_merge_can_split_into_free_fragments() -> None:
    table = _table(
        1,
        3,
        [_cell(0, 1, "A"), _cell(0, 0, "B", col_span=3)],
    )
    result = normalize_table(table)
    assert _geometry(result.table) == [(0, 1, 1, 1), (0, 0, 1, 1), (0, 2, 1, 1)]
    assert [c.raw_text for c in result.table.cells] == ["A", "B", "B"]
    assert len(result.warnings) == 1
    assert result.warnings[0].code == "W_MERGE_CONFLICT"
    assert result.warnings[0].context["action"] == "split"
    _assert_non_overlapping(result.table)


def test_fully_covered_cell_is_dropped_with_warning() -> None:
    table = _table(1, 2, [_cell(0, 0, "A", col_span=2), _cell(0, 1, "B")])
    result = normalize_table(table)
    assert _geometry(result.table) == [(0, 0, 1, 2)]
    assert len(result.warnings) == 1
    assert result.warnings[0].code == "W_MERGE_CONFLICT"
    assert result.warnings[0].context["action"] == "dropped"
    _assert_non_overlapping(result.table)


def test_out_of_range_span_is_clipped_with_warning() -> None:
    # Bypass IR validation to simulate raw adapter cells reaching normalization.
    table = TableIR.model_construct(
        table_id="t1",
        n_rows=2,
        n_cols=2,
        cells=[_cell(1, 1, "overflow", row_span=3, col_span=2)],
    )
    result = normalize_table(table)
    assert _geometry(result.table) == [(1, 1, 1, 1)]
    assert result.table.cells[0].raw_text == "overflow"
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code == "W_MERGE_CONFLICT"
    assert warning.context["action"] == "shrunk"
    assert "out_of_bounds" in warning.context["reasons"]


def test_cell_starting_outside_table_is_dropped_with_warning() -> None:
    table = TableIR.model_construct(
        table_id="t1",
        n_rows=2,
        n_cols=2,
        cells=[_cell(5, 0, "outside")],
    )
    result = normalize_table(table)
    assert result.table.cells == []
    assert len(result.warnings) == 1
    assert result.warnings[0].code == "W_MERGE_CONFLICT"
    assert result.warnings[0].context["action"] == "dropped"


def test_empty_table_is_safe() -> None:
    empty = _table(0, 0, [])
    result = normalize_table(empty)
    assert result.table.cells == []
    assert result.warnings == []

    no_cells = _table(2, 2, [])
    result2 = normalize_table(no_cells)
    assert result2.table.cells == []
    assert result2.warnings == []
