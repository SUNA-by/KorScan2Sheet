from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from korscan2sheet.ir import TableCell, TableIR

__all__ = [
    "CellSignature",
    "LatencySummary",
    "TableCellF1Result",
    "compute_cer",
    "compute_merge_accuracy",
    "compute_table_cell_f1",
    "summarize_latencies",
    "table_cell_f1_from_counts",
]

CellSignature = tuple[int, int, int, int, str]


@dataclass(frozen=True)
class TableCellF1Result:
    precision: float
    recall: float
    f1: float
    matched: int
    gt_cells: int
    pred_cells: int

    def to_dict(self) -> dict[str, float | int]:
        return {
            "precision": self.precision,
            "recall": self.recall,
            "f1": self.f1,
            "matched": self.matched,
            "gt_cells": self.gt_cells,
            "pred_cells": self.pred_cells,
        }


@dataclass(frozen=True)
class LatencySummary:
    count: int
    p50: float
    p95: float
    mean: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "count": self.count,
            "p50": self.p50,
            "p95": self.p95,
            "mean": self.mean,
        }


def compute_cer(reference: str, hypothesis: str, normalize_ws: bool = True) -> float:
    """Character error rate via Levenshtein distance divided by reference length.

    Whitespace normalization collapses runs of whitespace to a single space and
    strips both ends. An empty reference with an empty hypothesis scores 0.0;
    an empty reference with any hypothesis text scores 1.0.
    """
    ref = normalize_whitespace(reference) if normalize_ws else reference
    hyp = normalize_whitespace(hypothesis) if normalize_ws else hypothesis
    if not ref:
        return 0.0 if not hyp else 1.0
    return _levenshtein(ref, hyp) / len(ref)


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def compute_table_cell_f1(
    gt_tables: Sequence[TableIR],
    pred_tables: Sequence[TableIR],
) -> TableCellF1Result:
    """Exact-match F1 over ``(row, col, row_span, col_span, normalized_text)``.

    Tables are paired positionally; extra tables on either side count as
    unmatched cells. Text is whitespace-normalized before comparison.
    """
    matched = 0
    gt_total = 0
    pred_total = 0
    for index in range(max(len(gt_tables), len(pred_tables))):
        gt_counter = _cell_counter(gt_tables[index]) if index < len(gt_tables) else Counter()
        pred_counter = _cell_counter(pred_tables[index]) if index < len(pred_tables) else Counter()
        matched += sum((gt_counter & pred_counter).values())
        gt_total += sum(gt_counter.values())
        pred_total += sum(pred_counter.values())
    return table_cell_f1_from_counts(matched, gt_total, pred_total)


def table_cell_f1_from_counts(
    matched: int,
    gt_cells: int,
    pred_cells: int,
) -> TableCellF1Result:
    """Compute precision/recall/F1 from matched and total cell counts.

    When both reference and prediction contain zero cells the sample is
    treated as a perfect match (1.0); otherwise any empty side yields 0.0.
    """
    if gt_cells < 0 or pred_cells < 0 or matched < 0:
        raise ValueError("cell counts must be non-negative")
    if matched > min(gt_cells, pred_cells):
        raise ValueError("matched count cannot exceed gt_cells or pred_cells")
    if gt_cells == 0 and pred_cells == 0:
        return TableCellF1Result(1.0, 1.0, 1.0, 0, 0, 0)
    precision = matched / pred_cells if pred_cells else 0.0
    recall = matched / gt_cells if gt_cells else 0.0
    f1 = 2.0 * precision * recall / (precision + recall) if precision + recall > 0.0 else 0.0
    return TableCellF1Result(precision, recall, f1, matched, gt_cells, pred_cells)


def compute_merge_accuracy(
    gt_tables: Sequence[TableIR],
    pred_tables: Sequence[TableIR],
) -> float:
    """Jaccard agreement of merged cell regions (``row_span > 1`` or ``col_span > 1``).

    A merged region is keyed by ``(table_index, row, col, row_span, col_span)``.
    If neither side contains merged cells the accuracy is 1.0.
    """
    gt_regions = _merged_regions(gt_tables)
    pred_regions = _merged_regions(pred_tables)
    if not gt_regions and not pred_regions:
        return 1.0
    union = gt_regions | pred_regions
    intersection = gt_regions & pred_regions
    return len(intersection) / len(union)


def summarize_latencies(samples_ms: Sequence[float]) -> LatencySummary:
    """Summarize latency samples (milliseconds) with linear-interpolated p50/p95."""
    if not samples_ms:
        return LatencySummary(count=0, p50=0.0, p95=0.0, mean=0.0)
    values = sorted(float(value) for value in samples_ms)
    count = len(values)
    mean = sum(values) / count
    return LatencySummary(
        count=count,
        p50=_percentile(values, 0.50),
        p95=_percentile(values, 0.95),
        mean=mean,
    )


def _cell_counter(table: TableIR) -> Counter[CellSignature]:
    counter: Counter[CellSignature] = Counter()
    for cell in table.cells:
        counter[
            (
                cell.row,
                cell.col,
                cell.row_span,
                cell.col_span,
                _normalized_cell_text(cell),
            )
        ] += 1
    return counter


def _normalized_cell_text(cell: TableCell) -> str:
    raw = cell.normalized_text if cell.normalized_text else cell.raw_text
    return normalize_whitespace(raw)


def _merged_regions(tables: Sequence[TableIR]) -> set[tuple[int, int, int, int, int]]:
    regions: set[tuple[int, int, int, int, int]] = set()
    for table_index, table in enumerate(tables):
        for cell in table.cells:
            if cell.row_span > 1 or cell.col_span > 1:
                regions.add((table_index, cell.row, cell.col, cell.row_span, cell.col_span))
    return regions


def _levenshtein(reference: str, hypothesis: str) -> int:
    if reference == hypothesis:
        return 0
    if not reference:
        return len(hypothesis)
    if not hypothesis:
        return len(reference)
    if len(reference) < len(hypothesis):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for row_index, ref_char in enumerate(reference, start=1):
        current = [row_index]
        for col_index, hyp_char in enumerate(hypothesis, start=1):
            substitution_cost = 0 if ref_char == hyp_char else 1
            current.append(
                min(
                    previous[col_index] + 1,
                    current[col_index - 1] + 1,
                    previous[col_index - 1] + substitution_cost,
                )
            )
        previous = current
    return previous[-1]


def _percentile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    rank = (len(sorted_values) - 1) * fraction
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return float(sorted_values[lower])
    weight = rank - lower
    return float(sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight)
