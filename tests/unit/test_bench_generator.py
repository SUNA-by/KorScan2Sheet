from __future__ import annotations

import hashlib
import re
from typing import Any

import pytest

from korscan2sheet.bench import generator
from korscan2sheet.bench.generator import (
    FICTIONAL_BUSINESS_NUMBER,
    PRESETS,
    TEMPLATES,
    discover_korean_font,
    generate_dataset,
    generate_sample,
    load_font,
    normalize_presets,
    normalize_templates,
)
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import PageIR


def _all_text(page: PageIR) -> str:
    parts = [block.text for block in page.blocks]
    for table in page.tables:
        parts.extend(cell.raw_text for cell in table.cells)
    return "\n".join(parts)


def _assert_valid_tables(page: PageIR) -> None:
    for table in page.tables:
        occupied: set[tuple[int, int]] = set()
        for cell in table.cells:
            assert cell.row >= 0
            assert cell.col >= 0
            assert cell.row_span >= 1
            assert cell.col_span >= 1
            assert cell.row + cell.row_span <= table.n_rows
            assert cell.col + cell.col_span <= table.n_cols
            for row in range(cell.row, cell.row + cell.row_span):
                for col in range(cell.col, cell.col + cell.col_span):
                    assert (row, col) not in occupied
                    occupied.add((row, col))


@pytest.mark.parametrize("template", TEMPLATES)
def test_generate_clean_template_has_valid_ground_truth(template: str) -> None:
    sample = generate_sample(template, "clean", seed=42)
    try:
        page = sample.ground_truth
        assert sample.sample_id == f"{template}-clean"
        assert sample.template == template
        assert sample.preset == "clean"
        assert sample.seed == 42
        assert sample.image.mode == "RGB"
        assert sample.image.size == (int(page.width), int(page.height))
        assert page.page_index == 0
        assert page.bbox_unit == "px"
        assert page.route == "ocr"
        assert page.engine_used == "synthetic_gt"
        assert len(page.blocks) >= 2
        assert len(page.tables) == 1
        _assert_valid_tables(page)

        text = _all_text(page)
        assert "가상" in text
        business_numbers = set(re.findall(r"\b\d{3}-\d{2}-\d{5}\b", text))
        assert business_numbers <= {FICTIONAL_BUSINESS_NUMBER}
        if template != "official_mixed":
            assert business_numbers == {FICTIONAL_BUSINESS_NUMBER}

        payload: dict[str, Any] = sample.ground_truth_dict()
        assert payload["page_index"] == 0
        assert payload["bbox_unit"] == "px"
        assert payload["engine_used"] == "synthetic_gt"
        assert len(payload["tables"]) == 1
        assert len(payload["tables"][0]["cells"]) == len(page.tables[0].cells)
    finally:
        sample.image.close()


def test_template_specific_structures() -> None:
    invoice = generate_sample("invoice_simple", "clean", seed=42)
    merged = generate_sample("merged_header", "clean", seed=42)
    receipt = generate_sample("receipt_narrow", "clean", seed=42)
    official = generate_sample("official_mixed", "clean", seed=42)
    try:
        invoice_table = invoice.ground_truth.tables[0]
        assert (invoice_table.n_rows, invoice_table.n_cols) == (6, 5)
        assert invoice_table.header_rows == 1
        assert all(cell.row_span == 1 and cell.col_span == 1 for cell in invoice_table.cells)

        merged_table = merged.ground_truth.tables[0]
        assert merged_table.header_rows == 2
        assert (merged_table.n_rows, merged_table.n_cols) == (6, 5)
        assert any(cell.row_span > 1 for cell in merged_table.cells)
        assert any(cell.col_span > 1 for cell in merged_table.cells)

        receipt_table = receipt.ground_truth.tables[0]
        assert (receipt_table.n_rows, receipt_table.n_cols) == (8, 3)
        assert receipt.image.width < invoice.image.width

        official_table = official.ground_truth.tables[0]
        assert official_table.n_cols == 4
        roles = {block.role for block in official.ground_truth.blocks}
        assert {"heading", "header", "paragraph", "footer", "caption"} <= roles
    finally:
        for sample in (invoice, merged, receipt, official):
            sample.image.close()


