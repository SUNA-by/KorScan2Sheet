from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import platform
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from korscan2sheet.adapters.registry import list_engines
from korscan2sheet.config import RunConfig
from korscan2sheet.core.batch import BatchResult, run_batch
from korscan2sheet.core.pipeline import (
    ALL_FORMATS,
    PipelineResult,
    PipelineRunner,
    normalize_formats,
)
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.events import CancelToken, ProgressEvent, Stage

__all__ = [
    "ALL_FORMATS",
    "ConversionController",
    "ConversionOutcome",
    "ConversionRequest",
    "ProgressCallback",
    "collect_doctor_report",
    "create_qt_worker",
    "ensure_pyside6_available",
    "is_pyside6_available",
    "pyside6_status",
]

ProgressCallback = Callable[[ProgressEvent], None]
OutcomeStatus = Literal["succeeded", "cancelled", "failed"]

_DOCTOR_PACKAGES: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    ("pydantic", "pydantic", ("pydantic",)),
    ("openpyxl", "openpyxl", ("openpyxl",)),
    ("pypdfium2", "pypdfium2", ("pypdfium2",)),
    ("Pillow", "PIL", ("Pillow",)),
    ("cv2", "cv2", ("opencv-python-headless", "opencv-python")),
    ("numpy", "numpy", ("numpy",)),
)
_PYSIDE6_HINT: Final = 'Install PySide6 optional GUI extra: pip install -e ".[gui]"'
_QT_WORKER_CLASS: Any = None


@dataclass(frozen=True)
class ConversionRequest:
    """Inputs and options selected in the GUI for one conversion run."""

    sources: tuple[Path, ...]
    output_dir: Path
    formats: tuple[str, ...] = ("xlsx",)
    engine: str = "mock"
    preprocess: str = "scan_clean"
    suppress_stamp: bool = False
    strict: bool = False
    preserve_raw: bool = False
    safe_formulas: bool = True


@dataclass(frozen=True)
class ConversionOutcome:
    """Structured result delivered to the UI/controller caller."""

    status: OutcomeStatus
    exit_code: int
    error: AppError | None
    outputs: tuple[Path, ...]
    pipeline_results: tuple[PipelineResult, ...] = ()
    batch_results: tuple[BatchResult, ...] = ()
    warnings: int = 0
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "succeeded"

    @property
    def error_code(self) -> str | None:
        return None if self.error is None else self.error.code.value

    def raise_for_error(self) -> None:
        """Re-raise the structured failure/cancel error when one is present."""
        if self.status != "succeeded" and self.error is not None:
            raise self.error

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "exit_code": self.exit_code,
            "error_code": self.error_code,
            "message": self.message,
            "outputs": [str(path) for path in self.outputs],
            "warnings": self.warnings,
            "error": None if self.error is None else self.error.to_dict(),
        }


def _emit(progress: ProgressCallback | None, event: ProgressEvent) -> None:
    if progress is not None:
        progress(event)


def _scaled_progress(
    callback: ProgressCallback | None,
    *,
    index: int,
    total: int,
) -> ProgressCallback | None:
    if callback is None:
        return None
    if total <= 1:
        return callback
    offset = (index / total) * 100.0
    span = 100.0 / total

    def _forward(event: ProgressEvent) -> None:
        mapped = offset + (event.percent / 100.0) * span
        callback(
            ProgressEvent(
                stage=event.stage,
                page_index=event.page_index,
                page_count=event.page_count,
                percent=min(100.0, max(0.0, mapped)),
                message=event.message,
                elapsed_ms=event.elapsed_ms,
            )
        )

    return _forward


