from __future__ import annotations

import codecs
import csv
import hashlib
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from korscan2sheet import __version__
from korscan2sheet.config import RunConfig
from korscan2sheet.core.pipeline import PipelineRunner
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.events import CancelToken, ProgressEvent, Stage
from korscan2sheet.ir import DocumentIR, TableCell, TableIR
from korscan2sheet.postprocess.tables import MERGE_CONFLICT_CODE
from tests.pdf_factory import build_pdf_bytes, write_pdf


def _write_input(tmp_path: Path, name: str = "sample.pdf") -> Path:
    path = tmp_path / name
    write_pdf(path)
    return path


def _find_cell(table: TableIR, raw_text: str) -> TableCell:
    for cell in table.cells:
        if cell.raw_text == raw_text:
            return cell
    raise AssertionError(f"cell with raw_text={raw_text!r} not found in {table.table_id!r}")


def _read_csv(path: Path) -> list[list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def test_pipeline_mock_end_to_end_creates_all_artifacts(tmp_path: Path) -> None:
    payload = build_pdf_bytes([[]])
    input_path = tmp_path / "in" / "sample.pdf"
    input_path.parent.mkdir(parents=True)
    input_path.write_bytes(payload)
    out_dir = tmp_path / "out"
    events: list[ProgressEvent] = []
    config = RunConfig(engine="mock", sheet_mode="per_table", strict=False)

    result = PipelineRunner(config).run(
        input_path,
        out_dir,
        formats="both",
        progress=events.append,
    )

    expected_names = [
        "sample.xlsx",
        "sample_p1_t1.csv",
        "sample_p1_t2.csv",
        "sample.ir.json",
    ]
    assert result.exit_code == ExitCode.SUCCESS
    assert [path.name for path in result.outputs] == expected_names
    assert all(path.parent == out_dir for path in result.outputs)
    assert result.manifest_path == out_dir / "manifest.json"
    assert sorted(path.name for path in out_dir.iterdir()) == sorted(
        [*expected_names, "manifest.json"]
    )

    manifest = result.manifest
    assert manifest.run_id == result.run_id
    assert manifest.app_version == __version__
    assert manifest.ir_schema_version == "1.0"
    assert manifest.input_name == "sample.pdf"
    assert manifest.input_sha256 == hashlib.sha256(payload).hexdigest()
    assert manifest.engine_requested == "mock"
    assert manifest.engine_actual_per_page == ["mock"]
    assert manifest.outputs == expected_names
    for name in manifest.outputs:
        assert Path(name).is_absolute() is False
        assert "/" not in name and "\\" not in name
    assert manifest.page_count == 1
    assert manifest.processed_pages == 1
    assert manifest.table_count == 2
    assert manifest.low_confidence_cell_count == 2
    assert manifest.warnings_count == len(result.warnings) == 1
    assert manifest.exit_code == 0
    assert manifest.elapsed_ms_total >= 0
    assert manifest.elapsed_ms_per_page == [0]

    manifest_text = result.manifest_path.read_text(encoding="utf-8")
    manifest_raw = json.loads(manifest_text)
    assert manifest_raw == manifest.model_dump(mode="json")
    assert tmp_path.name not in manifest_text

    ir_text = (out_dir / "sample.ir.json").read_text(encoding="utf-8")
    assert tmp_path.name not in ir_text
    ir_raw = json.loads(ir_text)
    assert ir_raw["schema_version"] == "1.0"
    document = DocumentIR.model_validate(ir_raw)
    assert document.source_path_name == "sample.pdf"
    assert document.run_id == result.run_id

    page = document.pages[0]
    assert page.page_index == 0
    assert page.engine_used == "mock"
    assert [table.table_id for table in page.tables] == ["거래명세-01", "병합충돌-01"]
    assert page.blocks[0].text == "거래명세서 (Invoice)"
    assert page.blocks[1].text == "공급자: 한국상사 Total: 1,234,000원"

    sales, conflict = page.tables
    formula = _find_cell(sales, "=SUM(A1:A2)")
    assert formula.raw_text == "=SUM(A1:A2)"
    assert formula.normalized_text == "=SUM(A1:A2)"
    assert formula.value_type == "text"
    assert formula.parsed_value is None

    currency = _find_cell(sales, "1,234,000원")
    assert currency.raw_text == "1,234,000원"
    assert currency.normalized_text == "1,234,000원"
    assert currency.value_type == "currency"
    assert currency.parsed_value == 1234000

    won_prefix = _find_cell(sales, "₩50,000")
    assert won_prefix.value_type == "currency"
    assert won_prefix.parsed_value == 50000

    percent = _find_cell(sales, "-3.5%")
    assert percent.value_type == "percent"
    assert percent.parsed_value == -3.5

    accounting = _find_cell(sales, "(12,000)")
    assert accounting.value_type == "int"
    assert accounting.parsed_value == -12000

    dotted_date = _find_cell(sales, "2026.05.01")
    assert dotted_date.value_type == "date"
    assert dotted_date.parsed_value == "2026-05-01"
    iso_date = _find_cell(sales, "2026-05-01")
    assert iso_date.value_type == "date"
    assert iso_date.parsed_value == "2026-05-01"

    wrapped = _find_cell(sales, "품목\n명세")
    assert wrapped.raw_text == "품목\n명세"
    assert wrapped.normalized_text == "품목명세"
    assert wrapped.value_type == "text"

    low_confidence = _find_cell(sales, "수량")
    assert low_confidence.confidence == 0.31
    mixed = _find_cell(sales, "OCR\n인식")
    assert mixed.normalized_text == "OCR 인식"
    assert mixed.confidence == 0.42

    assert sorted((c.row, c.col, c.row_span, c.col_span) for c in conflict.cells) == [
        (0, 0, 1, 2),
        (0, 2, 1, 1),
        (1, 0, 1, 1),
        (1, 2, 1, 1),
    ]
    assert _find_cell(conflict, "중복\n병합").normalized_text == "중복병합"
    assert _find_cell(conflict, "충돌 셀").col == 2

    assert [warning.code for warning in page.warnings] == [MERGE_CONFLICT_CODE]
    assert page.warnings[0].page_index == 0
    assert result.warnings == page.warnings

    workbook = load_workbook(out_dir / "sample.xlsx")
    assert workbook.sheetnames == ["거래명세-01", "병합충돌-01"]
    ws = workbook["거래명세-01"]
    assert {str(merged) for merged in ws.merged_cells.ranges} == {"A1:B1", "A3:A4"}
    assert ws["C1"].value == "2026-05-01"
    assert ws["D1"].value == "'=SUM(A1:A2)"
    assert ws["A2"].value == "품목명세"
    assert ws["B3"].value == 1234000
    assert ws["C3"].value == -3.5
    assert ws["D3"].value == -12000
    assert ws["B4"].value == 50000
    assert ws["C4"].value == "2026-05-01"
    assert ws["D4"].value == "OCR 인식"
    low_cell = ws["B2"]
    assert str(low_cell.fill.fgColor.rgb).endswith("FFF2CC")
    assert low_cell.comment is not None
    assert ws["D4"].fill.fill_type == "solid"

    conflict_ws = workbook["병합충돌-01"]
    assert {str(merged) for merged in conflict_ws.merged_cells.ranges} == {"A1:B1"}
    assert conflict_ws["A1"].value == "중복병합"
    assert conflict_ws["C1"].value == "충돌 셀"
    assert conflict_ws["A2"].value == -50000
    assert conflict_ws["C2"].value == "비고"

    csv1 = out_dir / "sample_p1_t1.csv"
    csv2 = out_dir / "sample_p1_t2.csv"
    assert csv1.read_bytes().startswith(codecs.BOM_UTF8)
    assert csv2.read_bytes().startswith(codecs.BOM_UTF8)
    assert _read_csv(csv1) == [
        ["항목", "", "2026-05-01", "'=SUM(A1:A2)"],
        ["품목명세", "수량", "단가", "금액"],
        ["합계", "1234000", "-3.5", "-12000"],
        ["", "50000", "2026-05-01", "OCR 인식"],
    ]
    assert _read_csv(csv2) == [
        ["중복병합", "", "충돌 셀"],
        ["-50000", "", "비고"],
    ]

    assert events
    assert events[0].stage == Stage.LOAD
    assert events[-1].stage == Stage.DONE
    assert events[-1].percent == 100.0
    stages = [event.stage for event in events]
    for required in (Stage.EXTRACT, Stage.POSTPROCESS, Stage.RENDER, Stage.MANIFEST):
        assert required in stages
    percents = [event.percent for event in events]
    assert percents == sorted(percents)
    assert all(event.page_count == 1 for event in events)


def test_pipeline_strict_mode_raises_quality_gate_after_writing(tmp_path: Path) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "strict_out"
    runner = PipelineRunner(RunConfig(engine="mock", strict=True))

    with pytest.raises(AppError) as exc:
        runner.run(input_path, out_dir, formats="xlsx")

    assert exc.value.code == ErrorCode.E_QUALITY_GATE
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert int(exc.value.exit_code) == 3
    assert exc.value.context["warnings_count"] >= 1
    assert "W_MERGE_CONFLICT" in exc.value.context["codes"]
    assert (out_dir / "sample.xlsx").is_file()
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["exit_code"] == 3
    assert manifest["warnings_count"] == exc.value.context["warnings_count"]


def test_pipeline_cancelled_token_aborts_with_cancelled_error(tmp_path: Path) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "cancel_out"
    token = CancelToken()
    token.cancel()
    events: list[ProgressEvent] = []

    with pytest.raises(AppError) as exc:
        PipelineRunner(RunConfig(engine="mock")).run(
            input_path,
            out_dir,
            formats="xlsx",
            cancel_token=token,
            progress=events.append,
        )

    assert exc.value.code == ErrorCode.E_CANCELLED
    assert exc.value.exit_code == ExitCode.CANCELLED
    assert int(exc.value.exit_code) == 130
    assert events
    assert events[-1].stage == Stage.CANCELLED
    assert not out_dir.exists()


def test_pipeline_preserve_raw_keeps_source_strings(tmp_path: Path) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "raw_out"
    runner = PipelineRunner(RunConfig(engine="mock", sheet_mode="per_table", preserve_raw=True))

    result = runner.run(input_path, out_dir, formats="xlsx")

    assert result.exit_code == ExitCode.SUCCESS
    ws = load_workbook(result.outputs[0])["거래명세-01"]
    assert ws["D1"].value == "'=SUM(A1:A2)"
    assert ws["A2"].value == "품목\n명세"
    assert ws["B3"].value == "1,234,000원"
    # preserve_raw writes strings, so a leading "-" is escaped like any formula-like text.
    assert ws["C3"].value == "'-3.5%"
    assert ws["D3"].value == "(12,000)"


def test_pipeline_accepts_xlsx_file_output_path_with_korean_name(tmp_path: Path) -> None:
    input_path = tmp_path / "거래 명세서.pdf"
    write_pdf(input_path)
    out_file = tmp_path / "결과" / "커스텀.xlsx"

    result = PipelineRunner(RunConfig(engine="mock")).run(input_path, out_file, formats="xlsx")

    assert result.outputs == [out_file]
    assert out_file.is_file()
    assert result.manifest_path == out_file.parent / "manifest.json"
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["input_name"] == "거래 명세서.pdf"
    assert manifest["outputs"] == ["커스텀.xlsx"]


def test_pipeline_missing_input_raises_input_not_found(tmp_path: Path) -> None:
    with pytest.raises(AppError) as exc:
        PipelineRunner().run(tmp_path / "missing.pdf", tmp_path / "out")
    assert exc.value.code == ErrorCode.E_INPUT_NOT_FOUND
    assert exc.value.exit_code == ExitCode.INPUT_ERROR


def test_pipeline_unsupported_extension_raises(tmp_path: Path) -> None:
    input_path = tmp_path / "notes.txt"
    input_path.write_text("hello", encoding="utf-8")
    with pytest.raises(AppError) as exc:
        PipelineRunner().run(input_path, tmp_path / "out")
    assert exc.value.code == ErrorCode.E_UNSUPPORTED_FORMAT
    assert exc.value.exit_code == ExitCode.INPUT_ERROR


def test_pipeline_unknown_engine_raises_engine_missing(tmp_path: Path) -> None:
    input_path = _write_input(tmp_path)
    runner = PipelineRunner(RunConfig(engine="not-installed-engine"))
    with pytest.raises(AppError) as exc:
        runner.run(input_path, tmp_path / "out")
    assert exc.value.code == ErrorCode.E_ENGINE_MISSING
    assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR


def test_pipeline_invalid_format_raises_invalid_option(tmp_path: Path) -> None:
    input_path = _write_input(tmp_path)
    with pytest.raises(AppError) as exc:
        PipelineRunner().run(input_path, tmp_path / "out", formats="unknown-format")
    assert exc.value.code == ErrorCode.E_INVALID_OPTION
    assert exc.value.exit_code == ExitCode.INPUT_ERROR
