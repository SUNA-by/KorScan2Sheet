from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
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
_COLUMN_GAP_FONT_RATIO = 1.2
_WORD_GAP_FONT_RATIO = 0.32
_MIN_WORD_GAP_PT = 1.0
_COLUMN_X_TOLERANCE_RATIO = 0.75
_MIN_COLUMN_X_TOLERANCE_PT = 4.0
_MIN_TABLE_ROWS = 2
_MIN_TABLE_COLS = 2
_REGION_TEXT_PAD_PT = 0.3
# Table rules are stroked/filled hairlines; anything thicker is a cell fill or graphic.
_RULE_MAX_THICKNESS_PT = 2.5
_RULE_MIN_LENGTH_PT = 8.0
_RULE_POSITION_TOLERANCE_PT = 1.5
_RULE_MERGE_GAP_PT = 2.5
_GRID_POSITION_TOLERANCE_PT = 2.0
_GRID_OVERLAP_TOLERANCE_PT = 2.5
_RULED_TABLE_OVERLAP_RATIO = 0.25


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


# Rule lines are stored as (position, start, end): (y, x0, x1) horizontally and
# (x, y0, y1) vertically, in PDF points with a bottom-left origin.
_RuleLine = tuple[float, float, float]


@dataclass(frozen=True)
class _VectorGrid:
    xs: tuple[float, ...]
    ys: tuple[float, ...]  # descending: ys[0] is the top border, ys[-1] the bottom border
    h_lines: tuple[_RuleLine, ...]
    v_lines: tuple[_RuleLine, ...]


class _DisjointSet:
    def __init__(self, size: int) -> None:
        self._parent = list(range(size))

    def find(self, item: int) -> int:
        root = item
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[item] != root:
            next_item = self._parent[item]
            self._parent[item] = root
            item = next_item
        return root

    def union(self, left: int, right: int) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self._parent[right_root] = left_root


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
                raw_h_rules, raw_v_rules = _read_rule_lines(page)
                textpage = page.get_textpage()
                try:
                    chars = _read_chars(textpage)
                    lines = _build_lines(chars, height_pt)
                    row_segments = [_split_segments(line, height_pt, textpage) for line in lines]
                    lines = _apply_segment_text(lines, row_segments)
                    ruled_tables = _extract_ruled_tables(
                        _detect_vector_grids(raw_h_rules, raw_v_rules),
                        textpage=textpage,
                        chars=chars,
                        page_index=page_index,
                        page_height=height_pt,
                    )
                    segment_tables = _extract_tables(row_segments, page_index)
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
    tables = _combine_tables(ruled_tables, segment_tables, page_index=page_index)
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


def _read_rule_lines(
    page: pdfium.PdfPage,
) -> tuple[list[_RuleLine], list[_RuleLine]]:
    """Read axis-aligned hairline path objects that can form table grids."""
    horizontal: list[_RuleLine] = []
    vertical: list[_RuleLine] = []
    try:
        page_objects = list(page.get_objects())
    except Exception:
        return horizontal, vertical
    for page_object in page_objects:
        if getattr(page_object, "type", None) != 2:
            continue
        try:
            bounds = page_object.get_bounds()
        except Exception:
            continue
        values = (float(bounds[0]), float(bounds[1]), float(bounds[2]), float(bounds[3]))
        if not all(math.isfinite(value) for value in values):
            continue
        x0, y0, x1, y1 = values
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        width = x1 - x0
        height = y1 - y0
        if height <= _RULE_MAX_THICKNESS_PT and width >= _RULE_MIN_LENGTH_PT:
            horizontal.append(((y0 + y1) / 2.0, x0, x1))
        elif width <= _RULE_MAX_THICKNESS_PT and height >= _RULE_MIN_LENGTH_PT:
            vertical.append(((x0 + x1) / 2.0, y0, y1))
    return horizontal, vertical


def _merge_intervals(
    intervals: list[tuple[float, float]],
    gap_tolerance: float,
) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[tuple[float, float]] = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end + gap_tolerance:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def _cluster_positions(values: list[float], tolerance: float) -> list[float]:
    if not values:
        return []
    ordered = sorted(values)
    clusters: list[list[float]] = [[ordered[0]]]
    for value in ordered[1:]:
        if abs(value - clusters[-1][-1]) <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [sum(cluster) / len(cluster) for cluster in clusters]


def _merge_rule_lines(raw_rules: list[_RuleLine]) -> list[_RuleLine]:
    if not raw_rules:
        return []
    ordered = sorted(raw_rules, key=lambda rule: (rule[0], rule[1], rule[2]))
    merged: list[_RuleLine] = []
    group: list[_RuleLine] = [ordered[0]]
    for rule in ordered[1:]:
        if abs(rule[0] - group[-1][0]) <= _RULE_POSITION_TOLERANCE_PT:
            group.append(rule)
            continue
        merged.extend(_flush_rule_group(group))
        group = [rule]
    merged.extend(_flush_rule_group(group))
    return merged


