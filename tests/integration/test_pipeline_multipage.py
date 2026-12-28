from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from openpyxl import load_workbook
from PIL import Image

from korscan2sheet.cli.main import main
from korscan2sheet.config import RunConfig
from korscan2sheet.core.pipeline import PipelineRunner
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.events import CancelToken, ProgressEvent, Stage
from korscan2sheet.ir import DocumentIR
from tests.pdf_factory import write_pdf

_DIGITAL_TEXT = "Digital invoice text with enough characters for native routing."


def _write_multipage_tiff(path: Path, page_count: int = 3) -> Path:
    colors = [(255, 255, 255), (240, 240, 240), (230, 230, 230), (220, 220, 220)]
    frames = [Image.new("RGB", (60, 80), colors[index]) for index in range(page_count)]
    frames[0].save(path, save_all=True, append_images=frames[1:])
    return path


def test_pipeline_multipage_tiff_runs_every_page_and_cleans_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    input_path = _write_multipage_tiff(tmp_path / "sample.tiff", 3)
    out_dir = tmp_path / "out"
    events: list[ProgressEvent] = []

    result = PipelineRunner(RunConfig(engine="mock", sheet_mode="per_table", strict=False)).run(
        input_path, out_dir, formats="both", progress=events.append
    )

    expected_names = [
        "sample.xlsx",
        "sample_p1_t1.csv",
        "sample_p1_t2.csv",
        "sample_p2_t1.csv",
        "sample_p2_t2.csv",
        "sample_p3_t1.csv",
        "sample_p3_t2.csv",
        "sample.ir.json",
    ]
    assert result.exit_code == ExitCode.SUCCESS
    assert [path.name for path in result.outputs] == expected_names
    assert sorted(path.name for path in out_dir.iterdir()) == sorted(
        [*expected_names, "manifest.json"]
    )
    assert list(scratch.iterdir()) == []

    manifest = result.manifest
    assert manifest.page_count == 3
    assert manifest.processed_pages == 3
    assert manifest.engine_requested == "mock"
    assert manifest.engine_actual_per_page == ["mock", "mock", "mock"]
    assert manifest.table_count == 6
    assert manifest.low_confidence_cell_count == 6
    assert manifest.warnings_count == len(result.warnings) == 3
    assert manifest.elapsed_ms_per_page == [0, 0, 0]
    assert manifest.outputs == expected_names

    manifest_raw = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest_raw["page_count"] == 3
    assert manifest_raw["processed_pages"] == 3
    assert manifest_raw["engine_actual_per_page"] == ["mock", "mock", "mock"]

    document = result.document
    assert document.page_count == 3
    assert [page.page_index for page in document.pages] == [0, 1, 2]
    assert [page.route for page in document.pages] == ["ocr", "ocr", "ocr"]
    assert [page.engine_used for page in document.pages] == ["mock", "mock", "mock"]
    assert [[table.table_id for table in page.tables] for page in document.pages] == [
        ["거래명세-01", "병합충돌-01"],
        ["거래명세-02", "병합충돌-02"],
        ["거래명세-03", "병합충돌-03"],
    ]
    assert all(len(page.warnings) == 1 for page in document.pages)

    ir_document = DocumentIR.model_validate(
        json.loads((out_dir / "sample.ir.json").read_text(encoding="utf-8"))
    )
    assert [page.route for page in ir_document.pages] == ["ocr", "ocr", "ocr"]
    assert [page.page_index for page in ir_document.pages] == [0, 1, 2]

    workbook = load_workbook(out_dir / "sample.xlsx")
    assert workbook.sheetnames == [
        "거래명세-01",
        "병합충돌-01",
        "거래명세-02",
        "병합충돌-02",
        "거래명세-03",
        "병합충돌-03",
    ]
    for csv_name in expected_names[1:7]:
        assert (out_dir / csv_name).read_bytes().startswith(b"\xef\xbb\xbf")

    assert events
    assert events[0].stage == Stage.LOAD
    assert events[-1].stage == Stage.DONE
    assert events[-1].percent == 100.0
    assert events[-1].page_index == 2
    assert all(event.page_count == 3 for event in events)
    percents = [event.percent for event in events]
    assert percents == sorted(percents)
    stages = {event.stage for event in events}
    for required in (
        Stage.LOAD,
        Stage.TRIAGE,
        Stage.EXTRACT,
        Stage.POSTPROCESS,
        Stage.RENDER,
        Stage.MANIFEST,
        Stage.DONE,
    ):
        assert required in stages

    extract_pages = [event.page_index for event in events if event.stage == Stage.EXTRACT]
    assert extract_pages == [0, 1, 2]
    assert len(extract_pages) == manifest.processed_pages
    for page_index in range(manifest.processed_pages):
        page_stages = {
            event.stage for event in events if event.page_index == page_index and event.stage
        }
        assert Stage.TRIAGE in page_stages
        assert Stage.EXTRACT in page_stages
        assert Stage.POSTPROCESS in page_stages


