from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from korscan2sheet.bench import runner as runner_module
from korscan2sheet.bench.runner import (
    REGRESSION_THRESHOLD,
    REPORT_JSON_NAME,
    REPORT_MD_NAME,
    run_benchmark,
)
from korscan2sheet.cli.main import main
from korscan2sheet.errors import AppError, ErrorCode, ExitCode


def test_run_benchmark_mock_writes_reports_and_cleans_temp_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[Path] = []
    real_tempdir = tempfile.TemporaryDirectory

    def recording_tempdir(*args: Any, **kwargs: Any) -> Any:
        manager = real_tempdir(*args, **kwargs)
        created.append(Path(manager.name))
        return manager

    monkeypatch.setattr(
        runner_module,
        "tempfile",
        SimpleNamespace(TemporaryDirectory=recording_tempdir),
    )
    out_dir = tmp_path / "bench-out"

    result = run_benchmark(
        out_dir,
        engine="mock",
        presets=["clean"],
        templates=["receipt_narrow"],
        seed=7,
    )

    report_path = out_dir / REPORT_JSON_NAME
    markdown_path = out_dir / REPORT_MD_NAME
    assert result.report_path == report_path
    assert result.markdown_path == markdown_path
    assert report_path.is_file()
    assert markdown_path.is_file()
    assert created
    assert all(not path.exists() for path in created)

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["schema_version"] == "1.0"
    assert report["engine"] == "mock"
    assert report["seed"] == 7
    assert report["templates"] == ["receipt_narrow"]
    assert report["presets"] == ["clean"]
    assert report["sample_count"] == 1
    assert report["regressed"] is False
    assert report["regressions"] == []
    assert report["baseline"] is None

    metrics = report["metrics"]
    assert metrics["cer"] >= 0.0
    assert metrics["cer_raw"] >= 0.0
    assert 0.0 <= metrics["table_cell_precision"] <= 1.0
    assert 0.0 <= metrics["table_cell_recall"] <= 1.0
    assert 0.0 <= metrics["table_cell_f1"] <= 1.0
    assert 0.0 <= metrics["merge_accuracy"] <= 1.0
    latency = metrics["latency_ms"]
    assert latency["count"] == 1
    assert latency["p50"] >= 0.0
    assert latency["p95"] == pytest.approx(latency["p50"])
    assert latency["mean"] == pytest.approx(latency["p50"])
    peak_rss_mb = report["peak_rss_mb"]
    assert peak_rss_mb is None or (isinstance(peak_rss_mb, float) and peak_rss_mb > 0.0)
    assert metrics["peak_rss_mb"] == peak_rss_mb
    assert metrics["gt_cells"] == 24
    assert metrics["pred_cells"] >= 1
    assert metrics["pred_cells"] == sum(sample["pred_cell_count"] for sample in report["samples"])

    assert len(report["samples"]) == 1
    sample = report["samples"][0]
    assert sample["sample_id"] == "receipt_narrow-clean"
    assert sample["template"] == "receipt_narrow"
    assert sample["preset"] == "clean"
    assert sample["seed"] == 7
    assert sample["page_count"] == 1
    assert sample["gt_table_count"] == 1
    assert sample["pred_table_count"] >= 1
    assert sample["gt_cell_count"] == 24
    assert sample["matched_cell_count"] == metrics["matched_cells"]
    assert sample["cer"] == pytest.approx(metrics["cer"])
    assert sample["table_cell_f1"] == pytest.approx(metrics["table_cell_f1"])
    assert sample["merge_accuracy"] == pytest.approx(metrics["merge_accuracy"])
    assert sample["latency_ms"] == pytest.approx(latency["p50"])

    markdown = markdown_path.read_text(encoding="utf-8")
    assert markdown.startswith("# KorScan2Sheet Benchmark Report")
    assert "## Aggregate Metrics" in markdown
    assert "## Per-sample Results" in markdown
    assert "receipt_narrow-clean" in markdown
    assert f"{metrics['cer']:.4f}" in markdown
    assert f"{metrics['table_cell_f1']:.4f}" in markdown
    assert f"{latency['p50']:.2f}" in markdown
    if peak_rss_mb is None:
        assert "| Peak RSS (MB) | N/A |" in markdown
    else:
        assert f"| Peak RSS (MB) | {peak_rss_mb:.2f} |" in markdown
    assert "No baseline was provided." in markdown


