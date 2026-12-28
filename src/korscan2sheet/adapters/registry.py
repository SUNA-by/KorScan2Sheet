from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities
from korscan2sheet.errors import AppError, ErrorCode

__all__ = [
    "AdapterSpec",
    "DEFAULT_ADAPTERS",
    "EngineDiagnostic",
    "available_engines",
    "create_engine",
    "diagnose_engine",
    "diagnose_engines",
    "list_engines",
    "register_adapter",
]


@dataclass(frozen=True)
class AdapterSpec:
    module: str
    class_name: str


# Engines are referenced by name only; importing the module happens on demand so
# optional SDK extras are never imported at package import time.
DEFAULT_ADAPTERS: dict[str, AdapterSpec] = {
    "mock": AdapterSpec("korscan2sheet.adapters.mock", "MockOCREngine"),
    "fallback_grid": AdapterSpec("korscan2sheet.adapters.fallback_grid", "FallbackGridEngine"),
    "tesseract": AdapterSpec("korscan2sheet.adapters.tesseract", "TesseractEngine"),
    "paddle": AdapterSpec("korscan2sheet.adapters.paddle", "PaddleOCREngine"),
}
_REGISTRY: dict[str, AdapterSpec] = dict(DEFAULT_ADAPTERS)


class EngineDiagnostic(BaseModel):
    """Availability snapshot for doctor/CLI output."""

    model_config = ConfigDict(extra="forbid")

    name: str
    available: bool
    reason: str = ""
    capabilities: EngineCapabilities | None = None


def register_adapter(name: str, module: str, class_name: str) -> None:
    """Register (or replace) a lazy adapter lookup entry."""
    _REGISTRY[name] = AdapterSpec(module=module, class_name=class_name)


def available_engines() -> list[str]:
    """Return registered engine names in deterministic order."""
    return sorted(_REGISTRY)


def create_engine(name: str) -> BaseOCREngine:
    """Instantiate a registered engine and verify it is usable offline."""
    engine_cls = _load_engine_class(name)
    try:
        engine = engine_cls()
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            ErrorCode.E_ENGINE_RUNTIME,
            f"Failed to initialize OCR engine: {name}",
            context={"engine": name},
            cause=exc,
        ) from exc

    try:
        is_available = engine.is_available()
    except Exception as exc:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            f"OCR engine availability check failed: {name}",
            hint="Install the matching optional extra and verify it works offline.",
            context={"engine": name},
            cause=exc,
        ) from exc

    if not is_available:
        reason = _unavailable_reason(engine)
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            f"OCR engine is not available: {name} ({reason})",
            hint="Install the matching optional extra and verify it works offline.",
            context={"engine": name, "reason": reason},
        )
    return engine


def diagnose_engine(name: str) -> EngineDiagnostic:
    """Report availability without raising for missing optional engines."""
    spec = _REGISTRY.get(name)
    if spec is None:
        return EngineDiagnostic(
            name=name,
            available=False,
            reason=f"not registered (available: {', '.join(available_engines())})",
        )
    try:
        engine_cls = _load_engine_class(name)
        engine = engine_cls()
        if not engine.is_available():
            return EngineDiagnostic(
                name=name,
                available=False,
                reason=_unavailable_reason(engine),
            )
        return EngineDiagnostic(
            name=name,
            available=True,
            capabilities=engine.capabilities(),
        )
    except AppError as exc:
        return EngineDiagnostic(name=name, available=False, reason=exc.message)
    except Exception as exc:
        return EngineDiagnostic(
            name=name,
            available=False,
            reason=f"{type(exc).__name__}: {exc}",
        )


def diagnose_engines() -> list[EngineDiagnostic]:
    """Diagnose every registered engine deterministically."""
    return [diagnose_engine(name) for name in available_engines()]


def list_engines() -> list[EngineDiagnostic]:
    """Return registration and availability diagnostics for all engines (for doctor)."""
    return diagnose_engines()


def _unavailable_reason(engine: BaseOCREngine) -> str:
    reason_getter = getattr(engine, "availability_reason", None)
    if callable(reason_getter):
        reason = reason_getter()
        if isinstance(reason, str) and reason:
            return reason
    return "engine reported unavailable"


def _load_engine_class(name: str) -> type[BaseOCREngine]:
    spec = _REGISTRY.get(name)
    if spec is None:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            f"OCR engine is not registered: {name}",
            hint=f"Available engines: {', '.join(available_engines()) or '(none)'}",
            context={"engine": name},
        )
    try:
        module = importlib.import_module(spec.module)
        resolved: Any = getattr(module, spec.class_name)
    except (ImportError, AttributeError) as exc:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            f"OCR engine module is not available: {name}",
            hint="Install the matching optional extra for this engine.",
            context={"engine": name, "module": spec.module},
            cause=exc,
        ) from exc
    if not (isinstance(resolved, type) and issubclass(resolved, BaseOCREngine)):
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            f"Adapter {name!r} does not implement BaseOCREngine",
            context={"engine": name, "module": spec.module},
        )
    return resolved
