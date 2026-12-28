from __future__ import annotations

import logging
from contextvars import ContextVar
from datetime import UTC
from typing import Any

_RUN_ID: ContextVar[str] = ContextVar("run_id", default="-")
_STAGE: ContextVar[str] = ContextVar("stage", default="-")
_PAGE_INDEX: ContextVar[str] = ContextVar("page_index", default="-")


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = _RUN_ID.get()
        record.stage = _STAGE.get()
        record.page_index = _PAGE_INDEX.get()
        return True


def bind_log_context(
    *, run_id: str | None = None, stage: str | None = None, page_index: int | None = None
) -> None:
    if run_id is not None:
        _RUN_ID.set(run_id)
    if stage is not None:
        _STAGE.set(stage)
    if page_index is not None:
        _PAGE_INDEX.set(str(page_index))


def clear_log_context() -> None:
    _RUN_ID.set("-")
    _STAGE.set("-")
    _PAGE_INDEX.set("-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        import json
        from datetime import datetime

        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "run_id": getattr(record, "run_id", "-"),
            "stage": getattr(record, "stage", "-"),
            "page_index": getattr(record, "page_index", "-"),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(*, json_logs: bool = False, level: int = logging.INFO) -> None:
    """Configure root logger. Safe to call multiple times (idempotent reset)."""
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)

    handler = logging.StreamHandler()
    handler.addFilter(ContextFilter())
    if json_logs:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s [run=%(run_id)s stage=%(stage)s page=%(page_index)s] "
                "%(name)s: %(message)s"
            )
        )
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    # Ensure context fields exist even if setup_logging() wasn't called.
    if not any(isinstance(f, ContextFilter) for f in logger.filters):
        logger.addFilter(ContextFilter())
    return logger
