"""Adaptive frame sampling.

One sequential decode pass:
* every frame at ~8 fps is compared (tiny grayscale, mean abs difference) -> scene cuts, even sub-second flashes;
* a regular probe grid (default every 0.5 s, widened for long videos) is written as JPEG into the temp workspace;
* each cut also gets its own probe frame.
OCR later runs on a *subset* of the probes (see temporal_ocr), so cost scales with how much actually changes.
Everything here lives in the workspace and is deleted with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


class VideoError(Exception):
    pass


@dataclass
class Probe:
    idx: int
    t: float
    path: Path
    sig: np.ndarray                    # tiny gray image, for static-frame detection
    is_cut: bool = False
    bands: np.ndarray | None = None    # edge density per horizontal band: cheap 'is there text here?' signal


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    fps: float
    frames: int
    cuts: list[float] = field(default_factory=list)


def _sig(frame: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (48, 84), interpolation=cv2.INTER_AREA).astype(np.int16)


BANDS = 16


def edge_bands(frame: np.ndarray) -> np.ndarray:
    """Share of strong-edge pixels in each of BANDS horizontal stripes of a downscaled frame. Text (thin high-contrast
    strokes) raises a stripe's density sharply; slow background motion does not."""
    g = cv2.cvtColor(cv2.resize(frame, (180, max(32, int(180 * frame.shape[0] / frame.shape[1]))), interpolation=cv2.INTER_AREA),
                     cv2.COLOR_BGR2GRAY)
    grad = cv2.morphologyEx(g, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    m = (grad > 70).astype(np.float32)
    return np.array([s.mean() for s in np.array_split(m, BANDS, axis=0)], dtype=np.float32)


def text_trigger_indices(probes: list["Probe"], jump: float, limit: int = 6) -> list[int]:
    """Probes whose edge density in some stripe is an ISOLATED spike (higher than both neighbours, or than the outer
    neighbours of a 2-probe pair): text that appeared briefly between the regular OCR samples. Heuristic with a hard
    cap on extra OCR calls. Verified on a synthetic 0.7 s flash only; on busy real footage (dancing cut-outs) it also
    fires on motion, which is why the threshold is high and `limit` small. Recall for brief real overlays is UNPROVEN."""
    n = len(probes)
    B = [p.bands for p in probes]
    scored = []
    for i in range(n):
        if B[i] is None:
            continue
        prev, nxt = (B[i - 1] if i > 0 else B[i]), (B[i + 1] if i < n - 1 else B[i])
        d = float(np.max(B[i] - np.maximum(prev, nxt)))
        if 1 < i < n - 2 and B[i + 1] is not None:
            d = max(d, float(np.max(np.minimum(B[i], B[i + 1]) - np.maximum(B[i - 2], B[i + 2]))))
        if d >= jump:
            scored.append((d, i))
    scored.sort(reverse=True)
    return sorted(i for _, i in scored[:limit])


def probe_video(video: Path, workdir: Path, fcfg: dict) -> tuple[VideoInfo, list[Probe]]:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise VideoError("OpenCV could not open the video")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if not (1 <= fps <= 240):
            fps = 30.0
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        duration = n / fps if n > 0 else 0.0
        interval = fcfg["probe_interval_sec"]
        if duration and duration / interval > fcfg["max_probe_frames"]:
            interval = duration / fcfg["max_probe_frames"]
        step = max(1, round(fps * interval))
        mini = max(1, round(fps / 8))
        frames_dir = workdir / "frames"
        frames_dir.mkdir(exist_ok=True)
        q, side = fcfg["jpeg_quality"], fcfg["max_side"]
        probes: list[Probe] = []
        cuts: list[float] = []
        prev_sig: np.ndarray | None = None
        last_probe_i = -10 ** 9
        i = 0
        while True:
            if not cap.grab():
                break
            on_grid, on_mini = i % step == 0, i % mini == 0
            if on_grid or on_mini:
                ok, frame = cap.retrieve()
                if not ok or frame is None:
                    i += 1
                    continue
                sig = _sig(frame)
                diff = float(np.abs(sig - prev_sig).mean()) if prev_sig is not None else 0.0
                is_cut = diff >= fcfg["scene_cut_threshold"]
                if is_cut:
                    cuts.append(i / fps)
                if on_grid or (is_cut and i - last_probe_i >= max(2, mini)):
                    big = max(frame.shape[:2])
                    img = frame if big <= side else cv2.resize(frame, None, fx=side / big, fy=side / big, interpolation=cv2.INTER_AREA)
                    p = frames_dir / f"f{len(probes):04d}.jpg"
                    cv2.imwrite(str(p), img, [cv2.IMWRITE_JPEG_QUALITY, q])
                    probes.append(Probe(len(probes), i / fps, p, sig, is_cut, edge_bands(img)))
                    last_probe_i = i
                prev_sig = sig
            i += 1
        if not probes:
            raise VideoError("no frames could be decoded")
        if not duration:
            duration = i / fps
        # probes appended for cuts can interleave with the grid: keep time order and renumber
        probes.sort(key=lambda p: p.t)
        for k, p in enumerate(probes):
            p.idx = k
        return VideoInfo(duration, w, h, fps, i, cuts), probes
    finally:
        cap.release()


def baseline_indices(probes: list[Probe], stride: int) -> list[int]:
    """Probes OCR'd in the first pass: every Nth, first, last, and every scene-cut frame (plus the one before it)."""
    n = len(probes)
    keep = {0, n - 1}
    keep.update(range(0, n, max(1, stride)))
    for p in probes:
        if p.is_cut:
            keep.add(p.idx)
            if p.idx > 0:
                keep.add(p.idx - 1)
    return sorted(keep)


def fingerprints(probes: list[Probe], count: int) -> list[tuple[int, float, str]]:
    """Perceptual hashes of `count` evenly spaced probe frames, for re-upload detection."""
    import imagehash
    from PIL import Image
    if not probes:
        return []
    picks = sorted({probes[min(len(probes) - 1, round(k * (len(probes) - 1) / max(1, count - 1)))].idx for k in range(count)})
    out = []
    for k, idx in enumerate(picks):
        with Image.open(probes[idx].path) as im:
            out.append((k, probes[idx].t, str(imagehash.phash(im))))
    return out


def hamming_hex(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")
