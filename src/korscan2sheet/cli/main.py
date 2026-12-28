from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import platform
import sys
from collections.abc import Sequence

from korscan2sheet import __version__
from korscan2sheet.config import RunConfig
from korscan2sheet.errors import AppError, ErrorCode, ExitCode

__all__ = ["build_parser", "main"]

_DOCTOR_PACKAGES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("pydantic", "pydantic", ("pydantic",)),
    ("openpyxl", "openpyxl", ("openpyxl",)),
    ("pypdfium2", "pypdfium2", ("pypdfium2",)),
    ("Pillow", "PIL", ("Pillow",)),
    ("cv2", "cv2", ("opencv-python-headless", "opencv-python")),
    ("numpy", "numpy", ("numpy",)),
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="korscan2sheet", add_help=True)
    parser.add_argument("--version", action="store_true", help="Show version and exit")

    subparsers = parser.add_subparsers(dest="command")
    convert = subparsers.add_parser("convert", help="Convert a PDF/image via an OCR engine")
    convert.add_argument("input", help="Input PDF or image path")
    convert.add_argument(
        "--out",
        required=True,
        help="Output directory (or .xlsx file path)",
    )
    convert.add_argument(
        "--format",
        choices=("xlsx", "csv", "docx", "ir", "both"),
        default="xlsx",
        help="Output format; 'both' keeps writing xlsx + csv + ir (default: xlsx)",
    )
    convert.add_argument(
        "--engine",
        default="mock",
        help="OCR engine name (default: mock)",
    )
    convert.add_argument(
        "--sheet-mode",
        choices=("per_table", "per_page", "single"),
        default="per_page",
        help="XLSX sheet layout (default: per_page)",
    )
    convert.add_argument(
        "--pages",
        default=None,
        help="1-based page selection, e.g. 1-3,5 (default: all pages)",
    )
    convert.add_argument(
        "--force-ocr",
        action="store_true",
        help="Treat every page as an OCR page regardless of triage",
    )
    convert.add_argument(
        "--preprocess",
        choices=("none", "fast", "scan_clean", "heavy_stamp"),
        default="scan_clean",
        help="Preprocessing preset for OCR pages (default: scan_clean)",
    )
    convert.add_argument(
        "--suppress-stamp",
        action="store_true",
        help="Suppress red seal/stamp ink before OCR (also implied by heavy_stamp)",
    )
    convert.add_argument(
        "--allow-fallback",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Fall back when native PDF extraction or the OCR engine fails (default: off)",
    )
    convert.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 3 when any warning is produced",
    )
    convert.add_argument(
        "--safe-formulas",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Neutralize spreadsheet formula injection (default: on)",
    )

    batch = subparsers.add_parser(
        "batch",
        help="Convert all supported files in a directory and write batch_report.json",
    )
    batch.add_argument("input_dir", help="Input directory")
    batch.add_argument(
        "--out",
        required=True,
        help="Output directory for per-file folders and batch_report.json",
    )
    batch.add_argument(
        "--glob",
        default="*",
        help="Glob pattern for input files (default: *)",
    )
    batch.add_argument(
        "--recursive",
        action="store_true",
        help="Recurse into subdirectories",
    )
    batch.add_argument(
        "--resume",
        action="store_true",
        help="Skip files whose existing manifest matches hash, version, and exit code 0",
    )
    batch.add_argument(
        "--format",
        choices=("xlsx", "csv", "docx", "ir", "both"),
        default="xlsx",
        help="Output format; 'both' keeps writing xlsx + csv + ir (default: xlsx)",
    )
    batch.add_argument(
        "--engine",
        default="mock",
        help="OCR engine name (default: mock)",
    )
    batch.add_argument(
        "--sheet-mode",
        choices=("per_table", "per_page", "single"),
        default="per_page",
        help="XLSX sheet layout (default: per_page)",
    )
    batch.add_argument(
        "--pages",
        default=None,
        help="1-based page selection, e.g. 1-3,5 (default: all pages)",
    )
    batch.add_argument(
        "--preprocess",
        choices=("none", "fast", "scan_clean", "heavy_stamp"),
        default="scan_clean",
        help="Preprocessing preset for OCR pages (default: scan_clean)",
    )
    batch.add_argument(
        "--suppress-stamp",
        action="store_true",
        help="Suppress red seal/stamp ink before OCR (also implied by heavy_stamp)",
    )
    batch.add_argument(
        "--allow-fallback",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Fall back when native PDF extraction or the OCR engine fails (default: off)",
    )
    batch.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 3 when any page warning is produced",
    )
    batch.add_argument(
        "--safe-formulas",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Neutralize spreadsheet formula injection (default: on)",
    )

    inspect = subparsers.add_parser(
        "inspect",
        help="Report page sizes, routes, and text length without converting",
    )
    inspect.add_argument("input", help="Input PDF or image path")
    inspect.add_argument(
        "--pages",
        default=None,
        help="1-based page selection, e.g. 1-3,5 (default: all pages)",
    )
    inspect.add_argument(
        "--force-ocr",
        action="store_true",
        help="Force the ocr route for every page",
    )

    subparsers.add_parser(
        "doctor",
        help="Report Python/OS, core package availability, and registered engines as JSON",
    )

    models = subparsers.add_parser(
        "models",
        help="List, verify, and explicitly download OCR model files",
    )
    models_sub = models.add_subparsers(dest="models_command", required=True)
    models_sub.add_parser("list", help="List registry models and local status as JSON")
    models_verify = models_sub.add_parser(
        "verify",
        help="Verify one model or every registry model against its SHA-256",
    )
    models_verify.add_argument(
        "model_id",
        nargs="?",
        default=None,
        help="Model id to verify (default: every registered model)",
    )
    models_download = models_sub.add_parser(
        "download",
        help="Explicitly download a model into the local cache and verify its SHA-256",
    )
    models_download.add_argument("model_id", help="Model id to download")

    bench = subparsers.add_parser(
        "bench",
        help="Benchmark a pipeline engine on synthetic Korean documents",
    )
    bench.add_argument(
        "--out",
        required=True,
        help="Output directory for report.json and report.md",
    )
    bench.add_argument(
        "--engine",
        default="mock",
        help="OCR engine name (default: mock)",
    )
    bench.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic generator seed (default: 42)",
    )
    bench.add_argument(
        "--templates",
        nargs="+",
        default=None,
        help="Templates to include, space- or comma-separated (default: all)",
    )
    bench.add_argument(
        "--presets",
        nargs="+",
        default=None,
        help="Degradation presets, space- or comma-separated (default: all)",
    )
    bench.add_argument(
        "--baseline",
        default=None,
        help="Path to a prior report.json for regression comparison",
    )
    bench.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="Exit with code 3 (E_QUALITY_GATE) when a baseline regression is detected",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        # CLI output is allowed to use stdout.
        print(__version__)
        return 0
    if args.command == "convert":
        return _run_convert(args)
    if args.command == "batch":
        return _run_batch(args)
    if args.command == "inspect":
        return _run_inspect(args)
    if args.command == "doctor":
        return _run_doctor()
    if args.command == "models":
        return _run_models(args)
    if args.command == "bench":
        return _run_bench(args)
    parser.print_help()
    return 0


