from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

from korscan2sheet.ir import BBox, PageIR, TableCell, TableIR, TextBlock, WarningItem

__all__ = [
    "NATIVE_PDF_ENGINE",
    "W_NATIVE_PDF_FALLBACK",
    "NativePdfResult",
    "extract_native_pdf_page",
]

NATIVE_PDF_ENGINE = "native_pdf"
W_NATIVE_PDF_FALLBACK = "W_NATIVE_PDF_FALLBACK"

# PDFium exposes glyph boxes only; these thresholds recover lines/columns from points.
_LINE_CENTER_TOLERANCE_RATIO = 0.5
_MIN_LINE_TOLERANCE_PT = 2.0
_MIN_COLUMN_GAP_PT = 6.0
_COLUMN_GAP_FONT_RATIO = 1.8
_COLUMN_X_TOLERANCE_RATIO = 0.75
_MIN_COLUMN_X_TOLERANCE_PT = 4.0
_MIN_TABLE_ROWS = 2
_MIN_TABLE_COLS = 2


@dataclass(frozen=True)
class NativePdfResult:
    """Outcome of direct extraction; ``page is None`` signals an OCR fallback is needed."""

    page: PageIR | None
    warning: WarningItem | None = None


@dataclass(frozen=True)
class _CharBox:
    text: str
    left: float
    bottom: float
    right: float
    top: float

    @property
    def width(self) -> float:
        return max(0.0, self.right - self.left)

    @property
    def height(self) -> float:
        return max(0.0, self.top - self.bottom)

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2.0

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0

    @property
    def is_space(self) -> bool:
        return self.text.isspace()


@dataclass
class _LineGroup:
    chars: list[_CharBox]
    left: float
    right: float
    bottom: float
    top: float

    @classmethod
    def seed(cls, char: _CharBox) -> _LineGroup:
        return cls([char], char.left, char.right, char.bottom, char.top)

    def add(self, char: _CharBox) -> None:
        self.chars.append(char)
        self.left = min(self.left, char.left)
        self.right = max(self.right, char.right)
        self.bottom = min(self.bottom, char.bottom)
        self.top = max(self.top, char.top)

    @property
    def height(self) -> float:
        return max(1.0, self.top - self.bottom)

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0


@dataclass(frozen=True)
class _LayoutLine:
    chars: tuple[_CharBox, ...]
    text: str
    left: float
    bottom: float
    right: float
    top: float

    @property
    def height(self) -> float:
        return max(1.0, self.top - self.bottom)

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0


@dataclass(frozen=True)
class _Segment:
    text: str
    left: float
    bottom: float
    right: float
    top: float
    bbox: BBox

    @property
    def width(self) -> float:
        return max(0.0, self.right - self.left)


@dataclass
class _ColumnCluster:
    segments: list[tuple[int, _Segment]]
    left: float
    right: float

    @classmethod
    def seed(cls, row_index: int, segment: _Segment) -> _ColumnCluster:
        return cls([(row_index, segment)], segment.left, segment.right)

    def add(self, row_index: int, segment: _Segment) -> None:
        self.segments.append((row_index, segment))
        self.left = min(self.left, segment.left)
        self.right = max(self.right, segment.right)


def extract_native_pdf_page(
    input_path: str | Path,
    page_index: int,
    *,
    source_name: str | None = None,
) -> NativePdfResult:
    """Extract ``TextBlock``/``TableIR`` geometry directly from a digital PDF page.

    All bboxes are in PDF points with a top-left origin, matching the pixel layout
    convention used by OCR pages. Extraction problems never raise into the pipeline:
    they return ``page=None`` plus a structured warning so the caller can fall back.
    """
    path = Path(input_path)
    label = source_name or path.name
    try:
        document = pdfium.PdfDocument(path)
        try:
            page = document.get_page(page_index)
            try:
                raw_width, raw_height = page.get_size()
                width_pt = float(raw_width) if float(raw_width) > 0 else 1.0
                height_pt = float(raw_height) if float(raw_height) > 0 else 1.0
                textpage = page.get_textpage()
                try:
                    chars = _read_chars(textpage)
                finally:
                    textpage.close()
            finally:
                page.close()
        finally:
            document.close()
    except Exception as exc:  # PDFium bindings raise several error/OS types.
        return NativePdfResult(
            page=None,
            warning=WarningItem(
                code=W_NATIVE_PDF_FALLBACK,
                message=(
                    f"Native PDF extraction failed on page {page_index + 1}: {type(exc).__name__}"
                ),
                page_index=page_index,
                severity="warn",
                context={
                    "reason": "exception",
                    "error": type(exc).__name__,
                    "input": label,
                },
            ),
        )

    lines = _build_lines(chars, height_pt)
    if not lines:
        return NativePdfResult(
            page=None,
            warning=WarningItem(
                code=W_NATIVE_PDF_FALLBACK,
                message=f"Native PDF extraction produced no text on page {page_index + 1}",
                page_index=page_index,
                severity="warn",
                context={"reason": "empty", "input": label},
            ),
        )

    blocks = [
        _to_text_block(line, index, page_index, height_pt) for index, line in enumerate(lines)
    ]
    tables = _extract_tables(lines, page_index, height_pt)
    page_ir = PageIR(
        page_index=page_index,
        width=width_pt,
        height=height_pt,
        bbox_unit="pt",
        route="native_pdf",
        engine_used=NATIVE_PDF_ENGINE,
        deskew_angle_deg=0.0,
        elapsed_ms=0,
        blocks=blocks,
        tables=tables,
        warnings=[],
    )
    return NativePdfResult(page=page_ir)


