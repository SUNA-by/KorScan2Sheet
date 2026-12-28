from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.events import ProgressEvent, Stage
from korscan2sheet.gui import app as gui_app
from korscan2sheet.gui import worker as gui_worker
from korscan2sheet.gui.worker import (
    ConversionController,
    ConversionRequest,
    collect_doctor_report,
)


def _make_png(path: Path) -> Path:
    image = Image.new("RGB", (400, 300), "white")
    try:
        image.save(path, format="PNG")
    finally:
        image.close()
    return path


def test_controller_runs_mock_conversion_and_forwards_progress(tmp_path: Path) -> None:
    sample = _make_png(tmp_path / "sample.png")
    output_dir = tmp_path / "out"
    request = ConversionRequest(
        sources=(sample,),
        output_dir=output_dir,
        formats=("xlsx", "ir"),
        engine="mock",
    )
    controller = ConversionController(request)
    events: list[ProgressEvent] = []

    outcome = controller.run(progress=events.append)

    assert outcome.ok is True
    assert outcome.status == "succeeded"
    assert outcome.exit_code == 0
    assert outcome.error is None
    assert outcome.error_code is None
    assert len(outcome.pipeline_results) == 1
    assert outcome.pipeline_results[0].manifest_path.is_file()
    assert outcome.batch_results == ()
    assert outcome.outputs
    assert all(path.is_file() for path in outcome.outputs)
    assert any(path.suffix == ".xlsx" for path in outcome.outputs)
    assert any(path.name.endswith(".ir.json") for path in outcome.outputs)
    assert outcome.to_dict()["ok"] is True

    assert events
    assert all(isinstance(event, ProgressEvent) for event in events)
    assert any(event.stage == Stage.LOAD for event in events)
    assert events[-1].stage == Stage.DONE
    assert events[-1].percent == pytest.approx(100.0)
    assert [event.percent for event in events] == sorted(event.percent for event in events)


def test_controller_cancel_returns_cancelled_outcome_with_e_cancelled(tmp_path: Path) -> None:
    sample = _make_png(tmp_path / "sample.png")
    output_dir = tmp_path / "out-cancel"
    request = ConversionRequest(sources=(sample,), output_dir=output_dir, engine="mock")
    controller = ConversionController(request)
    events: list[ProgressEvent] = []

    def on_progress(event: ProgressEvent) -> None:
        events.append(event)
        if event.stage == Stage.LOAD:
            controller.cancel()

    outcome = controller.run(progress=on_progress)

    assert outcome.ok is False
    assert outcome.status == "cancelled"
    assert outcome.exit_code == int(ExitCode.CANCELLED)
    assert outcome.exit_code == 130
    assert isinstance(outcome.error, AppError)
    assert outcome.error.code == ErrorCode.E_CANCELLED
    assert outcome.error_code == ErrorCode.E_CANCELLED.value
    assert outcome.outputs == ()
    assert outcome.pipeline_results == ()
    assert any(event.stage == Stage.CANCELLED for event in events)
    with pytest.raises(AppError) as exc_info:
        outcome.raise_for_error()
    assert exc_info.value.code == ErrorCode.E_CANCELLED

    pre_cancelled = ConversionController(request)
    pre_cancelled.cancel()
    pre_events: list[ProgressEvent] = []
    pre_outcome = pre_cancelled.run(progress=pre_events.append)

    assert pre_outcome.status == "cancelled"
    assert pre_outcome.error is not None
    assert pre_outcome.error.code == ErrorCode.E_CANCELLED
    assert pre_events and pre_events[-1].stage == Stage.CANCELLED
    assert pre_outcome.outputs == ()


