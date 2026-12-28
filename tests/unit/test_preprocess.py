from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from korscan2sheet.preprocess.ops import (
    adaptive_binarize,
    apply_clahe,
    estimate_and_deskew,
    to_grayscale,
)
from korscan2sheet.preprocess.pipeline import PREPROCESS_PRESETS, preprocess_image
from korscan2sheet.preprocess.stamp import suppress_red_stamp


def _base_text_image() -> Image.Image:
    image = Image.new("L", (600, 400), 255)
    draw = ImageDraw.Draw(image)
    for row in range(6):
        y = 60 + row * 50
        for col in range(8):
            x = 50 + col * 60
            draw.rectangle((x, y, x + 40, y + 12), fill=0)
    return image


def _tilted_text_image(angle_deg: float) -> Image.Image:
    # Pillow's positive angle is counter-clockwise; the deskew correction is its inverse.
    return _base_text_image().rotate(
        angle_deg,
        resample=Image.Resampling.BICUBIC,
        expand=True,
        fillcolor=255,
    )


def _red_pixel_count(image: Image.Image) -> int:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    red = array[:, :, 0]
    green = array[:, :, 1]
    blue = array[:, :, 2]
    mask = (red > 120) & (red > green * 1.5) & (red > blue * 1.5) & (green < 180)
    return int(np.count_nonzero(mask))


def _black_pixel_count(image: Image.Image) -> int:
    array = np.asarray(image.convert("RGB"), dtype=np.int16)
    mask = (array[:, :, 0] < 60) & (array[:, :, 1] < 60) & (array[:, :, 2] < 60)
    return int(np.count_nonzero(mask))


