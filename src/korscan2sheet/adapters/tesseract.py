from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from typing import Any, Final

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import PageIR, TextBlock

__all__ = [
    "TESSERACT_ENGINE_NAME",
    "TesseractEngine",
    "parse_tesseract_data",
]

TESSERACT_ENGINE_NAME: Final = "tesseract"
_TESSERACT_LANG: Final = "kor+eng"
_TESSERACT_BINARY: Final = "tesseract"


@dataclass
class _LineAccumulator:
    words: list[str] = field(default_factory=list)
    confidences: list[float] = field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None

    def add(
        self,
        word: str,
        confidence: float,
        bbox: tuple[float, float, float, float],
    ) -> None:
        self.words.append(word)
        self.confidences.append(confidence)
        if self.bbox is None:
            self.bbox = bbox
            return
        x0, y0, x1, y1 = self.bbox
        self.bbox = (
            min(x0, bbox[0]),
            min(y0, bbox[1]),
            max(x1, bbox[2]),
            max(y1, bbox[3]),
        )


class TesseractEngine(BaseOCREngine):
    """Optional pytesseract adapter with line-level TextBlock extraction."""

    name = TESSERACT_ENGINE_NAME

    def is_available(self) -> bool:
        available, _ = self._availability()
        return available

    def availability_reason(self) -> str:
        _, reason = self._availability()
        return reason

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            supports_tables=False,
            supports_merge=False,
            supports_confidence=True,
            requires_models=False,
            supported_langs=["kor", "eng"],
        )

    def _availability(self) -> tuple[bool, str]:
        try:
            import_module("pytesseract")
        except Exception as exc:
            return False, f"pytesseract is not importable: {type(exc).__name__}"
        if shutil.which(_TESSERACT_BINARY) is None:
            return False, "tesseract binary not found on PATH"
        return True, "ready"

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        try:
            pytesseract = import_module("pytesseract")
        except Exception as exc:
            raise AppError(
                ErrorCode.E_ENGINE_MISSING,
                "tesseract engine is not available: pytesseract is not installed",
                hint="Install the ocr-tesseract extra and the Tesseract binary.",
                context={"engine": self.name, "page_index": page_index},
                cause=exc,
            ) from exc
        if shutil.which(_TESSERACT_BINARY) is None:
            raise AppError(
                ErrorCode.E_ENGINE_MISSING,
                "tesseract engine is not available: tesseract binary not found on PATH",
                hint="Install Tesseract OCR and ensure `tesseract` is on PATH.",
                context={"engine": self.name, "page_index": page_index},
            )
        if image is None:
            raise AppError(
                ErrorCode.E_EMPTY_OUTPUT,
                "tesseract requires a raster page image",
                context={"engine": self.name, "page_index": page_index},
            )

        output_dict = getattr(getattr(pytesseract, "Output", None), "DICT", "dict")
        try:
            raw_data = pytesseract.image_to_data(
                image,
                lang=_TESSERACT_LANG,
                output_type=output_dict,
            )
            blocks = parse_tesseract_data(raw_data, page_index=page_index)
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.E_ENGINE_RUNTIME,
                "tesseract OCR failed while processing page",
                context={"engine": self.name, "page_index": page_index},
                cause=exc,
            ) from exc

        width, height = _page_dimensions(image, blocks)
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
            tables=[],
            warnings=[],
        )
        return EngineResult(page=page)


def parse_tesseract_data(data: Any, page_index: int = 0) -> list[TextBlock]:
    """Convert pytesseract ``image_to_data(output_type=DICT)`` into line TextBlocks."""
    if not isinstance(data, Mapping):
        raise ValueError("tesseract image_to_data result must be a mapping")
    texts_raw = data.get("text")
    if texts_raw is None:
        return []
    if isinstance(texts_raw, (str, bytes)) or not isinstance(texts_raw, Sequence):
        raise ValueError("tesseract 'text' column must be a sequence")

    count = len(texts_raw)
    texts = list(texts_raw)
    confs = _column(data, "conf", count, default=-1)
    lefts = _column(data, "left", count, default=0)
    tops = _column(data, "top", count, default=0)
    widths = _column(data, "width", count, default=0)
    heights = _column(data, "height", count, default=0)
    block_nums = _column(data, "block_num", count, default=0)
    par_nums = _column(data, "par_num", count, default=0)
    line_nums = _column(data, "line_num", count, default=0)

    lines: dict[tuple[int, int, int], _LineAccumulator] = {}
    for index in range(count):
        raw_text = texts[index]
        if raw_text is None:
            continue
        word = str(raw_text).strip()
        if not word:
            continue
        confidence = _to_float(confs[index])
        # Tesseract reports -1 for non-text layout rows (blocks/paragraphs/lines).
        if confidence is None or confidence < 0:
            continue
        normalized_confidence = min(max(confidence / 100.0, 0.0), 1.0)
        left = _to_float(lefts[index]) or 0.0
        top = _to_float(tops[index]) or 0.0
        width = max(0.0, _to_float(widths[index]) or 0.0)
        height = max(0.0, _to_float(heights[index]) or 0.0)
        key = (
            _to_int(block_nums[index]),
            _to_int(par_nums[index]),
            _to_int(line_nums[index]),
        )
        accumulator = lines.get(key)
        if accumulator is None:
            accumulator = _LineAccumulator()
            lines[key] = accumulator
        accumulator.add(
            word,
            normalized_confidence,
            (left, top, left + width, top + height),
        )

    blocks: list[TextBlock] = []
    for order, accumulator in enumerate(lines.values()):
        if not accumulator.words:
            continue
        blocks.append(
            TextBlock(
                block_id=f"p{page_index}-tess-b{order + 1}",
                role="paragraph",
                text=" ".join(accumulator.words),
                bbox=accumulator.bbox,
                confidence=sum(accumulator.confidences) / len(accumulator.confidences),
                reading_order=order,
            )
        )
    return blocks


def _column(
    data: Mapping[str, Any],
    key: str,
    count: int,
    *,
    default: Any,
) -> list[Any]:
    raw = data.get(key)
    if raw is None:
        return [default] * count
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ValueError(f"tesseract {key!r} column must be a sequence")
    values = list(raw)
    if len(values) < count:
        values.extend([default] * (count - len(values)))
    return values[:count]


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int:
    number = _to_float(value)
    return int(number) if number is not None else 0


def _page_dimensions(image: object, blocks: Sequence[TextBlock]) -> tuple[float, float]:
    size = getattr(image, "size", None)
    if isinstance(size, (list, tuple)) and len(size) == 2:
        width = _to_float(size[0])
        height = _to_float(size[1])
        if width is not None and height is not None and width > 0 and height > 0:
            return width, height
    max_x = max(
        (block.bbox[2] for block in blocks if block.bbox is not None),
        default=0.0,
    )
    max_y = max(
        (block.bbox[3] for block in blocks if block.bbox is not None),
        default=0.0,
    )
    return max(1.0, max_x), max(1.0, max_y)
