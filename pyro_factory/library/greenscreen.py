"""Greenscreen SUGGESTION (never a decision): share of strongly green pixels in evenly spaced frames of the template video."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from pyro_factory.library.assets import frames_at


def green_fraction(frame: np.ndarray) -> float:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return float(((h >= 40) & (h <= 85) & (s >= 110) & (v >= 70)).mean())      # OpenCV hue 0-179: 40-85 = green


def suggest(path: Path, frames: int = 8, min_fraction: float = 0.2) -> tuple[bool, float]:
    """(suggested, median green fraction). Median over frames so one green scene does not trigger it."""
    fr = frames_at(path, frames)
    if not fr:
        return False, 0.0
    med = float(np.median([green_fraction(f) for _t, f in fr]))
    return med >= min_fraction, round(med, 3)
