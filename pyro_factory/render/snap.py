"""Snapping for dragging the meme, the background or a text in the 9:16 frame.

A box (x0, y0, x1, y1 as fractions of the frame) snaps by its left / centre / right edge to vertical guide lines and by its top / centre /
bottom edge to horizontal ones, when it comes within `THRESHOLD` of one. Returns the correction to add to the move and the guides that
are active (to draw them).
"""

from __future__ import annotations

THRESHOLD = 0.022
FRAME_X = (0.0, 0.5, 1.0)                       # frame edges and centre
FRAME_Y = (0.0, 1 / 3, 0.5, 2 / 3, 1.0)         # + rule-of-thirds lines
TEXT_X = (0.06, 0.5, 0.94)                      # text keeps a safe margin from the edges
TEXT_Y = (0.06, 1 / 3, 0.5, 2 / 3, 0.94)

Guide = tuple[str, float]                       # ("v", x) or ("h", y)


def _best(features: tuple[float, float, float], lines: tuple[float, ...], threshold: float) -> float | None:
    """Smallest correction that puts one feature on one line, or None if nothing is close enough."""
    found = [(abs(t - f), t - f) for f in features for t in lines if abs(t - f) <= threshold]
    return min(found)[1] if found else None


def snap_box(box: tuple[float, float, float, float], xs: tuple[float, ...], ys: tuple[float, ...],
             threshold: float = THRESHOLD) -> tuple[float, float, list[Guide]]:
    """(correction_x, correction_y, guides) for a box that is about to be placed where `box` says."""
    x0, y0, x1, y1 = box
    cx = _best((x0, (x0 + x1) / 2, x1), xs, threshold)
    cy = _best((y0, (y0 + y1) / 2, y1), ys, threshold)
    guides: list[Guide] = []
    if cx is not None:
        feats = (x0 + cx, (x0 + x1) / 2 + cx, x1 + cx)
        guides += [("v", t) for t in xs if any(abs(t - f) < 1e-6 for f in feats)]
    if cy is not None:
        feats = (y0 + cy, (y0 + y1) / 2 + cy, y1 + cy)
        guides += [("h", t) for t in ys if any(abs(t - f) < 1e-6 for f in feats)]
    return cx or 0.0, cy or 0.0, guides
