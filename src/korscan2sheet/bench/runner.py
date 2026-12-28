from __future__ import annotations

import ctypes
import importlib
import json
import math
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from korscan2sheet.bench.generator import (
    SyntheticSample,
    generate_dataset,
    normalize_presets,
    normalize_templates,
)
from korscan2sheet.bench.metrics import (
    compute_cer,
    compute_merge_accuracy,
    compute_table_cell_f1,
    summarize_latencies,
    table_cell_f1_from_counts,
)
from korscan2sheet.config import RunConfig
from korscan2sheet.core.pipeline import PipelineRunner
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import PageIR

__all__ = [
    "REGRESSION_THRESHOLD",
    "REPORT_JSON_NAME",
    "REPORT_MD_NAME",
    "BenchmarkRunResult",
    "SampleResult",
    "run_benchmark",
]

REPORT_JSON_NAME: Final = "report.json"
REPORT_MD_NAME: Final = "report.md"
REPORT_SCHEMA_VERSION: Final = "1.0"
REGRESSION_THRESHOLD: Final = 0.02
_REGRESSION_EPSILON: Final = 1e-9


@dataclass(frozen=True)
class SampleResult:
    sample_id: str
    template: str
    preset: str
    seed: int
    cer: float
    cer_raw: float
    table_cell_precision: float
    table_cell_recall: float
    table_cell_f1: float
    merge_accuracy: float
    latency_ms: float
    page_count: int
    gt_table_count: int
    pred_table_count: int
    gt_cell_count: int
    pred_cell_count: int
    matched_cell_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "template": self.template,
            "preset": self.preset,
            "seed": self.seed,
            "cer": self.cer,
            "cer_raw": self.cer_raw,
            "table_cell_precision": self.table_cell_precision,
            "table_cell_recall": self.table_cell_recall,
            "table_cell_f1": self.table_cell_f1,
            "merge_accuracy": self.merge_accuracy,
            "latency_ms": self.latency_ms,
            "page_count": self.page_count,
            "gt_table_count": self.gt_table_count,
            "pred_table_count": self.pred_table_count,
            "gt_cell_count": self.gt_cell_count,
            "pred_cell_count": self.pred_cell_count,
            "matched_cell_count": self.matched_cell_count,
        }


@dataclass(frozen=True)
class BenchmarkRunResult:
    engine: str
    seed: int
    samples: list[SampleResult]
    metrics: dict[str, Any]
    report: dict[str, Any]
    report_path: Path
    markdown_path: Path
    baseline: dict[str, Any] | None
    regressed: bool
    regressions: list[str]
    peak_rss_mb: float | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "engine": self.engine,
            "seed": self.seed,
            "sample_count": len(self.samples),
            "metrics": self.metrics,
            "peak_rss_mb": self.peak_rss_mb,
            "regressed": self.regressed,
            "regressions": list(self.regressions),
            "baseline": self.baseline,
            "report": str(self.report_path),
            "report_md": str(self.markdown_path),
            "exit_code": 0,
            "error_code": None,
        }