class ConversionController:
    """Pure-Python worker controller for ``PipelineRunner`` and ``run_batch``.

    The controller owns one ``CancelToken`` per task so a UI thread can request
    cancellation while the blocking ``run`` call executes on a background thread.
    All failures are converted into a structured ``ConversionOutcome`` retaining
    the original ``AppError``; success is never fabricated.
    """

    def __init__(self, request: ConversionRequest) -> None:
        self.request = request
        self._cancel_token = CancelToken()

    @property
    def cancel_token(self) -> CancelToken:
        return self._cancel_token

    def cancel(self) -> None:
        self._cancel_token.cancel()

    def run(self, progress: ProgressCallback | None = None) -> ConversionOutcome:
        try:
            return self._run(progress)
        except AppError as exc:
            if exc.code == ErrorCode.E_CANCELLED:
                return ConversionOutcome(
                    status="cancelled",
                    exit_code=int(exc.exit_code),
                    error=exc,
                    outputs=(),
                    message=exc.message,
                )
            return ConversionOutcome(
                status="failed",
                exit_code=int(exc.exit_code),
                error=exc,
                outputs=(),
                message=exc.message,
            )
        except Exception as exc:  # Defensive boundary: never pretend an empty success.
            wrapped = AppError(
                ErrorCode.E_ENGINE_RUNTIME,
                f"GUI worker failed unexpectedly: {type(exc).__name__}",
                hint="Check the input file and selected options, then retry.",
                context={"error": type(exc).__name__, "detail": str(exc)},
                cause=exc,
            )
            return ConversionOutcome(
                status="failed",
                exit_code=int(wrapped.exit_code),
                error=wrapped,
                outputs=(),
                message=wrapped.message,
            )

    def _run(self, progress: ProgressCallback | None) -> ConversionOutcome:
        request = self.request
        sources = tuple(Path(source) for source in request.sources)
        if not sources:
            raise AppError(
                ErrorCode.E_INVALID_OPTION,
                "No input files or folders were queued",
                hint="Drop files/folders or use the file picker first.",
            )
        if not str(request.output_dir).strip():
            raise AppError(
                ErrorCode.E_INVALID_OPTION,
                "Output folder is required",
                hint="Choose an output folder before starting conversion.",
            )
        output_root = Path(request.output_dir)
        config = RunConfig.from_mapping(
            {
                "engine": request.engine,
                "preprocess": request.preprocess,
                "suppress_stamp": bool(request.suppress_stamp),
                "strict": bool(request.strict),
                "preserve_raw": bool(request.preserve_raw),
                "safe_formulas": bool(request.safe_formulas),
            }
        )
        formats = normalize_formats(request.formats)
        if self._cancel_token.is_cancelled():
            _emit(
                progress,
                ProgressEvent(
                    stage=Stage.CANCELLED,
                    percent=0.0,
                    message="사용자 취소",
                ),
            )
            raise AppError(ErrorCode.E_CANCELLED, "Operation cancelled")

        total = len(sources)
        used_names: set[str] = set()
        outputs: list[Path] = []
        pipeline_results: list[PipelineResult] = []
        batch_results: list[BatchResult] = []
        warnings = 0
        runner = PipelineRunner(config)

        for index, source in enumerate(sources):
            if self._cancel_token.is_cancelled():
                _emit(
                    progress,
                    ProgressEvent(
                        stage=Stage.CANCELLED,
                        percent=(index / total) * 100.0,
                        message="사용자 취소",
                    ),
                )
                raise AppError(ErrorCode.E_CANCELLED, "Operation cancelled")

            target_dir = _target_dir(
                source=source,
                output_root=output_root,
                total_sources=total,
                used_names=used_names,
            )
            source_progress = _scaled_progress(progress, index=index, total=total)
            if source.is_dir():
                _emit(
                    source_progress,
                    ProgressEvent(
                        stage=Stage.LOAD,
                        percent=0.0,
                        message=f"배치 시작: {source.name or str(source)}",
                    ),
                )
                batch_result = run_batch(
                    source,
                    target_dir,
                    config,
                    formats=formats,
                    cancel_token=self._cancel_token,
                )
                batch_results.append(batch_result)
                outputs.append(batch_result.report_path)
                report = batch_result.report
                failed = int(report.get("failed", 0))
                succeeded = int(report.get("succeeded", 0))
                skipped = int(report.get("skipped", 0))
                _emit(
                    source_progress,
                    ProgressEvent(
                        stage=Stage.DONE,
                        percent=100.0,
                        message=(f"배치 완료: 성공 {succeeded}, 건너뜀 {skipped}, 실패 {failed}"),
                    ),
                )
                if int(batch_result.exit_code) != 0 or failed > 0:
                    error = AppError(
                        ErrorCode.E_QUALITY_GATE,
                        f"Batch completed with {failed} failed file(s)",
                        hint="Review batch_report.json and retry failed files.",
                        context={
                            "report": batch_result.report_path.name,
                            "failed": failed,
                            "succeeded": succeeded,
                            "skipped": skipped,
                        },
                    )
                    return ConversionOutcome(
                        status="failed",
                        exit_code=int(error.exit_code),
                        error=error,
                        outputs=tuple(outputs),
                        pipeline_results=tuple(pipeline_results),
                        batch_results=tuple(batch_results),
                        warnings=warnings,
                        message=error.message,
                    )
                continue

            result = runner.run(
                source,
                target_dir,
                formats=formats,
                cancel_token=self._cancel_token,
                progress=source_progress,
            )
            pipeline_results.append(result)
            outputs.extend(result.outputs)
            warnings += len(result.warnings)

        return ConversionOutcome(
            status="succeeded",
            exit_code=0,
            error=None,
            outputs=tuple(outputs),
            pipeline_results=tuple(pipeline_results),
            batch_results=tuple(batch_results),
            warnings=warnings,
            message=f"변환 완료: {total}개 입력",
        )