def test_cli_bench_runs_and_emits_summary_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_dir = tmp_path / "cli-out"

    code = main(
        [
            "bench",
            "--out",
            str(out_dir),
            "--engine",
            "mock",
            "--seed",
            "13",
            "--templates",
            "receipt_narrow",
            "--presets",
            "clean",
            "rotate_3deg",
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["engine"] == "mock"
    assert payload["seed"] == 13
    assert payload["sample_count"] == 2
    assert payload["regressed"] is False
    assert payload["regressions"] == []
    assert payload["exit_code"] == 0
    assert payload["error_code"] is None
    assert Path(payload["report"]) == out_dir / REPORT_JSON_NAME
    assert Path(payload["report_md"]) == out_dir / REPORT_MD_NAME
    assert (out_dir / REPORT_JSON_NAME).is_file()
    assert (out_dir / REPORT_MD_NAME).is_file()

    report = json.loads((out_dir / REPORT_JSON_NAME).read_text(encoding="utf-8"))
    assert report["sample_count"] == 2
    assert [sample["preset"] for sample in report["samples"]] == ["clean", "rotate_3deg"]
    assert report["metrics"]["latency_ms"]["count"] == 2
    assert payload["metrics"] == report["metrics"]
    assert payload["peak_rss_mb"] == report["peak_rss_mb"]


def test_cli_bench_matches_repository_mock_baseline_without_regression(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    baseline_path = Path(__file__).resolve().parents[2] / "benchmarks" / "baseline.json"
    baseline_payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert baseline_payload["engine"] == "mock"
    assert baseline_payload["note"] == "harness regression baseline, not OCR quality"
    assert baseline_payload["sample_count"] == 24
    assert baseline_payload["seed"] == 42

    out_dir = tmp_path / "baseline-out"
    code = main(
        [
            "bench",
            "--out",
            str(out_dir),
            "--engine",
            "mock",
            "--seed",
            "42",
            "--baseline",
            str(baseline_path),
            "--fail-on-regression",
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["sample_count"] == 24
    assert payload["regressed"] is False
    assert payload["regressions"] == []
    assert payload["baseline"]["regressed"] is False
    assert payload["exit_code"] == 0
    assert payload["error_code"] is None

    report = json.loads((out_dir / REPORT_JSON_NAME).read_text(encoding="utf-8"))
    assert report["regressed"] is False
    assert report["baseline"]["path"] == "baseline.json"
    assert report["metrics"]["table_cell_f1"] == pytest.approx(
        baseline_payload["metrics"]["table_cell_f1"]
    )
    assert report["metrics"]["cer"] == pytest.approx(baseline_payload["metrics"]["cer"])


def test_run_benchmark_regression_thresholds_and_flags(tmp_path: Path) -> None:
    base_out = tmp_path / "base"
    base = run_benchmark(
        base_out,
        engine="mock",
        presets=["clean"],
        templates=["receipt_narrow"],
        seed=33,
    )
    current_cer = float(base.metrics["cer"])
    current_f1 = float(base.metrics["table_cell_f1"])
    assert current_cer > REGRESSION_THRESHOLD
    assert current_f1 < 1.0 - REGRESSION_THRESHOLD

    def write_baseline(name: str, *, cer: float, f1: float) -> Path:
        path = tmp_path / name
        path.write_text(
            json.dumps({"metrics": {"cer": cer, "table_cell_f1": f1}}),
            encoding="utf-8",
        )
        return path

    at_threshold = write_baseline(
        "threshold.json",
        cer=current_cer - REGRESSION_THRESHOLD,
        f1=current_f1 + REGRESSION_THRESHOLD,
    )
    no_regression = run_benchmark(
        tmp_path / "threshold-run",
        engine="mock",
        presets=["clean"],
        templates=["receipt_narrow"],
        seed=33,
        compare_baseline=at_threshold,
    )
    assert no_regression.regressed is False
    assert no_regression.regressions == []
    assert no_regression.report["baseline"]["regressed"] is False

    f1_only = write_baseline(
        "f1-only.json",
        cer=current_cer,
        f1=min(1.0, current_f1 + 0.05),
    )
    f1_regression = run_benchmark(
        tmp_path / "f1-run",
        engine="mock",
        presets=["clean"],
        templates=["receipt_narrow"],
        seed=33,
        compare_baseline=f1_only,
    )
    assert f1_regression.regressed is True
    assert len(f1_regression.regressions) == 1
    assert "table_cell_f1" in f1_regression.regressions[0]
    assert f1_regression.report["baseline"]["delta"]["table_cell_f1"] == pytest.approx(-0.05)

    cer_only = write_baseline(
        "cer-only.json",
        cer=max(0.0, current_cer - 0.05),
        f1=current_f1,
    )
    cer_regression = run_benchmark(
        tmp_path / "cer-run",
        engine="mock",
        presets=["clean"],
        templates=["receipt_narrow"],
        seed=33,
        compare_baseline=cer_only,
    )
    assert cer_regression.regressed is True
    assert len(cer_regression.regressions) == 1
    assert "cer" in cer_regression.regressions[0]
    assert cer_regression.report["baseline"]["delta"]["cer"] == pytest.approx(0.05)


def test_cli_bench_fail_on_regression_returns_quality_gate_exit_code(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first_out = tmp_path / "first"
    first_code = main(
        [
            "bench",
            "--out",
            str(first_out),
            "--engine",
            "mock",
            "--seed",
            "21",
            "--templates",
            "receipt_narrow",
            "--presets",
            "clean",
        ]
    )
    capsys.readouterr()
    assert first_code == 0
    baseline_report_path = first_out / REPORT_JSON_NAME
    first_report = json.loads(baseline_report_path.read_text(encoding="utf-8"))
    current_cer = float(first_report["metrics"]["cer"])
    current_f1 = float(first_report["metrics"]["table_cell_f1"])
    assert current_cer > 0.1
    assert current_f1 < 0.9

    same_code = main(
        [
            "bench",
            "--out",
            str(tmp_path / "same"),
            "--engine",
            "mock",
            "--seed",
            "21",
            "--templates",
            "receipt_narrow",
            "--presets",
            "clean",
            "--baseline",
            str(baseline_report_path),
            "--fail-on-regression",
        ]
    )
    same_captured = capsys.readouterr()
    assert same_code == 0
    same_payload = json.loads(same_captured.out)
    assert same_payload["ok"] is True
    assert same_payload["regressed"] is False
    assert same_captured.err == ""

    regressed_baseline = tmp_path / "regressed-baseline.json"
    modified = json.loads(baseline_report_path.read_text(encoding="utf-8"))
    modified["metrics"]["cer"] = max(0.0, current_cer - 0.1)
    modified["metrics"]["table_cell_f1"] = min(1.0, current_f1 + 0.1)
    regressed_baseline.write_text(
        json.dumps(modified, ensure_ascii=False),
        encoding="utf-8",
    )

    regressed_out = tmp_path / "regressed"
    regressed_code = main(
        [
            "bench",
            "--out",
            str(regressed_out),
            "--engine",
            "mock",
            "--seed",
            "21",
            "--templates",
            "receipt_narrow",
            "--presets",
            "clean",
            "--baseline",
            str(regressed_baseline),
            "--fail-on-regression",
        ]
    )
    regressed_captured = capsys.readouterr()
    assert regressed_code == int(ExitCode.CONVERSION_ERROR)
    assert regressed_code == 3
    regressed_payload = json.loads(regressed_captured.out)
    assert regressed_payload["ok"] is False
    assert regressed_payload["error_code"] == ErrorCode.E_QUALITY_GATE.value
    assert regressed_payload["exit_code"] == 3
    assert regressed_payload["regressed"] is True
    assert len(regressed_payload["regressions"]) == 2
    assert any("cer" in reason for reason in regressed_payload["regressions"])
    assert any("table_cell_f1" in reason for reason in regressed_payload["regressions"])
    assert regressed_captured.err == ""

    written = json.loads((regressed_out / REPORT_JSON_NAME).read_text(encoding="utf-8"))
    assert written["regressed"] is True
    assert written["baseline"]["regressed"] is True
    markdown = (regressed_out / REPORT_MD_NAME).read_text(encoding="utf-8")
    assert "Regression reasons:" in markdown
    assert "table_cell_f1" in markdown
    assert "cer" in markdown

    no_flag_out = tmp_path / "no-flag"
    no_flag_code = main(
        [
            "bench",
            "--out",
            str(no_flag_out),
            "--engine",
            "mock",
            "--seed",
            "21",
            "--templates",
            "receipt_narrow",
            "--presets",
            "clean",
            "--baseline",
            str(regressed_baseline),
        ]
    )
    no_flag_captured = capsys.readouterr()
    assert no_flag_code == 0
    no_flag_payload = json.loads(no_flag_captured.out)
    assert no_flag_payload["ok"] is True
    assert no_flag_payload["regressed"] is True
    assert no_flag_payload["exit_code"] == 0
    assert no_flag_captured.err == ""


def test_run_benchmark_rejects_missing_or_invalid_baseline(tmp_path: Path) -> None:
    out_dir = tmp_path / "not-created"
    with pytest.raises(AppError) as missing_exc:
        run_benchmark(
            out_dir,
            engine="mock",
            presets=["clean"],
            templates=["receipt_narrow"],
            compare_baseline=tmp_path / "missing.json",
        )
    assert missing_exc.value.code == ErrorCode.E_INPUT_NOT_FOUND
    assert missing_exc.value.exit_code == ExitCode.INPUT_ERROR
    assert not out_dir.exists()

    invalid_json = tmp_path / "invalid.json"
    invalid_json.write_text("{not-json", encoding="utf-8")
    with pytest.raises(AppError) as invalid_exc:
        run_benchmark(
            out_dir,
            engine="mock",
            presets=["clean"],
            templates=["receipt_narrow"],
            compare_baseline=invalid_json,
        )
    assert invalid_exc.value.code == ErrorCode.E_INVALID_OPTION
    assert not out_dir.exists()

    missing_metric = tmp_path / "missing-metric.json"
    missing_metric.write_text(json.dumps({"metrics": {"cer": 0.1}}), encoding="utf-8")
    with pytest.raises(AppError) as metric_exc:
        run_benchmark(
            out_dir,
            engine="mock",
            presets=["clean"],
            templates=["receipt_narrow"],
            compare_baseline=missing_metric,
        )
    assert metric_exc.value.code == ErrorCode.E_INVALID_OPTION


def test_cli_bench_invalid_template_returns_input_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(
        [
            "bench",
            "--out",
            str(tmp_path / "out"),
            "--templates",
            "no_such_template",
        ]
    )
    captured = capsys.readouterr()

    assert code == int(ExitCode.INPUT_ERROR)
    assert code == 2
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_INVALID_OPTION.value
    assert captured.out == ""
