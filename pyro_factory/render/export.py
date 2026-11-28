"""Render the finished short-format video: every frame from the Compositor goes to ffmpeg (H.264, mp4). Sound: the template's audio and/or the
background video's audio (looped), each only if it exists and is not muted; both are mixed.

Runs in a worker thread; `progress(done, total, element)` says what is being drawn right now and `cancel` (a threading.Event) stops it
and removes the half-written file. The file only gets its final name when ffmpeg finished successfully.
"""

from __future__ import annotations

import functools
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from pyro_factory.render.compose import Compositor, Plan
from pyro_factory.video.fetch import ffmpeg_exe

SIZES = {"1080p": (1080, 1920), "720p": (720, 1280)}
FADE_SEC = 1.0                                   # the music fades out over the last second


class RenderError(Exception):
    pass


class Cancelled(Exception):
    pass


@functools.lru_cache(maxsize=32)
def has_audio(path: Path) -> bool:
    exe = ffmpeg_exe()
    return bool(exe) and "Audio:" in subprocess.run([exe, "-i", str(path)], capture_output=True, text=True).stderr


@dataclass
class Track:
    role: str                                  # meme | background | clip | music
    path: Path
    volume: float                              # 1 = 100 %
    start: float = 0.0                         # where it begins in the finished video
    ss: float = 0.0                            # where in the file it starts
    length: float | None = None                # how much of it is used (None = all)
    loop: bool = False


def audio_mix(plan: Plan, comp: Compositor | None = None) -> list[Track]:
    """The sounds that end up in the video, each with its volume and place in the sequence: the meme's own (during the meme), the background
    video's (looped under the meme), the sound of video clips (during their clip) and the music (looped over everything, faded out at the end)."""
    own = comp is None
    comp = comp or Compositor(plan, (2, 2))
    try:
        out = []
        if not plan.mute_template and plan.vol_template > 0 and has_audio(plan.template):
            out.append(Track("meme", plan.template, plan.vol_template, comp.meme_start, comp.t0, comp.meme_duration))
        if plan.keyed and plan.background and plan.background_is_video and not plan.mute_background and plan.vol_background > 0 and has_audio(plan.background):
            out.append(Track("background", plan.background, plan.vol_background, comp.meme_start, 0.0, comp.meme_duration, True))
        for sg in comp.segments:
            sp = sg.spec
            if sp.kind == "video" and not sp.mute and sp.volume > 0 and has_audio(sp.path):
                out.append(Track("clip", sp.path, sp.volume, sg.start, min(max(sp.trim_start or 0.0, 0.0), max(0.0, sg.reader.duration - 0.2)), sg.dur))
        if plan.music and not plan.mute_music and plan.vol_music > 0 and has_audio(plan.music):
            out.append(Track("music", plan.music, plan.vol_music, 0.0, 0.0, comp.duration, True))
        return out
    finally:
        if own:
            comp.close()


def audio_sources(plan: Plan) -> list[Path]:
    return [t.path for t in audio_mix(plan)]


def input_args(t: Track) -> list[str]:
    args = ["-stream_loop", "-1"] if t.loop else []
    if t.ss > 0:
        args += ["-ss", f"{t.ss:.3f}"]
    if t.length is not None and t.role != "music":
        args += ["-t", f"{t.length:.3f}"]
    return args + ["-i", str(t.path)]


def audio_filter(tracks: list[Track], seconds: float) -> str | None:
    """The ffmpeg filter graph that sets every track's volume, places it in time and mixes everything into [a] (inputs 1..n are the tracks, in order)."""
    if not tracks:
        return None
    parts = []
    for i, t in enumerate(tracks, 1):
        chain = f"volume={t.volume:.3f}"
        if t.role == "music":
            chain += f",afade=t=out:st={max(0.0, seconds - FADE_SEC):.3f}:d={FADE_SEC}"
        if t.start > 0.001:
            chain += f",adelay={int(round(t.start * 1000))}:all=1"
        parts.append(f"[{i}:a]{chain}[a{i}]")
    if len(tracks) == 1:
        return ";".join(parts).replace("[a1]", "[a]")
    n = len(tracks)
    return ";".join(parts) + f";{''.join(f'[a{i}]' for i in range(1, n + 1))}amix=inputs={n}:duration=longest,volume={n},alimiter=limit=0.95[a]"


def describe(comp: Compositor, t: float) -> str:
    """What is on screen at time t, for the progress line."""
    parts = []
    texts = comp.active_layers(t)
    if texts:
        parts.append("text “" + (texts[0].text if len(texts[0].text) <= 36 else texts[0].text[:35] + "…") + "”" + (f" (+{len(texts) - 1})" if len(texts) > 1 else ""))
    i, sg, lt = comp.segment_at(t)
    n = len(comp.segments)
    if sg.spec.kind != "meme":
        parts.append(f"{sg.spec.kind} clip {i + 1} of {n} ({sg.spec.path.name})")
    elif comp.plan.keyed:
        bg = comp.plan.background
        parts.append(f"{'cut-out' if comp.plan.mask else 'greenscreen'} over {bg.name if bg else 'checkerboard (no background chosen)'}"
                     + (f" (clip {i + 1} of {n})" if n > 1 else ""))
    else:
        parts.append("template" + (f" (clip {i + 1} of {n})" if n > 1 else ""))
    if comp._fade(i, sg, lt) < 0.999:
        parts.append("fading through black")
    return " + ".join(parts)


def render(plan: Plan, out: Path, size: tuple[int, int], progress: Callable[[int, int, str], None] = lambda *_: None,
           cancel: threading.Event | None = None) -> Path:
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        raise RenderError("ffmpeg not found (pip install imageio-ffmpeg)")
    cancel = cancel or threading.Event()
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.mp4")
    comp = Compositor(plan, size)
    total = comp.frames
    tracks = audio_mix(plan, comp)
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}", "-r", f"{comp.fps:g}", "-i", "-"]
    for t in tracks:
        cmd += input_args(t)
    cmd += ["-map", "0:v"]
    graph = audio_filter(tracks, total / comp.fps)
    if graph:
        cmd += ["-filter_complex", graph, "-map", "[a]"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-b:a", "160k"] if tracks else ["-an"]
    cmd += ["-t", f"{total / comp.fps:.3f}", "-movflags", "+faststart", str(part)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for i in range(total):
            if cancel.is_set():
                raise Cancelled()
            t = i / comp.fps
            if i % 3 == 0:
                progress(i, total, describe(comp, t))
            try:
                proc.stdin.write(comp.frame_at(t).tobytes())
            except (BrokenPipeError, OSError):
                break                                              # ffmpeg died: its message is read below
        progress(total, total, "writing audio and finishing the file…")
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace").strip()
        if proc.wait() != 0 or not part.exists() or part.stat().st_size == 0:
            raise RenderError(err.splitlines()[-1] if err else "ffmpeg failed")
        part.replace(out)
        return out
    except BaseException:
        proc.kill()
        proc.wait()
        part.unlink(missing_ok=True)
        raise
    finally:
        comp.close()
        proc.stderr.close()
        try:
            if not proc.stdin.closed:
                proc.stdin.close()
        except OSError:                                            # ffmpeg is already gone
            pass
