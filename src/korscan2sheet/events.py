from __future__ import annotations

from enum import StrEnum
from threading import Event

from pydantic import BaseModel, ConfigDict, Field


class Stage(StrEnum):
    LOAD = "load"
    TRIAGE = "triage"
    PREPROCESS = "preprocess"
    EXTRACT = "extract"
    POSTPROCESS = "postprocess"
    RENDER = "render"
    MANIFEST = "manifest"
    DONE = "done"
    CANCELLED = "cancelled"


class CancelledError(RuntimeError):
    """Internal sentinel; boundaries convert this to AppError(E_CANCELLED)."""


class CancelToken:
    def __init__(self) -> None:
        self._event = Event()

    def cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise CancelledError("Operation cancelled")


class ProgressEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Stage
    page_index: int | None = Field(default=None, ge=0)
    page_count: int | None = Field(default=None, ge=0)
    percent: float = Field(default=0.0, ge=0.0, le=100.0)
    message: str = ""
    elapsed_ms: int = Field(default=0, ge=0)
