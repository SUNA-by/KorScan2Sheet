from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from korscan2sheet import __version__
from korscan2sheet.config import RunConfig
from korscan2sheet.core.pipeline import PipelineRunner
from korscan2sheet.core.security import SUPPORTED_INPUT_EXTENSIONS
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.events import CancelToken
from korscan2sheet.ir import SCHEMA_VERSION
from korscan2sheet.renderers.csv_writer import sanitize_file_stem

__all__ = ["BATCH_REPORT_FILENAME", "BatchResult", "run_batch"]

BATCH_REPORT_FILENAME = "batch_report.json"


@dataclass(frozen=True)
class BatchResult:
    report: dict[str, Any]
    report_path: Path
    exit_code: ExitCode

    @property
    def total(self) -> int:
        return int(self.report["total"])

    @property
    def succeeded(self) -> int:
        return int(self.report["succeeded"])

    @property
    def skipped(self) -> int:
        return int(self.report["skipped"])

    @property
    def failed(self) -> int:
        return int(self.report["failed"])


def run_batch(
    input_dir: str | Path,
    output_dir: str | Path,
    config: RunConfig | None = None,
    *,
    glob_pattern: str = "*",
    resume: bool = False,
    recursive: bool = False,
    formats: str | Sequence[str] | None = None,
    cancel_token: CancelToken | None = None,
) -> BatchResult:
    """Convert every supported input file under ``input_dir`` independently.

    Per-file failures are recorded in ``batch_report.json`` without stopping the
    remaining files. A batch with any failed entry returns ``ExitCode.CONVERSION_ERROR``
    even when the individual file error was an input error.
    """
    input_root = Path(input_dir)
    if not input_root.exists() or not input_root.is_dir():
        raise AppError(
            ErrorCode.E_INPUT_NOT_FOUND,
            f"Input directory not found: {input_root.name or str(input_root)}",
            hint="Check the input directory path and retry.",
            context={"input_dir": input_root.name},
        )

    files = _collect_input_files(
        input_root,
        glob_pattern=glob_pattern,
        recursive=recursive,
    )
    if not files:
        raise AppError(
            ErrorCode.E_INPUT_NOT_FOUND,
            f"No supported input files found in directory: {input_root.name or str(input_root)}",
            hint=(
                "Check --glob/--recursive and that files use supported formats "
                "(PDF, PNG, JPG/JPEG, TIFF, BMP, WEBP)."
            ),
            context={
                "input_dir": input_root.name,
                "glob": glob_pattern,
                "recursive": recursive,
            },
        )

    output_root = Path(output_dir)
    try:
        output_root.mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_OUTPUT_LOCKED,
            f"Output directory is locked or not writable: {output_root.name}",
            hint="Close files using the output folder and retry.",
            context={"output": output_root.name},
            cause=exc,
        ) from exc

    runner = PipelineRunner(config if config is not None else RunConfig())
    assignments = _assign_output_dirs(files, input_root, output_root)
    entries: list[dict[str, Any]] = []
    succeeded = 0
    skipped = 0
    failed = 0
    batch_started = time.perf_counter()

    for source, file_output, relative_input in assignments:
        if cancel_token is not None and cancel_token.is_cancelled():
            raise AppError(ErrorCode.E_CANCELLED, "Operation cancelled")
        entry_started = time.perf_counter()
        manifest_file = file_output / "manifest.json"
        try:
            input_sha256 = _sha256_file(source) if resume else ""
            if resume and _manifest_matches(manifest_file, input_sha256):
                elapsed_ms = _elapsed_ms(entry_started)
                entries.append(
                    _entry(
                        relative_input=relative_input,
                        file_output=file_output,
                        output_root=output_root,
                        status="skipped",
                        exit_code=0,
                        error_code=None,
                        elapsed_ms=elapsed_ms,
                    )
                )
                skipped += 1
                continue

            result = runner.run(
                source,
                file_output,
                formats=formats,
                cancel_token=cancel_token,
            )
            elapsed_ms = _elapsed_ms(entry_started)
            if int(result.exit_code) == 0:
                status = "succeeded"
                exit_code = 0
                error_code: str | None = None
                succeeded += 1
            else:
                status = "failed"
                exit_code = int(result.exit_code)
                error_code = ErrorCode.E_QUALITY_GATE.value
                failed += 1
            entries.append(
                _entry(
                    relative_input=relative_input,
                    file_output=file_output,
                    output_root=output_root,
                    status=status,
                    exit_code=exit_code,
                    error_code=error_code,
                    elapsed_ms=elapsed_ms,
                )
            )
        except AppError as exc:
            if exc.code == ErrorCode.E_CANCELLED:
                raise
            entries.append(
                _entry(
                    relative_input=relative_input,
                    file_output=file_output,
                    output_root=output_root,
                    status="failed",
                    exit_code=int(exc.exit_code),
                    error_code=exc.code.value,
                    elapsed_ms=_elapsed_ms(entry_started),
                    error_message=exc.message,
                )
            )
            failed += 1
        except Exception as exc:
            entries.append(
                _entry(
                    relative_input=relative_input,
                    file_output=file_output,
                    output_root=output_root,
                    status="failed",
                    exit_code=int(ExitCode.CONVERSION_ERROR),
                    error_code=ErrorCode.E_ENGINE_RUNTIME.value,
                    elapsed_ms=_elapsed_ms(entry_started),
                    error_message=f"{type(exc).__name__}: {exc}",
                )
            )
            failed += 1

    exit_code = ExitCode.CONVERSION_ERROR if failed else ExitCode.SUCCESS
    report: dict[str, Any] = {
        "total": len(entries),
        "succeeded": succeeded,
        "skipped": skipped,
        "failed": failed,
        "exit_code": int(exit_code),
        "error_code": ErrorCode.E_QUALITY_GATE.value if failed else None,
        "elapsed_ms_total": _elapsed_ms(batch_started),
        "files": entries,
    }
    report_path = output_root / BATCH_REPORT_FILENAME
    _write_batch_report(report_path, report)
    return BatchResult(report=report, report_path=report_path, exit_code=exit_code)


