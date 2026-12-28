from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.adapters.mock import MockOCREngine
from korscan2sheet.cli.main import build_parser, main
from korscan2sheet.config import RunConfig
from korscan2sheet.core import pipeline as pipeline_module
from korscan2sheet.core.pipeline import PipelineRunner
from korscan2sheet.errors import ErrorCode, ExitCode
from korscan2sheet.io.native_pdf import W_NATIVE_PDF_FALLBACK, NativePdfResult
from korscan2sheet.ir import DocumentIR, WarningItem
from korscan2sheet.preprocess.pipeline import PreprocessPreset, PreprocessResult
from tests.pdf_factory import write_pdf

_DIGITAL_TEXT = "Digital invoice text with enough characters for native routing."


def _scan_like_image(angle_deg: float = -4.0, *, with_stamp: bool = False) -> Image.Image:
    image = Image.new("RGB", (600, 400), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    # A table grid plus text-like blocks gives the skew estimator horizontal structure.
    for row in range(5):
        y = 70 + row * 55
        draw.rectangle((50, y, 540, y + 10), fill=(0, 0, 0))
    for col in range(6):
        x = 50 + col * 98
        draw.rectangle((x, 70, x + 6, 290), fill=(0, 0, 0))
    for row in range(4):
        y = 98 + row * 55
        for col in range(4):
            x = 70 + col * 120
            draw.rectangle((x, y, x + 70, y + 12), fill=(0, 0, 0))
    if with_stamp:
        draw.ellipse((450, 300, 550, 390), outline=(205, 30, 30), width=10)
    tilted = image.rotate(
        angle_deg,
        resample=Image.Resampling.BICUBIC,
        expand=True,
        fillcolor=(255, 255, 255),
    )
    return tilted


def _write_scan_image(path: Path, angle_deg: float = -4.0, *, with_stamp: bool = False) -> Path:
    _scan_like_image(angle_deg, with_stamp=with_stamp).save(path)
    return path


def _red_pixel_count(image: Image.Image) -> int:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    red = array[:, :, 0]
    green = array[:, :, 1]
    blue = array[:, :, 2]
    mask = (red > 120) & (red > green * 1.5) & (red > blue * 1.5) & (green < 180)
    return int(np.count_nonzero(mask))


class _CapturingEngine(BaseOCREngine):
    """Mock engine that snapshots the image handed to it before the pipeline closes it."""

    name = "mock"

    def __init__(self) -> None:
        self._inner = MockOCREngine()
        self.images: list[dict[str, object]] = []

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> EngineCapabilities:
        return self._inner.capabilities()

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        assert isinstance(image, Image.Image)
        self.images.append(
            {
                "mode": image.mode,
                "size": image.size,
                "red_pixels": _red_pixel_count(image),
                "is_closed": False,
            }
        )
        return self._inner.run_page(page_index, image=image)


def test_pipeline_records_deskew_angle_for_skewed_scan_image(tmp_path: Path) -> None:
    input_path = _write_scan_image(tmp_path / "skewed.png", -4.0)
    out_dir = tmp_path / "out"

    result = PipelineRunner(RunConfig(engine="mock", preprocess="scan_clean")).run(
        input_path,
        out_dir,
        formats="ir",
    )

    assert result.exit_code == ExitCode.SUCCESS
    page = result.document.pages[0]
    assert page.route == "ocr"
    assert page.engine_used == "mock"
    assert abs(page.deskew_angle_deg - 4.0) <= 0.8
    assert result.manifest.engine_actual_per_page == ["mock"]

    ir_raw = json.loads((out_dir / "skewed.ir.json").read_text(encoding="utf-8"))
    assert ir_raw["pages"][0]["deskew_angle_deg"] == page.deskew_angle_deg
    ir_document = DocumentIR.model_validate(ir_raw)
    assert ir_document.pages[0].deskew_angle_deg == page.deskew_angle_deg


def test_pipeline_preprocess_none_keeps_zero_deskew_angle(tmp_path: Path) -> None:
    input_path = _write_scan_image(tmp_path / "skewed.png", -4.0)
    out_dir = tmp_path / "out_none"

    result = PipelineRunner(RunConfig(engine="mock", preprocess="none")).run(
        input_path,
        out_dir,
        formats="ir",
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert result.document.pages[0].deskew_angle_deg == 0.0
    ir_raw = json.loads((out_dir / "skewed.ir.json").read_text(encoding="utf-8"))
    assert ir_raw["pages"][0]["deskew_angle_deg"] == 0.0


def test_pipeline_suppress_stamp_reaches_preprocessing(tmp_path: Path) -> None:
    input_path = _write_scan_image(tmp_path / "stamped.png", 0.0, with_stamp=True)
    plain_out = tmp_path / "plain"
    stamp_out = tmp_path / "stamped_out"

    plain_engine = _CapturingEngine()
    PipelineRunner(RunConfig(engine="mock", preprocess="none")).run(
        input_path,
        plain_out,
        formats="ir",
        engine=plain_engine,
    )
    stamp_engine = _CapturingEngine()
    PipelineRunner(RunConfig(engine="mock", preprocess="none", suppress_stamp=True)).run(
        input_path,
        stamp_out,
        formats="ir",
        engine=stamp_engine,
    )

    assert len(plain_engine.images) == 1
    assert len(stamp_engine.images) == 1
    assert int(plain_engine.images[0]["red_pixels"]) > 500
    assert stamp_engine.images[0]["red_pixels"] == 0
    assert stamp_engine.images[0]["mode"] == "RGB"


def test_pipeline_fast_preset_applies_deskew_and_releases_processed_buffer(
    tmp_path: Path,
) -> None:
    input_path = _write_scan_image(tmp_path / "skewed.png", -4.0)
    engine = _CapturingEngine()

    result = PipelineRunner(RunConfig(engine="mock", preprocess="fast")).run(
        input_path,
        tmp_path / "fast_out",
        formats="ir",
        engine=engine,
    )

    assert result.exit_code == ExitCode.SUCCESS
    assert len(engine.images) == 1
    assert engine.images[0]["mode"] == "L"
    assert abs(result.document.pages[0].deskew_angle_deg - 4.0) <= 0.8


def test_cli_parser_accepts_preprocess_stamp_and_fallback_flags() -> None:
    parser = build_parser()

    defaults = parser.parse_args(["convert", "in.png", "--out", "out"])
    assert defaults.preprocess == "scan_clean"
    assert defaults.suppress_stamp is False
    assert defaults.allow_fallback is False

    enabled = parser.parse_args(
        [
            "convert",
            "in.png",
            "--out",
            "out",
            "--preprocess",
            "heavy_stamp",
            "--suppress-stamp",
            "--allow-fallback",
        ]
    )
    assert enabled.preprocess == "heavy_stamp"
    assert enabled.suppress_stamp is True
    assert enabled.allow_fallback is True

    disabled = parser.parse_args(["convert", "in.png", "--out", "out", "--no-allow-fallback"])
    assert disabled.allow_fallback is False


def test_cli_convert_wires_preprocess_stamp_and_fallback_flags(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = _write_scan_image(tmp_path / "skewed.png", -4.0, with_stamp=True)
    out_dir = tmp_path / "cli_out"
    calls: list[tuple[str, bool]] = []
    original = pipeline_module.preprocess_image

    def _spy(
        image: Image.Image,
        preset: PreprocessPreset = "scan_clean",
        *,
        suppress_stamp: bool = False,
    ) -> PreprocessResult:
        calls.append((preset, suppress_stamp))
        return original(image, preset, suppress_stamp=suppress_stamp)

    monkeypatch.setattr(pipeline_module, "preprocess_image", _spy)

    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_dir),
            "--format",
            "ir",
            "--preprocess",
            "none",
            "--suppress-stamp",
            "--allow-fallback",
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    assert json.loads(captured.out)["ok"] is True
    assert calls == [("none", True)]
    ir_raw = json.loads((out_dir / "skewed.ir.json").read_text(encoding="utf-8"))
    assert ir_raw["pages"][0]["deskew_angle_deg"] == 0.0
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["engine_actual_per_page"] == ["mock"]


def test_cli_convert_preprocess_default_deskews_without_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_scan_image(tmp_path / "skewed.png", -4.0)
    out_dir = tmp_path / "default_out"

    code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(out_dir),
            "--format",
            "ir",
            "--preprocess",
            "scan_clean",
        ]
    )
    capsys.readouterr()

    assert code == 0
    ir_raw = json.loads((out_dir / "skewed.ir.json").read_text(encoding="utf-8"))
    assert abs(ir_raw["pages"][0]["deskew_angle_deg"] - 4.0) <= 0.8


