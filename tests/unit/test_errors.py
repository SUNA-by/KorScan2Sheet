from __future__ import annotations

from korscan2sheet.errors import AppError, ErrorCode, ExitCode, exit_code_for


def test_exit_code_mapping() -> None:
    assert exit_code_for(ErrorCode.E_INPUT_NOT_FOUND) == ExitCode.INPUT_ERROR
    assert exit_code_for(ErrorCode.E_OUTPUT_LOCKED) == ExitCode.CONVERSION_ERROR
    assert exit_code_for(ErrorCode.E_ENGINE_MISSING) == ExitCode.ENVIRONMENT_ERROR
    assert exit_code_for(ErrorCode.E_CANCELLED) == ExitCode.CANCELLED


def test_app_error_to_dict() -> None:
    err = AppError(
        ErrorCode.E_INVALID_OPTION,
        "bad option",
        hint="check --dpi",
        context={"dpi": 1},
    )
    d = err.to_dict()
    assert d["code"] == "E_INVALID_OPTION"
    assert d["exit_code"] == 2
    assert d["context"]["dpi"] == 1
