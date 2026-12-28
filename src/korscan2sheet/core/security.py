from __future__ import annotations

from pathlib import Path
from typing import TypeVar, cast

from korscan2sheet.errors import AppError, ErrorCode

FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
DEFAULT_MAX_PIXELS = 40_000_000
SUPPORTED_INPUT_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".webp"}
)

_T = TypeVar("_T")


def escape_formula_cell(value: _T, safe_formulas: bool = True) -> _T:
    """Neutralize spreadsheet formula injection without changing numeric types.

    Negative int/float values are already numeric cells, so they must stay numeric
    instead of being prefixed into strings.
    """
    if safe_formulas and isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return cast(_T, "'" + value)
    return value


def validate_input_extension(path: str | Path) -> str:
    """Validate an input file suffix and return its normalized lowercase form."""
    suffix = Path(path).suffix.lower()
    if suffix not in SUPPORTED_INPUT_EXTENSIONS:
        raise AppError(
            ErrorCode.E_UNSUPPORTED_FORMAT,
            f"Unsupported input format: {suffix or '(none)'}",
            hint="Supported: PDF, PNG, JPG/JPEG, TIFF, BMP, WEBP",
            context={"suffix": suffix},
        )
    return suffix


def validate_pixel_limit(
    width: int,
    height: int,
    *,
    max_pixels: int = DEFAULT_MAX_PIXELS,
) -> int:
    """Reject images above the pixel budget to guard against decompression bombs.

    The M0 error contract has no dedicated pixel-limit code, so an oversized input
    is reported as a limit-exceeded input error (exit code 2).
    """
    if width <= 0 or height <= 0:
        raise AppError(
            ErrorCode.E_UNSUPPORTED_FORMAT,
            f"Invalid image dimensions: {width}x{height}",
            context={"width": width, "height": height},
        )
    if max_pixels <= 0:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "max_pixels must be a positive integer",
            context={"max_pixels": max_pixels},
        )
    pixels = width * height
    if pixels > max_pixels:
        raise AppError(
            ErrorCode.E_PAGE_LIMIT_EXCEEDED,
            f"Image exceeds pixel limit: {width}x{height} = {pixels} px > {max_pixels} px",
            hint="Downsample the input image or raise the pixel limit explicitly.",
            context={
                "width": width,
                "height": height,
                "pixels": pixels,
                "max_pixels": max_pixels,
            },
        )
    return pixels
