from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from korscan2sheet.adapters import registry
from korscan2sheet.adapters.fallback_grid import (
    FALLBACK_GRID_ENGINE_NAME,
    W_FALLBACK_NO_GRID,
    FallbackGridEngine,
)
from korscan2sheet.errors import AppError, ErrorCode


def _three_by_two_grid_image() -> Image.Image:
    image = Image.new("RGB", (360, 300), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    xs = (40, 190, 320)
    ys = (30, 100, 180, 260)
    for y in ys:
        draw.line((xs[0], y, xs[-1], y), fill=(0, 0, 0), width=3)
    for x in xs:
        draw.line((x, ys[0], x, ys[-1]), fill=(0, 0, 0), width=3)
    return image


def test_fallback_grid_is_registered_and_exposes_capabilities() -> None:
    assert FALLBACK_GRID_ENGINE_NAME in registry.DEFAULT_ADAPTERS
    assert FALLBACK_GRID_ENGINE_NAME in registry.available_engines()

    engine = registry.create_engine(FALLBACK_GRID_ENGINE_NAME)
    assert isinstance(engine, FallbackGridEngine)
    assert engine.is_available() is True

    capabilities = engine.capabilities()
    assert capabilities.supports_tables is True
    assert capabilities.supports_merge is False
    assert capabilities.supports_confidence is True
    assert capabilities.requires_models is False
    assert capabilities.supported_langs == []

    diagnostics = {item.name: item for item in registry.list_engines()}
    assert diagnostics[FALLBACK_GRID_ENGINE_NAME].available is True
    assert diagnostics[FALLBACK_GRID_ENGINE_NAME].capabilities == capabilities


def test_fallback_grid_detects_three_by_two_table() -> None:
    image = _three_by_two_grid_image()

    result = FallbackGridEngine().run_page(2, image=image)

    page = result.page
    assert page.page_index == 2
    assert page.engine_used == FALLBACK_GRID_ENGINE_NAME
    assert page.route == "ocr"
    assert page.bbox_unit == "px"
    assert (page.width, page.height) == (360.0, 300.0)
    assert page.blocks == []
    assert result.warnings == []

    assert len(page.tables) == 1
    table = page.tables[0]
    assert table.n_rows == 3
    assert table.n_cols == 2
    assert table.bbox is not None
    assert table.confidence == 0.1
    assert len(table.cells) == 6

    cells = {(cell.row, cell.col): cell for cell in table.cells}
    assert set(cells) == {(row, col) for row in range(3) for col in range(2)}
    for cell in cells.values():
        assert cell.row_span == 1
        assert cell.col_span == 1
        assert cell.raw_text == ""
        assert cell.confidence == 0.1
        assert cell.source_flags == ["fallback_grid_no_text"]
        assert cell.bbox is not None
        x0, y0, x1, y1 = cell.bbox
        assert 0.0 <= x0 < x1 <= 360.0
        assert 0.0 <= y0 < y1 <= 300.0

    # Neighbouring cells share grid boundaries without overlapping.
    assert cells[(0, 0)].bbox is not None
    assert cells[(0, 1)].bbox is not None
    assert cells[(0, 0)].bbox[2] == cells[(0, 1)].bbox[0]
    assert cells[(0, 0)].bbox[1] < cells[(1, 0)].bbox[1]


@pytest.mark.parametrize(
    "image",
    [
        Image.new("RGB", (200, 200), (255, 255, 255)),
        Image.new("L", (160, 120), 0),
        Image.new("L", (0, 0)),
    ],
)
def test_fallback_grid_blank_image_returns_warning_without_tables(image: Image.Image) -> None:
    result = FallbackGridEngine().run_page(0, image=image)

    assert result.page.tables == []
    assert result.page.blocks == []
    assert result.page.engine_used == FALLBACK_GRID_ENGINE_NAME
    assert result.page.width > 0.0
    assert result.page.height > 0.0
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.code == W_FALLBACK_NO_GRID
    assert warning.page_index == 0
    assert warning.severity == "warn"
    assert warning.context["reason"] == "no_grid"


def test_fallback_grid_lines_without_cross_grid_returns_warning() -> None:
    image = Image.new("L", (220, 120), 255)
    draw = ImageDraw.Draw(image)
    draw.line((20, 50, 200, 50), fill=0, width=3)
    draw.line((20, 90, 200, 90), fill=0, width=3)

    result = FallbackGridEngine().run_page(1, image=image)

    assert result.page.tables == []
    assert [warning.code for warning in result.warnings] == [W_FALLBACK_NO_GRID]


def test_fallback_grid_requires_raster_image() -> None:
    with pytest.raises(AppError) as exc:
        FallbackGridEngine().run_page(0, image=None)
    assert exc.value.code == ErrorCode.E_EMPTY_OUTPUT