def run_benchmark(
    out_dir: str | Path,
    engine: str = "mock",
    presets: Sequence[str] | str | None = None,
    templates: Sequence[str] | str | None = None,
    seed: int = 42,
    compare_baseline: str | Path | None = None,
) -> BenchmarkRunResult:
    """Generate synthetic samples, run the pipeline, and write JSON/Markdown reports."""
    if not isinstance(engine, str) or not engine.strip():
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Benchmark engine name must be a non-empty string",
            context={"engine": engine},
        )
    normalized_engine = engine.strip()
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Benchmark seed must be an integer",
            context={"seed": seed},
        )
    selected_templates = normalize_templates(templates)
    selected_presets = normalize_presets(presets)

    baseline_path: Path | None = None
    baseline_values: tuple[float, float] | None = None
    if compare_baseline is not None:
        baseline_path = Path(compare_baseline)
        baseline_values = _load_baseline_metrics(baseline_path)

    pipeline = PipelineRunner(RunConfig(engine=normalized_engine))
    sample_results: list[SampleResult] = []
    rss_before_mb = _peak_rss_mb()
    with tempfile.TemporaryDirectory(prefix="korscan2sheet-bench-") as tmp:
        workspace = Path(tmp)
        inputs_dir = workspace / "inputs"
        outputs_dir = workspace / "outputs"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        outputs_dir.mkdir(parents=True, exist_ok=True)
        for sample in generate_dataset(
            templates=selected_templates,
            presets=selected_presets,
            seed=seed,
        ):
            sample_results.append(
                _run_sample(
                    pipeline=pipeline,
                    sample=sample,
                    inputs_dir=inputs_dir,
                    outputs_dir=outputs_dir,
                )
            )

    rss_after_mb = _peak_rss_mb()
    peak_values = [value for value in (rss_before_mb, rss_after_mb) if value is not None]
    peak_rss_mb: float | None = max(peak_values) if peak_values else None

    metrics = _aggregate_metrics(sample_results, peak_rss_mb=peak_rss_mb)
    baseline_report: dict[str, Any] | None = None
    regressions: list[str] = []
    if baseline_path is not None and baseline_values is not None:
        baseline_report = _evaluate_baseline(metrics, baseline_values, baseline_path)
        regressions = list(baseline_report["regressions"])
    regressed = bool(regressions)

    report: dict[str, Any] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "engine": normalized_engine,
        "seed": seed,
        "templates": list(selected_templates),
        "presets": list(selected_presets),
        "sample_count": len(sample_results),
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "metrics": metrics,
        "peak_rss_mb": peak_rss_mb,
        "samples": [sample.to_dict() for sample in sample_results],
        "baseline": baseline_report,
        "regressed": regressed,
        "regressions": regressions,
    }

    out_path = Path(out_dir)
    report_path = out_path / REPORT_JSON_NAME
    markdown_path = out_path / REPORT_MD_NAME
    _write_reports(out_path, report_path, markdown_path, report)

    return BenchmarkRunResult(
        engine=normalized_engine,
        seed=seed,
        samples=sample_results,
        metrics=metrics,
        report=report,
        report_path=report_path,
        markdown_path=markdown_path,
        baseline=baseline_report,
        regressed=regressed,
        regressions=regressions,
        peak_rss_mb=peak_rss_mb,
    )


class _ProcessMemoryCounters(ctypes.Structure):
    # PROCESS_MEMORY_COUNTERS from psapi.h; fixed-width ctypes fields avoid
    # needing platform-specific wintypes on non-Windows hosts.
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _peak_rss_mb() -> float | None:
    """Return process peak RSS in MiB, or None when the platform cannot report it."""
    if sys.platform == "win32":
        return _peak_rss_mb_windows()
    return _peak_rss_mb_posix()


def _peak_rss_mb_windows() -> float | None:
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    try:
        kernel32 = windll.kernel32
        psapi = windll.psapi
        # Explicit argtypes/restype are required: the default ctypes int return
        # truncates the HANDLE on 64-bit Windows and makes the call fail.
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.restype = ctypes.c_void_p
        get_process_memory_info = psapi.GetProcessMemoryInfo
        get_process_memory_info.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_ProcessMemoryCounters),
            ctypes.c_uint32,
        ]
        get_process_memory_info.restype = ctypes.c_int
        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        ok = get_process_memory_info(
            get_current_process(),
            ctypes.byref(counters),
            counters.cb,
        )
    except (AttributeError, OSError, ValueError):
        return None
    if not ok:
        return None
    peak_bytes = int(counters.PeakWorkingSetSize)
    if peak_bytes <= 0:
        return None
    return peak_bytes / (1024.0 * 1024.0)


