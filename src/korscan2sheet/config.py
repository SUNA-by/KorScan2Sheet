from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

import yaml
from platformdirs import user_cache_dir, user_data_dir
from pydantic import BaseModel, ConfigDict, Field

from korscan2sheet.errors import AppError, ErrorCode

APP_NAME = "korscan2sheet"
ENV_HOME = "KORSCAN2SHEET_HOME"


class AppPaths(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    home: Path
    cache_dir: Path
    models_dir: Path
    logs_dir: Path

    @classmethod
    def discover(cls) -> AppPaths:
        env_home = os.environ.get(ENV_HOME)
        base = Path(env_home).expanduser() if env_home else Path(user_data_dir(APP_NAME))
        cache = Path(user_cache_dir(APP_NAME))
        return cls(
            home=base,
            cache_dir=cache,
            models_dir=base / "models",
            logs_dir=base / "logs",
        )

    def ensure_dirs(self) -> None:
        for path in (self.home, self.cache_dir, self.models_dir, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)


class RunConfig(BaseModel):
    """Execution config for convert/batch. M0 contract only; CLI wiring comes later."""

    model_config = ConfigDict(extra="forbid")

    engine: str = "mock"
    dpi: int = Field(default=300, ge=72, le=1200)
    pages: str | None = None
    force_ocr: bool = False
    preprocess: Literal["none", "fast", "scan_clean", "heavy_stamp"] = "scan_clean"
    suppress_stamp: bool = False
    sheet_mode: Literal["per_table", "per_page", "single"] = "per_table"
    preserve_raw: bool = False
    safe_formulas: bool = True
    conf_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    stitch_tables: bool = False
    strict: bool = False
    json_logs: bool = False
    overwrite: bool = False
    allow_fallback: bool = False

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> RunConfig:
        try:
            return cls.model_validate(data)
        except Exception as exc:  # pydantic ValidationError
            raise AppError(
                ErrorCode.E_INVALID_OPTION,
                "Invalid run configuration",
                context={"errors": str(exc)},
                cause=exc,
            ) from exc


def load_config_file(path: Path) -> RunConfig:
    if not path.exists():
        raise AppError(
            ErrorCode.E_INPUT_NOT_FOUND,
            f"Config file not found: {path.name}",
            context={"path": str(path)},
        )
    suffix = path.suffix.lower()
    try:
        if suffix in {".yaml", ".yml"}:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        elif suffix == ".toml":
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        else:
            raise AppError(
                ErrorCode.E_UNSUPPORTED_FORMAT,
                f"Unsupported config format: {suffix}",
                hint="Use .yaml, .yml, or .toml",
            )
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Failed to parse config file: {path.name}",
            cause=exc,
        ) from exc
    if not isinstance(data, dict):
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Config root must be a mapping/object",
            context={"path": str(path)},
        )
    return RunConfig.from_mapping(data)
