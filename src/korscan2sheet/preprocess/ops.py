from __future__ import annotations

import math
from typing import Final

import cv2
import numpy as np
from PIL import Image

__all__ = [
    "MAX_DESKEW_ANGLE_DEG",
    "adaptive_binarize",
    "apply_clahe",
    "estimate_and_deskew",
    "to_grayscale",
]

MAX_DESKEW_ANGLE_DEG: Final = 15.0
_COARSE_ANGLE_STEP_DEG = 1.0
_FINE_ANGLE_STEP_DEG = 0.1
_MIN_DESKEW_ANGLE_DEG = 0.1
_MIN_CONTRAST = 8
_MIN_FOREGROUND_PIXELS = 20
_MIN_FOREGROUND_RATIO = 0.0002
_MAX_FOREGROUND_RATIO = 0.6
_MAX_SAMPLED_FOREGROUND_PIXELS = 60_000
_MIN_SCORE_IMPROVEMENT_RATIO = 0.003


def to_grayscale(image: Image.Image) -> Image.Image:
    """Convert any Pillow mode to 8-bit grayscale, compositing alpha over white."""
    if image.width <= 0 or image.height <= 0:
        return image.convert("L") if image.mode != "L" else image.copy()
    if image.mode == "L":
        return image.copy()

    # Transparent pixels must become white paper rather than black ink, otherwise
    # deskew/binarization would treat empty alpha regions as foreground.
    has_transparency = image.mode in {"RGBA", "LA", "PA"} or (
        image.mode == "P" and "transparency" in image.info
    )
    if has_transparency:
        rgba = image.convert("RGBA")
        try:
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            try:
                composed = Image.alpha_composite(background, rgba)
            finally:
                background.close()
        finally:
            rgba.close()
        try:
            return composed.convert("L")
        finally:
            composed.close()
    return image.convert("L")


def estimate_and_deskew(
    image: Image.Image,
    *,
    max_angle_deg: float = MAX_DESKEW_ANGLE_DEG,
) -> tuple[Image.Image, float]:
    """Estimate fine skew in ``[-15, +15]`` degrees and rotate it back to level.

    Returns ``(image, angle)`` where a positive ``angle`` is the counter-clockwise
    correction applied to the image. Uniform, blank, or structureless inputs are
    returned unchanged with ``0.0``.
    """
    limit = min(abs(float(max_angle_deg)), MAX_DESKEW_ANGLE_DEG)
    if limit <= 0.0 or image.width <= 0 or image.height <= 0:
        return image.copy(), 0.0

    gray = image if image.mode == "L" else to_grayscale(image)
    try:
        gray_array = np.asarray(gray, dtype=np.uint8)
        if gray_array.size == 0:
            return image.copy(), 0.0
        low = int(np.min(gray_array))
        high = int(np.max(gray_array))
        if high - low < _MIN_CONTRAST:
            return image.copy(), 0.0
        _, foreground = cv2.threshold(
            gray_array,
            0,
            255,
            cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU,
        )
    finally:
        if gray is not image:
            gray.close()

    ys, xs = np.nonzero(foreground)
    if ys.size < _MIN_FOREGROUND_PIXELS:
        return image.copy(), 0.0
    ratio = float(ys.size) / float(foreground.size)
    if ratio < _MIN_FOREGROUND_RATIO or ratio > _MAX_FOREGROUND_RATIO:
        return image.copy(), 0.0

    # Deterministic stride subsampling keeps the angle search fast on 300 DPI pages.
    if ys.size > _MAX_SAMPLED_FOREGROUND_PIXELS:
        stride = int(math.ceil(ys.size / _MAX_SAMPLED_FOREGROUND_PIXELS))
        ys = ys[::stride]
        xs = xs[::stride]

    xs_float = xs.astype(np.float64)
    ys_float = ys.astype(np.float64)

    def score(angle_deg: float) -> float:
        radians = math.radians(angle_deg)
        projected = -math.sin(radians) * xs_float + math.cos(radians) * ys_float
        bins = np.floor(projected).astype(np.int64)
        bins -= int(np.min(bins))
        counts = np.bincount(bins)
        return float(np.dot(counts, counts))

    base_score = score(0.0)
    coarse_angles = np.arange(
        -limit, limit + (_COARSE_ANGLE_STEP_DEG / 2.0), _COARSE_ANGLE_STEP_DEG
    )
    best_angle = 0.0
    best_score = base_score
    for candidate in coarse_angles:
        candidate_score = score(float(candidate))
        if candidate_score > best_score:
            best_angle = float(candidate)
            best_score = candidate_score

    fine_start = max(-limit, best_angle - _COARSE_ANGLE_STEP_DEG)
    fine_end = min(limit, best_angle + _COARSE_ANGLE_STEP_DEG)
    fine_angles = np.arange(
        fine_start, fine_end + (_FINE_ANGLE_STEP_DEG / 2.0), _FINE_ANGLE_STEP_DEG
    )
    for candidate in fine_angles:
        candidate_score = score(float(candidate))
        if candidate_score > best_score:
            best_angle = float(candidate)
            best_score = candidate_score

    best_angle = max(-limit, min(limit, round(best_angle, 2)))
    if abs(best_angle) < _MIN_DESKEW_ANGLE_DEG:
        return image.copy(), 0.0
    if base_score > 0.0 and (best_score - base_score) / base_score < _MIN_SCORE_IMPROVEMENT_RATIO:
        return image.copy(), 0.0

    return _rotate_on_white(image, best_angle), best_angle