def test_cli_allow_fallback_enables_ocr_fallback_for_failed_native_pdf(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_path = tmp_path / "mixed.pdf"
    write_pdf(input_path, [[_DIGITAL_TEXT]], page_size=(200.0, 200.0))

    def _empty_extract(
        input_path: str | Path,
        page_index: int,
        **_: object,
    ) -> NativePdfResult:
        return NativePdfResult(
            page=None,
            warning=WarningItem(
                code=W_NATIVE_PDF_FALLBACK,
                message="Native PDF extraction produced no text",
                page_index=page_index,
                context={"reason": "empty"},
            ),
        )

    monkeypatch.setattr(pipeline_module, "extract_native_pdf_page", _empty_extract)

    rejected_out = tmp_path / "rejected"
    rejected_code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(rejected_out),
            "--format",
            "ir",
            "--no-allow-fallback",
        ]
    )
    rejected_capture = capsys.readouterr()
    assert rejected_code == int(ExitCode.CONVERSION_ERROR)
    rejected_error = json.loads(rejected_capture.err)
    assert rejected_error["code"] == ErrorCode.E_EMPTY_OUTPUT.value
    assert not rejected_out.exists()

    accepted_out = tmp_path / "accepted"
    accepted_code = main(
        [
            "convert",
            str(input_path),
            "--out",
            str(accepted_out),
            "--format",
            "ir",
            "--allow-fallback",
        ]
    )
    accepted_capture = capsys.readouterr()
    assert accepted_code == 0
    accepted_payload = json.loads(accepted_capture.out)
    assert accepted_payload["ok"] is True
    assert accepted_payload["warnings"] >= 1
    ir_raw = json.loads((accepted_out / "mixed.ir.json").read_text(encoding="utf-8"))
    first_page = ir_raw["pages"][0]
    assert first_page["route"] == "native_pdf"
    assert first_page["engine_used"] == "mock"
    assert any(warning["code"] == W_NATIVE_PDF_FALLBACK for warning in first_page["warnings"])
