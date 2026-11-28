"""Background removal for memes that are NOT on a greenscreen (rembg, a neural network that finds the foreground; runs on the CPU).

The result is stored, not re-computed: a *mask video* (grey, white = keep, black = remove) with the same length as the template file, at
reduced size and frame rate (a mask follows the subject; it does not need every frame). It lives in the library (asset kind `cutout_mask`)
and is linked to the template (`sources.cutout_asset_id`), so every project that uses this template reuses it. The composition uses the
mask exactly like the greenscreen key: the template's picture, with the mask as its opacity, over the chosen background.

rembg downloads its model once (4.6 MB fast, 44 MB better, 170 MB best) into ~/.rembg on first use, so the first run needs the internet.
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from pyro_factory.video.fetch import ffmpeg_exe

MODELS = {"fast": ("u2netp", "Fast (u2netp, 5 MB)"), "better": ("silueta", "Better (silueta, 44 MB)"),
          "best": ("isnet-general-use", "Best, slow (isnet, 170 MB)")}
DEFAULT_MODEL = "fast"
MASK_FPS = 15                 # masks per second at most
MASK_SIDE = 384               # longest side of the mask video

_sessions: dict[str, object] = {}
_lock = threading.Lock()


class CutoutError(Exception):
    pass


def unavailable() -> str:
    """Why background removal cannot run here ('' = it can)."""
    try:
        import rembg  # noqa: F401
    except ImportError:
        return "background removal needs rembg:  pip install rembg"
    except Exception as e:                                      # e.g. a broken onnxruntime / numba install
        return f"rembg cannot be loaded ({type(e).__name__}: {e})"
    return "" if ffmpeg_exe() else "background removal needs ffmpeg (pip install imageio-ffmpeg)"


def _session(model: str):
    name = MODELS[model][0]
    with _lock:
        if name not in _sessions:
            from rembg import new_session
            _sessions[name] = new_session(name)
        return _sessions[name]


def mask_frame(bgr: np.ndarray, model: str = DEFAULT_MODEL) -> np.ndarray:
    """Grey mask (uint8, same size as the picture): 255 = foreground."""
    from rembg import remove
    out = remove(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), session=_session(model), only_mask=True)
    return np.asarray(out, np.uint8)


def preview(video: Path, t: float, model: str = DEFAULT_MODEL) -> tuple[np.ndarray, np.ndarray]:
    """(frame, mask) of one moment, for judging the result before committing to the whole video."""
    cap = cv2.VideoCapture(str(video))
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
    finally:
        cap.release()
    if not ok:
        raise CutoutError("cannot read that frame")
    small = _shrink(frame, MASK_SIDE)
    return small, mask_frame(small, model)


def _shrink(img: np.ndarray, side: int) -> np.ndarray:
    big = max(img.shape[:2])
    return cv2.resize(img, None, fx=side / big, fy=side / big, interpolation=cv2.INTER_AREA) if big > side else img


def make_mask(video: Path, out: Path, model: str = DEFAULT_MODEL, progress: Callable[[int, int], None] = lambda *_: None,
              cancel: threading.Event | None = None) -> Path:
    """Run the background removal over the whole `video` and write the mask video to `out` (mp4, grey). `progress(done, total)`."""
    if reason := unavailable():
        raise CutoutError(reason)
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise CutoutError(f"cannot open {video.name}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, round(fps / MASK_FPS))
    total = max(1, (count + step - 1) // step)
    ok, first = cap.read()
    if not ok:
        raise CutoutError("the video has no frames")
    h, w = _shrink(first, MASK_SIDE).shape[:2]
    w, h = w - w % 2, h - h % 2                                       # even sizes for H.264
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.mp4")
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", f"{fps / step:.4f}", "-i", "-",
           "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuvj420p", "-movflags", "+faststart", str(part)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        done, i, frame = 0, 0, first
        while ok:
            if i % step == 0:
                if cancel is not None and cancel.is_set():
                    raise CutoutError("cancelled")
                small = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
                try:
                    proc.stdin.write(np.ascontiguousarray(mask_frame(small, model)).tobytes())
                except (BrokenPipeError, OSError):
                    break
                done += 1
                progress(done, total)
            i += 1
            ok, frame = cap.read()
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace").strip()
        if proc.wait() != 0 or not part.exists() or part.stat().st_size == 0:
            raise CutoutError(err.splitlines()[-1] if err else "ffmpeg failed")
        part.replace(out)
        return out
    except BaseException:
        proc.kill()
        proc.wait()
        part.unlink(missing_ok=True)
        raise
    finally:
        cap.release()
        proc.stderr.close()
        try:
            if not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
