from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.adapters.fallback_grid import (
    FALLBACK_GRID_ENGINE_NAME,
    W_FALLBACK_NO_GRID,
    FallbackGridEngine,
)
from korscan2sheet.cli.main import main
from korscan2sheet.config import RunConfig
from korscan2sheet.core import pipeline as pipeline_module
from korscan2sheet.core.pipeline import W_ENGINE_FALLBACK, PipelineRunner
from korscan2sheet.errors import AppError, ErrorCode, ExitCode


def _write_grid_scan(path: Path, *, grid: bool = True) -> Path:
    image = Image.new("RGB", (420, 320), (255, 255, 255))
    if grid:
        draw = ImageDraw.Draw(image)
        xs = (40, 220, 380)
        ys = (30, 100, 190, 290)
        for y in ys:
            draw.line((xs[0], y, xs[-1], y), fill=(0, 0, 0), width=4)
        for x in xs:
            draw.line((x, ys[0], x, ys[-1]), fill=(0, 0, 0), width=4)
    image.save(path)
    return path


class _FailingEngine(BaseOCREngine):
    name = "failing"

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error or AppError(
            ErrorCode.E_ENGINE_RUNTIME,
            "synthetic OCR engine failure",
        )

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            supports_tables=True,
            supports_merge=True,
            supports_confidence=True,
            requires_models=False,
            supported_langs=["ko", "en"],
        )

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        raise self.error


class _FailingFallbackGridEngine(_FailingEngine):
    name = FALLBACK_GRID_ENGINE_NAME


@pytest.mark.parametrize(
    "failure",
    [
        AppError(ErrorCode.E_ENGINE_RUNTIME, "synthetic OCR engine failure"),
        RuntimeError("synthetic OCR runtime crash"),
    ],
)
def test_pipeline_degrades_to_fallback_grid_when_allowed(
    tmp_path: Path,
    failure: Exception,
) -> None:
    input_path = _write_grid_scan(tmp_path / "grid.png")
    out_dir = tmp_path / "out"

    result = PipelineRunner(RunConfig(engine="failing", allow_fallback=True)).run(
        input_path,
        out_dir,
        formats="ir",
        engine=_FailingEngine(failure),
    )

    assert result.exit_code == ExitCode.SUCCESS
    page = result.document.pages[0]
    assert page.route == "ocr"
    assert page.engine_used == FALLBACK_GRID_ENGINE_NAME
    assert len(page.tables) == 1
    table = page.tables[0]
    assert (table.n_rows, table.n_cols) == (3, 2)
    assert len(table.cells) == 6
    assert all(cell.raw_text == "" for cell in table.cells)
    assert all(cell.source_flags == ["fallback_grid_no_text"] for cell in table.cells)

    fallback_warnings = [warning for warning in page.warnings if warning.code == W_ENGINE_FALLBACK]
    assert len(fallback_warnings) == 1
    warning = fallback_warnings[0]
    assert warning.page_index == 0
    assert warning.context["requested_engine"] == "failing"
    assert warning.context["fallback_engine"] == FALLBACK_GRID_ENGINE_NAME
    assert warning.context["error_code"] == ErrorCode.E_ENGINE_RUNTIME.value
    assert any(item.code == W_ENGINE_FALLBACK and item.page_index == 0 for item in result.warnings)

    assert result.manifest.engine_requested == "failing"
    assert result.manifest.engine_actual_per_page == [FALLBACK_GRID_ENGINE_NAME]
    assert result.manifest.table_count == 1
    assert result.manifest.processed_pages == 1
    assert result.manifest.warnings_count == len(result.warnings)

    manifest_raw = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_raw["engine_requested"] == "failing"
    assert manifest_raw["engine_actual_per_page"] == [FALLBACK_GRID_ENGINE_NAME]
    ir_raw = json.loads((out_dir / "grid.ir.json").read_text(encoding="utf-8"))
    assert ir_raw["pages"][0]["engine_used"] == FALLBACK_GRID_ENGINE_NAME
    assert ir_raw["pages"][0]["route"] == "ocr"
    assert any(item["code"] == W_ENGINE_FALLBACK for item in ir_raw["pages"][0]["warnings"])


def test_pipeline_engine_failure_without_fallback_propagates_app_error(tmp_path: Path) -> None:
    input_path = _write_grid_scan(tmp_path / "grid.png")
    out_dir = tmp_path / "no_fallback"

    with pytest.raises(AppError) as exc:
        PipelineRunner(RunConfig(engine="failing", allow_fallback=False)).run(
            input_path,
            out_dir,
            formats="ir",
            engine=_FailingEngine(),
        )

    assert exc.value.code == ErrorCode.E_ENGINE_RUNTIME
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert not out_dir.exists()


def test_pipeline_propagates_error_when_fallback_grid_also_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_grid_scan(tmp_path / "grid.png")
    out_dir = tmp_path / "fallback_failure"

    def _create(name: str) -> BaseOCREngine:
        if name == FALLBACK_GRID_ENGINE_NAME:
            return _FailingFallbackGridEngine(
                AppError(ErrorCode.E_ENGINE_RUNTIME, "fallback grid failed")
            )
        raise AssertionError(f"unexpected engine request: {name}")

    monkeypatch.setattr(pipeline_module, "create_engine", _create)

    with pytest.raises(AppError) as exc:
        PipelineRunner(RunConfig(engine="failing", preprocess="none", allow_fallback=True)).run(
            input_path,
            out_dir,
            formats="ir",
            engine=_FailingEngine(),
        )

    assert exc.value.code == ErrorCode.E_ENGINE_RUNTIME
    assert exc.value.message == "fallback grid failed"
    assert not out_dir.exists()


