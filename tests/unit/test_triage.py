from __future__ import annotations

from korscan2sheet.core.triage import (
    HYBRID_IMAGE_COVERAGE,
    MAX_BROKEN_RATIO,
    MIN_NATIVE_CHARS,
    PageProbe,
    classify_page,
)

# 200x200 pt page -> 40 area units of 1000 pt²; 40 chars = 1.0 char/unit.
_SMALL_PDF = {"page_width_pt": 200.0, "page_height_pt": 200.0}
_A4_PDF = {"page_width_pt": 595.0, "page_height_pt": 842.0}
_DIGITAL_TEXT = (
    "거래명세서 공급자 한국상사 합계 1,234,000원 Invoice total 2026-05-01 품목 수량 단가 금액"
)


def test_image_is_always_ocr() -> None:
    decision = classify_page(PageProbe(source_kind="image", text=_DIGITAL_TEXT))
    assert decision.route == "ocr"
    assert decision.reason == "image input"


def test_pdf_with_sufficient_digital_text_is_native_pdf() -> None:
    decision = classify_page(
        PageProbe(source_kind="pdf", text=_DIGITAL_TEXT, **_A4_PDF),
    )
    assert decision.route == "native_pdf"
    assert decision.text_length >= MIN_NATIVE_CHARS
    assert decision.broken_ratio == 0.0
    assert decision.char_density > 0.0
    assert decision.reason == "sufficient digital text"


def test_pdf_without_text_is_ocr() -> None:
    decision = classify_page(PageProbe(source_kind="pdf", text="", **_A4_PDF))
    assert decision.route == "ocr"
    assert decision.text_length == 0
    assert decision.reason == "no extractable text"

    whitespace_only = classify_page(PageProbe(source_kind="pdf", text=" \n\t ", **_A4_PDF))
    assert whitespace_only.route == "ocr"
    assert whitespace_only.text_length == 0


def test_pdf_with_short_text_is_ocr() -> None:
    text = "가" * (MIN_NATIVE_CHARS - 1)
    decision = classify_page(PageProbe(source_kind="pdf", text=text, **_SMALL_PDF))
    assert decision.route == "ocr"
    assert "insufficient text" in decision.reason


def test_pdf_with_sparse_text_density_is_ocr() -> None:
    text = "가" * (MIN_NATIVE_CHARS + 5)
    decision = classify_page(
        PageProbe(
            source_kind="pdf",
            text=text,
            page_width_pt=2000.0,
            page_height_pt=2000.0,
        )
    )
    assert decision.route == "ocr"
    assert "text density" in decision.reason


def test_replacement_characters_force_ocr() -> None:
    text = _DIGITAL_TEXT[:20] + "\ufffd" * 5
    decision = classify_page(PageProbe(source_kind="pdf", text=text, **_A4_PDF))
    assert decision.route == "ocr"
    assert decision.broken_char_count == 5
    assert decision.broken_ratio > MAX_BROKEN_RATIO
    assert "broken character ratio" in decision.reason


def test_private_use_area_glyphs_force_ocr() -> None:
    text = _DIGITAL_TEXT[:20] + "\ue000\ue001\ue002"
    decision = classify_page(PageProbe(source_kind="pdf", text=text, **_A4_PDF))
    assert decision.route == "ocr"
    assert decision.broken_char_count == 3
    assert decision.broken_ratio > MAX_BROKEN_RATIO


def test_low_broken_ratio_is_tolerated() -> None:
    base = "가" * (MIN_NATIVE_CHARS - 1)
    text = base + "\ufffd"
    decision = classify_page(PageProbe(source_kind="pdf", text=text, **_SMALL_PDF))
    assert decision.text_length == MIN_NATIVE_CHARS
    assert decision.broken_char_count == 1
    assert decision.broken_ratio == MAX_BROKEN_RATIO
    assert decision.route == "native_pdf"


def test_force_ocr_overrides_digital_route() -> None:
    probe = PageProbe(source_kind="pdf", text=_DIGITAL_TEXT, **_A4_PDF)
    assert classify_page(probe).route == "native_pdf"

    forced = classify_page(probe, force_ocr=True)
    assert forced.route == "ocr"
    assert forced.reason == "force_ocr"

    forced_image = classify_page(
        PageProbe(source_kind="image", text=_DIGITAL_TEXT),
        force_ocr=True,
    )
    assert forced_image.route == "ocr"


def test_digital_text_with_large_embedded_image_is_hybrid() -> None:
    hybrid = classify_page(
        PageProbe(
            source_kind="pdf",
            text=_DIGITAL_TEXT,
            image_coverage=HYBRID_IMAGE_COVERAGE,
            **_A4_PDF,
        )
    )
    assert hybrid.route == "hybrid"
    assert "image coverage" in hybrid.reason

    mostly_text = classify_page(
        PageProbe(
            source_kind="pdf",
            text=_DIGITAL_TEXT,
            image_coverage=0.25,
            **_A4_PDF,
        )
    )
    assert mostly_text.route == "native_pdf"


def test_missing_page_dimensions_skip_density_check() -> None:
    text = "가" * MIN_NATIVE_CHARS
    decision = classify_page(PageProbe(source_kind="pdf", text=text))
    assert decision.route == "native_pdf"
    assert decision.char_density == 0.0


def test_text_length_ignores_whitespace() -> None:
    decision = classify_page(
        PageProbe(source_kind="pdf", text="가 나\n다\t라", **_A4_PDF),
    )
    assert decision.text_length == 4
    assert decision.route == "ocr"