def _flush_rule_group(group: list[_RuleLine]) -> list[_RuleLine]:
    position = sum(rule[0] for rule in group) / len(group)
    intervals = _merge_intervals([(rule[1], rule[2]) for rule in group], _RULE_MERGE_GAP_PT)
    return [(position, start, end) for start, end in intervals]


def _is_covered(
    position: float,
    start: float,
    end: float,
    rules: Sequence[_RuleLine],
) -> bool:
    if end <= start:
        return False
    matching = [
        (min(rule[1], rule[2]), max(rule[1], rule[2]))
        for rule in rules
        if abs(rule[0] - position) <= _GRID_POSITION_TOLERANCE_PT
    ]
    intervals = _merge_intervals(matching, gap_tolerance=1.0)
    covered = sum(
        max(0.0, min(interval_end, end) - max(interval_start, start))
        for interval_start, interval_end in intervals
        if min(interval_end, end) > max(interval_start, start)
    )
    return covered >= 0.5 * (end - start)


def _detect_vector_grids(
    raw_h_rules: list[_RuleLine],
    raw_v_rules: list[_RuleLine],
) -> list[_VectorGrid]:
    h_lines = _merge_rule_lines(raw_h_rules)
    v_lines = _merge_rule_lines(raw_v_rules)
    if len(h_lines) < 2 or len(v_lines) < 2:
        return []

    line_set = _DisjointSet(len(v_lines))
    for index, (_x_value, y_start, y_end) in enumerate(v_lines):
        for other_index in range(index + 1, len(v_lines)):
            _other_x, other_start, other_end = v_lines[other_index]
            overlap = min(y_end, other_end) - max(y_start, other_start)
            longer = max(y_end - y_start, other_end - other_start)
            # Verticals of one table share most of their height, while full-page borders
            # or separator rules extend far beyond the table and must not join its grid.
            if longer > 0 and overlap >= 0.35 * longer:
                line_set.union(index, other_index)

    # Interior column rules can be interrupted by merged cells; a horizontal rule that
    # touches them still proves they belong to the same table.
    for h_position, h_start, h_end in h_lines:
        touching = [
            index
            for index, (x_value, y_start, y_end) in enumerate(v_lines)
            if h_start - _GRID_POSITION_TOLERANCE_PT
            <= x_value
            <= h_end + _GRID_POSITION_TOLERANCE_PT
            and y_start - _GRID_POSITION_TOLERANCE_PT
            <= h_position
            <= y_end + _GRID_POSITION_TOLERANCE_PT
        ]
        for other_index in touching[1:]:
            line_set.union(touching[0], other_index)

    grouped: dict[int, list[_RuleLine]] = {}
    for index, line in enumerate(v_lines):
        grouped.setdefault(line_set.find(index), []).append(line)

    grids: list[_VectorGrid] = []
    for group in grouped.values():
        xs = _cluster_positions([line[0] for line in group], _GRID_POSITION_TOLERANCE_PT)
        if len(xs) < _MIN_TABLE_COLS + 1:
            continue
        x_min, x_max = xs[0], xs[-1]
        y_min = min(line[1] for line in group) - _GRID_OVERLAP_TOLERANCE_PT
        y_max = max(line[2] for line in group) + _GRID_OVERLAP_TOLERANCE_PT
        related_h: list[_RuleLine] = []
        for h_line in h_lines:
            y_value, x_start, x_end = h_line
            if not y_min <= y_value <= y_max:
                continue
            overlap = min(x_end, x_max) - max(x_start, x_min)
            if overlap <= 0:
                continue
            if overlap >= 0.5 * min(x_end - x_start, x_max - x_min):
                related_h.append(h_line)
        ys = sorted(
            _cluster_positions([line[0] for line in related_h], _GRID_POSITION_TOLERANCE_PT),
            reverse=True,
        )
        if len(ys) < 2:
            continue
        grids.append(
            _VectorGrid(
                xs=tuple(xs),
                ys=tuple(ys),
                h_lines=tuple(related_h),
                v_lines=tuple(group),
            )
        )
    return grids


def _extract_ruled_tables(
    grids: list[_VectorGrid],
    *,
    textpage: pdfium.PdfTextPage,
    chars: list[_CharBox],
    page_index: int,
    page_height: float,
) -> list[TableIR]:
    tables: list[TableIR] = []
    for grid in grids:
        table = _build_ruled_table(
            grid,
            textpage=textpage,
            chars=chars,
            page_index=page_index,
            page_height=page_height,
            table_index=len(tables),
        )
        if table is not None:
            tables.append(table)
    return tables