def test_controller_reports_corrupt_and_missing_input_as_app_error(tmp_path: Path) -> None:
    missing_outcome = ConversionController(
        ConversionRequest(
            sources=(tmp_path / "missing.pdf",),
            output_dir=tmp_path / "out-missing",
            engine="mock",
        )
    ).run()

    assert missing_outcome.ok is False
    assert missing_outcome.status == "failed"
    assert isinstance(missing_outcome.error, AppError)
    assert missing_outcome.error.code == ErrorCode.E_INPUT_NOT_FOUND
    assert missing_outcome.exit_code == int(ExitCode.INPUT_ERROR)
    assert missing_outcome.outputs == ()
    with pytest.raises(AppError) as missing_exc:
        missing_outcome.raise_for_error()
    assert missing_exc.value.code == ErrorCode.E_INPUT_NOT_FOUND

    corrupt_pdf = tmp_path / "corrupt.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\nthis is not a valid pdf")
    corrupt_outcome = ConversionController(
        ConversionRequest(
            sources=(corrupt_pdf,),
            output_dir=tmp_path / "out-corrupt",
            engine="mock",
        )
    ).run()

    assert corrupt_outcome.ok is False
    assert corrupt_outcome.status == "failed"
    assert isinstance(corrupt_outcome.error, AppError)
    assert corrupt_outcome.error.code == ErrorCode.E_PDF_CORRUPT
    assert corrupt_outcome.exit_code == int(ExitCode.INPUT_ERROR)
    assert corrupt_outcome.outputs == ()
    assert corrupt_outcome.to_dict()["error_code"] == ErrorCode.E_PDF_CORRUPT.value


def test_controller_wraps_unexpected_exception_without_fake_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = _make_png(tmp_path / "sample.png")
    request = ConversionRequest(
        sources=(sample,),
        output_dir=tmp_path / "out-unexpected",
        engine="mock",
    )

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr(gui_worker.PipelineRunner, "run", boom)

    outcome = ConversionController(request).run()

    assert outcome.ok is False
    assert outcome.status == "failed"
    assert isinstance(outcome.error, AppError)
    assert outcome.error.code == ErrorCode.E_ENGINE_RUNTIME
    assert outcome.exit_code == int(ExitCode.CONVERSION_ERROR)
    assert outcome.error.context["error"] == "RuntimeError"
    assert "unexpected failure" in outcome.error.context["detail"]
    assert outcome.outputs == ()


