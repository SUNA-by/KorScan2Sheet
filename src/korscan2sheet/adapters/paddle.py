from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from importlib import import_module
from typing import Any, Final

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.config import AppPaths
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import BBox, PageIR, TableCell, TableIR, TextBlock

__all__ = [
    "PADDLE_ENGINE_NAME",
    "PaddleOCREngine",
    "parse_paddle_result",
]

PADDLE_ENGINE_NAME: Final = "paddle"
_PADDLE_LANG: Final = "korean"
_MAX_HTML_SPAN: Final = 1000


@dataclass
class _RawCell:
    text: str = ""
    rowspan: int = 1
    colspan: int = 1
    is_header: bool = False


@dataclass
class _RawRow:
    cells: list[_RawCell] = field(default_factory=list)


class PaddleOCREngine(BaseOCREngine):
    """Optional PaddleOCR adapter; imports the SDK lazily and never auto-downloads."""

    name = PADDLE_ENGINE_NAME

    def is_available(self) -> bool:
        available, _ = self._availability()
        return available

    def availability_reason(self) -> str:
        _, reason = self._availability()
        return reason

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            supports_tables=True,
            supports_merge=True,
            supports_confidence=True,
            requires_models=True,
            supported_langs=["kor", "eng"],
        )

    def _availability(self) -> tuple[bool, str]:
        try:
            import_module("paddleocr")
        except Exception as exc:
            return False, f"paddleocr is not importable: {type(exc).__name__}"
        # Availability intentionally stops at import: model loading/download is explicit.
        return True, "ready"

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        try:
            paddleocr = import_module("paddleocr")
        except Exception as exc:
            raise AppError(
                ErrorCode.E_ENGINE_MISSING,
                "paddle engine is not available: paddleocr is not installed",
                hint="Install the ocr-paddle extra and download verified models explicitly.",
                context={"engine": self.name, "page_index": page_index},
                cause=exc,
            ) from exc
        if image is None:
            raise AppError(
                ErrorCode.E_EMPTY_OUTPUT,
                "paddle OCR requires a raster page image",
                context={"engine": self.name, "page_index": page_index},
            )

        try:
            ocr_cls = paddleocr.PaddleOCR
            models_dir = str(AppPaths.discover().models_dir)
            # Explicit local dirs prevent PaddleOCR from falling back to auto-download.
            ocr = ocr_cls(
                lang=_PADDLE_LANG,
                det_model_dir=models_dir,
                rec_model_dir=models_dir,
                cls_model_dir=models_dir,
            )
            if hasattr(ocr, "ocr"):
                raw_result = ocr.ocr(image)
            elif hasattr(ocr, "predict"):
                raw_result = ocr.predict(image)
            else:
                raise RuntimeError("PaddleOCR instance exposes neither ocr() nor predict()")
            blocks, tables = parse_paddle_result(raw_result, page_index=page_index)
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.E_ENGINE_RUNTIME,
                "paddle OCR failed while processing page",
                context={"engine": self.name, "page_index": page_index},
                cause=exc,
            ) from exc

        width, height = _page_dimensions(image, blocks, tables)
        page = PageIR(
            page_index=page_index,
            width=width,
            height=height,
            bbox_unit="px",
            route="ocr",
            engine_used=self.name,
            deskew_angle_deg=0.0,
            elapsed_ms=0,
            blocks=blocks,
            tables=tables,
            warnings=[],
        )
        return EngineResult(page=page)


def parse_paddle_result(
    raw_result: Any,
    page_index: int = 0,
    *,
    table_html: str | Sequence[str] | None = None,
) -> tuple[list[TextBlock], list[TableIR]]:
    """Pure parser for PaddleOCR-style OCR line results and HTML tables."""
    blocks = _parse_paddle_blocks(raw_result, page_index=page_index)
    html_items: list[str] = []
    if table_html is not None:
        _collect_html_items(table_html, html_items)
    _collect_html_from_raw(raw_result, html_items)

    tables: list[TableIR] = []
    for html in html_items:
        parsed = _parse_html_tables(
            html,
            page_index=page_index,
            starting_index=len(tables),
        )
        tables.extend(parsed)
    return blocks, tables


def _parse_paddle_blocks(raw_result: Any, *, page_index: int) -> list[TextBlock]:
    blocks: list[TextBlock] = []
    for entry in _iter_line_entries(raw_result):
        normalized = _normalize_paddle_line(entry)
        if normalized is None:
            continue
        text, confidence, bbox = normalized
        cleaned = text.strip()
        if not cleaned:
            continue
        order = len(blocks)
        blocks.append(
            TextBlock(
                block_id=f"p{page_index}-paddle-b{order + 1}",
                role="paragraph",
                text=cleaned,
                bbox=bbox,
                confidence=_normalize_confidence(confidence),
                reading_order=order,
            )
        )
    return blocks


