from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from korscan2sheet import __version__
from korscan2sheet.cli.main import main
from korscan2sheet.errors import ErrorCode, ExitCode
from tests.pdf_factory import write_pdf


def _write_input(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    write_pdf(path)
    return path


def test_cli_version_is_preserved(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def test_cli_without_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage:" in capsys.readouterr().out


def test_cli_convert_writes_requested_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "out"
    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_dir),
            "--format",
            "both",
            "--engine",
            "mock",
            "--sheet-mode",
            "per_table",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["manifest"] == "manifest.json"
    assert payload["warnings"] == 1
    assert payload["outputs"] == [
        "sample.xlsx",
        "sample_p1_t1.csv",
        "sample_p1_t2.csv",
        "sample.ir.json",
    ]
    for name in [*payload["outputs"], "manifest.json"]:
        assert (out_dir / name).is_file()


def test_cli_convert_strict_returns_quality_gate_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "strict_out"
    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_dir),
            "--format",
            "xlsx",
            "--strict",
        ]
    )
    captured = capsys.readouterr()
    assert code == int(ExitCode.CONVERSION_ERROR)
    assert code == 3
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_QUALITY_GATE.value
    assert error["exit_code"] == 3
    assert error["context"]["warnings_count"] >= 1
    assert captured.out == ""


def test_cli_convert_missing_input_returns_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["convert", str(tmp_path / "missing.pdf"), "--out", str(tmp_path / "out")])
    captured = capsys.readouterr()
    assert code == int(ExitCode.INPUT_ERROR)
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_INPUT_NOT_FOUND.value


def test_cli_convert_unknown_engine_returns_environment_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path = _write_input(tmp_path)
    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(tmp_path / "out"),
            "--engine",
            "unknown-engine",
        ]
    )
    captured = capsys.readouterr()
    assert code == int(ExitCode.ENVIRONMENT_ERROR)
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_ENGINE_MISSING.value


def test_cli_no_safe_formulas_and_xlsx_out_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path = _write_input(tmp_path)
    out_file = tmp_path / "result.xlsx"
    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_file),
            "--format",
            "xlsx",
            "--sheet-mode",
            "per_table",
            "--no-safe-formulas",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["outputs"] == ["result.xlsx"]
    assert out_file.is_file()
    ws = load_workbook(out_file)["거래명세-01"]
    assert ws["D1"].value == "=SUM(A1:A2)"
    assert ws["D1"].data_type == "f"


def test_cli_convert_defaults_to_per_page_sheet_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path = _write_input(tmp_path)
    out_file = tmp_path / "per_page.xlsx"
    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_file),
            "--format",
            "xlsx",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(captured.out)["outputs"] == ["per_page.xlsx"]
    assert load_workbook(out_file).sheetnames == ["Page 1"]
