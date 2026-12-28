from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from korscan2sheet.ir import PageIR, WarningItem

__all__ = ["BaseOCREngine", "EngineCapabilities", "EngineResult"]


class EngineCapabilities(BaseModel):
    """Static description of what an OCR engine can extract."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    supports_tables: bool = True
    supports_merge: bool = True
    supports_confidence: bool = True
    requires_models: bool = False
    supported_langs: list[str] = Field(default_factory=lambda: ["ko", "en"])


class EngineResult(BaseModel):
    """One-page OCR output plus engine-level warnings.

    Page-level data (including ``engine_used``) stays in ``page``; warnings here are
    engine diagnostics such as fallbacks that the pipeline merges into the page.
    """

    model_config = ConfigDict(extra="forbid")

    page: PageIR
    warnings: list[WarningItem] = Field(default_factory=list)


class BaseOCREngine(ABC):
    """Adapter contract isolated from any concrete OCR SDK.

    Optional SDKs must only be imported inside ``is_available``/``run_page`` so
    importing the core package never requires them.
    """

    name: ClassVar[str] = ""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when the engine's SDK and required models are usable offline."""

    @abstractmethod
    def capabilities(self) -> EngineCapabilities:
        """Describe supported features for diagnostics and pipeline decisions."""

    @abstractmethod
    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        """Run OCR on one page and return a validated result."""
