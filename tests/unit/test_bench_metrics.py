from __future__ import annotations

import pytest

from korscan2sheet.bench.metrics import (
    LatencySummary,
    TableCellF1Result,
    compute_cer,
    compute_merge_accuracy,
    compute_table_cell_f1,
    summarize_latencies,
)
from korscan2sheet.ir import TableCell, TableIR


def _cell(
    row: int,
    col: int,
    text: str,
    *,
    row_span: int = 1,
    col_span: int = 1,
    normalized_text: str | None = None,
) -> TableCell:
    return TableCell(
        row=row,
        col=col,
        row_span=row_span,
        col_span=col_span,
        raw_text=text,
        normalized_text=text if normalized_text is None else normalized_text,
    )


def _table(cells: list[TableCell], *, n_rows: int, n_cols: int, table_id: str = "t1") -> TableIR:
    return TableIR(table_id=table_id, n_rows=n_rows, n_cols=n_cols, cells=cells)


def test_compute_cer_exact_match_is_zero() -> None:
    assert compute_cer("가상 거래명세서", "가상 거래명세서") == 0.0
    assert compute_cer("", "") == 0.0
    assert compute_cer("abc", "abc", normalize_ws=False) == 0.0


def test_compute_cer_counts_levenshtein_edits() -> None:
    assert compute_cer("가나다", "가나마") == pytest.approx(1 / 3)
    assert compute_cer("가나다라", "가나") == pytest.approx(0.5)
    assert compute_cer("가나", "가나다라") == pytest.approx(1.0)
    assert compute_cer("가나다", "가나다라마") == pytest.approx(2 / 3)


def test_compute_cer_whitespace_normalization() -> None:
    reference = "가나다\n\n라마바"
    hypothesis = "  가나다   라마바 "
    assert compute_cer(reference, hypothesis) == 0.0
    assert compute_cer(reference, hypothesis, normalize_ws=False) > 0.0
    assert compute_cer("가나다 라마바", "가나다라마바") == pytest.approx(1 / 7)


def test_compute_cer_empty_edges() -> None:
    assert compute_cer("", "가상") == 1.0
    assert compute_cer("가상", "") == 1.0
    assert compute_cer("", "   ") == 0.0
    assert compute_cer("", "   ", normalize_ws=False) == 1.0


def test_table_cell_f1_exact_match() -> None:
    reference = [_table([_cell(0, 0, "가상"), _cell(0, 1, "품목")], n_rows=1, n_cols=2)]
    prediction = [_table([_cell(0, 0, "가상"), _cell(0, 1, "품목")], n_rows=1, n_cols=2)]

    result = compute_table_cell_f1(reference, prediction)

    assert result == TableCellF1Result(
        precision=1.0,
        recall=1.0,
        f1=1.0,
        matched=2,
        gt_cells=2,
        pred_cells=2,
    )
    assert result.to_dict()["f1"] == 1.0


def test_table_cell_f1_partial_match() -> None:
    reference = [_table([_cell(0, 0, "가상"), _cell(0, 1, "품목")], n_rows=1, n_cols=2)]
    prediction = [_table([_cell(0, 0, "가상"), _cell(0, 1, "다름")], n_rows=1, n_cols=2)]

    result = compute_table_cell_f1(reference, prediction)

    assert result.matched == 1
    assert result.gt_cells == 2
    assert result.pred_cells == 2
    assert result.precision == pytest.approx(0.5)
    assert result.recall == pytest.approx(0.5)
    assert result.f1 == pytest.approx(0.5)


def test_table_cell_f1_counts_span_and_text_mismatches() -> None:
    reference = [_table([_cell(0, 0, "병합", col_span=2)], n_rows=1, n_cols=2)]
    split_prediction = [_table([_cell(0, 0, "병합"), _cell(0, 1, "나뉨")], n_rows=1, n_cols=2)]
    empty_prediction: list[TableIR] = []

    split_result = compute_table_cell_f1(reference, split_prediction)
    assert split_result.matched == 0
    assert split_result.precision == 0.0
    assert split_result.recall == 0.0
    assert split_result.f1 == 0.0

    missing_result = compute_table_cell_f1(reference, empty_prediction)
    assert missing_result.matched == 0
    assert missing_result.f1 == 0.0

    text_result = compute_table_cell_f1(
        [_table([_cell(0, 0, "가상")], n_rows=1, n_cols=1)],
        [_table([_cell(0, 0, "가상정산")], n_rows=1, n_cols=1)],
    )
    assert text_result.f1 == 0.0


