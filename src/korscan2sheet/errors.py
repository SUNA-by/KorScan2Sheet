from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Any


class ExitCode(IntEnum):
    SUCCESS = 0
    INPUT_ERROR = 2
    CONVERSION_ERROR = 3
    ENVIRONMENT_ERROR = 4
    CANCELLED = 130


class ErrorCode(StrEnum):
    # Input/usage
    E_INPUT_NOT_FOUND = "E_INPUT_NOT_FOUND"
    E_UNSUPPORTED_FORMAT = "E_UNSUPPORTED_FORMAT"
    E_PDF_ENCRYPTED = "E_PDF_ENCRYPTED"
    E_PDF_CORRUPT = "E_PDF_CORRUPT"
    E_INVALID_OPTION = "E_INVALID_OPTION"
    E_PAGE_LIMIT_EXCEEDED = "E_PAGE_LIMIT_EXCEEDED"

    # Conversion/output/quality
    E_EMPTY_OUTPUT = "E_EMPTY_OUTPUT"
    E_ENGINE_RUNTIME = "E_ENGINE_RUNTIME"
    E_OUTPUT_LOCKED = "E_OUTPUT_LOCKED"
    E_QUALITY_GATE = "E_QUALITY_GATE"
    E_SCHEMA_INVALID = "E_SCHEMA_INVALID"

    # Environment/dependency/model
    E_ENGINE_MISSING = "E_ENGINE_MISSING"
    E_MODEL_MISSING = "E_MODEL_MISSING"
    E_MODEL_CHECKSUM = "E_MODEL_CHECKSUM"
    E_DISK_PERMISSION = "E_DISK_PERMISSION"

    # User/cancel
    E_CANCELLED = "E_CANCELLED"


_ERROR_CODE_TO_EXIT_CODE: dict[ErrorCode, ExitCode] = {
    ErrorCode.E_INPUT_NOT_FOUND: ExitCode.INPUT_ERROR,
    ErrorCode.E_UNSUPPORTED_FORMAT: ExitCode.INPUT_ERROR,
    ErrorCode.E_PDF_ENCRYPTED: ExitCode.INPUT_ERROR,
    ErrorCode.E_PDF_CORRUPT: ExitCode.INPUT_ERROR,
    ErrorCode.E_INVALID_OPTION: ExitCode.INPUT_ERROR,
    ErrorCode.E_PAGE_LIMIT_EXCEEDED: ExitCode.INPUT_ERROR,
    ErrorCode.E_EMPTY_OUTPUT: ExitCode.CONVERSION_ERROR,
    ErrorCode.E_ENGINE_RUNTIME: ExitCode.CONVERSION_ERROR,
    ErrorCode.E_OUTPUT_LOCKED: ExitCode.CONVERSION_ERROR,
    ErrorCode.E_QUALITY_GATE: ExitCode.CONVERSION_ERROR,
    ErrorCode.E_SCHEMA_INVALID: ExitCode.CONVERSION_ERROR,
    ErrorCode.E_ENGINE_MISSING: ExitCode.ENVIRONMENT_ERROR,
    ErrorCode.E_MODEL_MISSING: ExitCode.ENVIRONMENT_ERROR,
    ErrorCode.E_MODEL_CHECKSUM: ExitCode.ENVIRONMENT_ERROR,
    ErrorCode.E_DISK_PERMISSION: ExitCode.ENVIRONMENT_ERROR,
    ErrorCode.E_CANCELLED: ExitCode.CANCELLED,
}


def exit_code_for(error_code: ErrorCode) -> ExitCode:
    return _ERROR_CODE_TO_EXIT_CODE[error_code]


class AppError(Exception):
    """Typed application error carrying a stable code and exit code."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        hint: str | None = None,
        context: dict[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.context = context or {}
        self.exit_code = exit_code_for(code)
        self.__cause__ = cause

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "message": self.message,
            "hint": self.hint,
            "context": self.context,
            "exit_code": int(self.exit_code),
        }

    def __str__(self) -> str:
        base = f"[{self.code.value}] {self.message}"
        if self.hint:
            return f"{base} (hint: {self.hint})"
        return base