def test_pipeline_fallback_blank_scan_reports_no_grid_warning(tmp_path: Path) -> None:
    input_path = _write_grid_scan(tmp_path / "blank.png", grid=False)
    out_dir = tmp_path / "blank_out"

    result = PipelineRunner(
        RunConfig(engine="failing", preprocess="none", allow_fallback=True)
    ).run(
        input_path,
        out_dir,
        formats="ir",
        engine=_FailingEngine(),
    )

    assert result.exit_code == ExitCode.SUCCESS
    page = result.document.pages[0]
    assert page.engine_used == FALLBACK_GRID_ENGINE_NAME
    assert page.tables == []
    codes = [warning.code for warning in page.warnings]
    assert W_ENGINE_FALLBACK in codes
    assert W_FALLBACK_NO_GRID in codes
    assert result.manifest.engine_actual_per_page == [FALLBACK_GRID_ENGINE_NAME]
    assert result.manifest.table_count == 0


def test_pipeline_engine_initialization_failure_uses_fallback_grid_when_allowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_grid_scan(tmp_path / "grid.png")
    out_dir = tmp_path / "init_fallback"
    original_create = pipeline_module.create_engine
    requested: list[str] = []

    def _create(name: str) -> BaseOCREngine:
        requested.append(name)
        if name == "broken":
            raise AppError(ErrorCode.E_ENGINE_MISSING, "engine not installed")
        return original_create(name)

    monkeypatch.setattr(pipeline_module, "create_engine", _create)

    result = PipelineRunner(RunConfig(engine="broken", preprocess="none", allow_fallback=True)).run(
        input_path, out_dir, formats="ir"
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert requested == ["broken", FALLBACK_GRID_ENGINE_NAME]
    page = result.document.pages[0]
    assert page.engine_used == FALLBACK_GRID_ENGINE_NAME
    warning = next(item for item in page.warnings if item.code == W_ENGINE_FALLBACK)
    assert warning.context["requested_engine"] == "broken"
    assert warning.context["fallback_engine"] == FALLBACK_GRID_ENGINE_NAME
    assert warning.context["error_code"] == ErrorCode.E_ENGINE_MISSING.value
    assert result.manifest.engine_requested == "broken"
    assert result.manifest.engine_actual_per_page == [FALLBACK_GRID_ENGINE_NAME]


def test_cli_convert_allow_fallback_degrades_failing_engine(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_grid_scan(tmp_path / "grid.png")
    original_create = pipeline_module.create_engine

    def _create(name: str) -> BaseOCREngine:
        if name == "failing":
            return _FailingEngine()
        return original_create(name)

    monkeypatch.setattr(pipeline_module, "create_engine", _create)

    rejected_out = tmp_path / "cli_rejected"
    rejected_code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(rejected_out),
            "--format",
            "ir",
            "--engine",
            "failing",
            "--preprocess",
            "none",
            "--no-allow-fallback",
        ]
    )
    rejected_capture = capsys.readouterr()
    assert rejected_code == int(ExitCode.CONVERSION_ERROR)
    assert json.loads(rejected_capture.err)["code"] == ErrorCode.E_ENGINE_RUNTIME.value
    assert not rejected_out.exists()

    accepted_out = tmp_path / "cli_accepted"
    accepted_code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(accepted_out),
            "--format",
            "ir",
            "--engine",
            "failing",
            "--preprocess",
            "none",
            "--allow-fallback",
        ]
    )
    accepted_capture = capsys.readouterr()
    assert accepted_code == 0
    assert json.loads(accepted_capture.out)["ok"] is True
    manifest = json.loads((accepted_out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["engine_requested"] == "failing"
    assert manifest["engine_actual_per_page"] == [FALLBACK_GRID_ENGINE_NAME]
    ir_raw = json.loads((accepted_out / "grid.ir.json").read_text(encoding="utf-8"))
    first_page = ir_raw["pages"][0]
    assert first_page["engine_used"] == FALLBACK_GRID_ENGINE_NAME
    assert any(warning["code"] == W_ENGINE_FALLBACK for warning in first_page["warnings"])


def test_cli_doctor_outputs_environment_and_engine_report(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["doctor"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["python_version"]
    assert payload["python_implementation"]
    assert payload["os"]

    packages = payload["packages"]
    assert set(packages) == {"pydantic", "openpyxl", "pypdfium2", "Pillow", "cv2", "numpy"}
    for status in packages.values():
        assert status["installed"] is True
        assert status["version"]

    engines = {item["name"]: item for item in payload["engines"]}
    assert engines["mock"]["available"] is True
    assert engines[FALLBACK_GRID_ENGINE_NAME]["available"] is True
    capabilities = engines[FALLBACK_GRID_ENGINE_NAME]["capabilities"]
    assert capabilities["supports_tables"] is True
    assert capabilities["supports_merge"] is False
    assert capabilities["supported_langs"] == []
    assert payload["adapters"] == payload["engines"]
    assert isinstance(FallbackGridEngine(), BaseOCREngine)