def _run_convert(args: argparse.Namespace) -> int:
    # Lazy import keeps `--version` fast and avoids importing renderer libraries early.
    from korscan2sheet.core.pipeline import PipelineRunner

    try:
        config = RunConfig.from_mapping(
            {
                "engine": args.engine,
                "sheet_mode": args.sheet_mode,
                "pages": args.pages,
                "force_ocr": bool(args.force_ocr),
                "preprocess": args.preprocess,
                "suppress_stamp": bool(args.suppress_stamp),
                "allow_fallback": bool(args.allow_fallback),
                "strict": bool(args.strict),
                "safe_formulas": bool(args.safe_formulas),
            }
        )
        result = PipelineRunner(config).run(args.input, args.out, formats=args.format)
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.exit_code)

    print(
        json.dumps(
            {
                "ok": True,
                "run_id": result.run_id,
                "outputs": [path.name for path in result.outputs],
                "manifest": result.manifest_path.name,
                "warnings": len(result.warnings),
                "exit_code": int(result.exit_code),
            },
            ensure_ascii=False,
        )
    )
    return int(result.exit_code)


def _run_inspect(args: argparse.Namespace) -> int:
    from korscan2sheet.core.pipeline import inspect_input

    try:
        result = inspect_input(
            args.input,
            pages=args.pages,
            force_ocr=bool(args.force_ocr),
        )
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.exit_code)

    print(json.dumps(result.to_dict(), ensure_ascii=False))
    return 0