def _iter_line_entries(node: Any) -> Iterator[Any]:
    if isinstance(node, Mapping):
        if "rec_texts" in node or "texts" in node:
            texts = node.get("rec_texts", node.get("texts"))
            if isinstance(texts, Sequence) and not isinstance(texts, (str, bytes)):
                scores = _first_present(
                    node,
                    ("rec_scores", "scores", "confidences"),
                )
                polys = _first_present(
                    node,
                    (
                        "rec_polys",
                        "dt_polys",
                        "polys",
                        "boxes",
                        "bboxes",
                    ),
                )
                for index, text in enumerate(texts):
                    yield {
                        "text": text,
                        "confidence": _safe_index(scores, index),
                        "bbox": _safe_index(polys, index),
                    }
            return
        if _first_present(node, ("text", "rec_text", "transcription")) is not None:
            yield node
            return
        for key in ("lines", "ocr", "result", "results", "pages"):
            if key in node:
                yield from _iter_line_entries(node[key])
        return
    if isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        if _is_classic_line(node):
            yield node
            return
        for item in node:
            yield from _iter_line_entries(item)


def _is_classic_line(node: Sequence[Any]) -> bool:
    if (
        len(node) == 2
        and isinstance(node[1], (list, tuple))
        and len(node[1]) == 2
        and isinstance(node[1][0], str)
    ):
        return True
    if (
        len(node) == 2
        and isinstance(node[0], str)
        and isinstance(node[1], (int, float))
        and not isinstance(node[1], bool)
    ):
        return True
    return (
        len(node) == 3
        and isinstance(node[0], str)
        and isinstance(node[1], (int, float))
        and not isinstance(node[1], bool)
    )


def _normalize_paddle_line(entry: Any) -> tuple[str, Any, BBox | None] | None:
    if isinstance(entry, Mapping):
        text = _first_present(entry, ("text", "rec_text", "transcription"))
        if text is None:
            return None
        confidence = _first_present(entry, ("confidence", "conf", "score", "rec_score"))
        box = _first_present(
            entry,
            ("bbox", "box", "points", "poly", "polygon", "dt_poly", "rec_poly"),
        )
        return str(text), confidence, _box_to_bbox(box)
    if isinstance(entry, (list, tuple)):
        if len(entry) == 2 and isinstance(entry[1], (list, tuple)) and len(entry[1]) == 2:
            return str(entry[1][0]), entry[1][1], _box_to_bbox(entry[0])
        if len(entry) == 2 and isinstance(entry[0], str):
            return str(entry[0]), entry[1], None
        if len(entry) == 3 and isinstance(entry[0], str):
            return str(entry[0]), entry[1], _box_to_bbox(entry[2])
    return None


