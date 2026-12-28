from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from korscan2sheet.adapters import paddle as paddle_module
from korscan2sheet.adapters import tesseract as tesseract_module
from korscan2sheet.adapters.base import EngineCapabilities
from korscan2sheet.adapters.paddle import PaddleOCREngine, parse_paddle_result
from korscan2sheet.adapters.registry import DEFAULT_ADAPTERS, list_engines
from korscan2sheet.adapters.tesseract import TesseractEngine, parse_tesseract_data
from korscan2sheet.cli.main import main
from korscan2sheet.errors import AppError, ErrorCode, ExitCode


def _block_optional_sdks(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing(name: str) -> Any:
        raise ModuleNotFoundError(f"No module named {name!r}")

    monkeypatch.setattr(tesseract_module, "import_module", _missing)
    monkeypatch.setattr(paddle_module, "import_module", _missing)


def _available_tesseract(monkeypatch: pytest.MonkeyPatch, fake: Any) -> None:
    monkeypatch.setattr(tesseract_module, "import_module", lambda name: fake)
    monkeypatch.setattr(
        tesseract_module.shutil,
        "which",
        lambda name: "C:/fake/tesseract.exe",
    )


def test_optional_adapters_are_registered_and_diagnosed_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_optional_sdks(monkeypatch)

    assert {"mock", "fallback_grid", "tesseract", "paddle"} <= set(DEFAULT_ADAPTERS)
    diagnostics = {item.name: item for item in list_engines()}
    assert {"mock", "fallback_grid", "tesseract", "paddle"} <= set(diagnostics)
    assert diagnostics["mock"].available is True
    assert diagnostics["fallback_grid"].available is True

    for name in ("tesseract", "paddle"):
        diagnostic = diagnostics[name]
        assert diagnostic.available is False
        assert "not importable" in diagnostic.reason
        assert diagnostic.capabilities is None

    tesseract_engine = TesseractEngine()
    assert tesseract_engine.name == "tesseract"
    assert tesseract_engine.is_available() is False
    assert "not importable" in tesseract_engine.availability_reason()
    assert tesseract_engine.capabilities() == EngineCapabilities(
        supports_tables=False,
        supports_merge=False,
        supports_confidence=True,
        requires_models=False,
        supported_langs=["kor", "eng"],
    )

    paddle_engine = PaddleOCREngine()
    assert paddle_engine.name == "paddle"
    assert paddle_engine.is_available() is False
    assert "not importable" in paddle_engine.availability_reason()
    assert paddle_engine.capabilities() == EngineCapabilities(
        supports_tables=True,
        supports_merge=True,
        supports_confidence=True,
        requires_models=True,
        supported_langs=["kor", "eng"],
    )


def test_cli_doctor_reports_optional_engines_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _block_optional_sdks(monkeypatch)

    code = main(["doctor"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    engines = {item["name"]: item for item in payload["engines"]}
    assert {"mock", "fallback_grid", "tesseract", "paddle"} <= set(engines)
    assert engines["tesseract"]["available"] is False
    assert engines["paddle"]["available"] is False
    assert "not importable" in engines["tesseract"]["reason"]
    assert "not importable" in engines["paddle"]["reason"]


def test_optional_engines_run_page_raise_engine_missing_without_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_optional_sdks(monkeypatch)
    image = Image.new("RGB", (120, 80), "white")

    for engine in (TesseractEngine(), PaddleOCREngine()):
        with pytest.raises(AppError) as exc:
            engine.run_page(0, image=image)
        assert exc.value.code == ErrorCode.E_ENGINE_MISSING
        assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR
        assert exc.value.context["engine"] == engine.name
        assert exc.value.context["page_index"] == 0


def test_tesseract_requires_binary_as_well_as_python_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_pytesseract = SimpleNamespace()
    monkeypatch.setattr(tesseract_module, "import_module", lambda name: fake_pytesseract)
    monkeypatch.setattr(tesseract_module.shutil, "which", lambda name: None)

    engine = TesseractEngine()
    assert engine.is_available() is False
    assert "binary" in engine.availability_reason()

    with pytest.raises(AppError) as exc:
        engine.run_page(0, image=Image.new("RGB", (100, 60), "white"))
    assert exc.value.code == ErrorCode.E_ENGINE_MISSING
    assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR


def test_tesseract_run_page_converts_mocked_image_to_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, Any] = {}
    ocr_data = {
        "block_num": [1, 1, 1, 1, 2],
        "par_num": [1, 1, 1, 1, 1],
        "line_num": [1, 1, 1, 2, 1],
        "text": ["거래", "명세서", "layout", "Total", "noise"],
        "conf": [95, 85, -1, 50, -1],
        "left": [10, 65, 0, 10, 300],
        "top": [20, 20, 0, 60, 100],
        "width": [50, 60, 100, 40, 10],
        "height": [20, 20, 10, 20, 10],
    }

    def fake_image_to_data(image: object, **kwargs: Any) -> dict[str, Any]:
        calls["image"] = image
        calls["kwargs"] = kwargs
        return ocr_data

    fake_pytesseract = SimpleNamespace(
        Output=SimpleNamespace(DICT="dict"),
        image_to_data=fake_image_to_data,
    )
    _available_tesseract(monkeypatch, fake_pytesseract)
    engine = TesseractEngine()
    assert engine.is_available() is True
    image = Image.new("RGB", (400, 200), "white")

    result = engine.run_page(3, image=image)

    assert calls["image"] is image
    assert calls["kwargs"] == {"lang": "kor+eng", "output_type": "dict"}
    page = result.page
    assert page.page_index == 3
    assert page.engine_used == "tesseract"
    assert page.route == "ocr"
    assert page.bbox_unit == "px"
    assert (page.width, page.height) == (400.0, 200.0)
    assert page.tables == []
    assert page.warnings == []
    assert result.warnings == []

    assert len(page.blocks) == 2
    first, second = page.blocks
    assert first.block_id == "p3-tess-b1"
    assert first.role == "paragraph"
    assert first.text == "거래 명세서"
    assert first.bbox == (10.0, 20.0, 125.0, 40.0)
    assert first.confidence == pytest.approx(0.90)
    assert first.reading_order == 0

    assert second.block_id == "p3-tess-b2"
    assert second.text == "Total"
    assert second.bbox == (10.0, 60.0, 50.0, 80.0)
    assert second.confidence == pytest.approx(0.50)
    assert second.reading_order == 1

    for block in page.blocks:
        assert block.confidence is not None
        assert 0.0 <= block.confidence <= 1.0
    assert all(block.text != "noise" for block in page.blocks)
    assert all(block.text != "layout" for block in page.blocks)


def test_parse_tesseract_data_filters_minus_one_and_normalizes_bounds() -> None:
    data = {
        "block_num": [1, 1, 2],
        "par_num": [1, 1, 1],
        "line_num": [1, 1, 1],
        "text": ["0%", "100%", "ignored"],
        "conf": [0, 100, -1],
        "left": [1, 11, 0],
        "top": [2, 2, 0],
        "width": [10, 10, 5],
        "height": [8, 8, 5],
    }

    blocks = parse_tesseract_data(data, page_index=5)

    assert len(blocks) == 1
    assert blocks[0].block_id == "p5-tess-b1"
    assert blocks[0].text == "0% 100%"
    assert blocks[0].confidence == pytest.approx(0.5)
    assert blocks[0].bbox == (1.0, 2.0, 21.0, 10.0)
    assert blocks[0].reading_order == 0


def test_tesseract_run_page_wraps_runtime_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_image_to_data(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("pytesseract exploded")

    fake_pytesseract = SimpleNamespace(
        Output=SimpleNamespace(DICT="dict"),
        image_to_data=broken_image_to_data,
    )
    _available_tesseract(monkeypatch, fake_pytesseract)

    with pytest.raises(AppError) as exc:
        TesseractEngine().run_page(1, image=Image.new("RGB", (100, 60), "white"))

    assert exc.value.code == ErrorCode.E_ENGINE_RUNTIME
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert isinstance(exc.value.__cause__, RuntimeError)


def test_paddle_is_available_only_checks_import_without_model_init(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _NoAccessModule:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"unexpected paddleocr attribute access: {name}")

    monkeypatch.setattr(
        paddle_module,
        "import_module",
        lambda name: _NoAccessModule(),
    )
    engine = PaddleOCREngine()

    assert engine.is_available() is True
    assert engine.availability_reason() == "ready"


def test_paddle_run_page_uses_local_model_dirs_and_parses_fake_sdk(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KORSCAN2SHEET_HOME", str(tmp_path / "paddle-home"))
    init_kwargs: dict[str, Any] = {}

    class _FakePaddleOCR:
        def __init__(self, **kwargs: Any) -> None:
            init_kwargs.update(kwargs)

        def ocr(self, image: object) -> list[Any]:
            return [
                [
                    [[[10, 10], [60, 10], [60, 30], [10, 30]], ("견적서", 0.99)],
                ]
            ]

    fake_module = SimpleNamespace(PaddleOCR=_FakePaddleOCR)
    monkeypatch.setattr(paddle_module, "import_module", lambda name: fake_module)
    image = Image.new("RGB", (200, 100), "white")

    result = PaddleOCREngine().run_page(4, image=image)

    expected_models = str(tmp_path / "paddle-home" / "models")
    assert init_kwargs["lang"] == "korean"
    assert init_kwargs["det_model_dir"] == expected_models
    assert init_kwargs["rec_model_dir"] == expected_models
    assert init_kwargs["cls_model_dir"] == expected_models
    page = result.page
    assert page.page_index == 4
    assert page.engine_used == "paddle"
    assert (page.width, page.height) == (200.0, 100.0)
    assert [block.text for block in page.blocks] == ["견적서"]
    assert page.blocks[0].confidence == pytest.approx(0.99)
    assert page.blocks[0].bbox == (10.0, 10.0, 60.0, 30.0)


def test_paddle_run_page_wraps_runtime_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BrokenPaddleOCR:
        def __init__(self, **kwargs: Any) -> None:
            raise RuntimeError("model load failed")

    fake_module = SimpleNamespace(PaddleOCR=_BrokenPaddleOCR)
    monkeypatch.setattr(paddle_module, "import_module", lambda name: fake_module)

    with pytest.raises(AppError) as exc:
        PaddleOCREngine().run_page(0, image=Image.new("RGB", (100, 60), "white"))

    assert exc.value.code == ErrorCode.E_ENGINE_RUNTIME
    assert exc.value.exit_code == ExitCode.CONVERSION_ERROR
    assert isinstance(exc.value.__cause__, RuntimeError)


def test_parse_paddle_result_extracts_text_blocks_and_html_table() -> None:
    raw_result = {
        "rec_texts": ["견적서", "공급자"],
        "rec_scores": [0.98, 0.91],
        "rec_polys": [
            [[10, 10], [100, 10], [100, 30], [10, 30]],
            [[10, 50], [60, 50], [60, 70], [10, 70]],
        ],
        "table_res_list": [
            {
                "pred_html": (
                    "<table>"
                    "<tr><th rowspan='2'>항목</th><th colspan='2'>금액</th></tr>"
                    "<tr><td>단가</td><td>합계</td></tr>"
                    "<tr><td colspan='2'>100</td><td>비고</td></tr>"
                    "</table>"
                )
            }
        ],
    }

    blocks, tables = parse_paddle_result(raw_result, page_index=2)

    assert [block.text for block in blocks] == ["견적서", "공급자"]
    assert [block.block_id for block in blocks] == ["p2-paddle-b1", "p2-paddle-b2"]
    assert [block.role for block in blocks] == ["paragraph", "paragraph"]
    assert [block.reading_order for block in blocks] == [0, 1]
    assert blocks[0].confidence == pytest.approx(0.98)
    assert blocks[1].confidence == pytest.approx(0.91)
    assert blocks[0].bbox == (10.0, 10.0, 100.0, 30.0)
    assert blocks[1].bbox == (10.0, 50.0, 60.0, 70.0)

    assert len(tables) == 1
    table = tables[0]
    assert table.table_id == "p2-paddle-t1"
    assert (table.n_rows, table.n_cols) == (3, 3)
    assert table.header_rows == 1
    cells = {(cell.row, cell.col): cell for cell in table.cells}
    assert set(cells) == {
        (0, 0),
        (0, 1),
        (1, 1),
        (1, 2),
        (2, 0),
        (2, 2),
    }
    assert cells[(0, 0)].raw_text == "항목"
    assert (cells[(0, 0)].row_span, cells[(0, 0)].col_span) == (2, 1)
    assert cells[(0, 1)].raw_text == "금액"
    assert (cells[(0, 1)].row_span, cells[(0, 1)].col_span) == (1, 2)
    assert cells[(1, 1)].raw_text == "단가"
    assert cells[(1, 2)].raw_text == "합계"
    assert cells[(2, 0)].raw_text == "100"
    assert (cells[(2, 0)].row_span, cells[(2, 0)].col_span) == (1, 2)
    assert cells[(2, 2)].raw_text == "비고"
    for cell in table.cells:
        assert cell.row >= 0
        assert cell.col >= 0
        assert cell.row_span >= 1
        assert cell.col_span >= 1
        assert cell.row + cell.row_span <= table.n_rows
        assert cell.col + cell.col_span <= table.n_cols


def test_parse_paddle_result_accepts_classic_lines_and_explicit_table_html() -> None:
    raw_result = [
        [
            [[[5, 6], [55, 6], [55, 26], [5, 26]], ("합계", 0.87)],
            [[[5, 40], [55, 40], [55, 60], [5, 60]], ("금액", 95)],
            [[[5, 70], [55, 70], [55, 90], [5, 90]], ("   ", 0.9)],
        ]
    ]
    table_html = "<table><tr><td>A</td><td>B</td></tr><tr><td colspan='2'>C</td></tr></table>"

    blocks, tables = parse_paddle_result(raw_result, table_html=table_html)

    assert [block.text for block in blocks] == ["합계", "금액"]
    assert blocks[0].confidence == pytest.approx(0.87)
    assert blocks[1].confidence == pytest.approx(0.95)
    assert blocks[0].bbox == (5.0, 6.0, 55.0, 26.0)
    assert blocks[0].block_id == "p0-paddle-b1"
    assert len(tables) == 1
    table = tables[0]
    assert (table.n_rows, table.n_cols) == (2, 2)
    assert table.header_rows == 0
    cells = {(cell.row, cell.col): cell for cell in table.cells}
    assert cells[(0, 0)].raw_text == "A"
    assert cells[(0, 1)].raw_text == "B"
    assert cells[(1, 0)].raw_text == "C"
    assert cells[(1, 0)].col_span == 2


@pytest.mark.ocr_engine
def test_tesseract_real_sdk_smoke() -> None:
    engine = TesseractEngine()
    if not engine.is_available():
        pytest.skip(f"tesseract optional SDK unavailable: {engine.availability_reason()}")
    image = Image.new("RGB", (320, 120), "white")
    result = engine.run_page(0, image=image)
    assert result.page.engine_used == "tesseract"
    assert result.page.bbox_unit == "px"


@pytest.mark.ocr_engine
def test_paddle_real_sdk_smoke() -> None:
    engine = PaddleOCREngine()
    if not engine.is_available():
        pytest.skip(f"paddleocr optional SDK unavailable: {engine.availability_reason()}")
    image = Image.new("RGB", (320, 120), "white")
    result = engine.run_page(0, image=image)
    assert result.page.engine_used == "paddle"
    assert result.page.bbox_unit == "px"
