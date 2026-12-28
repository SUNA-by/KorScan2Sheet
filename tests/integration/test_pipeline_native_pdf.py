from __future__ import annotations

import json
from pathlib import Path

import pytest

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.adapters.mock import MockOCREngine
from korscan2sheet.config import RunConfig
from korscan2sheet.core import pipeline as pipeline_module
from korscan2sheet.core.pipeline import PipelineRunner
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.io.native_pdf import (
    NATIVE_PDF_ENGINE,
    W_NATIVE_PDF_FALLBACK,
    NativePdfResult,
)
from korscan2sheet.ir import DocumentIR, WarningItem
from tests.pdf_factory import write_pdf

_DIGITAL_TEXT = "Digital invoice text with enough characters for native routing."


class _RecordingEngine(BaseOCREngine):
    """Mock engine wrapper that records which pages actually reached OCR."""

    name = "mock"

    def __init__(self) -> None:
        self._inner = MockOCREngine()
        self.calls: list[int] = []

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> EngineCapabilities:
        return self._inner.capabilities()

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        self.calls.append(page_index)
        return self._inner.run_page(page_index, image=image)


def _write_mixed_pdf(path: Path) -> Path:
    write_pdf(path, [[_DIGITAL_TEXT], []], page_size=(200.0, 200.0))
    return path