def _build_ruled_table(
    grid: _VectorGrid,
    *,
    textpage: pdfium.PdfTextPage,
    chars: list[_CharBox],
    page_index: int,
    page_height: float,
    table_index: int,
) -> TableIR | None:
    n_rows = len(grid.ys) - 1
    n_cols = len(grid.xs) - 1
    if n_rows < 1 or n_cols < _MIN_TABLE_COLS:
        return None

    cells_set = _DisjointSet(n_rows * n_cols)

    def cell_index(row: int, col: int) -> int:
        return row * n_cols + col

    # Adjacent base cells belong to one logical cell when no rule separates them.
    for row in range(n_rows):
        row_top = grid.ys[row]
        row_bottom = grid.ys[row + 1]
        for col in range(n_cols - 1):
            boundary_x = grid.xs[col + 1]
            if not _is_covered(boundary_x, row_bottom, row_top, grid.v_lines):
                cells_set.union(cell_index(row, col), cell_index(row, col + 1))
    for row in range(n_rows - 1):
        boundary_y = grid.ys[row + 1]
        for col in range(n_cols):
            if not _is_covered(boundary_y, grid.xs[col], grid.xs[col + 1], grid.h_lines):
                cells_set.union(cell_index(row, col), cell_index(row + 1, col))

    components: dict[int, list[tuple[int, int]]] = {}
    for row in range(n_rows):
        for col in range(n_cols):
            components.setdefault(cells_set.find(cell_index(row, col)), []).append((row, col))

    cells: list[TableCell] = []
    cell_bboxes: list[BBox] = []
    for component in sorted(components.values(), key=lambda slots: (min(slots)[0], min(slots)[1])):
        rows = [row for row, _ in component]
        cols = [col for _, col in component]
        row_min, row_max = min(rows), max(rows)
        col_min, col_max = min(cols), max(cols)
        row_span = row_max - row_min + 1
        col_span = col_max - col_min + 1
        if len(component) != row_span * col_span:
            # Non-rectangular rule layout; leave the page to the segment-based extractor.
            return None
        left = grid.xs[col_min]
        right = grid.xs[col_max + 1]
        top = grid.ys[row_min]
        bottom = grid.ys[row_max + 1]
        text = _text_in_region(textpage, chars, left, bottom, right, top)
        if not text:
            continue
        bbox = _to_bbox(left, bottom, right, top, page_height)
        cell_bboxes.append(bbox)
        cells.append(
            TableCell(
                row=row_min,
                col=col_min,
                row_span=row_span,
                col_span=col_span,
                raw_text=text,
                confidence=None,
                bbox=bbox,
            )
        )
    if not cells:
        return None
    table_bbox: BBox = (
        min(box[0] for box in cell_bboxes),
        min(box[1] for box in cell_bboxes),
        max(box[2] for box in cell_bboxes),
        max(box[3] for box in cell_bboxes),
    )
    return TableIR(
        table_id=f"p{page_index + 1}-t{table_index + 1}",
        n_rows=n_rows,
        n_cols=n_cols,
        cells=cells,
        bbox=table_bbox,
        confidence=None,
    )


def _text_in_region(
    textpage: pdfium.PdfTextPage,
    chars: list[_CharBox],
    left: float,
    bottom: float,
    right: float,
    top: float,
) -> str:
    try:
        bounded = textpage.get_text_bounded(
            left=left,
            bottom=bottom,
            right=right,
            top=top,
        )
    except Exception:
        bounded = ""
    text = _normalize_region_text(bounded)
    if text:
        return text
    selected = [
        char
        for char in chars
        if not char.is_space
        and left - 0.5 <= char.center_x <= right + 0.5
        and bottom - 0.5 <= char.center_y <= top + 0.5
    ]
    return _text_from_chars(selected)


def _normalize_region_text(text: str) -> str:
    # PDFium may keep visual line breaks inside a merged cell; one-line cell values are
    # what spreadsheet cells expect, and Korean words already carry their own spaces.
    return " ".join(text.split())


def _text_from_chars(chars: list[_CharBox]) -> str:
    if not chars:
        return ""
    groups: list[_LineGroup] = []
    for char in sorted(chars, key=lambda item: (-item.top, item.left)):
        target = next((group for group in groups if _same_line(group, char)), None)
        if target is None:
            groups.append(_LineGroup.seed(char))
        else:
            target.add(char)
    groups.sort(key=lambda group: (-group.center_y, group.left))
    parts: list[str] = []
    for group in groups:
        ordered = tuple(
            sorted(
                (char for char in group.chars if not char.is_space),
                key=lambda item: (item.left, item.right, item.top),
            )
        )
        text = _chars_to_text(ordered)
        if text:
            parts.append(text)
    return " ".join(parts)