def _peak_rss_mb_posix() -> float | None:
    try:
        # Imported dynamically: `resource` is POSIX-only and Windows type stubs
        # expose it without its POSIX attributes.
        resource_module: Any = importlib.import_module("resource")
    except ImportError:
        return None
    try:
        usage = resource_module.getrusage(resource_module.RUSAGE_SELF)
        raw_peak = float(usage.ru_maxrss)
    except (AttributeError, OSError, ValueError):
        return None
    if raw_peak <= 0:
        return None
    # Linux reports ru_maxrss in KiB; macOS reports bytes.
    if sys.platform == "darwin":
        return raw_peak / (1024.0 * 1024.0)
    return raw_peak / 1024.0


def _run_sample(
    *,
    pipeline: PipelineRunner,
    sample: SyntheticSample,
    inputs_dir: Path,
    outputs_dir: Path,
) -> SampleResult:
    image_path = inputs_dir / f"{sample.sample_id}.png"
    try:
        sample.image.save(image_path, format="PNG")
    finally:
        sample.image.close()

    started = time.perf_counter()
    pipeline_result = pipeline.run(
        image_path,
        outputs_dir / sample.sample_id,
        formats="ir",
    )
    latency_ms = (time.perf_counter() - started) * 1000.0

    document = pipeline_result.document
    if not document.pages:
        raise AppError(
            ErrorCode.E_EMPTY_OUTPUT,
            "Benchmark pipeline returned no pages",
            context={"sample_id": sample.sample_id},
        )
    pred_page = document.pages[0]
    gt_page = sample.ground_truth
    gt_text = _page_text(gt_page)
    pred_text = _page_text(pred_page)
    cell_scores = compute_table_cell_f1(gt_page.tables, pred_page.tables)
    merge_accuracy = compute_merge_accuracy(gt_page.tables, pred_page.tables)
    return SampleResult(
        sample_id=sample.sample_id,
        template=sample.template,
        preset=sample.preset,
        seed=sample.seed,
        cer=compute_cer(gt_text, pred_text, normalize_ws=True),
        cer_raw=compute_cer(gt_text, pred_text, normalize_ws=False),
        table_cell_precision=cell_scores.precision,
        table_cell_recall=cell_scores.recall,
        table_cell_f1=cell_scores.f1,
        merge_accuracy=merge_accuracy,
        latency_ms=latency_ms,
        page_count=len(document.pages),
        gt_table_count=len(gt_page.tables),
        pred_table_count=len(pred_page.tables),
        gt_cell_count=cell_scores.gt_cells,
        pred_cell_count=cell_scores.pred_cells,
        matched_cell_count=cell_scores.matched,
    )


def _page_text(page: PageIR) -> str:
    parts: list[str] = []
    for block in sorted(page.blocks, key=lambda item: (item.reading_order, item.block_id)):
        text = block.text.strip()
        if text:
            parts.append(text)
    for table in page.tables:
        for cell in sorted(
            table.cells,
            key=lambda item: (item.row, item.col, item.row_span, item.col_span),
        ):
            raw_text = cell.raw_text if cell.raw_text else cell.normalized_text
            text = raw_text.strip()
            if text:
                parts.append(text)
    return " ".join(parts)


def _aggregate_metrics(
    samples: Sequence[SampleResult],
    *,
    peak_rss_mb: float | None = None,
) -> dict[str, Any]:
    count = len(samples)
    if count == 0:
        raise AppError(
            ErrorCode.E_EMPTY_OUTPUT,
            "No benchmark samples were produced",
        )
    matched = sum(sample.matched_cell_count for sample in samples)
    gt_cells = sum(sample.gt_cell_count for sample in samples)
    pred_cells = sum(sample.pred_cell_count for sample in samples)
    cell_scores = table_cell_f1_from_counts(matched, gt_cells, pred_cells)
    latency = summarize_latencies([sample.latency_ms for sample in samples])
    return {
        "cer": sum(sample.cer for sample in samples) / count,
        "cer_raw": sum(sample.cer_raw for sample in samples) / count,
        "table_cell_precision": cell_scores.precision,
        "table_cell_recall": cell_scores.recall,
        "table_cell_f1": cell_scores.f1,
        "merge_accuracy": sum(sample.merge_accuracy for sample in samples) / count,
        "latency_ms": latency.to_dict(),
        "peak_rss_mb": peak_rss_mb,
        "matched_cells": matched,
        "gt_cells": gt_cells,
        "pred_cells": pred_cells,
    }