def _read_chars(textpage: pdfium.PdfTextPage) -> list[_CharBox]:
    chars: list[_CharBox] = []
    char_count = textpage.count_chars()
    for index in range(char_count):
        text = textpage.get_text_range(index, 1)
        if not text or text in {"\r", "\n"}:
            continue
        if len(text) == 1 and text.isspace():
            # Normalize all whitespace glyphs so column splitting is deterministic.
            text = " "
        try:
            left, bottom, right, top = textpage.get_charbox(index)
        except pdfium.PdfiumError:
            continue
        values = (float(left), float(bottom), float(right), float(top))
        if not all(math.isfinite(value) for value in values):
            continue
        left, bottom, right, top = values
        if right < left:
            left, right = right, left
        if top < bottom:
            bottom, top = top, bottom
        box = _CharBox(text=text, left=left, bottom=bottom, right=right, top=top)
        if text.isspace() and box.width <= 0:
            continue
        if not text.isspace() and box.width <= 0 and box.height <= 0:
            continue
        chars.append(box)
    return chars


def _build_lines(chars: list[_CharBox], page_height: float) -> list[_LayoutLine]:
    non_space = [char for char in chars if not char.is_space]
    spaces = [char for char in chars if char.is_space]
    groups: list[_LineGroup] = []
    for char in sorted(non_space, key=lambda item: (-item.top, item.left)):
        target = next((group for group in groups if _same_line(group, char)), None)
        if target is None:
            groups.append(_LineGroup.seed(char))
        else:
            target.add(char)

    for space in spaces:
        best: _LineGroup | None = None
        best_distance = math.inf
        for group in groups:
            distance = abs(space.center_y - group.center_y)
            tolerance = max(3.0, 0.8 * group.height)
            if distance <= tolerance and distance < best_distance:
                best = group
                best_distance = distance
        if best is not None:
            best.add(space)

    lines: list[_LayoutLine] = []
    for group in groups:
        visible = [char for char in group.chars if not char.is_space]
        if not visible:
            continue
        ordered = tuple(sorted(group.chars, key=lambda item: (item.left, item.right, item.top)))
        font_height = max(
            1.0,
            max(char.top for char in visible) - min(char.bottom for char in visible),
        )
        gap_threshold = max(_MIN_COLUMN_GAP_PT, _COLUMN_GAP_FONT_RATIO * font_height)
        text = _chars_to_text(ordered, gap_threshold)
        if not text:
            continue
        lines.append(
            _LayoutLine(
                chars=ordered,
                text=text,
                left=min(char.left for char in visible),
                bottom=min(char.bottom for char in visible),
                right=max(char.right for char in visible),
                top=max(char.top for char in visible),
            )
        )
    lines.sort(key=lambda line: (-line.center_y, line.left))
    return lines


def _same_line(group: _LineGroup, char: _CharBox) -> bool:
    char_height = max(1.0, char.height)
    overlap = min(char.top, group.top) - max(char.bottom, group.bottom)
    if overlap >= 0.4 * min(char_height, group.height):
        return True
    tolerance = max(
        _MIN_LINE_TOLERANCE_PT,
        _LINE_CENTER_TOLERANCE_RATIO * max(char_height, group.height),
    )
    return abs(char.center_y - group.center_y) <= tolerance


def _chars_to_text(chars: tuple[_CharBox, ...], gap_threshold: float) -> str:
    parts: list[str] = []
    previous: _CharBox | None = None
    for char in chars:
        if (
            previous is not None
            and not previous.is_space
            and not char.is_space
            and char.left - previous.right > gap_threshold
        ):
            parts.append(" ")
        parts.append(" " if char.is_space else char.text)
        previous = char
    return "".join(parts).strip()


def _to_bbox(
    left: float,
    bottom: float,
    right: float,
    top: float,
    page_height: float,
) -> BBox:
    x0 = round(max(0.0, left), 3)
    x1 = round(max(x0, right), 3)
    y0 = round(max(0.0, page_height - top), 3)
    y1 = round(max(y0, page_height - bottom), 3)
    return (x0, y0, x1, y1)


def _to_text_block(
    line: _LayoutLine,
    reading_order: int,
    page_index: int,
    page_height: float,
) -> TextBlock:
    return TextBlock(
        block_id=f"p{page_index + 1}-b{reading_order + 1}",
        role="paragraph",
        text=line.text,
        bbox=_to_bbox(line.left, line.bottom, line.right, line.top, page_height),
        confidence=None,
        reading_order=reading_order,
    )


