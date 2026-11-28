"""ffmpeg helpers for the library: length of a media file, cutting a section out of a video."""

from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path
from typing import Callable

from pyro_factory.video.fetch import ffmpeg_exe


class MediaError(Exception):
    pass


def duration(path: Path) -> float | None:
    """Length in seconds of a video or audio file (read from ffmpeg's header report), None when it cannot be read."""
    exe = ffmpeg_exe()
    if not exe:
        return None
    err = subprocess.run([exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    return round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 2) if m else None


def has_audio(path: Path) -> bool:
    exe = ffmpeg_exe()
    return bool(exe) and "Audio:" in subprocess.run([exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr


def trim(src: Path, dst: Path, start: float, end: float, progress: Callable[[float], None] = lambda _f: None,
         cancel: threading.Event | None = None) -> Path:
    """Cut [start, end] seconds out of `src` into `dst` (mp4, H.264 + AAC), frame-accurate (it re-encodes, CRF 17). `progress` gets 0..1."""
    exe = ffmpeg_exe()
    if not exe:
        raise MediaError("ffmpeg not found (pip install imageio-ffmpeg)")
    if end <= start:
        raise MediaError("the end of the section must be after its start")
    length = end - start
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-nostats", "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dst)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise MediaError("cancelled")
            if line.startswith("out_time_ms="):
                try:
                    progress(min(1.0, int(line.split("=")[1]) / 1e6 / length))
                except ValueError:
                    pass
        err = proc.stderr.read().strip()
        if proc.wait() != 0 or not dst.exists() or dst.stat().st_size == 0:
            raise MediaError(err.splitlines()[-1] if err else "ffmpeg failed")
        return dst
    except BaseException:
        proc.kill()
        proc.wait()
        dst.unlink(missing_ok=True)
        raise
    finally:
        proc.stdout.close()
        proc.stderr.close()
