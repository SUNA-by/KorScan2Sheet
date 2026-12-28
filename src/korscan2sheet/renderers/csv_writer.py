from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from korscan2sheet.config import RunConfig
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import DocumentIR, WarningItem
from korscan2sheet.postprocess.tables import OccupancyGrid, normalize_table
from korscan2sheet.renderers._common import resolve_cell_value

__all__ = [
    "CSV_ENCODING",
    "CsvRenderResult",
    "render_csv",
    "sanitize_file_stem",
]

# Excel only auto-detects UTF-8 CSV when it starts with a BOM.
CSV_ENCODING = "utf-8-sig"
MAX_FILE_STEM_LENGTH = 80

_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class CsvRenderResult:
    files: list[Path]
    warnings: list[WarningItem]


def sanitize_file_stem(stem: str, *, fallback: str = "output") -> str:
    """Make a stem safe for Windows/POSIX filenames without changing its meaning."""
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("_", stem)
    cleaned = "".join(ch for ch in cleaned if unicodedata.category(ch) not in {"Cc", "Cf"})
    # Windows strips trailing dots/spaces, which would silently change the stem.
    cleaned = cleaned.strip().rstrip(".").strip()
    if not cleaned:
        cleaned = fallback
    return cleaned[:MAX_FILE_STEM_LENGTH]


def render_csv(
    document: DocumentIR,
    output_dir: Path,
    *,
    config: RunConfig,
    file_stem: str | None = None,
) -> CsvRenderResult:
    """Write one ``utf-8-sig`` CSV per table, using normalized non-overlapping grids."""
    out_dir = Path(output_dir)
    raw_stem = file_stem if file_stem is not None else Path(document.source_path_name).stem
    stem = sanitize_file_stem(raw_stem or "output")

    table_entries = [
        (page.page_index, local_index, table)
        for page in document.pages
        for local_index, table in enumerate(page.tables)
        if table.n_rows > 0 and table.n_cols > 0
    ]
    if not table_entries:
        raise AppError(
            ErrorCode.E_EMPTY_OUTPUT,
            "Document has no tables to export as CSV",
            context={"input": document.source_path_name},
        )

    files: list[Path] = []
    warnings: list[WarningItem] = []

    for page_index, local_index, table in table_entries:
        normalized = normalize_table(table, page_index=page_index)
        norm_table = normalized.table
        warnings.extend(normalized.warnings)

        grid = OccupancyGrid(norm_table.n_rows, norm_table.n_cols)
        for owner, cell in enumerate(norm_table.cells):
            if not grid.place(owner, cell.row, cell.col, cell.row_span, cell.col_span):
                raise AppError(
                    ErrorCode.E_SCHEMA_INVALID,
                    f"Table {table.table_id!r} still has overlapping cells after normalization",
                    context={"table_id": table.table_id, "row": cell.row, "col": cell.col},
                )

        rows: list[list[str]] = [
            ["" for _ in range(norm_table.n_cols)] for _ in range(norm_table.n_rows)
        ]
        for cell in norm_table.cells:
            value = resolve_cell_value(
                cell,
                preserve_raw=config.preserve_raw,
                safe_formulas=config.safe_formulas,
            )
            rows[cell.row][cell.col] = "" if value is None else str(value)

        path = out_dir / f"{stem}_p{page_index + 1}_t{local_index + 1}.csv"
        _write_csv(path, rows)
        files.append(path)

    return CsvRenderResult(files=files, warnings=warnings)


def _write_csv(path: Path, rows: list[list[str]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding=CSV_ENCODING, newline="") as handle:
            writer = csv.writer(handle)
            writer.writerows(rows)
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_OUTPUT_LOCKED,
            f"Output file is locked or not writable: {path.name}",
            hint="Close the file and retry, or choose another output folder.",
            context={"output": path.name},
            cause=exc,
        ) from exc