def _stamped_image() -> Image.Image:
    image = Image.new("RGB", (320, 160), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    # Black text-like strokes on the left and a red seal on the right never overlap.
    for row in range(4):
        y = 25 + row * 25
        draw.rectangle((20, y, 170, y + 8), fill=(0, 0, 0))
    draw.rectangle((20, 120, 160, 124), fill=(0, 0, 0))
    draw.ellipse((215, 35, 295, 115), outline=(200, 25, 25), width=8)
    draw.line((230, 75, 280, 75), fill=(225, 95, 95), width=6)
    return image


def test_to_grayscale_handles_rgb_and_rgba_transparency() -> None:
    rgb = Image.new("RGB", (8, 8), (10, 20, 30))
    gray_rgb = to_grayscale(rgb)
    assert gray_rgb.mode == "L"
    assert gray_rgb.size == (8, 8)
    assert gray_rgb.getpixel((0, 0)) < 40

    transparent = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    gray_transparent = to_grayscale(transparent)
    assert gray_transparent.mode == "L"
    assert gray_transparent.getpixel((0, 0)) == 255

    grayscale = to_grayscale(gray_rgb)
    assert grayscale.mode == "L"
    assert grayscale is not gray_rgb
    assert grayscale.tobytes() == gray_rgb.tobytes()


@pytest.mark.parametrize(
    "image",
    [
        Image.new("L", (0, 0)),
        Image.new("L", (64, 64), 255),
        Image.new("L", (64, 64), 0),
        Image.new("RGB", (64, 64), (200, 200, 200)),
    ],
)
def test_estimate_and_deskew_returns_zero_for_empty_and_solid_images(image: Image.Image) -> None:
    result, angle = estimate_and_deskew(image)

    assert angle == 0.0
    assert result.size == image.size
    assert result.mode == image.mode
    assert result.tobytes() == image.tobytes()


@pytest.mark.parametrize("input_rotation_deg", [-4.0, 4.0, -7.0, 2.5])
def test_estimate_and_deskew_detects_artificial_skew(input_rotation_deg: float) -> None:
    tilted = _tilted_text_image(input_rotation_deg)

    deskewed, angle = estimate_and_deskew(tilted)

    assert deskewed.size == tilted.size
    assert deskewed.mode == tilted.mode
    assert abs(angle - (-input_rotation_deg)) <= 0.6
    # A second pass on the corrected image should be essentially level.
    _, residual = estimate_and_deskew(deskewed)
    assert abs(residual) <= 0.4


def test_suppress_red_stamp_reduces_red_and_preserves_black_pixels() -> None:
    image = _stamped_image()
    red_before = _red_pixel_count(image)
    black_before = _black_pixel_count(image)
    assert red_before > 500
    assert black_before > 500

    suppressed = suppress_red_stamp(image)

    assert suppressed.mode == "RGB"
    assert suppressed.size == image.size
    assert _red_pixel_count(suppressed) < red_before * 0.05
    assert _red_pixel_count(suppressed) == 0
    assert _black_pixel_count(suppressed) == black_before
    # Source image must not be mutated in place.
    assert _red_pixel_count(image) == red_before


def test_suppress_red_stamp_leaves_grayscale_input_unchanged() -> None:
    gray = Image.new("L", (16, 16), 128)
    suppressed = suppress_red_stamp(gray)
    assert suppressed.mode == "L"
    assert suppressed.tobytes() == gray.tobytes()


def test_preprocess_presets_report_expected_applied_ops() -> None:
    image = _base_text_image()
    expected_ops = {
        "none": [],
        "fast": ["to_grayscale", "estimate_and_deskew"],
        "scan_clean": [
            "to_grayscale",
            "estimate_and_deskew",
            "apply_clahe",
            "adaptive_binarize",
        ],
        "heavy_stamp": [
            "suppress_red_stamp",
            "to_grayscale",
            "estimate_and_deskew",
            "apply_clahe",
            "adaptive_binarize",
        ],
    }
    assert PREPROCESS_PRESETS == ("none", "fast", "scan_clean", "heavy_stamp")

    for preset, ops in expected_ops.items():
        result = preprocess_image(image, preset)
        try:
            assert result.applied_ops == ops
            assert result.image.size == image.size
            assert result.image is not image
            if preset == "none":
                assert result.deskew_angle_deg == 0.0
                assert result.image.tobytes() == image.tobytes()
            else:
                assert result.image.mode == "L"
            if preset in {"scan_clean", "heavy_stamp"}:
                values = set(np.unique(np.asarray(result.image)).tolist())
                assert values <= {0, 255}
        finally:
            result.image.close()


def test_heavy_stamp_preset_suppresses_red_pixels() -> None:
    stamped = _stamped_image()
    assert _red_pixel_count(stamped) > 500

    result = preprocess_image(stamped, "heavy_stamp")

    try:
        assert result.applied_ops[0] == "suppress_red_stamp"
        assert _red_pixel_count(result.image) == 0
        assert result.image.mode == "L"
    finally:
        result.image.close()


def test_suppress_stamp_flag_is_applied_for_other_presets() -> None:
    stamped = _stamped_image()

    result = preprocess_image(stamped, "none", suppress_stamp=True)

    try:
        assert result.applied_ops == ["suppress_red_stamp"]
        assert result.deskew_angle_deg == 0.0
        assert _red_pixel_count(result.image) == 0
    finally:
        result.image.close()


def test_clahe_and_adaptive_binarize_handle_empty_images_without_crashing() -> None:
    empty = Image.new("L", (0, 0))
    assert apply_clahe(empty).size == (0, 0)
    assert adaptive_binarize(empty).size == (0, 0)

    solid = Image.new("L", (64, 64), 255)
    enhanced = apply_clahe(solid)
    binarized = adaptive_binarize(solid)
    assert enhanced.mode == "L" and enhanced.size == (64, 64)
    assert binarized.mode == "L" and binarized.size == (64, 64)


def test_preprocess_rejects_unknown_preset() -> None:
    with pytest.raises(ValueError):
        preprocess_image(Image.new("L", (8, 8), 255), "unknown")  # type: ignore[arg-type]
