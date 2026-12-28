from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from korscan2sheet import __version__
from korscan2sheet.adapters.base import BaseOCREngine, EngineResult
from korscan2sheet.adapters.fallback_grid import FALLBACK_GRID_ENGINE_NAME
from korscan2sheet.adapters.registry import create_engine
from korscan2sheet.config import RunConfig
from korscan2sheet.core import security
from korscan2sheet.core.triage import PageProbe, Route, classify_page
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.events import CancelledError, CancelToken, ProgressEvent, Stage
from korscan2sheet.io.loader import LoadedPage, open_page_stream
from korscan2sheet.io.native_pdf import (
    NATIVE_PDF_ENGINE,
    W_NATIVE_PDF_FALLBACK,
    NativePdfResult,
    extract_native_pdf_page,
)
from korscan2sheet.ir import (
    DocumentIR,
    PageIR,
    RunManifest,
    TableCell,
    TableIR,
    WarningItem,
)
from korscan2sheet.postprocess.numeric import apply_numeric_parsing
from korscan2sheet.postprocess.tables import normalize_table
from korscan2sheet.postprocess.text_ko import normalize_text_ko
from korscan2sheet.preprocess.pipeline import PreprocessPreset, preprocess_image
from korscan2sheet.renderers.csv_writer import render_csv, sanitize_file_stem
from korscan2sheet.renderers.docx import render_docx
from korscan2sheet.renderers.manifest import write_ir_json, write_manifest
from korscan2sheet.renderers.xlsx import render_xlsx

__all__ = [
    "ALL_FORMATS",
    "InspectPage",
    "InspectResult",
    "OutputFormat",
    "PipelineResult",
    "PipelineRunner",
    "ProgressCallback",
    "W_ENGINE_FALLBACK",
    "inspect_input",
    "normalize_formats",
]

OutputFormat = Literal["xlsx", "csv", "docx", "ir"]
ProgressCallback = Callable[[ProgressEvent], None]
W_ENGINE_FALLBACK: Final = "W_ENGINE_FALLBACK"

ALL_FORMATS: tuple[OutputFormat, ...] = ("xlsx", "csv", "docx", "ir")
# "both" keeps its legacy xlsx + csv + ir contract so existing batch/CLI callers
# remain stable; DOCX is requested explicitly with --format docx.
_FORMAT_EXPANSIONS: dict[str, tuple[OutputFormat, ...]] = {
    "xlsx": ("xlsx",),
    "csv": ("csv",),
    "docx": ("docx",),
    "ir": ("ir",),
    "both": ("xlsx", "csv", "ir"),
}


@dataclass(frozen=True)
class PipelineResult:
    run_id: str
    document: DocumentIR
    manifest: RunManifest
    outputs: list[Path]
    manifest_path: Path
    warnings: list[WarningItem]
    exit_code: ExitCode


@dataclass(frozen=True)
class InspectPage:
    page_index: int
    source_kind: Literal["image", "pdf"]
    width_px: int
    height_px: int
    width_pt: float | None
    height_pt: float | None
    route: Route
    text_length: int
    broken_ratio: float
    char_density: float
    reason: str


@dataclass(frozen=True)
class _ExtractionOutcome:
    page: PageIR
    engine_name: str
    warnings: tuple[WarningItem, ...]
    native_geometry: bool


@dataclass(frozen=True)
class InspectResult:
    input_name: str
    page_count: int
    pages: list[InspectPage]

    def to_dict(self) -> dict[str, Any]:
        return {
            "input": self.input_name,
            "page_count": self.page_count,
            "pages": [
                {
                    "page_index": page.page_index,
                    "route": page.route,
                    "width_px": page.width_px,
                    "height_px": page.height_px,
                    "width_pt": page.width_pt,
                    "height_pt": page.height_pt,
                    "text_length": page.text_length,
                }
                for page in self.pages
            ],
        }


