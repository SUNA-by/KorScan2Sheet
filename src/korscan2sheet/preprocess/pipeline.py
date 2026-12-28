from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from PIL import Image

from korscan2sheet.preprocess.ops import (
    adaptive_binarize,
    apply_clahe,
    estimate_and_deskew,
    to_grayscale,
)
from korscan2sheet.preprocess.stamp import suppress_red_stamp

__all__ = [
    "PREPROCESS_PRESETS",
    "PreprocessPreset",
    "PreprocessResult",
    "apply_preprocess",
    "preprocess_image",
]

PreprocessPreset = Literal["none", "fast", "scan_clean", "heavy_stamp"]
PREPROCESS_PRESETS: tuple[PreprocessPreset, ...] = ("none", "fast", "scan_clean", "heavy_stamp")


@dataclass(frozen=True)
class PreprocessResult:
    """Preprocessed page image plus the rotation actually applied to it."""

    image: Image.Image
    deskew_angle_deg: float
    applied_ops: list[str]


def preprocess_image(
    image: Image.Image,
    preset: PreprocessPreset = "scan_clean",
    *,
    suppress_stamp: bool = False,
) -> PreprocessResult:
    """Run the selected preprocessing preset and return a self-owned image.

    The returned image is always a new object, so callers can close it independently
    of the page bitmap they passed in. Intermediate buffers are closed as soon as the
    next operation has consumed them.
    """
    if preset not in PREPROCESS_PRESETS:
        raise ValueError(f"Unsupported preprocess preset: {preset!r}")

    applied_ops: list[str] = []
    current = image
    owned = False
    deskew_angle_deg = 0.0

    def replace(next_image: Image.Image, op_name: str) -> None:
        nonlocal current, owned
        if owned:
            current.close()
        current = next_image
        owned = True
        applied_ops.append(op_name)

    try:
        if suppress_stamp or preset == "heavy_stamp":
            replace(suppress_red_stamp(current), "suppress_red_stamp")

        if preset in {"fast", "scan_clean", "heavy_stamp"}:
            replace(to_grayscale(current), "to_grayscale")
            deskewed, deskew_angle_deg = estimate_and_deskew(current)
            replace(deskewed, "estimate_and_deskew")
            if preset in {"scan_clean", "heavy_stamp"}:
                replace(apply_clahe(current), "apply_clahe")
                replace(adaptive_binarize(current), "adaptive_binarize")

        if not owned:
            current = image.copy()
            owned = True
        return PreprocessResult(
            image=current,
            deskew_angle_deg=float(deskew_angle_deg),
            applied_ops=applied_ops,
        )
    except Exception:
        if owned:
            current.close()
        raise


apply_preprocess = preprocess_image
