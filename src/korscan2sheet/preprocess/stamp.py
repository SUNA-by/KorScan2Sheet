from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

__all__ = ["suppress_red_stamp"]

# OpenCV HSV hue spans 0..179 and red wraps around both ends, so two ranges are needed.
_RED_HUE_LOW_MAX = 10
_RED_HUE_HIGH_MIN = 170
_RED_MIN_SATURATION = 50
_RED_MIN_VALUE = 40


def suppress_red_stamp(image: Image.Image) -> Image.Image:
    """Whiten red seal/stamp pixels in HSV space while preserving dark ink.

    Only strongly saturated reddish pixels are replaced with white (255). Black text
    and table rules have low saturation and therefore stay untouched.
    """
    if image.width <= 0 or image.height <= 0:
        return image.copy()
    if image.mode == "L":
        # There is no chroma information to isolate red ink from grayscale scans.
        return image.copy()

    rgb = _to_rgb_on_white(image)
    try:
        array = np.asarray(rgb, dtype=np.uint8)
        hsv = cv2.cvtColor(array, cv2.COLOR_RGB2HSV)
        low_sat = np.array([0, _RED_MIN_SATURATION, _RED_MIN_VALUE], dtype=np.uint8)
        low_high = np.array([_RED_HUE_LOW_MAX, 255, 255], dtype=np.uint8)
        high_low = np.array(
            [_RED_HUE_HIGH_MIN, _RED_MIN_SATURATION, _RED_MIN_VALUE], dtype=np.uint8
        )
        high_high = np.array([180, 255, 255], dtype=np.uint8)
        mask = cv2.bitwise_or(
            cv2.inRange(hsv, low_sat, low_high), cv2.inRange(hsv, high_low, high_high)
        )
        if not np.any(mask):
            return rgb.copy()
        suppressed = array.copy()
        suppressed[mask > 0] = 255
        return Image.fromarray(suppressed)
    finally:
        if rgb is not image:
            rgb.close()


def _to_rgb_on_white(image: Image.Image) -> Image.Image:
    if image.mode == "RGB":
        return image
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
            return composed.convert("RGB")
        finally:
            composed.close()
    return image.convert("RGB")