def _build_lines(chars: list[_CharBox], page_height: float) -> list[_LayoutLine]:
    _ = page_height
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
        text = _chars_to_text(ordered)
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


def _apply_segment_text(
    lines: list[_LayoutLine],
    row_segments: list[list[_Segment]],
) -> list[_LayoutLine]:
    refined: list[_LayoutLine] = []
    for line, segments in zip(lines, row_segments, strict=True):
        text = " ".join(segment.text for segment in segments if segment.text).strip()
        if text and text != line.text:
            refined.append(replace(line, text=text))
        else:
            refined.append(line)
    return refined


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


def _chars_to_text(chars: Sequence[_CharBox]) -> str:
    parts: list[str] = []
    previous: _CharBox | None = None
    for char in chars:
        if (
            previous is not None
            and not previous.is_space
            and not char.is_space
            and _has_word_gap(previous, char)
        ):
            parts.append(" ")
        parts.append(" " if char.is_space else char.text)
        previous = char
    return "".join(parts).strip()


def _has_word_gap(previous: _CharBox, current: _CharBox) -> bool:
    gap = current.left - previous.right
    font_height = max(1.0, max(previous.height, current.height))
    threshold = max(_MIN_WORD_GAP_PT, _WORD_GAP_FONT_RATIO * font_height)
    return gap > threshold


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


def _column_gap_threshold(chars: Sequence[_CharBox]) -> float:
    heights = [char.height for char in chars if not char.is_space and char.height > 0]
    if not heights:
        return _MIN_COLUMN_GAP_PT
    # The tallest glyph on the row sets the scale for letter-spaced headings, while the
    # generous word-space allowance keeps whole phrases inside one segment.
    return max(_MIN_COLUMN_GAP_PT, _COLUMN_GAP_FONT_RATIO * max(heights))


def _text_for_chunk(
    chunk: Sequence[_CharBox],
    textpage: pdfium.PdfTextPage,
) -> str:
    visible = [char for char in chunk if not char.is_space]
    if not visible:
        return ""
    left = min(char.left for char in visible)
    bottom = min(char.bottom for char in visible)
    right = max(char.right for char in visible)
    top = max(char.top for char in visible)
    try:
        bounded = textpage.get_text_bounded(
            left=left - _REGION_TEXT_PAD_PT,
            bottom=bottom - _REGION_TEXT_PAD_PT,
            right=right + _REGION_TEXT_PAD_PT,
            top=top + _REGION_TEXT_PAD_PT,
        )
    except Exception:
        bounded = ""
    # PDFium's own extraction keeps word spaces that are missing from per-glyph boxes.
    text = _normalize_region_text(bounded)
    if text:
        return text
    return _chars_to_text(chunk)


def _split_segments(
    line: _LayoutLine,
    page_height: float,
    textpage: pdfium.PdfTextPage,
) -> list[_Segment]:
    gap_threshold = _column_gap_threshold(line.chars)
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
        text = _text_for_chunk(chunk, textpage)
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
    row_segments: list[list[_Segment]],
    page_index: int,
) -> list[TableIR]:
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


def _combine_tables(
    ruled_tables: list[TableIR],
    segment_tables: list[TableIR],
    *,
    page_index: int,
) -> list[TableIR]:
    combined: list[TableIR] = list(ruled_tables)
    for table in segment_tables:
        if not _overlaps_any(table, ruled_tables):
            combined.append(table)
    combined.sort(key=lambda table: _table_sort_key(table))
    return [
        table.model_copy(update={"table_id": f"p{page_index + 1}-t{index + 1}"})
        for index, table in enumerate(combined)
    ]


def _table_sort_key(table: TableIR) -> tuple[float, float, float, float]:
    bbox = _table_bbox(table)
    return (bbox[1], bbox[0], bbox[3], bbox[2])


def _table_bbox(table: TableIR) -> BBox:
    if table.bbox is not None:
        return table.bbox
    boxes = [cell.bbox for cell in table.cells if cell.bbox is not None]
    if not boxes:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _intersection_area(first: BBox, second: BBox) -> float:
    width = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    return width * height


def _overlaps_any(table: TableIR, ruled_tables: Sequence[TableIR]) -> bool:
    box = _table_bbox(table)
    area = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    center_x = (box[0] + box[2]) / 2.0
    center_y = (box[1] + box[3]) / 2.0
    for ruled in ruled_tables:
        ruled_box = _table_bbox(ruled)
        if area > 0 and _intersection_area(box, ruled_box) >= _RULED_TABLE_OVERLAP_RATIO * area:
            return True
        if ruled_box[0] <= center_x <= ruled_box[2] and ruled_box[1] <= center_y <= ruled_box[3]:
            return True
    return False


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