def test_presets_are_deterministic_distinct_and_keep_ground_truth() -> None:
    digests: dict[str, str] = {}
    tables_by_preset: dict[str, Any] = {}
    for preset in PRESETS:
        first = generate_sample("invoice_simple", preset, seed=42)
        second = generate_sample("invoice_simple", preset, seed=42)
        try:
            assert first.image.mode == "RGB"
            assert first.image.width > 0
            assert first.image.height > 0
            assert first.image.tobytes() == second.image.tobytes()
            assert first.ground_truth_dict() == second.ground_truth_dict()
            digests[preset] = hashlib.sha256(first.image.tobytes()).hexdigest()
            tables_by_preset[preset] = first.ground_truth_dict()["tables"]
        finally:
            first.image.close()
            second.image.close()

    assert set(PRESETS) == {
        "clean",
        "rotate_3deg",
        "noise_blur",
        "jpeg_lowq",
        "red_stamp",
        "mixed_dpi",
    }
    assert len(set(digests.values())) == len(PRESETS)
    for preset in PRESETS:
        assert tables_by_preset[preset] == tables_by_preset["clean"]


def test_different_seed_changes_document_deterministically() -> None:
    sample_a = generate_sample("invoice_simple", "clean", seed=42)
    sample_b = generate_sample("invoice_simple", "clean", seed=43)
    try:
        assert sample_a.ground_truth_dict() != sample_b.ground_truth_dict()
        assert sample_a.image.tobytes() != sample_b.image.tobytes()
    finally:
        sample_a.image.close()
        sample_b.image.close()


def test_generate_dataset_is_template_major_and_deterministic() -> None:
    samples = list(generate_dataset(["invoice_simple", "receipt_narrow"], ["clean"], seed=7))
    try:
        assert [sample.sample_id for sample in samples] == [
            "invoice_simple-clean",
            "receipt_narrow-clean",
        ]
        assert all(sample.seed == 7 for sample in samples)
    finally:
        for sample in samples:
            sample.image.close()

    assert normalize_templates("receipt_narrow, invoice_simple,receipt_narrow") == (
        "receipt_narrow",
        "invoice_simple",
    )
    assert normalize_presets(["clean", "red_stamp"]) == ("clean", "red_stamp")
    assert normalize_templates(None) == TEMPLATES
    assert normalize_presets(None) == PRESETS


def test_generator_falls_back_when_no_system_font_is_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(generator, "discover_korean_font", lambda: None)

    font = load_font(24)
    assert font is not None

    sample = generate_sample("invoice_simple", "clean", seed=42)
    try:
        assert sample.image.mode == "RGB"
        assert sample.image.size == (1240, 1754)
        assert FICTIONAL_BUSINESS_NUMBER in _all_text(sample.ground_truth)
    finally:
        sample.image.close()


def test_discover_korean_font_returns_file_or_none() -> None:
    font = discover_korean_font()
    assert font is None or font.is_file()


def test_generator_rejects_unknown_template_or_preset() -> None:
    with pytest.raises(AppError) as template_exc:
        generate_sample("not-a-template", "clean", seed=42)
    assert template_exc.value.code == ErrorCode.E_INVALID_OPTION
    assert template_exc.value.exit_code == 2

    with pytest.raises(AppError) as preset_exc:
        generate_sample("invoice_simple", "not-a-preset", seed=42)
    assert preset_exc.value.code == ErrorCode.E_INVALID_OPTION

    with pytest.raises(AppError) as empty_exc:
        normalize_templates([])
    assert empty_exc.value.code == ErrorCode.E_INVALID_OPTION

    with pytest.raises(AppError) as unknown_exc:
        normalize_presets("clean,unknown")
    assert unknown_exc.value.code == ErrorCode.E_INVALID_OPTION