def normalize_formats(formats: str | Sequence[str] | None = None) -> tuple[OutputFormat, ...]:
    """Expand CLI/Python format requests (``xlsx|csv|docx|ir|both`` or a sequence)."""
    if formats is None:
        return ("xlsx",)
    raw_items = (
        [part.strip().lower() for part in formats.split(",")]
        if isinstance(formats, str)
        else [str(part).strip().lower() for part in formats]
    )
    items = [item for item in raw_items if item]
    if not items:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "No output format requested",
            hint="Use xlsx, csv, docx, ir, or both",
        )
    selected: list[OutputFormat] = []
    for item in items:
        expanded = _FORMAT_EXPANSIONS.get(item)
        if expanded is None:
            raise AppError(
                ErrorCode.E_INVALID_OPTION,
                f"Unsupported output format: {item}",
                hint="Use xlsx, csv, docx, ir, or both",
                context={"format": item},
            )
        for fmt in expanded:
            if fmt not in selected:
                selected.append(fmt)
    return tuple(selected)


def inspect_input(
    input_path: str | Path,
    *,
    pages: str | None = None,
    force_ocr: bool = False,
    dpi: int = 300,
) -> InspectResult:
    """Probe pages and report sizes, routes, and text lengths without converting."""
    source = Path(input_path)
    inspected: list[InspectPage] = []
    with open_page_stream(source, pages=pages, dpi=dpi, render_images=False) as stream:
        page_count = stream.page_count
        for loaded in stream:
            decision = classify_page(_probe_from_page(loaded), force_ocr=force_ocr)
            inspected.append(
                InspectPage(
                    page_index=loaded.page_index,
                    source_kind=loaded.source_kind,
                    width_px=loaded.width,
                    height_px=loaded.height,
                    width_pt=loaded.page_width_pt,
                    height_pt=loaded.page_height_pt,
                    route=decision.route,
                    text_length=decision.text_length,
                    broken_ratio=decision.broken_ratio,
                    char_density=decision.char_density,
                    reason=decision.reason,
                )
            )
    return InspectResult(input_name=source.name, page_count=page_count, pages=inspected)


