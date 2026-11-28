"""Temporary video acquisition. The original video is NEVER stored permanently.

* Workspace: a private temp directory that is removed in `finally` (exceptions, Ctrl+C, SystemExit from SIGTERM).
* sweep_stale(): at start-up removes work directories left behind by a hard kill (SIGKILL / power loss).
* download(): public yt-dlp access only (no login, no cookies, no bypass), size/duration limited.
"""

from __future__ import annotations

import logging
import shutil
import sys
import tempfile
import time
from pathlib import Path

log = logging.getLogger("pyro_factory")
PREFIX = "pyro_"


class AcquireError(Exception):
    """The video could not be fetched (private, removed, geo-blocked, too large, network...)."""


class NoVideo(AcquireError):
    """The post has no video at all (TikTok photo slideshow), so retrying another way is pointless."""


def work_root(cfg: dict) -> Path:
    p = cfg["paths"].get("temp") or ""
    root = Path(p) if p else Path(tempfile.gettempdir()) / "pyro_factory_work"
    root.mkdir(parents=True, exist_ok=True)
    return root


def sweep_stale(cfg: dict, max_age_sec: float = 0, prefix: str = PREFIX) -> int:
    """Delete leftover work dirs. max_age_sec=0 removes all (safe: the single-instance lock guarantees no other run)."""
    root, n = work_root(cfg), 0
    for d in root.glob(prefix + "*"):
        try:
            if max_age_sec and time.time() - d.stat().st_mtime < max_age_sec:
                continue
            shutil.rmtree(d, ignore_errors=True)
            n += 1
        except OSError:
            pass
    if n:
        log.info("Removed %d stale temporary work dir(s).", n)
    return n


class Workspace:
    """with Workspace(cfg) as ws: ws.path ... -- directory is gone afterwards, whatever happens inside."""

    def __init__(self, cfg: dict, prefix: str = PREFIX) -> None:
        self.cfg, self.prefix, self.path = cfg, prefix, None

    def __enter__(self) -> "Workspace":
        self.path = Path(tempfile.mkdtemp(prefix=self.prefix, dir=work_root(self.cfg)))
        return self

    def __exit__(self, *exc) -> bool:
        self.cleanup()
        return False                                 # never swallow the exception

    def cleanup(self) -> None:
        if self.path and self.path.exists():
            shutil.rmtree(self.path, ignore_errors=True)
            if self.path.exists():                   # Windows/NTFS may hold a handle briefly
                time.sleep(0.3)
                shutil.rmtree(self.path, ignore_errors=True)
            if self.path.exists():
                log.error("Could not remove temp dir %s", self.path)
        self.path = None


def ffmpeg_exe() -> str | None:
    """System ffmpeg, else the one shipped by the pip package `imageio-ffmpeg`."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def tool_options() -> dict:
    """yt-dlp options for the helper tools it needs: ffmpeg (merging video + audio) and a JavaScript runtime (YouTube's player code).
    System tools win; the pip packages `imageio-ffmpeg` and `deno` (requirements.txt) are the fallback, found next to this Python
    even when the virtual environment is not activated. Missing tools only reduce quality (e.g. no audio on YouTube)."""
    opts: dict = {}
    ffmpeg = ffmpeg_exe()
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    scripts = Path(sys.executable).parent
    for name in ("deno", "node", "bun"):
        exe = shutil.which(name) or next((str(p) for p in (scripts / name, scripts / f"{name}.exe") if p.exists()), None)
        if exe:
            opts["js_runtimes"] = {name: {"path": exe}}
            break
    return opts


def check_has_video(info: dict) -> None:
    """TikTok photo posts (slideshows) come back as an audio track only; there is nothing to play or analyse."""
    if not any((f.get("vcodec") or "none") != "none" for f in info.get("formats") or [info]):
        raise NoVideo("this post has no video (a TikTok photo slideshow: only its sound exists)")


def download(url: str, workdir: Path, cfg: dict, fmt: str | None = None, limits: tuple[int, int] | None = None) -> tuple[Path, dict]:
    """Download one public video into workdir. `fmt` overrides analysis.download_format, `limits` = (max_mb, max_duration_sec)
    overrides the analysis limits. Returns (file path, yt-dlp info dict)."""
    try:
        import yt_dlp
    except ImportError as e:
        raise AcquireError("yt-dlp is not installed (pip install yt-dlp)") from e
    a = cfg["analysis"]
    max_mb, max_dur = limits or (a["max_video_mb"], a["max_duration_sec"])

    def too_long(info, *, incomplete=False):
        d = info.get("duration")
        if d and d > max_dur:
            return f"video is {d:.0f}s, limit is {max_dur}s"
        return None

    opts = {"format": fmt or a["download_format"], "outtmpl": str(workdir / "%(id)s.%(ext)s"), "quiet": True, "no_warnings": True,
            "noplaylist": True, "socket_timeout": a["download_timeout_sec"], "retries": 2, "fragment_retries": 2,
            "max_filesize": max_mb * 1024 * 1024, "match_filter": too_long, "noprogress": True, "nopart": True,
            "cachedir": False, "merge_output_format": "mp4", **tool_options()}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                raise AcquireError("no video info (filtered: too long / too large?)")
            check_has_video(info)
            ydl.process_ie_result(info, download=True)
            files = [f for f in workdir.iterdir() if f.is_file() and f.suffix.lower() in (".mp4", ".webm", ".mkv", ".mov")]
            if not files:
                raise AcquireError("no video file was produced (over the size/length limit?)")
            return files[0], info
    except AcquireError:
        raise
    except Exception as e:                             # yt_dlp.DownloadError etc.
        raise AcquireError(str(e).splitlines()[-1][:300]) from e