def test_table_cell_f1_normalizes_whitespace_in_cell_text() -> None:
    reference = [
        _table(
            [_cell(0, 0, "가상  품목\nA", normalized_text="")],
            n_rows=1,
            n_cols=1,
        )
    ]
    prediction = [_table([_cell(0, 0, "가상 품목 A")], n_rows=1, n_cols=1)]

    result = compute_table_cell_f1(reference, prediction)

    assert result.matched == 1
    assert result.f1 == 1.0


def test_table_cell_f1_empty_and_extra_tables() -> None:
    both_empty = compute_table_cell_f1([], [])
    assert both_empty.precision == 1.0
    assert both_empty.recall == 1.0
    assert both_empty.f1 == 1.0
    assert both_empty.gt_cells == 0
    assert both_empty.pred_cells == 0

    extra_prediction = compute_table_cell_f1(
        [],
        [_table([_cell(0, 0, "가상")], n_rows=1, n_cols=1)],
    )
    assert extra_prediction.f1 == 0.0

    reference = [
        _table([_cell(0, 0, "A")], n_rows=1, n_cols=1, table_id="t1"),
        _table([_cell(0, 0, "B")], n_rows=1, n_cols=1, table_id="t2"),
    ]
    prediction = [_table([_cell(0, 0, "A")], n_rows=1, n_cols=1, table_id="t1")]
    partial = compute_table_cell_f1(reference, prediction)
    assert partial.matched == 1
    assert partial.gt_cells == 2
    assert partial.pred_cells == 1
    assert partial.precision == pytest.approx(1.0)
    assert partial.recall == pytest.approx(0.5)
    assert partial.f1 == pytest.approx(2 / 3)


def _merged_tables() -> tuple[TableIR, TableIR]:
    base_cells = [
        _cell(0, 0, "헤더", col_span=2),
        _cell(0, 2, "c"),
        _cell(1, 0, "a"),
        _cell(1, 1, "세로", row_span=2),
        _cell(1, 2, "b"),
        _cell(2, 2, "d"),
    ]
    other_cells = [
        _cell(0, 0, "헤더", col_span=2),
        _cell(0, 2, "c"),
        _cell(1, 0, "a"),
        _cell(1, 1, "세로", row_span=2),
        _cell(1, 2, "b"),
        _cell(2, 2, "d"),
    ]
    return (
        _table(base_cells, n_rows=3, n_cols=3, table_id="gt"),
        _table(other_cells, n_rows=3, n_cols=3, table_id="pred"),
    )


def test_merge_accuracy_exact_and_partial() -> None:
    gt, pred = _merged_tables()
    assert compute_merge_accuracy([gt], [pred]) == 1.0

    missing_vertical = _table(
        [
            _cell(0, 0, "헤더", col_span=2),
            _cell(0, 2, "c"),
            _cell(1, 0, "a"),
            _cell(1, 1, "세로"),
            _cell(1, 2, "b"),
            _cell(2, 2, "d"),
        ],
        n_rows=3,
        n_cols=3,
    )
    assert compute_merge_accuracy([gt], [missing_vertical]) == pytest.approx(0.5)

    extra_merge = _table(
        [
            _cell(0, 0, "헤더", col_span=2),
            _cell(0, 2, "c"),
            _cell(1, 0, "a"),
            _cell(1, 1, "세로", row_span=2),
            _cell(1, 2, "b"),
            _cell(2, 0, "거짓", col_span=2),
            _cell(2, 2, "d"),
        ],
        n_rows=3,
        n_cols=3,
    )
    assert compute_merge_accuracy([gt], [extra_merge]) == pytest.approx(2 / 3)


def test_merge_accuracy_no_merges_and_disjoint_regions() -> None:
    plain = _table([_cell(0, 0, "A"), _cell(0, 1, "B")], n_rows=1, n_cols=2)
    assert compute_merge_accuracy([plain], [plain]) == 1.0
    assert compute_merge_accuracy([], []) == 1.0

    gt = _table([_cell(0, 0, "A", col_span=2)], n_rows=1, n_cols=2)
    pred = _table([_cell(0, 1, "B", col_span=2)], n_rows=2, n_cols=3)
    assert compute_merge_accuracy([gt], [pred]) == 0.0
    assert compute_merge_accuracy([gt], [plain]) == 0.0


def test_summarize_latencies_p50_p95_and_mean() -> None:
    summary = summarize_latencies([40.0, 10.0, 30.0, 20.0])

    assert summary == LatencySummary(count=4, p50=25.0, p95=38.5, mean=25.0)
    assert summary.to_dict() == {"count": 4, "p50": 25.0, "p95": 38.5, "mean": 25.0}


def test_summarize_latencies_single_and_empty() -> None:
    single = summarize_latencies([12.5])
    assert single == LatencySummary(count=1, p50=12.5, p95=12.5, mean=12.5)

    empty = summarize_latencies([])
    assert empty == LatencySummary(count=0, p50=0.0, p95=0.0, mean=0.0)
