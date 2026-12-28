from __future__ import annotations

from typing import Final

import cv2
import numpy as np
from PIL import Image

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import PageIR, TableCell, TableIR, WarningItem
from korscan2sheet.preprocess.ops import to_grayscale

__all__ = [
    "FALLBACK_GRID_ENGINE_NAME",
    "W_FALLBACK_NO_GRID",
    "FallbackGridEngine",
]

FALLBACK_GRID_ENGINE_NAME: Final = "fallback_grid"
W_FALLBACK_NO_GRID: Final = "W_FALLBACK_NO_GRID"
_CELL_CONFIDENCE: Final = 0.1
_CELL_SOURCE_FLAG: Final = "fallback_grid_no_text"
_MIN_CONTRAST = 8
_MIN_FOREGROUND_PIXELS = 20


class FallbackGridEngine(BaseOCREngine):
    """OpenCV morphological table-grid fallback.

    This engine does not read text. It recovers a rectangular cell grid from
    horizontal/vertical ruled lines so the pipeline can still emit a structured
    table when a primary OCR engine fails and ``allow_fallback`` is enabled.
    """

    name = FALLBACK_GRID_ENGINE_NAME

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            supports_tables=True,
            supports_merge=False,
            supports_confidence=True,
            requires_models=False,
            supported_langs=[],
        )

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        if not isinstance(image, Image.Image):
            raise AppError(
                ErrorCode.E_EMPTY_OUTPUT,
                "fallback_grid requires a raster page image",
                context={"page_index": page_index, "engine": self.name},
            )

        width, height = image.size
        # PageIR requires positive dimensions; a degenerate 0x0 bitmap still gets
        # the structured no-grid warning rather than crashing the fallback path.
        page_width = float(width) if width > 0 else 1.0
        page_height = float(height) if height > 0 else 1.0

        tables: list[TableIR] = []
        if width > 0 and height > 0:
            array = _to_uint8_array(image)
            grid = _detect_grid(array)
            if grid is not None:
                xs, ys = grid
                tables.append(_build_table(page_index, xs, ys))

        warnings: list[WarningItem] = []
        if not tables:
            warnings.append(_no_grid_warning(page_index, width, height))

        page = PageIR(
            page_index=page_index,
            width=page_width,
            height=page_height,
            bbox_unit="px",
            route="ocr",
            engine_used=self.name,
            deskew_angle_deg=0.0,
            elapsed_ms=0,
            blocks=[],
            tables=tables,
            warnings=[],
        )
        return EngineResult(page=page, warnings=warnings)


def _to_uint8_array(image: Image.Image) -> np.ndarray:
    gray = image if image.mode == "L" else to_grayscale(image)
    try:
        return np.array(gray, dtype=np.uint8, copy=True)
    finally:
        if gray is not image:
            gray.close()


def _detect_grid(array: np.ndarray) -> tuple[list[float], list[float]] | None:
    if array.ndim != 2 or array.shape[0] < 4 or array.shape[1] < 4:
        return None

    low = int(np.min(array))
    high = int(np.max(array))
    if high - low < _MIN_CONTRAST:
        return None

    _, binary = cv2.threshold(
        array,
        0,
        255,
        cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU,
    )
    if int(np.count_nonzero(binary)) < _MIN_FOREGROUND_PIXELS:
        return None

    height, width = binary.shape
    base_length = max(10, min(height, width) // 25)
    horizontal_length = max(3, min(base_length, max(3, width // 2)))
    vertical_length = max(3, min(base_length, max(3, height // 2)))

    horizontal_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (horizontal_length, 1),
    )
    vertical_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (1, vertical_length),
    )
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel)

    # Bridge tiny breaks caused by scan noise or intersecting glyphs; keep the
    # closing kernel short so separate rows/columns are never merged.
    horizontal_close = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (max(3, horizontal_length // 2), 1),
    )
    vertical_close = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (1, max(3, vertical_length // 2)),
    )
    horizontal = cv2.morphologyEx(horizontal, cv2.MORPH_CLOSE, horizontal_close)
    vertical = cv2.morphologyEx(vertical, cv2.MORPH_CLOSE, vertical_close)

    tolerance = max(3.0, min(height, width) * 0.01)
    ys = _extract_line_centers(
        horizontal,
        horizontal=True,
        min_length=horizontal_length,
        tolerance=tolerance,
    )
    xs = _extract_line_centers(
        vertical,
        horizontal=False,
        min_length=vertical_length,
        tolerance=tolerance,
    )
    if len(xs) < 2 or len(ys) < 2:
        return None
    return xs, ys


def _extract_line_centers(
    mask: np.ndarray,
    *,
    horizontal: bool,
    min_length: int,
    tolerance: float,
) -> list[float]:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    centers: list[float] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if horizontal:
            if w < min_length or w < 2 * max(1, h):
                continue
            centers.append(float(y) + (float(h) - 1.0) / 2.0)
        else:
            if h < min_length or h < 2 * max(1, w):
                continue
            centers.append(float(x) + (float(w) - 1.0) / 2.0)
    return _cluster_positions(centers, tolerance)


def _cluster_positions(values: list[float], tolerance: float) -> list[float]:
    clusters: list[list[float]] = []
    for value in sorted(values):
        if clusters and abs(value - clusters[-1][-1]) <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [sum(cluster) / len(cluster) for cluster in clusters]


def _build_table(
    page_index: int,
    xs: list[float],
    ys: list[float],
) -> TableIR:
    n_rows = len(ys) - 1
    n_cols = len(xs) - 1
    cells: list[TableCell] = []
    for row in range(n_rows):
        top = float(ys[row])
        bottom = float(ys[row + 1])
        for col in range(n_cols):
            left = float(xs[col])
            right = float(xs[col + 1])
            cells.append(
                TableCell(
                    row=row,
                    col=col,
                    row_span=1,
                    col_span=1,
                    raw_text="",
                    confidence=_CELL_CONFIDENCE,
                    bbox=(left, top, right, bottom),
                    source_flags=[_CELL_SOURCE_FLAG],
                )
            )
    table_bbox = (float(xs[0]), float(ys[0]), float(xs[-1]), float(ys[-1]))
    return TableIR(
        table_id=f"p{page_index + 1}-t1",
        n_rows=n_rows,
        n_cols=n_cols,
        cells=cells,
        bbox=table_bbox,
        header_rows=0,
        confidence=_CELL_CONFIDENCE,
    )


def _no_grid_warning(
    page_index: int,
    width: int,
    height: int,
) -> WarningItem:
    return WarningItem(
        code=W_FALLBACK_NO_GRID,
        message=(
            f"No table grid detected on page {page_index + 1}; fallback_grid produced no tables"
        ),
        page_index=page_index,
        severity="warn",
        context={"reason": "no_grid", "width": width, "height": height},
    )