def _split_segments(line: _LayoutLine, page_height: float) -> list[_Segment]:
    gap_threshold = max(_MIN_COLUMN_GAP_PT, _COLUMN_GAP_FONT_RATIO * line.height)
    chunks: list[list[_CharBox]] = []
    current: list[_CharBox] = []
    previous_right: float | None = None
    for char in line.chars:
        if current and previous_right is not None and char.left - previous_right > gap_threshold:
            chunks.append(current)
            current = []
        current.append(char)
        previous_right = char.right if previous_right is None else max(previous_right, char.right)
    if current:
        chunks.append(current)

    segments: list[_Segment] = []
    for chunk in chunks:
        visible = [char for char in chunk if not char.is_space]
        if not visible:
            continue
        text = _chars_to_text(tuple(chunk), math.inf)
        if not text:
            continue
        left = min(char.left for char in visible)
        bottom = min(char.bottom for char in visible)
        right = max(char.right for char in visible)
        top = max(char.top for char in visible)
        segments.append(
            _Segment(
                text=text,
                left=left,
                bottom=bottom,
                right=right,
                top=top,
                bbox=_to_bbox(left, bottom, right, top, page_height),
            )
        )
    segments.sort(key=lambda segment: (segment.left, segment.right))
    return segments


def _extract_tables(
    lines: list[_LayoutLine],
    page_index: int,
    page_height: float,
) -> list[TableIR]:
    row_segments = [_split_segments(line, page_height) for line in lines]
    runs: list[list[list[_Segment]]] = []
    current: list[list[_Segment]] = []
    for segments in row_segments:
        if len(segments) >= _MIN_TABLE_COLS:
            current.append(segments)
        else:
            if len(current) >= _MIN_TABLE_ROWS:
                runs.append(current)
            current = []
    if len(current) >= _MIN_TABLE_ROWS:
        runs.append(current)

    tables: list[TableIR] = []
    for run in runs:
        table = _build_table(run, page_index=page_index, table_index=len(tables))
        if table is not None:
            tables.append(table)
    return tables


def _build_table(
    rows: list[list[_Segment]],
    *,
    page_index: int,
    table_index: int,
) -> TableIR | None:
    all_segments = [(row_index, segment) for row_index, row in enumerate(rows) for segment in row]
    if not all_segments:
        return None
    font_height = max(
        1.0,
        sum(max(1.0, segment.top - segment.bottom) for _, segment in all_segments)
        / len(all_segments),
    )
    x_tolerance = max(_MIN_COLUMN_X_TOLERANCE_PT, _COLUMN_X_TOLERANCE_RATIO * font_height)

    clusters: list[_ColumnCluster] = []
    for row_index, segment in sorted(
        all_segments,
        key=lambda item: (item[1].left, item[1].right, item[0]),
    ):
        target: _ColumnCluster | None = None
        for cluster in clusters:
            overlap = min(segment.right, cluster.right) - max(segment.left, cluster.left)
            min_width = max(
                0.001,
                min(segment.width, max(0.001, cluster.right - cluster.left)),
            )
            if overlap >= 0.5 * min_width or abs(segment.left - cluster.left) <= x_tolerance:
                target = cluster
                break
        if target is None:
            clusters.append(_ColumnCluster.seed(row_index, segment))
        else:
            target.add(row_index, segment)

    clusters.sort(key=lambda cluster: (cluster.left, cluster.right))
    if len(clusters) < _MIN_TABLE_COLS:
        return None

    grid: list[list[_Segment | None]] = [
        [None for _ in range(len(clusters))] for _ in range(len(rows))
    ]
    for column_index, cluster in enumerate(clusters):
        for row_index, segment in cluster.segments:
            if grid[row_index][column_index] is not None:
                return None
            grid[row_index][column_index] = segment

    # Every row must still contain multiple cells after column alignment; otherwise the
    # run was probably spaced prose rather than a table.
    if any(sum(cell is not None for cell in row) < _MIN_TABLE_COLS for row in grid):
        return None

    cells: list[TableCell] = []
    bboxes: list[BBox] = []
    for row_index, row in enumerate(grid):
        for column_index, grid_cell in enumerate(row):
            if grid_cell is None:
                continue
            bboxes.append(grid_cell.bbox)
            cells.append(
                TableCell(
                    row=row_index,
                    col=column_index,
                    raw_text=grid_cell.text,
                    confidence=None,
                    bbox=grid_cell.bbox,
                )
            )
    if not cells:
        return None
    table_bbox: BBox = (
        min(box[0] for box in bboxes),
        min(box[1] for box in bboxes),
        max(box[2] for box in bboxes),
        max(box[3] for box in bboxes),
    )
    return TableIR(
        table_id=f"p{page_index + 1}-t{table_index + 1}",
        n_rows=len(rows),
        n_cols=len(clusters),
        cells=cells,
        bbox=table_bbox,
        confidence=None,
    )