def _target_dir(
    *,
    source: Path,
    output_root: Path,
    total_sources: int,
    used_names: set[str],
) -> Path:
    if total_sources == 1:
        return output_root
    base_name = source.stem if source.is_file() else (source.name or "input")
    candidate = base_name
    suffix = 2
    while candidate.casefold() in used_names:
        candidate = f"{base_name}_{suffix}"
        suffix += 1
    used_names.add(candidate.casefold())
    return output_root / candidate


def pyside6_status() -> dict[str, Any]:
    """Inspect the optional PySide6 dependency without importing it."""
    try:
        spec = importlib.util.find_spec("PySide6")
    except (ImportError, ValueError) as exc:
        return {
            "available": False,
            "version": None,
            "reason": f"PySide6 lookup failed: {type(exc).__name__}",
            "hint": _PYSIDE6_HINT,
        }
    if spec is None:
        return {
            "available": False,
            "version": None,
            "reason": "PySide6 is not installed (optional extra 'gui')",
            "hint": _PYSIDE6_HINT,
        }
    version: str | None = None
    try:
        version = importlib.metadata.version("PySide6")
    except importlib.metadata.PackageNotFoundError:
        version = None
    return {
        "available": True,
        "version": version,
        "reason": "",
        "hint": _PYSIDE6_HINT,
    }


def is_pyside6_available() -> bool:
    return bool(pyside6_status()["available"])


def ensure_pyside6_available() -> None:
    status = pyside6_status()
    if not status["available"]:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            "PySide6 GUI dependency is not available",
            hint=_PYSIDE6_HINT,
            context={
                "dependency": "PySide6",
                "reason": status["reason"],
                "optional_extra": "gui",
            },
        )


def collect_doctor_report() -> dict[str, Any]:
    """Collect Python/OS/package/engine diagnostics for the GUI doctor tab."""
    packages: dict[str, dict[str, Any]] = {}
    for label, module_name, distribution_names in _DOCTOR_PACKAGES:
        packages[label] = _package_status(module_name, distribution_names)
    engine_reports = [diagnostic.model_dump(mode="json") for diagnostic in list_engines()]
    return {
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "os": platform.platform(),
        "packages": packages,
        "gui": pyside6_status(),
        "engines": engine_reports,
    }


def _package_status(
    module_name: str,
    distribution_names: tuple[str, ...],
) -> dict[str, Any]:
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        return {"installed": False, "version": None, "error": type(exc).__name__}
    version: str | None = None
    for distribution_name in distribution_names:
        try:
            version = importlib.metadata.version(distribution_name)
            break
        except importlib.metadata.PackageNotFoundError:
            continue
    if version is None:
        raw_version = getattr(module, "__version__", None)
        if isinstance(raw_version, str):
            version = raw_version
    return {"installed": True, "version": version}


def _load_qt_worker_class() -> Any:
    global _QT_WORKER_CLASS
    if _QT_WORKER_CLASS is not None:
        return _QT_WORKER_CLASS
    ensure_pyside6_available()
    try:
        from PySide6 import QtCore
    except Exception as exc:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            "PySide6 could not be imported",
            hint=_PYSIDE6_HINT,
            context={"dependency": "PySide6", "error": type(exc).__name__},
            cause=exc,
        ) from exc

    class QtConversionWorker(QtCore.QThread):
        progress = QtCore.Signal(object)
        completed = QtCore.Signal(object)

        def __init__(self, controller: ConversionController, parent: Any = None) -> None:
            super().__init__(parent)
            self._controller = controller

        def run(self) -> None:
            outcome = self._controller.run(progress=self.progress.emit)
            self.completed.emit(outcome)

        def cancel(self) -> None:
            self._controller.cancel()

    _QT_WORKER_CLASS = QtConversionWorker
    return QtConversionWorker


def create_qt_worker(
    request: ConversionRequest,
    *,
    progress_callback: Callable[[ProgressEvent], None] | None = None,
    completed_callback: Callable[[ConversionOutcome], None] | None = None,
    parent: Any = None,
) -> Any:
    """Create the lazy PySide6 QThread wrapper, or raise E_ENGINE_MISSING."""
    worker_cls = _load_qt_worker_class()
    worker = worker_cls(ConversionController(request), parent=parent)
    if progress_callback is not None:
        worker.progress.connect(progress_callback)
    if completed_callback is not None:
        worker.completed.connect(completed_callback)
    return worker