def _collect_input_files(
    input_root: Path,
    *,
    glob_pattern: str,
    recursive: bool,
) -> list[Path]:
    try:
        iterator = input_root.rglob(glob_pattern) if recursive else input_root.glob(glob_pattern)
        candidates = [
            path
            for path in iterator
            if path.is_file() and path.suffix.lower() in SUPPORTED_INPUT_EXTENSIONS
        ]
    except (ValueError, NotImplementedError) as exc:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Invalid glob pattern: {glob_pattern}",
            context={"glob": glob_pattern},
            cause=exc,
        ) from exc
    candidates.sort(key=lambda path: path.relative_to(input_root).as_posix())
    return candidates


def _assign_output_dirs(
    files: list[Path],
    input_root: Path,
    output_root: Path,
) -> list[tuple[Path, Path, str]]:
    used_names: set[str] = set()
    assignments: list[tuple[Path, Path, str]] = []
    for source in files:
        base_name = sanitize_file_stem(source.stem, fallback="input")
        candidate = base_name
        suffix = 2
        while candidate.casefold() in used_names:
            candidate = f"{base_name}_{suffix}"
            suffix += 1
        used_names.add(candidate.casefold())
        relative_input = source.relative_to(input_root).as_posix()
        assignments.append((source, output_root / candidate, relative_input))
    return assignments


def _entry(
    *,
    relative_input: str,
    file_output: Path,
    output_root: Path,
    status: str,
    exit_code: int,
    error_code: str | None,
    elapsed_ms: int,
    error_message: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "input": relative_input,
        "output_dir": file_output.name,
        "status": status,
        "exit_code": exit_code,
        "error_code": error_code,
        "elapsed_ms": elapsed_ms,
        "manifest_path": _manifest_reference(output_root, file_output),
    }
    if error_message is not None:
        entry["error_message"] = error_message
    return entry


def _manifest_reference(output_root: Path, file_output: Path) -> str | None:
    manifest_path = file_output / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        return manifest_path.relative_to(output_root).as_posix()
    except ValueError:
        return manifest_path.name


def _manifest_matches(manifest_path: Path, input_sha256: str) -> bool:
    if not manifest_path.is_file():
        return False
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(raw, dict):
        return False
    exit_code = raw.get("exit_code")
    return (
        raw.get("input_sha256") == input_sha256
        and raw.get("app_version") == __version__
        and raw.get("ir_schema_version") == SCHEMA_VERSION
        and isinstance(exit_code, int)
        and not isinstance(exit_code, bool)
        and exit_code == 0
    )


def _write_batch_report(path: Path, report: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_OUTPUT_LOCKED,
            f"Output file is locked or not writable: {path.name}",
            hint="Close the file and retry, or choose another output folder.",
            context={"output": path.name},
            cause=exc,
        ) from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))