def _load_baseline_metrics(path: Path) -> tuple[float, float]:
    if not path.is_file():
        raise AppError(
            ErrorCode.E_INPUT_NOT_FOUND,
            f"Baseline report not found: {path.name}",
            hint="Run bench first and pass its report.json as --baseline.",
            context={"baseline": path.name},
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Failed to read baseline report: {path.name}",
            context={"baseline": path.name, "error": type(exc).__name__},
            cause=exc,
        ) from exc
    if not isinstance(payload, dict):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Baseline report must be a JSON object",
            context={"baseline": path.name},
        )
    metrics_obj = payload.get("metrics", payload)
    if not isinstance(metrics_obj, dict):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Baseline report has an invalid metrics object",
            context={"baseline": path.name},
        )
    table_cell_f1 = _require_metric(
        metrics_obj.get("table_cell_f1"),
        "table_cell_f1",
        path,
        minimum=0.0,
        maximum=1.0,
    )
    cer = _require_metric(
        metrics_obj.get("cer"),
        "cer",
        path,
        minimum=0.0,
        maximum=None,
    )
    return table_cell_f1, cer


def _require_metric(
    value: Any,
    key: str,
    path: Path,
    *,
    minimum: float,
    maximum: float | None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Baseline report is missing a numeric {key!r} metric",
            context={"baseline": path.name, "metric": key},
        )
    number = float(value)
    if not math.isfinite(number):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Baseline metric {key!r} must be finite",
            context={"baseline": path.name, "metric": key},
        )
    if number < minimum or (maximum is not None and number > maximum):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Baseline metric {key!r} is out of range",
            context={"baseline": path.name, "metric": key},
        )
    return number


def _evaluate_baseline(
    metrics: dict[str, Any],
    baseline_values: tuple[float, float],
    baseline_path: Path,
) -> dict[str, Any]:
    baseline_f1, baseline_cer = baseline_values
    current_f1 = float(metrics["table_cell_f1"])
    current_cer = float(metrics["cer"])
    f1_drop = baseline_f1 - current_f1
    cer_worsening = current_cer - baseline_cer
    regressions: list[str] = []
    if f1_drop > REGRESSION_THRESHOLD + _REGRESSION_EPSILON:
        regressions.append(
            "table_cell_f1 dropped by "
            f"{f1_drop:.4f} (baseline {baseline_f1:.4f}, current {current_f1:.4f}, "
            f"threshold {REGRESSION_THRESHOLD:.2f})"
        )
    if cer_worsening > REGRESSION_THRESHOLD + _REGRESSION_EPSILON:
        regressions.append(
            "cer worsened by "
            f"{cer_worsening:.4f} (baseline {baseline_cer:.4f}, current {current_cer:.4f}, "
            f"threshold {REGRESSION_THRESHOLD:.2f})"
        )
    return {
        "path": baseline_path.name,
        "threshold": REGRESSION_THRESHOLD,
        "baseline": {"table_cell_f1": baseline_f1, "cer": baseline_cer},
        "current": {"table_cell_f1": current_f1, "cer": current_cer},
        "delta": {
            "table_cell_f1": current_f1 - baseline_f1,
            "cer": current_cer - baseline_cer,
        },
        "regressed": bool(regressions),
        "regressions": regressions,
    }


