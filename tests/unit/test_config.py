from __future__ import annotations

from pathlib import Path

import pytest

from korscan2sheet.config import RunConfig, load_config_file
from korscan2sheet.errors import AppError, ErrorCode


def test_run_config_defaults() -> None:
    cfg = RunConfig()
    assert cfg.engine == "mock"
    assert cfg.dpi == 300
    assert cfg.safe_formulas is True
    assert cfg.sheet_mode == "per_table"


def test_run_config_validation_error() -> None:
    with pytest.raises(AppError) as exc:
        RunConfig.from_mapping({"dpi": 1})
    assert exc.value.code == ErrorCode.E_INVALID_OPTION


def test_load_config_file_yaml(tmp_path: Path) -> None:
    p = tmp_path / "cfg.yaml"
    p.write_text("engine: mock\ndpi: 200\n", encoding="utf-8")
    cfg = load_config_file(p)
    assert cfg.engine == "mock"
    assert cfg.dpi == 200


def test_load_config_file_missing(tmp_path: Path) -> None:
    with pytest.raises(AppError) as exc:
        load_config_file(tmp_path / "nope.yaml")
    assert exc.value.code == ErrorCode.E_INPUT_NOT_FOUND