class PipelineRunner:
    """Vertical-slice pipeline: stream pages -> triage -> engine -> postprocess -> render."""

    def __init__(self, config: RunConfig | None = None) -> None:
        self.config = config if config is not None else RunConfig()

    def run(
        self,
        input_path: str | Path,
        out_path: str | Path,
        *,
        formats: str | Sequence[str] | None = None,
        cancel_token: CancelToken | None = None,
        progress: ProgressCallback | None = None,
        engine: BaseOCREngine | None = None,
    ) -> PipelineResult:
        started = time.perf_counter()
        selected_formats = normalize_formats(formats)
        source = Path(input_path)
        out = Path(out_path)
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        page_count = 0
        last_percent = 0.0

        def emit(
            stage: Stage,
            *,
            percent: float,
            message: str = "",
            page_index: int | None = None,
            stage_started: float | None = None,
        ) -> None:
            nonlocal last_percent
            last_percent = percent
            if progress is None:
                return
            origin = started if stage_started is None else stage_started
            progress(
                ProgressEvent(
                    stage=stage,
                    page_index=page_index,
                    page_count=page_count,
                    percent=percent,
                    message=message,
                    elapsed_ms=int((time.perf_counter() - origin) * 1000),
                )
            )

        def check_cancel() -> None:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()

        try:
            check_cancel()
            if not source.is_file():
                raise AppError(
                    ErrorCode.E_INPUT_NOT_FOUND,
                    f"Input file not found: {source.name}",
                    hint="Check the input path and retry.",
                    context={"input": source.name},
                )
            security.validate_input_extension(source)
            sha256 = _sha256_file(source)
            check_cancel()

            engine_init_error: AppError | None = None
            if engine is not None:
                ocr_engine = engine
            else:
                try:
                    ocr_engine = create_engine(self.config.engine)
                except AppError as exc:
                    if (
                        not self.config.allow_fallback
                        or self.config.engine == FALLBACK_GRID_ENGINE_NAME
                    ):
                        raise
                    engine_init_error = exc
                    ocr_engine = create_engine(FALLBACK_GRID_ENGINE_NAME)
            pages: list[PageIR] = []
            with open_page_stream(
                source,
                pages=self.config.pages,
                dpi=self.config.dpi,
            ) as stream:
                page_count = stream.page_count
                selected_count = len(stream.selected_indices)
                emit(
                    Stage.LOAD,
                    percent=0.0,
                    message=f"{page_count}페이지 입력 확인",
                )
                pages_span = 76.0 / max(1, selected_count)
                for position, loaded in enumerate(stream):
                    try:
                        check_cancel()
                        page_index = loaded.page_index
                        page_started = time.perf_counter()
                        window_start = 2.0 + position * pages_span

                        decision = classify_page(
                            _probe_from_page(loaded),
                            force_ocr=self.config.force_ocr,
                        )
                        emit(
                            Stage.TRIAGE,
                            percent=window_start + pages_span * 0.10,
                            message=f"페이지 경로 판별: {decision.route}",
                            page_index=page_index,
                            stage_started=page_started,
                        )
                        check_cancel()

                        emit(
                            Stage.EXTRACT,
                            percent=window_start + pages_span * 0.30,
                            message=(
                                "디지털 PDF 직접 추출"
                                if _use_native_pdf(decision.route, self.config.force_ocr)
                                else "OCR 실행"
                            ),
                            page_index=page_index,
                            stage_started=page_started,
                        )
                        outcome = _extract_page(
                            source=source,
                            loaded=loaded,
                            route=decision.route,
                            force_ocr=self.config.force_ocr,
                            allow_fallback=self.config.allow_fallback,
                            preprocess_preset=self.config.preprocess,
                            suppress_stamp=self.config.suppress_stamp,
                            ocr_engine=ocr_engine,
                            requested_engine_name=self.config.engine,
                            engine_init_error=engine_init_error,
                        )
                        check_cancel()

                        emit(
                            Stage.POSTPROCESS,
                            percent=window_start + pages_span * 0.55,
                            message="텍스트/표 후처리",
                            page_index=page_index,
                            stage_started=page_started,
                        )
                        page = _postprocess_page(
                            outcome.page,
                            fallback_engine_name=outcome.engine_name,
                            engine_warnings=outcome.warnings,
                        )
                        if outcome.native_geometry:
                            page = page.model_copy(
                                update={
                                    "page_index": page_index,
                                    "route": "native_pdf",
                                    "engine_used": NATIVE_PDF_ENGINE,
                                    "bbox_unit": "pt",
                                }
                            )
                        else:
                            page = page.model_copy(
                                update={
                                    "page_index": page_index,
                                    "route": decision.route,
                                    "engine_used": outcome.engine_name,
                                    "width": float(loaded.width),
                                    "height": float(loaded.height),
                                    "bbox_unit": "px",
                                }
                            )
                        pages.append(page)
                        emit(
                            Stage.POSTPROCESS,
                            percent=window_start + pages_span * 0.90,
                            message="후처리 완료",
                            page_index=page_index,
                            stage_started=page_started,
                        )
                    finally:
                        # Drop the page bitmap immediately after extraction.
                        loaded.release()
                check_cancel()

            if not pages:
                raise AppError(
                    ErrorCode.E_EMPTY_OUTPUT,
                    "No pages were processed",
                    context={"input": source.name},
                )

            document = DocumentIR(
                run_id=run_id,
                source_path_name=source.name,
                source_sha256=sha256,
                page_count=len(pages),
                pages=pages,
            )

            out_dir, xlsx_path = _resolve_output_paths(source, out)
            stem = sanitize_file_stem(source.stem)
            outputs: list[Path] = []
            render_warnings: list[WarningItem] = []
            render_started = time.perf_counter()
            emit(
                Stage.RENDER,
                percent=80.0,
                message="문서 렌더링",
                stage_started=render_started,
            )
            if "xlsx" in selected_formats:
                xlsx_result = render_xlsx(document, xlsx_path, config=self.config)
                outputs.append(xlsx_result.output_path)
                render_warnings.extend(xlsx_result.warnings)
            if "csv" in selected_formats:
                csv_result = render_csv(document, out_dir, config=self.config, file_stem=stem)
                outputs.extend(csv_result.files)
                render_warnings.extend(csv_result.warnings)
            if "docx" in selected_formats:
                docx_result = render_docx(
                    document,
                    out_dir / f"{stem}.docx",
                    config=self.config,
                )
                outputs.append(docx_result.output_path)
                render_warnings.extend(docx_result.warnings)
            if "ir" in selected_formats:
                outputs.append(write_ir_json(document, out_dir / f"{stem}.ir.json"))
            if not outputs:
                raise AppError(
                    ErrorCode.E_EMPTY_OUTPUT,
                    "No outputs were produced",
                    context={"input": source.name},
                )
            emit(
                Stage.RENDER,
                percent=88.0,
                message="렌더링 완료",
                stage_started=render_started,
            )
            check_cancel()

            manifest_started = time.perf_counter()
            emit(
                Stage.MANIFEST,
                percent=92.0,
                message="매니페스트 기록",
                stage_started=manifest_started,
            )
            all_warnings = _collect_warnings(document) + render_warnings
            strict_failed = self.config.strict and bool(all_warnings)
            exit_code = ExitCode.CONVERSION_ERROR if strict_failed else ExitCode.SUCCESS
            manifest = RunManifest(
                run_id=run_id,
                app_version=__version__,
                input_name=source.name,
                input_sha256=sha256,
                engine_requested=self.config.engine,
                engine_actual_per_page=[p.engine_used for p in document.pages],
                outputs=[path.name for path in outputs],
                page_count=page_count,
                processed_pages=len(document.pages),
                table_count=sum(len(p.tables) for p in document.pages),
                low_confidence_cell_count=_count_low_confidence_cells(
                    document, self.config.conf_threshold
                ),
                warnings_count=len(all_warnings),
                elapsed_ms_total=int((time.perf_counter() - started) * 1000),
                elapsed_ms_per_page=[p.elapsed_ms for p in document.pages],
                exit_code=int(exit_code),
            )
            manifest_path = write_manifest(manifest, out_dir / "manifest.json")
            emit(
                Stage.MANIFEST,
                percent=96.0,
                message="매니페스트 기록 완료",
                stage_started=manifest_started,
            )
            if strict_failed:
                raise AppError(
                    ErrorCode.E_QUALITY_GATE,
                    f"Strict mode failed with {len(all_warnings)} warning(s)",
                    hint="Review the recorded warnings or rerun without --strict.",
                    context={
                        "warnings_count": len(all_warnings),
                        "codes": sorted({warning.code for warning in all_warnings}),
                        "manifest": manifest_path.name,
                    },
                )
            emit(
                Stage.DONE,
                percent=100.0,
                message="변환 완료",
                page_index=pages[-1].page_index,
            )
            return PipelineResult(
                run_id=run_id,
                document=document,
                manifest=manifest,
                outputs=outputs,
                manifest_path=manifest_path,
                warnings=all_warnings,
                exit_code=exit_code,
            )
        except CancelledError as exc:
            emit(Stage.CANCELLED, percent=last_percent, message="사용자 취소")
            raise AppError(ErrorCode.E_CANCELLED, "Operation cancelled", cause=exc) from exc