def _write_reports(
    out_path: Path,
    report_path: Path,
    markdown_path: Path,
    report: dict[str, Any],
) -> None:
    try:
        out_path.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        markdown_path.write_text(_render_markdown(report), encoding="utf-8")
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_DISK_PERMISSION,
            "Benchmark report is not writable",
            hint="Choose a writable output directory and close any locked files.",
            context={"output_dir": out_path.name},
            cause=exc,
        ) from exc
    except OSError as exc:
        raise AppError(
            ErrorCode.E_DISK_PERMISSION,
            f"Failed to write benchmark report: {type(exc).__name__}",
            context={"output_dir": out_path.name},
            cause=exc,
        ) from exc


def _render_markdown(report: dict[str, Any]) -> str:
    metrics = report["metrics"]
    latency = metrics["latency_ms"]
    templates = ", ".join(f"`{name}`" for name in report["templates"])
    presets = ", ".join(f"`{name}`" for name in report["presets"])
    peak_rss_mb = report.get("peak_rss_mb")
    peak_rss_text = f"{peak_rss_mb:.2f}" if isinstance(peak_rss_mb, (int, float)) else "N/A"
    lines: list[str] = [
        "# KorScan2Sheet Benchmark Report",
        "",
        f"- Engine: `{report['engine']}`",
        f"- Seed: `{report['seed']}`",
        f"- Samples: `{report['sample_count']}`",
        f"- Templates: {templates}",
        f"- Presets: {presets}",
        f"- Generated (UTC): `{report['generated_at_utc']}`",
        f"- Regressed: `{str(report['regressed']).lower()}`",
        "",
        "## Aggregate Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| CER (whitespace-normalized) | {metrics['cer']:.4f} |",
        f"| CER (raw) | {metrics['cer_raw']:.4f} |",
        f"| Table cell precision | {metrics['table_cell_precision']:.4f} |",
        f"| Table cell recall | {metrics['table_cell_recall']:.4f} |",
        f"| Table cell F1 | {metrics['table_cell_f1']:.4f} |",
        f"| Merge accuracy | {metrics['merge_accuracy']:.4f} |",
        f"| Latency p50 (ms) | {latency['p50']:.2f} |",
        f"| Latency p95 (ms) | {latency['p95']:.2f} |",
        f"| Latency mean (ms) | {latency['mean']:.2f} |",
        f"| Peak RSS (MB) | {peak_rss_text} |",
        f"| Samples | {metrics['latency_ms']['count']} |",
        "",
        "## Per-sample Results",
        "",
        "| Sample | Template | Preset | CER | Table cell F1 | Merge accuracy | Latency (ms) |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for sample in report["samples"]:
        lines.append(
            f"| {sample['sample_id']} | {sample['template']} | {sample['preset']} | "
            f"{sample['cer']:.4f} | {sample['table_cell_f1']:.4f} | "
            f"{sample['merge_accuracy']:.4f} | {sample['latency_ms']:.2f} |"
        )

    lines.extend(["", "## Baseline Comparison", ""])
    baseline = report.get("baseline")
    if baseline is None:
        lines.append("No baseline was provided.")
    else:
        lines.extend(
            [
                f"- Baseline file: `{baseline['path']}`",
                f"- Threshold: `{baseline['threshold']}`",
                f"- Regressed: `{str(baseline['regressed']).lower()}`",
                "",
                "| Metric | Baseline | Current | Delta |",
                "| --- | ---: | ---: | ---: |",
                f"| table_cell_f1 | {baseline['baseline']['table_cell_f1']:.4f} | "
                f"{baseline['current']['table_cell_f1']:.4f} | "
                f"{baseline['delta']['table_cell_f1']:+.4f} |",
                f"| cer | {baseline['baseline']['cer']:.4f} | "
                f"{baseline['current']['cer']:.4f} | "
                f"{baseline['delta']['cer']:+.4f} |",
            ]
        )
        if baseline["regressions"]:
            lines.extend(["", "Regression reasons:", ""])
            lines.extend(f"- {reason}" for reason in baseline["regressions"])
    lines.append("")
    return "\n".join(lines)
