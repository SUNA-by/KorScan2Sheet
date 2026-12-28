from __future__ import annotations

from korscan2sheet.core.security import escape_formula_cell
from korscan2sheet.ir import TableCell

__all__ = ["CellValue", "resolve_cell_value"]

CellValue = str | int | float | None

_NUMERIC_VALUE_TYPES = frozenset({"int", "float", "currency", "percent"})


def resolve_cell_value(
    cell: TableCell,
    *,
    preserve_raw: bool = False,
    safe_formulas: bool = True,
) -> CellValue:
    """Choose the value a renderer writes for a cell and neutralize formulas.

    Parsed numeric values stay real ``int``/``float`` so negative numbers survive
    as numbers; only strings can be formula-injection payloads.
    """
    value: CellValue
    parsed = cell.parsed_value
    if preserve_raw:
        value = cell.raw_text
    elif (
        cell.value_type in _NUMERIC_VALUE_TYPES
        and isinstance(parsed, (int, float))
        and not isinstance(parsed, bool)
    ):
        value = parsed
    elif cell.value_type == "date" and isinstance(parsed, str):
        value = parsed
    else:
        value = cell.normalized_text or cell.raw_text
    return escape_formula_cell(value, safe_formulas=safe_formulas)