def _probe_from_page(page: LoadedPage) -> PageProbe:
    return PageProbe(
        source_kind=page.source_kind,
        text=page.text,
        page_width_pt=page.page_width_pt,
        page_height_pt=page.page_height_pt,
        image_coverage=page.image_coverage,
    )


def _use_native_pdf(route: Route, force_ocr: bool) -> bool:
    return route == "native_pdf" and not force_ocr


def _extract_page(
    *,
    source: Path,
    loaded: LoadedPage,
    route: Route,
    force_ocr: bool,
    allow_fallback: bool,
    preprocess_preset: PreprocessPreset,
    suppress_stamp: bool,
    ocr_engine: BaseOCREngine,
    requested_engine_name: str,
    engine_init_error: AppError | None,
) -> _ExtractionOutcome:
    page_index = loaded.page_index
    native_fallback_needed = False
    native_fallback_source: WarningItem | None = None
    if _use_native_pdf(route, force_ocr):
        try:
            native = extract_native_pdf_page(source, page_index)
        except Exception as exc:  # Defensive: extractors should return a structured warning.
            native = NativePdfResult(
                page=None,
                warning=WarningItem(
                    code=W_NATIVE_PDF_FALLBACK,
                    message=(
                        f"Native PDF extraction failed on page {page_index + 1}: "
                        f"{type(exc).__name__}"
                    ),
                    page_index=page_index,
                    severity="warn",
                    context={"reason": "exception", "error": type(exc).__name__},
                ),
            )
        if native.page is not None:
            return _ExtractionOutcome(
                page=native.page,
                engine_name=NATIVE_PDF_ENGINE,
                warnings=(),
                native_geometry=True,
            )
        if not allow_fallback:
            reason = "empty"
            if native.warning is not None:
                raw_reason = native.warning.context.get("reason")
                if isinstance(raw_reason, str) and raw_reason:
                    reason = raw_reason
            raise AppError(
                ErrorCode.E_EMPTY_OUTPUT,
                f"Native PDF extraction failed on page {page_index + 1}",
                hint="Enable fallback (allow_fallback) or rerun with --force-ocr.",
                context={"page_index": page_index, "reason": reason},
            )
        native_fallback_needed = True
        native_fallback_source = native.warning

    used_engine = ocr_engine
    engine_fallback_error = engine_init_error
    fallback_requested_name = requested_engine_name if engine_init_error is not None else None
    try:
        engine_result = _run_engine_page(
            ocr_engine,
            page_index,
            loaded,
            preprocess_preset=preprocess_preset,
            suppress_stamp=suppress_stamp,
        )
    except AppError as exc:
        if (
            not allow_fallback
            or ocr_engine.name == FALLBACK_GRID_ENGINE_NAME
            or loaded.image is None
        ):
            raise
        fallback_engine = create_engine(FALLBACK_GRID_ENGINE_NAME)
        engine_result = _run_engine_page(
            fallback_engine,
            page_index,
            loaded,
            preprocess_preset=preprocess_preset,
            suppress_stamp=suppress_stamp,
        )
        used_engine = fallback_engine
        engine_fallback_error = exc
        fallback_requested_name = ocr_engine.name

    extra_warnings: list[WarningItem] = []
    if native_fallback_needed:
        extra_warnings.append(
            _native_fallback_warning(page_index, native_fallback_source, used_engine.name)
        )
    if engine_fallback_error is not None:
        extra_warnings.append(
            _engine_fallback_warning(
                page_index=page_index,
                requested_engine=fallback_requested_name or requested_engine_name,
                fallback_engine=used_engine.name,
                error=engine_fallback_error,
            )
        )
    return _ExtractionOutcome(
        page=engine_result.page,
        engine_name=used_engine.name,
        warnings=(*extra_warnings, *engine_result.warnings),
        native_geometry=False,
    )


