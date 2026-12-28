from __future__ import annotations

import json
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

from korscan2sheet.cli.main import main
from korscan2sheet.config import RunConfig
from korscan2sheet.core.pipeline import PipelineRunner, normalize_formats
from korscan2sheet.errors import ExitCode
from korscan2sheet.renderers.docx import KOREAN_FONT_NAME
from tests.pdf_factory import write_pdf


def _write_input(tmp_path: Path, name: str = "sample.pdf") -> Path:
    path = tmp_path / name
    write_pdf(path)
    return path


def _assert_east_asian_font(run_xml: str) -> None:
    assert f'w:eastAsia="{KOREAN_FONT_NAME}"' in run_xml


def test_pipeline_docx_format_writes_docx_and_manifest(tmp_path: Path) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    result = PipelineRunner(RunConfig(engine="mock")).run(
        input_path,
        out_dir,
        formats="docx",
    )

    docx_path = out_dir / "sample.docx"
    manifest_path = out_dir / "manifest.json"
    assert result.exit_code == ExitCode.SUCCESS
    assert result.outputs == [docx_path]
    assert docx_path.is_file()
    assert manifest_path.is_file()

    manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_raw["outputs"] == ["sample.docx"]
    assert manifest_raw["exit_code"] == 0
    assert manifest_raw["engine_requested"] == "mock"
    assert manifest_raw["engine_actual_per_page"] == ["mock"]
    assert manifest_raw["table_count"] == 2

    loaded = Document(str(docx_path))
    assert [paragraph.text for paragraph in loaded.paragraphs] == [
        "거래명세서 (Invoice)",
        "공급자: 한국상사 Total: 1,234,000원",
    ]
    assert loaded.paragraphs[0].style.name == "Heading 1"
    _assert_east_asian_font(loaded.paragraphs[0].runs[0]._element.xml)

    assert len(loaded.tables) == 2
    sales_table = loaded.tables[0]
    assert len(sales_table.rows) == 4
    assert len(sales_table.columns) == 4
    assert sales_table.cell(0, 0)._tc is sales_table.cell(0, 1)._tc
    assert sales_table.cell(2, 0)._tc is sales_table.cell(3, 0)._tc
    assert sales_table.cell(0, 0).text == "항목"
    assert sales_table.cell(0, 2).text == "2026-05-01"
    assert sales_table.cell(0, 3).text == "'=SUM(A1:A2)"
    assert sales_table.cell(2, 0).text == "합계"
    assert sales_table.cell(3, 1).text == "50000"
    _assert_east_asian_font(sales_table.cell(0, 0).paragraphs[0].runs[0]._element.xml)

    conflict_table = loaded.tables[1]
    assert conflict_table.cell(0, 0)._tc is conflict_table.cell(0, 1)._tc
    assert conflict_table.cell(0, 0)._tc is not conflict_table.cell(0, 2)._tc
    assert conflict_table.cell(0, 0).text == "중복병합"
    assert conflict_table.cell(0, 2).text == "충돌 셀"


def test_cli_convert_docx_format_writes_docx_and_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_input(tmp_path)
    out_dir = tmp_path / "cli_out"

    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_dir),
            "--format",
            "docx",
            "--engine",
            "mock",
        ]
    )
    captured = capsys.readouterr()

    assert code == int(ExitCode.SUCCESS)
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["outputs"] == ["sample.docx"]
    assert payload["manifest"] == "manifest.json"
    assert (out_dir / "sample.docx").is_file()
    assert (out_dir / "manifest.json").is_file()
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["outputs"] == ["sample.docx"]
    assert manifest["exit_code"] == 0

    loaded = Document(str(out_dir / "sample.docx"))
    assert len(loaded.tables) == 2
    assert loaded.paragraphs[0].runs[0]._element.rPr.rFonts.get(qn("w:eastAsia")) == (
        KOREAN_FONT_NAME
    )


def test_cli_batch_docx_format_writes_per_file_docx(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_dir = tmp_path / "batch_input"
    input_dir.mkdir()
    _write_input(input_dir, "sample.pdf")
    out_dir = tmp_path / "batch_out"

    code = main(
        [
            "batch",
            str(input_dir),
            "--out",
            str(out_dir),
            "--format",
            "docx",
            "--engine",
            "mock",
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["succeeded"] == 1
    docx_path = out_dir / "sample" / "sample.docx"
    assert docx_path.is_file()
    manifest_path = out_dir / "sample" / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["outputs"] == ["sample.docx"]
    assert len(Document(str(docx_path)).tables) == 2


def test_normalize_formats_accepts_docx_and_keeps_legacy_both() -> None:
    assert normalize_formats("docx") == ("docx",)
    assert normalize_formats("xlsx,docx") == ("xlsx", "docx")
    assert normalize_formats("both") == ("xlsx", "csv", "ir")
