from __future__ import annotations

from korscan2sheet.postprocess.text_ko import (
    normalize_control_chars,
    normalize_text_ko,
    normalize_whitespace,
    restore_korean_linebreaks,
)


def test_korean_wrapped_word_joins_without_space() -> None:
    assert normalize_text_ko("거래\n명세서") == "거래명세서"
    assert restore_korean_linebreaks("가나다\n라마바") == "가나다라마바"


def test_english_words_keep_space_across_linebreak() -> None:
    assert normalize_text_ko("Hello\nworld") == "Hello world"
    assert normalize_text_ko("Invoice\nTotal") == "Invoice Total"


def test_mixed_script_gets_space() -> None:
    assert normalize_text_ko("한글\nEnglish") == "한글 English"
    assert normalize_text_ko("OCR\n인식") == "OCR 인식"


def test_multiple_spaces_collapse() -> None:
    assert normalize_text_ko("가나다   라마바") == "가나다 라마바"
    assert normalize_whitespace("  가나다   라마바  ") == "가나다 라마바"
    assert normalize_whitespace("가나다\t\t라마바") == "가나다 라마바"


def test_sentence_and_paragraph_breaks_are_preserved() -> None:
    assert (
        normalize_text_ko("첫 문장입니다.\n둘째 문장입니다.") == "첫 문장입니다.\n둘째 문장입니다."
    )
    assert normalize_text_ko("문단1\n\n문단2") == "문단1\n\n문단2"


def test_control_chars_removed_and_deterministic() -> None:
    raw = "가나\x00다\t마"
    assert normalize_control_chars(raw) == "가나다 마"
    assert normalize_text_ko(raw) == "가나다 마"
    assert normalize_text_ko("거래\n명세서") == normalize_text_ko("거래\n명세서")