def _native_fallback_warning(
    page_index: int,
    warning: WarningItem | None,
    engine_name: str,
) -> WarningItem:
    reason = "empty"
    error_name: str | None = None
    if warning is not None:
        raw_reason = warning.context.get("reason")
        if isinstance(raw_reason, str) and raw_reason:
            reason = raw_reason
        raw_error = warning.context.get("error")
        if isinstance(raw_error, str) and raw_error:
            error_name = raw_error
    context: dict[str, Any] = {
        "reason": reason,
        "fallback_engine": engine_name,
    }
    if error_name is not None:
        context["error"] = error_name
    return WarningItem(
        code=W_NATIVE_PDF_FALLBACK,
        message=(
            f"Native PDF extraction failed on page {page_index + 1}; falling back to {engine_name}"
        ),
        page_index=page_index,
        severity="warn",
        context=context,
    )


def _engine_fallback_warning(
    *,
    page_index: int,
    requested_engine: str,
    fallback_engine: str,
    error: AppError,
) -> WarningItem:
    context: dict[str, Any] = {
        "requested_engine": requested_engine,
        "fallback_engine": fallback_engine,
        "error_code": error.code.value,
        "reason": error.message,
    }
    if error.context:
        context["error_context"] = error.context
    return WarningItem(
        code=W_ENGINE_FALLBACK,
        message=(
            f"OCR engine {requested_engine!r} failed on page {page_index + 1}; "
            f"falling back to {fallback_engine}"
        ),
        page_index=page_index,
        severity="warn",
        context=context,
    )


