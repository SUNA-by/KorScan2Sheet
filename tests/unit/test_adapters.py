from __future__ import annotations

import pytest

from korscan2sheet.adapters import registry
from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.adapters.mock import MockOCREngine
from korscan2sheet.errors import AppError, ErrorCode, ExitCode


class _UnavailableEngine(BaseOCREngine):
    name = "unavailable"

    def is_available(self) -> bool:
        return False

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(requires_models=True)

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        raise AssertionError("unavailable engine must not run")


def test_mock_engine_is_registered_and_available() -> None:
    assert "mock" in registry.available_engines()
    engine = registry.create_engine("mock")
    assert isinstance(engine, MockOCREngine)
    assert engine.is_available() is True

    capabilities = engine.capabilities()
    assert capabilities.supports_tables is True
    assert capabilities.supports_merge is True
    assert capabilities.supports_confidence is True
    assert capabilities.requires_models is False
    assert set(capabilities.supported_langs) >= {"ko", "en"}

    diagnostics = {item.name: item for item in registry.diagnose_engines()}
    assert diagnostics["mock"].available is True
    assert diagnostics["mock"].capabilities == capabilities


def test_mock_engine_returns_deterministic_sample_page() -> None:
    engine = MockOCREngine()
    first = engine.run_page(0)
    second = engine.run_page(0)
    assert first == second
    assert isinstance(first, EngineResult)

    page = first.page
    assert page.page_index == 0
    assert page.engine_used == "mock"
    assert page.route == "ocr"
    assert len(page.tables) == 2

    table = page.tables[0]
    texts = {cell.raw_text for cell in table.cells}
    assert "=SUM(A1:A2)" in texts
    assert "1,234,000원" in texts
    assert "-3.5%" in texts
    assert "2026.05.01" in texts
    assert any(cell.row_span > 1 or cell.col_span > 1 for cell in table.cells)
    assert any(cell.confidence is not None and cell.confidence < 0.5 for cell in table.cells)

    other_page = engine.run_page(1).page
    assert other_page.page_index == 1
    assert other_page.tables[0].table_id != table.table_id


def test_unknown_engine_raises_engine_missing() -> None:
    with pytest.raises(AppError) as exc:
        registry.create_engine("definitely-not-registered")
    assert exc.value.code == ErrorCode.E_ENGINE_MISSING
    assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR

    diagnostic = registry.diagnose_engine("definitely-not-registered")
    assert diagnostic.available is False
    assert "not registered" in diagnostic.reason


def test_missing_adapter_module_raises_engine_missing() -> None:
    registry.register_adapter(
        "broken-module-test",
        "korscan2sheet.adapters._does_not_exist",
        "BrokenEngine",
    )
    with pytest.raises(AppError) as exc:
        registry.create_engine("broken-module-test")
    assert exc.value.code == ErrorCode.E_ENGINE_MISSING
    assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR

    diagnostic = registry.diagnose_engine("broken-module-test")
    assert diagnostic.available is False


def test_unavailable_engine_raises_engine_missing() -> None:
    registry.register_adapter("unavailable-test", __name__, "_UnavailableEngine")
    with pytest.raises(AppError) as exc:
        registry.create_engine("unavailable-test")
    assert exc.value.code == ErrorCode.E_ENGINE_MISSING

    diagnostic = registry.diagnose_engine("unavailable-test")
    assert diagnostic.available is False
    assert "unavailable" in diagnostic.reason