def apply_clahe(
    image: Image.Image,
    *,
    clip_limit: float = 2.0,
    tile_grid_size: tuple[int, int] = (8, 8),
) -> Image.Image:
    """Apply Contrast Limited Adaptive Histogram Equalization to a grayscale image."""
    gray = to_grayscale(image)
    if gray.width <= 0 or gray.height <= 0:
        return gray
    if clip_limit <= 0.0 or tile_grid_size[0] <= 0 or tile_grid_size[1] <= 0:
        gray.close()
        raise ValueError("CLAHE clip_limit and tile_grid_size must be positive")
    try:
        array = np.asarray(gray, dtype=np.uint8)
        clahe = cv2.createCLAHE(
            clipLimit=float(clip_limit),
            tileGridSize=(int(tile_grid_size[0]), int(tile_grid_size[1])),
        )
        enhanced = clahe.apply(array)
        return Image.fromarray(enhanced)
    finally:
        gray.close()


def adaptive_binarize(
    image: Image.Image,
    *,
    block_size: int = 31,
    c: float = 11.0,
) -> Image.Image:
    """Binarize with a locally adaptive Gaussian threshold to suppress scan noise."""
    gray = to_grayscale(image)
    if gray.width <= 0 or gray.height <= 0:
        return gray
    try:
        array = np.asarray(gray, dtype=np.uint8)
        width, height = gray.size
        min_dimension = min(width, height)
        if min_dimension < 3:
            _, binary = cv2.threshold(array, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        else:
            block = max(3, int(block_size))
            if block % 2 == 0:
                block += 1
            largest_odd = min_dimension if min_dimension % 2 == 1 else min_dimension - 1
            block = min(block, largest_odd)
            binary = cv2.adaptiveThreshold(
                array,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY,
                block,
                float(c),
            )
        return Image.fromarray(binary)
    finally:
        gray.close()


def _rotate_on_white(image: Image.Image, angle_deg: float) -> Image.Image:
    working = image
    converted: Image.Image | None = None
    if image.mode not in {"L", "LA", "RGB", "RGBA"}:
        working = to_grayscale(image)
        converted = working
    try:
        return working.rotate(
            angle_deg,
            resample=Image.Resampling.BICUBIC,
            expand=False,
            fillcolor=_white_fill(working.mode),
        )
    finally:
        if converted is not None:
            converted.close()


def _white_fill(mode: str) -> int | tuple[int, ...]:
    if mode == "L":
        return 255
    if mode == "LA":
        return (255, 255)
    if mode == "RGB":
        return (255, 255, 255)
    if mode == "RGBA":
        return (255, 255, 255, 255)
    return 255