def test_controller_runs_batch_for_directory_and_reports_partial_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    _make_png(input_dir / "a.png")
    _make_png(input_dir / "b.png")
    output_dir = tmp_path / "out-batch"
    request = ConversionRequest(
        sources=(input_dir,),
        output_dir=output_dir,
        formats=("xlsx",),
        engine="mock",
    )
    events: list[ProgressEvent] = []

    outcome = ConversionController(request).run(progress=events.append)

    assert outcome.ok is True
    assert outcome.status == "succeeded"
    assert len(outcome.batch_results) == 1
    batch_result = outcome.batch_results[0]
    assert batch_result.report["total"] == 2
    assert batch_result.report["succeeded"] == 2
    assert batch_result.report["failed"] == 0
    assert batch_result.report_path == output_dir / "batch_report.json"
    assert batch_result.report_path.is_file()
    assert outcome.outputs == (batch_result.report_path,)
    assert events[0].stage == Stage.LOAD
    assert events[-1].stage == Stage.DONE
    assert events[-1].percent == pytest.approx(100.0)

    failed_output = tmp_path / "out-batch-failed"
    real_run = gui_worker.PipelineRunner.run

    def fail_second(
        self: gui_worker.PipelineRunner,
        input_path: str | Path,
        out_path: str | Path,
        **kwargs: object,
    ) -> object:
        if Path(input_path).name == "b.png":
            raise AppError(ErrorCode.E_ENGINE_RUNTIME, "simulated file failure")
        return real_run(self, input_path, out_path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(gui_worker.PipelineRunner, "run", fail_second)

    partial = ConversionController(
        ConversionRequest(
            sources=(input_dir,),
            output_dir=failed_output,
            formats=("xlsx",),
            engine="mock",
        )
    ).run()

    assert partial.ok is False
    assert partial.status == "failed"
    assert isinstance(partial.error, AppError)
    assert partial.error.code == ErrorCode.E_QUALITY_GATE
    assert partial.exit_code == int(ExitCode.CONVERSION_ERROR)
    assert len(partial.batch_results) == 1
    assert partial.batch_results[0].report["succeeded"] == 1
    assert partial.batch_results[0].report["failed"] == 1
    assert partial.outputs == (failed_output / "batch_report.json",)


def test_controller_rejects_empty_sources_and_invalid_options(tmp_path: Path) -> None:
    empty = ConversionController(
        ConversionRequest(sources=(), output_dir=tmp_path / "out-empty")
    ).run()
    assert empty.ok is False
    assert isinstance(empty.error, AppError)
    assert empty.error.code == ErrorCode.E_INVALID_OPTION
    assert empty.exit_code == int(ExitCode.INPUT_ERROR)

    sample = _make_png(tmp_path / "sample.png")
    invalid = ConversionController(
        ConversionRequest(
            sources=(sample,),
            output_dir=tmp_path / "out-invalid",
            formats=("bogus",),
        )
    ).run()
    assert invalid.ok is False
    assert isinstance(invalid.error, AppError)
    assert invalid.error.code == ErrorCode.E_INVALID_OPTION
    assert invalid.outputs == ()


def test_gui_app_import_and_missing_pyside6_diagnostic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert gui_app.__name__ == "korscan2sheet.gui.app"
    real_find_spec = gui_worker.importlib.util.find_spec

    def fake_find_spec(name: str, *args: object, **kwargs: object) -> object:
        if name == "PySide6":
            return None
        return real_find_spec(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(gui_worker.importlib.util, "find_spec", fake_find_spec)

    status = gui_worker.pyside6_status()
    assert status["available"] is False
    assert "PySide6" in status["reason"]
    assert "gui" in status["hint"]
    assert gui_worker.is_pyside6_available() is False

    report = collect_doctor_report()
    assert report["gui"]["available"] is False
    assert {"python", "os", "packages", "engines"} <= set(report)
    engine_names = {item["name"] for item in report["engines"]}
    assert {"mock", "fallback_grid"} <= engine_names

    sample = _make_png(tmp_path / "sample.png")
    request = ConversionRequest(sources=(sample,), output_dir=tmp_path / "out")
    with pytest.raises(AppError) as factory_exc:
        gui_worker.create_qt_worker(request)
    assert factory_exc.value.code == ErrorCode.E_ENGINE_MISSING
    assert factory_exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR

    with pytest.raises(AppError) as window_exc:
        gui_app.create_main_window()
    assert window_exc.value.code == ErrorCode.E_ENGINE_MISSING

    code = gui_app.main([])
    captured = capsys.readouterr()
    assert code == ExitCode.ENVIRONMENT_ERROR
    assert code == 4
    payload = json.loads(captured.err)
    assert payload["code"] == ErrorCode.E_ENGINE_MISSING.value
    assert payload["exit_code"] == 4
    assert "PySide6" in payload["hint"]


def test_gui_doctor_report_works_without_importing_pyside6() -> None:
    report = collect_doctor_report()
    assert report["python"]
    assert report["os"]
    assert report["packages"]["pydantic"]["installed"] is True
    assert report["gui"]["available"] == gui_worker.is_pyside6_available()
    engine_names = {item["name"] for item in report["engines"]}
    assert {"mock", "fallback_grid", "tesseract", "paddle"} <= engine_names


def test_open_output_folder_missing_path_raises_app_error(tmp_path: Path) -> None:
    with pytest.raises(AppError) as exc_info:
        gui_app.open_output_folder(tmp_path / "does-not-exist")
    assert exc_info.value.code == ErrorCode.E_INPUT_NOT_FOUND
    assert exc_info.value.exit_code == ExitCode.INPUT_ERROR


@pytest.mark.gui
def test_gui_main_window_smoke() -> None:
    if not gui_worker.is_pyside6_available():
        pytest.skip("PySide6 optional extra is not installed")
    qt_widgets = pytest.importorskip("PySide6.QtWidgets")
    app = qt_widgets.QApplication.instance() or qt_widgets.QApplication([])
    window = gui_app.create_main_window()
    try:
        assert window.windowTitle() == "KorScan2Sheet"
        assert window.queue_list.count() == 0
        assert window.engine_combo.count() >= 1
        assert window.progress_bar.value() == 0
        assert window.safe_formulas_check.isChecked() is True
        assert "python" in window.doctor_view.toPlainText()
        window._add_paths([str(Path(__file__).resolve())])
        assert window.queue_list.count() == 1
        window._clear_queue()
        assert window.queue_list.count() == 0
    finally:
        window.close()
    _ = app