def _run_batch(args: argparse.Namespace) -> int:
    from korscan2sheet.core.batch import run_batch

    try:
        config = RunConfig.from_mapping(
            {
                "engine": args.engine,
                "sheet_mode": args.sheet_mode,
                "pages": args.pages,
                "preprocess": args.preprocess,
                "suppress_stamp": bool(args.suppress_stamp),
                "allow_fallback": bool(args.allow_fallback),
                "strict": bool(args.strict),
                "safe_formulas": bool(args.safe_formulas),
            }
        )
        result = run_batch(
            args.input_dir,
            args.out,
            config,
            glob_pattern=args.glob,
            resume=bool(args.resume),
            recursive=bool(args.recursive),
            formats=args.format,
        )
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.exit_code)

    report = result.report
    print(
        json.dumps(
            {
                "ok": int(result.exit_code) == 0,
                "report": result.report_path.name,
                "total": report["total"],
                "succeeded": report["succeeded"],
                "skipped": report["skipped"],
                "failed": report["failed"],
                "exit_code": int(result.exit_code),
                "error_code": report.get("error_code"),
                "files": report["files"],
            },
            ensure_ascii=False,
        )
    )
    return int(result.exit_code)


def _run_doctor() -> int:
    from korscan2sheet.adapters.registry import list_engines

    engine_reports = [diagnostic.model_dump(mode="json") for diagnostic in list_engines()]
    payload = {
        "python": platform.python_version(),
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "os": platform.platform(),
        "packages": {
            key: _package_status(module_name, distribution_names)
            for key, module_name, distribution_names in _DOCTOR_PACKAGES
        },
        "engines": engine_reports,
        "adapters": engine_reports,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _run_bench(args: argparse.Namespace) -> int:
    from korscan2sheet.bench.runner import run_benchmark

    try:
        result = run_benchmark(
            args.out,
            engine=args.engine,
            presets=args.presets,
            templates=args.templates,
            seed=args.seed,
            compare_baseline=args.baseline,
        )
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.exit_code)

    gate_failed = bool(args.fail_on_regression and result.regressed)
    payload = result.to_summary_dict()
    if gate_failed:
        payload["ok"] = False
        payload["error_code"] = ErrorCode.E_QUALITY_GATE.value
        payload["exit_code"] = int(ExitCode.CONVERSION_ERROR)
    print(json.dumps(payload, ensure_ascii=False))
    return int(ExitCode.CONVERSION_ERROR) if gate_failed else 0


def _run_models(args: argparse.Namespace) -> int:
    from korscan2sheet.config import AppPaths
    from korscan2sheet.io import models as model_store

    paths = AppPaths.discover()
    action = args.models_command
    try:
        if action == "list":
            entries = model_store.list_models(paths)
            payload = {
                "ok": True,
                "models_dir": str(paths.models_dir),
                "count": len(entries),
                "models": [entry.model_dump(mode="json") for entry in entries],
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0

        if action == "verify":
            if args.model_id is None:
                report = model_store.verify_all_models(paths)
                exit_code = 0 if report.ok else int(ExitCode.ENVIRONMENT_ERROR)
                payload = {
                    "ok": report.ok,
                    "models_dir": str(paths.models_dir),
                    "verified": report.verified,
                    "missing": report.missing,
                    "corrupt": report.corrupt,
                    "exit_code": exit_code,
                    "results": [result.model_dump(mode="json") for result in report.results],
                }
                print(json.dumps(payload, ensure_ascii=False))
                return exit_code

            result = model_store.verify_model(args.model_id, paths)
            payload = {
                "ok": True,
                "models_dir": str(paths.models_dir),
                "result": result.model_dump(mode="json"),
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0

        if action == "download":
            path = model_store.download_model(args.model_id, paths)
            payload = {
                "ok": True,
                "model_id": args.model_id,
                "path": str(path),
                "size_bytes": path.stat().st_size,
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.exit_code)

    return int(ExitCode.INPUT_ERROR)


def _package_status(
    module_name: str,
    distribution_names: tuple[str, ...],
) -> dict[str, object]:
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