def test_pipeline_uses_native_pdf_for_digital_page_and_ocr_for_scanned_page(
    tmp_path: Path,
) -> None:
    input_path = _write_mixed_pdf(tmp_path / "mixed.pdf")
    out_dir = tmp_path / "out"
    engine = _RecordingEngine()

    result = PipelineRunner(RunConfig(engine="mock")).run(
        input_path,
        out_dir,
        formats="ir",
        engine=engine,
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert engine.calls == [1]
    assert result.manifest.engine_actual_per_page == [NATIVE_PDF_ENGINE, "mock"]
    assert result.manifest.processed_pages == 2
    assert [page.page_index for page in result.document.pages] == [0, 1]
    assert [page.route for page in result.document.pages] == ["native_pdf", "ocr"]
    assert [page.engine_used for page in result.document.pages] == [NATIVE_PDF_ENGINE, "mock"]
    assert [page.bbox_unit for page in result.document.pages] == ["pt", "px"]

    native_page, ocr_page = result.document.pages
    assert (native_page.width, native_page.height) == (200.0, 200.0)
    assert [block.text for block in native_page.blocks] == [_DIGITAL_TEXT]
    assert [block.reading_order for block in native_page.blocks] == [0]
    assert native_page.blocks[0].confidence is None
    assert native_page.blocks[0].bbox is not None
    assert native_page.tables == []
    assert ocr_page.tables != []
    assert all(table.confidence is not None for table in ocr_page.tables)

    manifest_raw = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_raw["engine_actual_per_page"] == [NATIVE_PDF_ENGINE, "mock"]
    assert manifest_raw["engine_requested"] == "mock"
    assert manifest_raw["page_count"] == 2
    assert manifest_raw["processed_pages"] == 2

    ir_raw = json.loads((out_dir / "mixed.ir.json").read_text(encoding="utf-8"))
    assert [page["route"] for page in ir_raw["pages"]] == ["native_pdf", "ocr"]
    assert [page["engine_used"] for page in ir_raw["pages"]] == [NATIVE_PDF_ENGINE, "mock"]
    ir_document = DocumentIR.model_validate(ir_raw)
    assert [page.route for page in ir_document.pages] == ["native_pdf", "ocr"]
    assert [page.engine_used for page in ir_document.pages] == [NATIVE_PDF_ENGINE, "mock"]


def test_pipeline_force_ocr_sends_digital_page_to_ocr_engine(tmp_path: Path) -> None:
    input_path = _write_mixed_pdf(tmp_path / "mixed.pdf")
    out_dir = tmp_path / "forced"
    engine = _RecordingEngine()

    result = PipelineRunner(RunConfig(engine="mock", force_ocr=True)).run(
        input_path,
        out_dir,
        formats="ir",
        engine=engine,
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert engine.calls == [0, 1]
    assert result.manifest.engine_actual_per_page == ["mock", "mock"]
    assert [page.route for page in result.document.pages] == ["ocr", "ocr"]
    assert [page.engine_used for page in result.document.pages] == ["mock", "mock"]
    assert [page.bbox_unit for page in result.document.pages] == ["px", "px"]

    manifest_raw = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_raw["engine_actual_per_page"] == ["mock", "mock"]
    ir_raw = json.loads((out_dir / "mixed.ir.json").read_text(encoding="utf-8"))
    assert [page["route"] for page in ir_raw["pages"]] == ["ocr", "ocr"]
    assert [page["engine_used"] for page in ir_raw["pages"]] == ["mock", "mock"]


def test_pipeline_native_pdf_empty_extraction_falls_back_with_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_mixed_pdf(tmp_path / "mixed.pdf")
    out_dir = tmp_path / "fallback"
    engine = _RecordingEngine()

    def _empty_extract(input_path: str | Path, page_index: int, **_: object) -> NativePdfResult:
        return NativePdfResult(
            page=None,
            warning=WarningItem(
                code=W_NATIVE_PDF_FALLBACK,
                message="Native PDF extraction produced no text",
                page_index=page_index,
                context={"reason": "empty"},
            ),
        )

    monkeypatch.setattr(pipeline_module, "extract_native_pdf_page", _empty_extract)

    result = PipelineRunner(RunConfig(engine="mock", allow_fallback=True)).run(
        input_path,
        out_dir,
        formats="ir",
        engine=engine,
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert engine.calls == [0, 1]
    assert result.manifest.engine_actual_per_page == ["mock", "mock"]
    first_page = result.document.pages[0]
    assert first_page.route == "native_pdf"
    assert first_page.engine_used == "mock"
    assert first_page.bbox_unit == "px"
    assert first_page.tables != []
    fallback_warnings = [
        warning for warning in first_page.warnings if warning.code == W_NATIVE_PDF_FALLBACK
    ]
    assert len(fallback_warnings) == 1
    fallback_warning = fallback_warnings[0]
    assert fallback_warning.page_index == 0
    assert fallback_warning.context["reason"] == "empty"
    assert fallback_warning.context["fallback_engine"] == "mock"
    assert any(
        warning.code == W_NATIVE_PDF_FALLBACK and warning.page_index == 0
        for warning in result.warnings
    )
    assert result.manifest.warnings_count == len(result.warnings) == 3

    manifest_raw = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_raw["engine_actual_per_page"] == ["mock", "mock"]
    assert manifest_raw["warnings_count"] == 3
    ir_raw = json.loads((out_dir / "mixed.ir.json").read_text(encoding="utf-8"))
    assert ir_raw["pages"][0]["engine_used"] == "mock"
    assert ir_raw["pages"][0]["route"] == "native_pdf"
    assert any(
        warning["code"] == W_NATIVE_PDF_FALLBACK for warning in ir_raw["pages"][0]["warnings"]
    )


def test_pipeline_native_pdf_exception_falls_back_with_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_mixed_pdf(tmp_path / "mixed.pdf")
    out_dir = tmp_path / "fallback_exception"
    engine = _RecordingEngine()

    def _raising_extract(input_path: str | Path, page_index: int, **_: object) -> NativePdfResult:
        raise RuntimeError("synthetic native extraction failure")

    monkeypatch.setattr(pipeline_module, "extract_native_pdf_page", _raising_extract)

    result = PipelineRunner(RunConfig(engine="mock", allow_fallback=True)).run(
        input_path,
        out_dir,
        formats="ir",
        engine=engine,
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert engine.calls == [0, 1]
    assert result.manifest.engine_actual_per_page == ["mock", "mock"]
    first_page = result.document.pages[0]
    assert first_page.engine_used == "mock"
    fallback_warning = next(
        warning for warning in first_page.warnings if warning.code == W_NATIVE_PDF_FALLBACK
    )
    assert fallback_warning.context["reason"] == "exception"
    assert fallback_warning.context["error"] == "RuntimeError"
    assert fallback_warning.context["fallback_engine"] == "mock"


def test_pipeline_native_pdf_failure_without_fallback_raises_empty_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_mixed_pdf(tmp_path / "mixed.pdf")
    out_dir = tmp_path / "no_fallback"
    engine = _RecordingEngine()

    def _empty_extract(input_path: str | Path, page_index: int, **_: object) -> NativePdfResult:
        return NativePdfResult(
            page=None,
            warning=WarningItem(
                code=W_NATIVE_PDF_FALLBACK,
                message="Native PDF extraction produced no text",
                page_index=page_index,
                context={"reason": "empty"},
            ),
        )

    monkeypatch.setattr(pipeline_module, "extract_native_pdf_page", _empty_extract)

    with pytest.raises(AppError) as exc:
        PipelineRunner(RunConfig(engine="mock", allow_fallback=False)).run(
            input_path,
            out_dir,
            formats="ir",
            engine=engine,
        )

    assert exc.value.code == ErrorCode.E_EMPTY_OUTPUT
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert exc.value.context == {"page_index": 0, "reason": "empty"}
    assert engine.calls == []
    assert not out_dir.exists()
