"""Letting a text follow something in the meme (a hand, a person, a moving object).

* `candidates()` proposes what could be followed at one moment, best guess first: the cut-out subject (greenscreen or stored background removal), the
  upper part of it ("head"), and the part that moves most. These are guesses from the picture itself (no object recognition model), so they are
  labelled "probably"; you choose, or draw your own region.
* `track_object()` follows the chosen region through the part of the video where the text is shown: optical flow (Lucas-Kanade) of the region's own
  corner points, forwards and backwards from the moment you chose it. The result is a list of (time, x, y) with x / y as fractions of the template
  picture, stored per text; the text keeps the offset it had at that moment relative to the object.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from pyro_factory.render.compose import Reader, chroma_key

SIDE = 320                         # frames are analysed at this size
TRACK_FPS = 15


class TrackError(Exception):
    pass


@dataclass
class Candidate:
    label: str
    bbox: tuple[float, float, float, float]      # x0, y0, x1, y1 as fractions of the template picture
    score: float


def _small(frame: np.ndarray) -> np.ndarray:
    big = max(frame.shape[:2])
    return cv2.resize(frame, None, fx=SIDE / big, fy=SIDE / big, interpolation=cv2.INTER_AREA) if big > SIDE else frame


def _components(mask: np.ndarray, min_area: float) -> list[tuple[float, tuple[float, float, float, float]]]:
    """(area fraction, bbox fractions) of the connected regions of a boolean mask, largest first."""
    h, w = mask.shape
    n, _lab, stats, _c = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if area / (w * h) >= min_area:
            out.append((float(area / (w * h)), (float(x / w), float(y / h), float((x + bw) / w), float((y + bh) / h))))
    return sorted(out, reverse=True)


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def candidates(template: Path, t: float, mask: Path | None = None, greenscreen: bool = False) -> list[Candidate]:
    """What could be followed at template time `t`, most likely first."""
    reader = Reader(template)
    masks = Reader(mask) if mask else None
    try:
        frame = _small(reader.frame(t))
        before, after = _small(reader.frame(max(0.0, t - 0.25))), _small(reader.frame(t + 0.25))
        h, w = frame.shape[:2]
        subject = None
        if masks is not None:
            m = masks.frame(t)
            subject = cv2.resize(m if m.ndim == 2 else m[:, :, 0], (w, h)) > 128
        elif greenscreen:
            subject = chroma_key(frame)[0] > 128
        found: list[Candidate] = []
        if subject is not None and subject.mean() > 0.01:
            parts = _components(subject, 0.01)
            if parts:
                area, (x0, y0, x1, y1) = parts[0]
                found.append(Candidate("Main subject (the person or thing that is cut out)", (x0, y0, x1, y1), 0.9))
                top = subject[:, :].copy()
                top[int(y0 * h + (y1 - y0) * h * 0.3):, :] = False                    # the upper third of the subject
                for _a, bb in _components(top, 0.002)[:1]:
                    found.append(Candidate("Head / top of the subject (probably)", bb, 0.7))
        diff = cv2.GaussianBlur(cv2.absdiff(cv2.cvtColor(before, cv2.COLOR_BGR2GRAY), cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)), (9, 9), 0)
        moving = cv2.morphologyEx((diff > 18).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)) > 0
        for area, bb in _components(moving, 0.004)[:3]:
            found.append(Candidate("Moving part (probably a hand or something being moved)" if area < 0.12 else "Everything that moves", bb,
                                   min(0.8, 0.35 + 3 * area)))
        found.append(Candidate("Centre of the picture", (0.3, 0.3, 0.7, 0.7), 0.1))
    finally:
        reader.close()
        if masks:
            masks.close()
    kept: list[Candidate] = []
    for c in sorted(found, key=lambda c: -c.score):
        if all(_iou(c.bbox, k.bbox) < 0.6 for k in kept):
            kept.append(c)
    return kept


def _features(gray: np.ndarray, box_px: tuple[int, int, int, int]) -> np.ndarray | None:
    x0, y0, x1, y1 = box_px
    mask = np.zeros_like(gray)
    mask[max(0, y0):max(1, y1), max(0, x0):max(1, x1)] = 255
    pts = cv2.goodFeaturesToTrack(gray, maxCorners=80, qualityLevel=0.01, minDistance=4, mask=mask)
    return pts


def track_object(template: Path, bbox: tuple[float, float, float, float], t_ref: float, t_from: float, t_to: float,
                 progress: Callable[[int, int], None] = lambda *_: None, cancel: threading.Event | None = None) -> list[list[float]]:
    """[[t, x, y], ...] of the centre of `bbox` (fractions) at TRACK_FPS between t_from and t_to (template time), chosen at t_ref."""
    reader = Reader(template)
    cap = cv2.VideoCapture(str(template))
    reader.close()
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        t_to = min(t_to, count / fps) if count else t_to
        step, grid = 1.0 / TRACK_FPS, []
        cap.set(cv2.CAP_PROP_POS_MSEC, t_from * 1000)
        next_t, gray, times = t_from, [], []
        total = max(1, int((t_to - t_from) * TRACK_FPS) + 1)
        while True:
            pos = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            ok, frame = cap.read()
            if not ok or pos > t_to + step:
                break
            if pos + 1e-3 >= next_t:
                gray.append(cv2.cvtColor(_small(frame), cv2.COLOR_BGR2GRAY))
                times.append(pos)
                next_t += step
                progress(len(gray), total)
            if cancel is not None and cancel.is_set():
                raise TrackError("cancelled")
        if len(gray) < 2:
            raise TrackError("the video is too short to follow anything")
        h, w = gray[0].shape
        i0 = int(np.argmin([abs(t - t_ref) for t in times]))
        box = (int(bbox[0] * w), int(bbox[1] * h), int(bbox[2] * w), int(bbox[3] * h))
        size = (max(6, box[2] - box[0]), max(6, box[3] - box[1]))
        start = np.array([(box[0] + box[2]) / 2, (box[1] + box[3]) / 2], np.float32)

        def run(order: list[int]) -> dict[int, np.ndarray]:
            centre = start.copy()
            pts = _features(gray[order[0]], box)
            out = {order[0]: centre.copy()}
            for a, b in zip(order, order[1:]):
                if pts is not None and len(pts) >= 4:
                    nxt, st, _e = cv2.calcOpticalFlowPyrLK(gray[a], gray[b], pts, None, winSize=(21, 21), maxLevel=3)
                    good = st.ravel() == 1
                    if good.sum() >= 4:
                        move = nxt[good] - pts[good]
                        med = np.median(move.reshape(-1, 2), axis=0)
                        inl = np.linalg.norm(move.reshape(-1, 2) - med, axis=1) < 6
                        if inl.sum() >= 3:
                            centre = centre + np.median(move.reshape(-1, 2)[inl], axis=0)
                            pts = nxt[good][inl]
                        else:
                            pts = None
                    else:
                        pts = None
                if pts is None or len(pts) < 12:                  # lost or thin: take new corner points around where the object is now
                    cx, cy = int(centre[0]), int(centre[1])
                    pts = _features(gray[b], (cx - size[0] // 2, cy - size[1] // 2, cx + size[0] // 2, cy + size[1] // 2))
                out[b] = centre.copy()
            return out

        forward = run(list(range(i0, len(gray))))
        backward = run(list(range(i0, -1, -1)))
        pos = {**backward, **forward}
        return [[round(times[i], 3), round(float(np.clip(pos[i][0] / w, -0.5, 1.5)), 4), round(float(np.clip(pos[i][1] / h, -0.5, 1.5)), 4)]
                for i in sorted(pos)]
    finally:
        cap.release()
