from __future__ import annotations

import json
from pathlib import Path

import pytest

from korscan2sheet.cli.main import build_parser, main
from korscan2sheet.errors import ErrorCode, ExitCode
from tests.pdf_factory import write_pdf


def _write_good_pdf(path: Path) -> Path:
    write_pdf(path)
    return path


def _write_corrupt_pdf(path: Path) -> Path:
    path.write_bytes(b"%PDF-1.4\nthis is not a valid pdf\n")
    return path


def _make_mixed_input_dir(tmp_path: Path, name: str = "inputs") -> Path:
    input_dir = tmp_path / name
    input_dir.mkdir()
    _write_good_pdf(input_dir / "good_a.pdf")
    _write_good_pdf(input_dir / "good_b.pdf")
    _write_corrupt_pdf(input_dir / "corrupt.pdf")
    (input_dir / "ignored.txt").write_text("not a supported input", encoding="utf-8")
    return input_dir


def test_cli_batch_processes_all_files_and_reports_partial_failure(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_dir = _make_mixed_input_dir(tmp_path)
    out_dir = tmp_path / "batch_out"

    code = main(["batch", str(input_dir), "--out", str(out_dir), "--format", "ir"])
    captured = capsys.readouterr()

    assert code == int(ExitCode.CONVERSION_ERROR) == 3
    assert captured.err == ""
    stdout_payload = json.loads(captured.out)
    assert stdout_payload["ok"] is False
    assert stdout_payload["report"] == "batch_report.json"
    assert stdout_payload["total"] == 3
    assert stdout_payload["succeeded"] == 2
    assert stdout_payload["skipped"] == 0
    assert stdout_payload["failed"] == 1
    assert stdout_payload["exit_code"] == 3

    report_path = out_dir / "batch_report.json"
    assert report_path.is_file()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["total"] == 3
    assert report["succeeded"] == 2
    assert report["skipped"] == 0
    assert report["failed"] == 1
    assert report["exit_code"] == 3
    assert report["error_code"] == ErrorCode.E_QUALITY_GATE.value
    assert [entry["input"] for entry in report["files"]] == [
        "corrupt.pdf",
        "good_a.pdf",
        "good_b.pdf",
    ]

    entries = {entry["input"]: entry for entry in report["files"]}
    assert "ignored.txt" not in entries
    for name, stem in (("good_a.pdf", "good_a"), ("good_b.pdf", "good_b")):
        entry = entries[name]
        assert entry["status"] == "succeeded"
        assert entry["exit_code"] == 0
        assert entry["error_code"] is None
        assert entry["elapsed_ms"] >= 0
        assert entry["output_dir"] == stem
        assert entry["manifest_path"] == f"{stem}/manifest.json"
        assert (out_dir / entry["manifest_path"]).is_file()
        assert (out_dir / stem / f"{stem}.ir.json").is_file()

    failed = entries["corrupt.pdf"]
    assert failed["status"] == "failed"
    assert failed["exit_code"] == int(ExitCode.INPUT_ERROR)
    assert failed["error_code"] == ErrorCode.E_PDF_CORRUPT.value
    assert failed["elapsed_ms"] >= 0
    assert failed["manifest_path"] is None
    assert "error_message" in failed


def test_cli_batch_resume_skips_successful_files_and_retries_failed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_dir = _make_mixed_input_dir(tmp_path)
    out_dir = tmp_path / "resume_out"
    args = ["batch", str(input_dir), "--out", str(out_dir), "--format", "ir"]

    first_code = main(args)
    capsys.readouterr()
    assert first_code == 3
    first_report = json.loads((out_dir / "batch_report.json").read_text(encoding="utf-8"))
    first_entries = {entry["input"]: entry for entry in first_report["files"]}
    assert first_entries["good_a.pdf"]["status"] == "succeeded"
    good_a_manifest_before = json.loads(
        (out_dir / "good_a" / "manifest.json").read_text(encoding="utf-8")
    )

    second_code = main([*args, "--resume"])
    second_capture = capsys.readouterr()
    assert second_code == 3
    second_payload = json.loads(second_capture.out)
    assert second_payload["total"] == 3
    assert second_payload["succeeded"] == 0
    assert second_payload["skipped"] == 2
    assert second_payload["failed"] == 1
    assert second_payload["exit_code"] == 3

    second_report = json.loads((out_dir / "batch_report.json").read_text(encoding="utf-8"))
    second_entries = {entry["input"]: entry for entry in second_report["files"]}
    for name, stem in (("good_a.pdf", "good_a"), ("good_b.pdf", "good_b")):
        entry = second_entries[name]
        assert entry["status"] == "skipped"
        assert entry["exit_code"] == 0
        assert entry["error_code"] is None
        assert entry["manifest_path"] == f"{stem}/manifest.json"
    assert second_entries["corrupt.pdf"]["status"] == "failed"
    assert second_entries["corrupt.pdf"]["error_code"] == ErrorCode.E_PDF_CORRUPT.value

    # Skipping must not rerun the pipeline or rewrite the successful manifest.
    good_a_manifest_after = json.loads(
        (out_dir / "good_a" / "manifest.json").read_text(encoding="utf-8")
    )
    assert good_a_manifest_after["run_id"] == good_a_manifest_before["run_id"]

    # Changing the source invalidates the SHA-256 resume check for that file only.
    write_pdf(input_dir / "good_a.pdf", [["Updated batch PDF content"]])
    third_code = main([*args, "--resume"])
    third_payload = json.loads(capsys.readouterr().out)
    assert third_code == 3
    assert third_payload["succeeded"] == 1
    assert third_payload["skipped"] == 1
    assert third_payload["failed"] == 1


def test_cli_batch_resume_all_skipped_returns_success(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_dir = tmp_path / "single_input"
    input_dir.mkdir()
    _write_good_pdf(input_dir / "only.pdf")
    out_dir = tmp_path / "single_out"

    first_code = main(["batch", str(input_dir), "--out", str(out_dir), "--format", "ir"])
    capsys.readouterr()
    assert first_code == 0

    second_code = main(
        ["batch", str(input_dir), "--out", str(out_dir), "--format", "ir", "--resume"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert second_code == 0
    assert payload["ok"] is True
    assert payload["total"] == 1
    assert payload["succeeded"] == 0
    assert payload["skipped"] == 1
    assert payload["failed"] == 0
    report = json.loads((out_dir / "batch_report.json").read_text(encoding="utf-8"))
    assert report["exit_code"] == 0
    assert report["error_code"] is None
    assert report["files"][0]["status"] == "skipped"
    assert report["files"][0]["manifest_path"] == "only/manifest.json"


def test_cli_batch_resume_retries_when_manifest_version_is_outdated(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_dir = tmp_path / "version_input"
    input_dir.mkdir()
    _write_good_pdf(input_dir / "doc.pdf")
    out_dir = tmp_path / "version_out"

    first_code = main(["batch", str(input_dir), "--out", str(out_dir), "--format", "ir"])
    capsys.readouterr()
    assert first_code == 0

    manifest_path = out_dir / "doc" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["app_version"] = "0.0.0-outdated"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    second_code = main(
        ["batch", str(input_dir), "--out", str(out_dir), "--format", "ir", "--resume"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert second_code == 0
    assert payload["succeeded"] == 1
    assert payload["skipped"] == 0
    refreshed = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert refreshed["app_version"] != "0.0.0-outdated"


@pytest.mark.parametrize("case", ["missing", "empty", "unsupported_only"])
def test_cli_batch_missing_or_empty_input_returns_input_not_found(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    input_dir = tmp_path / f"input_{case}"
    if case == "empty":
        input_dir.mkdir()
    elif case == "unsupported_only":
        input_dir.mkdir()
        (input_dir / "notes.txt").write_text("unsupported", encoding="utf-8")
    out_dir = tmp_path / f"out_{case}"

    code = main(["batch", str(input_dir), "--out", str(out_dir)])
    captured = capsys.readouterr()

    assert code == int(ExitCode.INPUT_ERROR) == 2
    assert captured.out == ""
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_INPUT_NOT_FOUND.value
    assert error["exit_code"] == 2
    assert not out_dir.exists()


def test_cli_batch_parser_accepts_batch_options() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "batch",
            "in_dir",
            "--out",
            "out_dir",
            "--glob",
            "*.pdf",
            "--recursive",
            "--resume",
            "--format",
            "both",
            "--engine",
            "mock",
            "--pages",
            "1-2",
            "--preprocess",
            "heavy_stamp",
            "--suppress-stamp",
            "--allow-fallback",
            "--strict",
            "--no-safe-formulas",
        ]
    )
    assert args.command == "batch"
    assert args.input_dir == "in_dir"
    assert args.out == "out_dir"
    assert args.glob == "*.pdf"
    assert args.recursive is True
    assert args.resume is True
    assert args.format == "both"
    assert args.engine == "mock"
    assert args.pages == "1-2"
    assert args.preprocess == "heavy_stamp"
    assert args.suppress_stamp is True
    assert args.allow_fallback is True
    assert args.strict is True
    assert args.safe_formulas is False

    defaults = parser.parse_args(["batch", "in_dir", "--out", "out_dir"])
    assert defaults.glob == "*"
    assert defaults.recursive is False
    assert defaults.resume is False
    assert defaults.format == "xlsx"
    assert defaults.engine == "mock"
    assert defaults.pages is None
    assert defaults.preprocess == "scan_clean"
    assert defaults.suppress_stamp is False
    assert defaults.allow_fallback is False
    assert defaults.strict is False
    assert defaults.safe_formulas is True


def test_cli_batch_recursive_glob_handles_same_stem_collisions(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_dir = tmp_path / "nested"
    input_dir.mkdir()
    _write_good_pdf(input_dir / "same.pdf")
    sub_dir = input_dir / "sub"
    sub_dir.mkdir()
    _write_good_pdf(sub_dir / "same.pdf")
    _write_good_pdf(sub_dir / "other.pdf")
    (sub_dir / "skip.png.txt").write_text("ignored", encoding="utf-8")
    out_dir = tmp_path / "nested_out"

    code = main(
        [
            "batch",
            str(input_dir),
            "--out",
            str(out_dir),
            "--glob",
            "*.pdf",
            "--recursive",
            "--format",
            "ir",
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["total"] == 3
    assert payload["succeeded"] == 3
    assert payload["failed"] == 0
    report = json.loads((out_dir / "batch_report.json").read_text(encoding="utf-8"))
    assert report["exit_code"] == 0
    assert [entry["input"] for entry in report["files"]] == [
        "same.pdf",
        "sub/other.pdf",
        "sub/same.pdf",
    ]
    assert sorted(entry["output_dir"] for entry in report["files"]) == [
        "other",
        "same",
        "same_2",
    ]
    assert all(entry["status"] == "succeeded" for entry in report["files"])