def test_pipeline_pages_filter_processes_only_selected_pages(tmp_path: Path) -> None:
    input_path = _write_multipage_tiff(tmp_path / "sample.tiff", 3)
    out_dir = tmp_path / "filtered"
    events: list[ProgressEvent] = []

    result = PipelineRunner(RunConfig(engine="mock", pages="2-3")).run(
        input_path,
        out_dir,
        formats="ir",
        progress=events.append,
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert [path.name for path in result.outputs] == ["sample.ir.json"]
    manifest = result.manifest
    assert manifest.page_count == 3
    assert manifest.processed_pages == 2
    assert manifest.engine_actual_per_page == ["mock", "mock"]
    assert manifest.table_count == 4
    assert [page.page_index for page in result.document.pages] == [1, 2]
    assert [table.table_id for page in result.document.pages for table in page.tables] == [
        "거래명세-02",
        "병합충돌-02",
        "거래명세-03",
        "병합충돌-03",
    ]
    assert all(event.page_count == 3 for event in events)
    assert [event.page_index for event in events if event.stage == Stage.EXTRACT] == [1, 2]
    assert events[-1].stage == Stage.DONE
    assert events[-1].page_index == 2


def test_pipeline_routes_digital_and_scanned_pdf_pages(tmp_path: Path) -> None:
    input_path = tmp_path / "mixed.pdf"
    write_pdf(
        input_path,
        [[_DIGITAL_TEXT], []],
        page_size=(200.0, 200.0),
    )

    normal = PipelineRunner(RunConfig(engine="mock")).run(
        input_path,
        tmp_path / "normal",
        formats="ir",
    )
    assert normal.exit_code == ExitCode.SUCCESS
    assert normal.manifest.page_count == 2
    assert normal.manifest.processed_pages == 2
    assert normal.manifest.engine_actual_per_page == ["native_pdf", "mock"]
    assert [page.page_index for page in normal.document.pages] == [0, 1]
    assert [page.route for page in normal.document.pages] == ["native_pdf", "ocr"]
    assert [page.engine_used for page in normal.document.pages] == ["native_pdf", "mock"]
    assert [page.bbox_unit for page in normal.document.pages] == ["pt", "px"]
    assert all(page.width > 0 and page.height > 0 for page in normal.document.pages)

    ir_raw = json.loads((tmp_path / "normal" / "mixed.ir.json").read_text(encoding="utf-8"))
    assert [page["route"] for page in ir_raw["pages"]] == ["native_pdf", "ocr"]
    assert [page["engine_used"] for page in ir_raw["pages"]] == ["native_pdf", "mock"]

    forced = PipelineRunner(RunConfig(engine="mock", force_ocr=True)).run(
        input_path,
        tmp_path / "forced",
        formats="ir",
    )
    assert [page.route for page in forced.document.pages] == ["ocr", "ocr"]
    assert [page.engine_used for page in forced.document.pages] == ["mock", "mock"]
    assert forced.manifest.engine_actual_per_page == ["mock", "mock"]


def test_pipeline_cancel_between_pages_cleans_workspace_and_skips_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    input_path = _write_multipage_tiff(tmp_path / "sample.tiff", 3)
    out_dir = tmp_path / "cancelled_out"
    token = CancelToken()
    events: list[ProgressEvent] = []

    def on_progress(event: ProgressEvent) -> None:
        events.append(event)
        if event.stage == Stage.EXTRACT and event.page_index == 0:
            token.cancel()

    with pytest.raises(AppError) as exc:
        PipelineRunner(RunConfig(engine="mock")).run(
            input_path,
            out_dir,
            formats="xlsx",
            cancel_token=token,
            progress=on_progress,
        )

    assert exc.value.code == ErrorCode.E_CANCELLED
    assert exc.value.exit_code == ExitCode.CANCELLED
    assert events[-1].stage == Stage.CANCELLED
    assert not out_dir.exists()
    assert list(scratch.iterdir()) == []


def test_cli_inspect_reports_multipage_tiff_without_converting(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_multipage_tiff(tmp_path / "multi.tiff", 3)

    code = main(["inspect", str(input_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["input"] == "multi.tiff"
    assert payload["page_count"] == 3
    assert [page["page_index"] for page in payload["pages"]] == [0, 1, 2]
    for page in payload["pages"]:
        assert set(page) == {
            "page_index",
            "route",
            "width_px",
            "height_px",
            "width_pt",
            "height_pt",
            "text_length",
        }
        assert page["route"] == "ocr"
        assert (page["width_px"], page["height_px"]) == (60, 80)
        assert page["width_pt"] is None
        assert page["height_pt"] is None
        assert page["text_length"] == 0
    assert sorted(path.name for path in tmp_path.iterdir()) == ["multi.tiff"]

    filtered_code = main(["inspect", str(input_path), "--pages", "2"])
    filtered = json.loads(capsys.readouterr().out)
    assert filtered_code == 0
    assert filtered["page_count"] == 3
    assert [page["page_index"] for page in filtered["pages"]] == [1]


def test_cli_inspect_pdf_routes_force_ocr_and_invalid_pages(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = tmp_path / "mixed.pdf"
    write_pdf(input_path, [[_DIGITAL_TEXT], []], page_size=(200.0, 200.0))

    code = main(["inspect", str(input_path)])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["page_count"] == 2
    first, second = payload["pages"]
    assert first["page_index"] == 0
    assert first["route"] == "native_pdf"
    assert first["text_length"] >= 20
    assert (first["width_pt"], first["height_pt"]) == (200.0, 200.0)
    assert (first["width_px"], first["height_px"]) == (834, 834)
    assert second["page_index"] == 1
    assert second["route"] == "ocr"
    assert second["text_length"] == 0

    forced_code = main(["inspect", str(input_path), "--pages", "1", "--force-ocr"])
    forced = json.loads(capsys.readouterr().out)
    assert forced_code == 0
    assert len(forced["pages"]) == 1
    assert forced["pages"][0]["page_index"] == 0
    assert forced["pages"][0]["route"] == "ocr"

    bad_code = main(["inspect", str(input_path), "--pages", "3"])
    bad_capture = capsys.readouterr()
    assert bad_code == int(ExitCode.INPUT_ERROR)
    assert bad_capture.out == ""
    error = json.loads(bad_capture.err)
    assert error["code"] == ErrorCode.E_INVALID_OPTION.value
    assert error["exit_code"] == 2

    missing_code = main(["inspect", str(tmp_path / "missing.pdf")])
    missing_capture = capsys.readouterr()
    assert missing_code == int(ExitCode.INPUT_ERROR)
    missing_error = json.loads(missing_capture.err)
    assert missing_error["code"] == ErrorCode.E_INPUT_NOT_FOUND.value


def test_cli_convert_passes_pages_and_force_ocr_to_pipeline(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = tmp_path / "mixed.pdf"
    write_pdf(input_path, [[_DIGITAL_TEXT], []], page_size=(200.0, 200.0))
    out_dir = tmp_path / "out"

    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_dir),
            "--format",
            "ir",
            "--pages",
            "1",
            "--force-ocr",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["outputs"] == ["mixed.ir.json"]

    ir_raw = json.loads((out_dir / "mixed.ir.json").read_text(encoding="utf-8"))
    assert len(ir_raw["pages"]) == 1
    assert ir_raw["pages"][0]["page_index"] == 0
    assert ir_raw["pages"][0]["route"] == "ocr"
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["page_count"] == 2
    assert manifest["processed_pages"] == 1
    assert manifest["engine_actual_per_page"] == ["mock"]

    bad_code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(tmp_path / "bad_out"),
            "--pages",
            "5",
        ]
    )
    bad_capture = capsys.readouterr()
    assert bad_code == int(ExitCode.INPUT_ERROR)
    error = json.loads(bad_capture.err)
    assert error["code"] == ErrorCode.E_INVALID_OPTION.value
    assert not (tmp_path / "bad_out").exists()