def _run_engine_page(
    ocr_engine: BaseOCREngine,
    page_index: int,
    loaded: LoadedPage,
    *,
    preprocess_preset: PreprocessPreset,
    suppress_stamp: bool,
) -> EngineResult:
    if loaded.image is None:
        raise AppError(
            ErrorCode.E_EMPTY_OUTPUT,
            f"Page {page_index + 1} has no raster image for OCR",
            context={"page_index": page_index},
        )
    processed_image = loaded.image
    try:
        try:
            preprocessed = preprocess_image(
                loaded.image,
                preprocess_preset,
                suppress_stamp=suppress_stamp,
            )
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.E_ENGINE_RUNTIME,
                f"Preprocessing failed on page {page_index}: {type(exc).__name__}",
                hint="Check the preprocess preset and input image compatibility.",
                context={"page_index": page_index, "preset": preprocess_preset},
                cause=exc,
            ) from exc
        processed_image = preprocessed.image
        try:
            engine_result = ocr_engine.run_page(page_index, image=processed_image)
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.E_ENGINE_RUNTIME,
                f"OCR engine failed on page {page_index}: {type(exc).__name__}",
                hint="Check the engine installation and input compatibility.",
                context={"engine": ocr_engine.name, "page_index": page_index},
                cause=exc,
            ) from exc
        page = engine_result.page.model_copy(
            update={"deskew_angle_deg": float(preprocessed.deskew_angle_deg)}
        )
        return engine_result.model_copy(update={"page": page})
    finally:
        # Release only the derived buffer; loaded.release() owns the source bitmap.
        if processed_image is not loaded.image:
            processed_image.close()


def _postprocess_page(
    page: PageIR,
    *,
    fallback_engine_name: str,
    engine_warnings: Sequence[WarningItem],
) -> PageIR:
    normalized_blocks = [
        block.model_copy(update={"text": normalize_text_ko(block.text)}) for block in page.blocks
    ]
    normalized_tables: list[TableIR] = []
    warnings: list[WarningItem] = [*engine_warnings, *page.warnings]
    for table in page.tables:
        processed_cells: list[TableCell] = []
        for cell in table.cells:
            normalized_text = normalize_text_ko(cell.raw_text)
            updated = cell.model_copy(update={"normalized_text": normalized_text})
            processed_cells.append(apply_numeric_parsing(updated))
        normalized = normalize_table(
            table.model_copy(update={"cells": processed_cells}),
            page_index=page.page_index,
        )
        normalized_tables.append(normalized.table)
        warnings.extend(normalized.warnings)
    return page.model_copy(
        update={
            "engine_used": page.engine_used or fallback_engine_name,
            "blocks": normalized_blocks,
            "tables": normalized_tables,
            "warnings": warnings,
        }
    )


def _resolve_output_paths(source: Path, out: Path) -> tuple[Path, Path]:
    """Return ``(output_dir, xlsx_path)`` for the ``--out`` argument.

    A path ending in ``.xlsx`` is treated as the workbook file itself; anything else
    is treated as the output directory with sidecar artifacts placed inside it.
    """
    if out.suffix.lower() == ".xlsx":
        return out.parent, out
    return out, out / f"{sanitize_file_stem(source.stem)}.xlsx"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _collect_warnings(document: DocumentIR) -> list[WarningItem]:
    warnings: list[WarningItem] = list(document.warnings)
    for page in document.pages:
        warnings.extend(page.warnings)
    return warnings


def _count_low_confidence_cells(document: DocumentIR, threshold: float) -> int:
    return sum(
        1
        for page in document.pages
        for table in page.tables
        for cell in table.cells
        if cell.confidence is not None and cell.confidence < threshold
    )
