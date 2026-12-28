from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "HYBRID_IMAGE_COVERAGE",
    "MAX_BROKEN_RATIO",
    "MIN_CHAR_DENSITY_PER_1000PT2",
    "MIN_NATIVE_CHARS",
    "PageProbe",
    "Route",
    "SourceKind",
    "TriageDecision",
    "classify_page",
]

Route = Literal["native_pdf", "ocr", "hybrid"]
SourceKind = Literal["image", "pdf"]

MIN_NATIVE_CHARS = 20
# Non-whitespace characters per 1000 pt² of page area.
MIN_CHAR_DENSITY_PER_1000PT2 = 0.02
# Broken ToUnicode mappings typically surface as U+FFFD or Private Use Area glyphs.
MAX_BROKEN_RATIO = 0.05
HYBRID_IMAGE_COVERAGE = 0.5


@dataclass(frozen=True)
class PageProbe:
    """Signals collected per page before choosing an extraction route."""

    source_kind: SourceKind
    text: str = ""
    page_width_pt: float | None = None
    page_height_pt: float | None = None
    image_coverage: float = 0.0


@dataclass(frozen=True)
class TriageDecision:
    route: Route
    text_length: int
    broken_char_count: int
    broken_ratio: float
    char_density: float
    image_coverage: float
    reason: str


def classify_page(probe: PageProbe, *, force_ocr: bool = False) -> TriageDecision:
    """Decide whether a page should use native PDF, OCR, or hybrid extraction."""
    text_length, broken_count = _count_text_chars(probe.text)
    broken_ratio = broken_count / text_length if text_length else 0.0
    char_density = _char_density(text_length, probe.page_width_pt, probe.page_height_pt)
    coverage = max(0.0, min(1.0, float(probe.image_coverage)))

    def decision(route: Route, reason: str) -> TriageDecision:
        return TriageDecision(
            route=route,
            text_length=text_length,
            broken_char_count=broken_count,
            broken_ratio=broken_ratio,
            char_density=char_density,
            image_coverage=coverage,
            reason=reason,
        )

    if force_ocr:
        return decision("ocr", "force_ocr")
    if probe.source_kind != "pdf":
        return decision("ocr", "image input")
    if text_length == 0:
        return decision("ocr", "no extractable text")
    if broken_ratio > MAX_BROKEN_RATIO:
        return decision(
            "ocr",
            f"broken character ratio {broken_ratio:.3f} > {MAX_BROKEN_RATIO:.3f}",
        )
    if text_length < MIN_NATIVE_CHARS:
        return decision(
            "ocr",
            f"insufficient text ({text_length} < {MIN_NATIVE_CHARS} chars)",
        )
    if _has_page_area(probe) and char_density < MIN_CHAR_DENSITY_PER_1000PT2:
        return decision(
            "ocr",
            f"text density {char_density:.4f} < {MIN_CHAR_DENSITY_PER_1000PT2:.4f}",
        )
    if coverage >= HYBRID_IMAGE_COVERAGE:
        return decision("hybrid", f"digital text with image coverage {coverage:.2f}")
    return decision("native_pdf", "sufficient digital text")


def _count_text_chars(text: str) -> tuple[int, int]:
    length = 0
    broken = 0
    for char in text:
        if char.isspace():
            continue
        length += 1
        if char == "\ufffd" or unicodedata.category(char) == "Co":
            broken += 1
    return length, broken


def _has_page_area(probe: PageProbe) -> bool:
    return (
        probe.page_width_pt is not None
        and probe.page_height_pt is not None
        and probe.page_width_pt > 0
        and probe.page_height_pt > 0
    )


def _char_density(
    text_length: int,
    width_pt: float | None,
    height_pt: float | None,
) -> float:
    if text_length <= 0 or width_pt is None or height_pt is None or width_pt <= 0 or height_pt <= 0:
        return 0.0
    return text_length / ((width_pt * height_pt) / 1000.0)