def _first_present(mapping: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return None


def _safe_index(values: Any, index: int) -> Any:
    if isinstance(values, Sequence) and not isinstance(values, (str, bytes)):
        if index < len(values):
            return values[index]
    return None


def _normalize_confidence(value: Any) -> float | None:
    number = _to_float(value)
    if number is None or number < 0:
        return None
    if number > 1.0:
        number = number / 100.0 if number <= 100.0 else 1.0
    return min(max(number, 0.0), 1.0)


def _box_to_bbox(box: Any) -> BBox | None:
    if box is None:
        return None
    if isinstance(box, Mapping):
        x0 = _to_float(box.get("x0", box.get("left")))
        y0 = _to_float(box.get("y0", box.get("top")))
        x1 = _to_float(box.get("x1"))
        y1 = _to_float(box.get("y1"))
        if x0 is None or y0 is None or x1 is None or y1 is None:
            return None
        return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if not isinstance(box, (list, tuple)):
        return None
    if len(box) == 4 and all(not isinstance(item, (list, tuple)) for item in box):
        x0 = _to_float(box[0])
        y0 = _to_float(box[1])
        x1 = _to_float(box[2])
        y1 = _to_float(box[3])
        if x0 is None or y0 is None or x1 is None or y1 is None:
            return None
        return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    points: list[tuple[float, float]] = []
    for point in box:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            return None
        x = _to_float(point[0])
        y = _to_float(point[1])
        if x is None or y is None:
            return None
        points.append((x, y))
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _collect_html_from_raw(node: Any, out: list[str], depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(node, Mapping):
        for key in ("table_html", "pred_html", "html"):
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                out.append(value)
        for key in ("tables", "table_res_list", "table_results", "res"):
            if key in node:
                _collect_html_items(node[key], out)
        for key in ("result", "results", "pages"):
            if key in node:
                _collect_html_from_raw(node[key], out, depth + 1)
        return
    if isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        for item in node:
            if isinstance(item, (Mapping, list, tuple)):
                _collect_html_from_raw(item, out, depth + 1)


def _collect_html_items(node: Any, out: list[str]) -> None:
    if node is None:
        return
    if isinstance(node, str):
        text = node.strip()
        lowered = text.lower()
        if "<table" in lowered or "<tr" in lowered:
            out.append(text)
        return
    if isinstance(node, Mapping):
        for key in ("html", "pred_html", "table_html"):
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                out.append(value)
                return
        for key in ("tables", "table_res_list", "table_results", "res"):
            if key in node:
                _collect_html_items(node[key], out)
        return
    if isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        for item in node:
            _collect_html_items(item, out)


class _SimpleTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[_RawRow]] = []
        self._depth = 0
        self._rows: list[_RawRow] = []
        self._row: _RawRow | None = None
        self._cell: _RawCell | None = None
        self._cell_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            if self._depth == 0:
                self._rows = []
            self._depth += 1
            return
        if self._depth != 1:
            return
        if tag == "tr":
            self._flush_row()
            self._row = _RawRow()
        elif tag in {"td", "th"}:
            self._flush_cell()
            if self._row is None:
                self._row = _RawRow()
            attr_map = {key.lower(): (value or "") for key, value in attrs}
            self._cell = _RawCell(
                rowspan=_parse_span(attr_map.get("rowspan")),
                colspan=_parse_span(attr_map.get("colspan")),
                is_header=(tag == "th"),
            )
            self._cell_text = []
        elif tag == "br" and self._cell is not None:
            self._cell_text.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "table":
            if self._depth == 1:
                self._flush_cell()
                self._flush_row()
                if self._rows:
                    self.tables.append(self._rows)
                self._rows = []
            self._depth = max(0, self._depth - 1)
            return
        if self._depth != 1:
            return
        if tag in {"td", "th"}:
            self._flush_cell()
        elif tag == "tr":
            self._flush_cell()
            self._flush_row()

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._cell is not None:
            self._cell_text.append(data)

    def close(self) -> None:
        super().close()
        if self._depth == 1:
            self._flush_cell()
            self._flush_row()
            if self._rows:
                self.tables.append(self._rows)
            self._rows = []
            self._depth = 0

    def _flush_cell(self) -> None:
        if self._cell is None:
            return
        self._cell.text = _clean_cell_text("".join(self._cell_text))
        if self._row is None:
            self._row = _RawRow()
        self._row.cells.append(self._cell)
        self._cell = None
        self._cell_text = []

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._row is None:
            return
        if self._row.cells:
            self._rows.append(self._row)
        self._row = None


def _parse_span(value: str | None) -> int:
    if value is None:
        return 1
    try:
        parsed = int(value.strip())
    except (TypeError, ValueError):
        return 1
    if parsed <= 0:
        return 1
    return min(parsed, _MAX_HTML_SPAN)


def _clean_cell_text(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _parse_html_tables(
    html: str,
    *,
    page_index: int,
    starting_index: int,
) -> list[TableIR]:
    parser = _SimpleTableParser()
    parser.feed(html)
    parser.close()
    tables: list[TableIR] = []
    for raw_rows in parser.tables:
        table = _build_table_ir(
            raw_rows,
            page_index=page_index,
            table_index=starting_index + len(tables),
        )
        if table is not None:
            tables.append(table)
    return tables


def _build_table_ir(
    raw_rows: list[_RawRow],
    *,
    page_index: int,
    table_index: int,
) -> TableIR | None:
    occupied: set[tuple[int, int]] = set()
    placed: list[tuple[int, int, _RawCell]] = []
    for row_index, raw_row in enumerate(raw_rows):
        col = 0
        for raw_cell in raw_row.cells:
            while any((row_index, col + offset) in occupied for offset in range(raw_cell.colspan)):
                col += 1
            placed.append((row_index, col, raw_cell))
            for row_offset in range(raw_cell.rowspan):
                for col_offset in range(raw_cell.colspan):
                    occupied.add((row_index + row_offset, col + col_offset))
            col += raw_cell.colspan
    if not placed:
        return None

    n_rows = max(row for row, _ in occupied) + 1
    n_cols = max(col for _, col in occupied) + 1
    cells = [
        TableCell(
            row=row,
            col=col,
            row_span=raw_cell.rowspan,
            col_span=raw_cell.colspan,
            raw_text=raw_cell.text,
            normalized_text=raw_cell.text,
        )
        for row, col, raw_cell in placed
    ]
    header_rows = 0
    for raw_row in raw_rows:
        if raw_row.cells and all(cell.is_header for cell in raw_row.cells):
            header_rows += 1
        else:
            break
    return TableIR(
        table_id=f"p{page_index}-paddle-t{table_index + 1}",
        n_rows=n_rows,
        n_cols=n_cols,
        cells=cells,
        header_rows=header_rows,
    )


def _page_dimensions(
    image: object,
    blocks: Sequence[TextBlock],
    tables: Sequence[TableIR],
) -> tuple[float, float]:
    size = getattr(image, "size", None)
    if isinstance(size, (list, tuple)) and len(size) == 2:
        width = _to_float(size[0])
        height = _to_float(size[1])
        if width is not None and height is not None and width > 0 and height > 0:
            return width, height
    xs: list[float] = []
    ys: list[float] = []
    for block in blocks:
        if block.bbox is not None:
            xs.append(block.bbox[2])
            ys.append(block.bbox[3])
    for table in tables:
        if table.bbox is not None:
            xs.append(table.bbox[2])
            ys.append(table.bbox[3])
    return max(1.0, max(xs, default=0.0)), max(1.0, max(ys, default=0.0))
