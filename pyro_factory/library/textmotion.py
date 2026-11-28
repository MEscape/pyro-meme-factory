"""How did the ORIGINAL text move? The analysis keeps one position per text (and, for text it saw moving, its path), but a Pyro video that was
analysed before that existed - or text that was only read once or twice while sliding - has no path. `measure()` looks at the Pyro video again (it is
streamed, never stored): OCR on a few frames per second inside the time the text is shown, the box that reads like the text is the text, and its
centre over time is the path. Used for "move like the original".
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from pyro_factory.video.ocr import _ratio, boxes_to_blocks, squash

SIDE = 640                      # frames are read at this size (the text of a meme is big)
MATCH = 0.6                     # how much of the text has to be read
MAX_READS = 40                  # about this many frames are read per text (OCR needs ~0.7 s each)
MOVE = 0.03                     # less than 3 % of the frame = it did not move


class MotionError(Exception):
    pass


def measure(source: str | Path, text: str, start: float, end: float, engine, fps: float = 5.0,
            progress: Callable[[int, int], None] = lambda *_: None, cancel: threading.Event | None = None) -> list[list[float]]:
    """[[seconds since `start`, cx, cy], ...] of the text between `start` and `end` (seconds of the Pyro video); [] if it did not move
    (or could not be found often enough to say). cx / cy are fractions of the frame."""
    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        raise MotionError("the video cannot be opened")
    key = squash(text)
    fps = min(fps, max(1.5, MAX_READS / max(0.5, end - start)))      # a long text is read less often: the wait stays about the same
    try:
        step, found, total = 1.0 / fps, [], max(1, int((end - start) * fps) + 1)
        for i in range(total):
            if cancel is not None and cancel.is_set():
                raise MotionError("cancelled")
            t = start + i * step
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = cap.read()
            if not ok:
                break
            big = max(frame.shape[:2])
            small = cv2.resize(frame, None, fx=SIDE / big, fy=SIDE / big, interpolation=cv2.INTER_AREA) if big > SIDE else frame
            boxes, W, H, img = engine.read_frame(small)
            best, best_r = None, 0.0
            for blk in boxes_to_blocks(boxes, W, H, img):
                r = _ratio(squash(blk.text), key)
                if r > best_r:
                    best, best_r = blk, r
            if best is not None and best_r >= MATCH:
                found.append((t - start, best.cx, best.cy))
            progress(i + 1, total)
    finally:
        cap.release()
    if len(found) < 3:
        return []
    xs = np.array([f[1] for f in found])
    ys = np.array([f[2] for f in found])
    if max(xs.max() - xs.min(), ys.max() - ys.min()) <= MOVE:
        return []
    k = np.ones(3) / 3                                          # a little smoothing: single misreads must not make the text jump
    xs, ys = np.convolve(np.pad(xs, 1, mode="edge"), k, "valid"), np.convolve(np.pad(ys, 1, mode="edge"), k, "valid")
    return [[round(f[0], 2), round(float(x), 3), round(float(y), 3)] for f, x, y in zip(found, xs, ys)]
