"""One frame of the finished short-format (9:16) video: template (optionally keyed over a background) + text. Used by the live
preview (small size) and by the renderer (full size), so the preview is exactly what gets rendered.

Placement: the template is scaled so that scale 1 fills the frame (cropping), then moved by (dx, dy) = fractions of the frame size. Anything the
picture does not cover shows a blurred copy of it (no greenscreen) or the background (greenscreen). `auto_transform` finds the scale and offset
that frame the picture, or the keyed subject, best.

Greenscreen: pixels that are clearly greener than they are red or blue become transparent (a soft "difference key", edges feathered,
green spill removed from the rest). Whatever is behind is the chosen background (image or looping video), or a grey checkerboard
while none is chosen. Without greenscreen the template simply fills the frame.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from pyro_factory.render import text as meme_text

MIN_SCALE, MAX_SCALE = 0.2, 4.0
DEFAULT_ANCHOR = 0.14            # vertical text centre when the Pyro video gave no position (top, where TikTok memes put it)


@dataclass
class TrackData:
    """Where an object of the meme was over time (template time; x / y = fractions of the template picture). A text that follows it keeps the
    offset it had at `t_ref`."""
    samples: list                                   # [[t, x, y], ...] sorted by t
    t_ref: float

    def at(self, tt: float) -> tuple[float, float]:
        a = np.asarray(self.samples, np.float64)
        return float(np.interp(tt, a[:, 0], a[:, 1])), float(np.interp(tt, a[:, 0], a[:, 2]))

    def offset(self, tt: float) -> tuple[float, float]:
        (x, y), (rx, ry) = self.at(tt), self.at(self.t_ref)
        return x - rx, y - ry


@dataclass
class Layer:
    text: str
    start: float | None = None
    end: float | None = None
    anchor: float = DEFAULT_ANCHOR
    pos: tuple[float, float] | None = None       # the centre the user chose (fractions of the frame); None = automatic
    id: int | None = None
    scale: float = 1.0                           # this text's own size factor
    track: TrackData | None = None               # follow an object of the meme
    motion: list | None = None                   # how the original text moved: [[seconds since it appeared, cx, cy], ...] (fractions of the frame)
    anchor_x: float | None = None                # the horizontal centre where the Pyro video had it (None = centred)
    font_name: str = ""
    text_color: str = "#FFFFFF"
    stroke_color: str = "#000000"
    bg_color: str = ""
    animation: str = "none"


@dataclass
class ClipSpec:
    """One clip of the sequence. kind 'meme' = the template with all the meme settings of the Plan; 'video' / 'image' = a file of the library."""
    kind: str
    id: int | None = None
    path: Path | None = None
    trim_start: float | None = None        # video: the part used (seconds of the file); None = from the start / to the end
    trim_end: float | None = None
    duration: float | None = None          # image: how long it is shown
    scale: float = 1.0                     # placement, same meaning as the meme's (1 = fills the frame)
    dx: float = 0.0
    dy: float = 0.0
    mute: bool = False
    volume: float = 1.0


@dataclass
class Segment:
    spec: ClipSpec
    start: float                           # seconds in the finished video
    dur: float
    reader: object = None                  # Reader of a video clip
    image: np.ndarray | None = None        # a still image clip


@dataclass
class Plan:
    template: Path
    layers: list[Layer] = field(default_factory=list)
    greenscreen: bool = False
    background: Path | None = None
    background_is_video: bool = False
    scale: float = 1.0                     # 1 = the template fills the frame
    dx: float = 0.0                        # offset as a fraction of the frame width / height
    dy: float = 0.0
    mute_template: bool = False
    mute_background: bool = False
    text_position: str = "detected"
    mask: Path | None = None               # stored background removal of the template (grey mask video): used like the greenscreen key
    music: Path | None = None
    mute_music: bool = False
    vol_template: float = 1.0              # 1 = 100 %
    vol_background: float = 1.0
    vol_music: float = 1.0
    trim_start: float | None = None        # the part of the template the meme uses (seconds of the template); everything else follows its length
    trim_end: float | None = None
    clips: list = field(default_factory=list)      # the sequence (ClipSpec); empty = just the meme
    fade_sec: float = 0.5                  # black fade between clips (0 = hard cut)
    fade_in: bool = False                  # also fade in from black at the very start
    fade_out: bool = False                 # and out to black at the very end
    bg_scale: float = 1.0                  # the background's own size / position, same meaning as the meme's
    bg_dx: float = 0.0
    bg_dy: float = 0.0
    fps: float | None = None               # configurable output FPS (None = min(30, template.fps))

    @property
    def keyed(self) -> bool:
        """The template is cut out (greenscreen or stored background removal) and shown over the background."""
        return self.greenscreen or self.mask is not None


class Reader:
    """Random access to a video's frames by time, cheap for the sequential case. Looping and unreadable files are handled here."""

    SKIP = 8                                                     # up to this many frames ahead are skipped by decoding, farther ones by seeking

    def __init__(self, path: Path, loop: bool = False) -> None:
        self.cap = cv2.VideoCapture(str(path))
        if not self.cap.isOpened():
            raise ValueError(f"cannot open {path.name}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        self.width, self.height = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.count = max(1, int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))
        self.duration = self.count / self.fps
        self.loop, self.pos, self.last = loop, -2, None

    def frame(self, t: float) -> np.ndarray | None:
        idx = int(t * self.fps + 1e-6)
        idx = idx % self.count if self.loop else min(max(idx, 0), self.count - 1)
        if idx == self.pos and self.last is not None:
            return self.last
        if self.pos >= 0 and 0 < idx - self.pos <= self.SKIP:                      # a short way forward (a 60 fps source at 30 fps): decode on, a seek is far slower
            for _ in range(idx - self.pos - 1):
                self.cap.grab()
        elif idx != self.pos + 1:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, img = self.cap.read()
        if ok:
            self.pos, self.last = idx, img
        elif self.loop and idx:                                  # reached the real end earlier than the frame count said
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, img = self.cap.read()
            self.pos, self.last = 0, img if ok else self.last
        return self.last

    def close(self) -> None:
        self.cap.release()


def cover(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """Scale to fill w x h and crop the overflow from the centre."""
    ih, iw = img.shape[:2]
    k = max(w / iw, h / ih)
    big = cv2.resize(img, (max(w, round(iw * k)), max(h, round(ih * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    y, x = (big.shape[0] - h) // 2, (big.shape[1] - w) // 2
    return np.ascontiguousarray(big[y:y + h, x:x + w])


def transform(img: np.ndarray, w: int, h: int, scale: float, dx: float, dy: float, blur_fill: bool) -> tuple[np.ndarray, np.ndarray | None]:
    """(picture of exactly w x h, mask of where the picture itself is: 255 inside, 0 outside; None = everywhere).
    Uncovered area is a blurred copy of the picture when `blur_fill`, else black (and 0 in the mask)."""
    ih, iw = img.shape[:2]
    k = max(w / iw, h / ih) * min(max(scale, MIN_SCALE), MAX_SCALE)
    nw, nh = iw * k, ih * k
    tx, ty = w / 2 + dx * w - nw / 2, h / 2 + dy * h - nh / 2
    if k < 1:                                                    # shrink with area averaging, then only move
        base = cv2.resize(img, (max(1, round(nw)), max(1, round(nh))), interpolation=cv2.INTER_AREA)
        m = np.float32([[1, 0, round(tx)], [0, 1, round(ty)]])
    else:
        base, m = img, np.float32([[k, 0, tx], [0, k, ty]])
    flags = cv2.INTER_LINEAR
    out = cv2.warpAffine(base, m, (w, h), flags=flags, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    mask = cv2.warpAffine(np.full(base.shape[:2], 255, np.uint8), m, (w, h), flags=flags, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    if mask.min() == 255:
        return out, None
    if blur_fill:
        back = cv2.resize(cv2.GaussianBlur(cover(img, max(8, w // 8), max(8, h // 8)), (0, 0), 3), (w, h), interpolation=cv2.INTER_LINEAR)
        a = mask.astype(np.float32) / 255.0
        return cv2.blendLinear(out, back, a, 1.0 - a), None
    return out, mask


def picture_box(iw: int, ih: int, w: int, h: int, scale: float, dx: float, dy: float) -> tuple[float, float, float, float]:
    """Where a picture of iw x ih lands in a w x h frame under `transform`, as fractions of the frame (may stick out past 0..1)."""
    k = max(w / iw, h / ih) * min(max(scale, MIN_SCALE), MAX_SCALE)
    fw, fh = iw * k / w, ih * k / h
    return 0.5 + dx - fw / 2, 0.5 + dy - fh / 2, 0.5 + dx + fw / 2, 0.5 + dy + fh / 2


def mask_alpha(mask_frame: np.ndarray, src_w: int, src_h: int) -> np.ndarray:
    """A mask video frame (any channel layout) as an 8-bit opacity picture of the template's size."""
    grey = mask_frame if mask_frame.ndim == 2 else mask_frame[:, :, 0]
    return cv2.resize(grey, (src_w, src_h), interpolation=cv2.INTER_LINEAR)


@functools.lru_cache(maxsize=16)
def subject_bbox(template: Path, mask: Path | None = None, size: tuple[int, int] = (180, 320), samples: int = 8) -> tuple[float, float, float, float] | None:
    """Box (x0, x1, y0, y1 as fractions of the unscaled frame) around everything that is not green (or, with a `mask`, everything the mask keeps),
    over several frames; None when nothing is keyed or nothing is left to key."""
    w, h = size
    reader = Reader(template)
    masks = Reader(mask) if mask else None
    try:
        union = np.zeros((h, w), bool)
        for i in range(samples):
            t = reader.duration * (i + 0.5) / samples
            frame = reader.frame(t)
            if masks is not None:
                m = masks.frame(t)
                alpha, _ = transform(cv2.merge([mask_alpha(m, frame.shape[1], frame.shape[0])] * 3), w, h, 1.0, 0.0, 0.0, blur_fill=False)
                alpha = alpha[:, :, 0]
            else:
                pic, _ = transform(frame, w, h, 1.0, 0.0, 0.0, blur_fill=False)
                alpha, _ = chroma_key(pic)
            union |= alpha > 128
    finally:
        reader.close()
        if masks:
            masks.close()
    if union.mean() < 0.02 or union.mean() > 0.9:
        return None
    cols, rows = np.where(union.mean(axis=0) > 0.004)[0], np.where(union.mean(axis=1) > 0.004)[0]
    return cols[0] / w, (cols[-1] + 1) / w, rows[0] / h, (rows[-1] + 1) / h


def auto_transform(template: Path, keyed: bool, size: tuple[int, int] = (180, 320), mask: Path | None = None) -> tuple[float, float, float]:
    """The scale and offset that frame the meme best: (scale, dx, dy).
    * no greenscreen: a (nearly) 9:16 clip fills the frame; any other shape is shown whole on blurred edges;
    * greenscreen: the subject (everything that is not green, over several frames) is scaled to fill the frame with a small margin,
      centred horizontally, and standing on the bottom edge when it already reaches the bottom of the source picture."""
    w, h = size
    if not keyed:
        reader = Reader(template)
        try:
            ih, iw = reader.frame(0.0).shape[:2]
        finally:
            reader.close()
        if abs((iw / ih) / (w / h) - 1) < 0.12:
            return 1.0, 0.0, 0.0
        return float(round(min(w / iw, h / ih) / max(w / iw, h / ih), 3)), 0.0, 0.0
    box = subject_bbox(Path(template), mask, size)
    if box is None:                                              # nothing keyed, or nothing to key: leave the placement alone
        return 1.0, 0.0, 0.0
    x0, x1, y0, y1 = box
    s = min(0.96 / (x1 - x0), 0.96 / (y1 - y0))
    s = min(max(s, MIN_SCALE), MAX_SCALE)
    dx = 0.5 - (0.5 + ((x0 + x1) / 2 - 0.5) * s)
    on_floor = y1 > 0.97
    dy = (1.0 - (0.5 + (y1 - 0.5) * s)) if on_floor else (0.5 - (0.5 + ((y0 + y1) / 2 - 0.5) * s))
    return float(round(s, 3)), float(round(dx, 3)), float(round(dy, 3))


def chroma_key(bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(opacity 0..255 per pixel, picture with the green spill removed). Opacity 0 = clearly green. All in 8-bit for speed."""
    b, g, r = cv2.split(bgr)
    other = cv2.max(r, b)
    greenness = cv2.subtract(g, other)                                       # how much greener than red/blue (saturating at 0)
    ramp = cv2.convertScaleAbs(cv2.subtract(greenness, 25), alpha=255 / 50)  # 0 below 25, full at 75
    alpha = cv2.GaussianBlur(cv2.subtract(255, ramp), (3, 3), 0)
    clean = cv2.merge([b, cv2.min(g, cv2.add(other, 8)), r])                 # no pixel stays much greener than its other channels
    return alpha, clean


def checkerboard(w: int, h: int) -> np.ndarray:
    s = max(8, w // 24)
    ys, xs = np.mgrid[0:h, 0:w]
    tile = (((ys // s) + (xs // s)) % 2).astype(np.uint8)
    return cv2.merge([np.where(tile, 70, 52).astype(np.uint8)] * 3)


class Compositor:
    def __init__(self, plan: Plan, size: tuple[int, int]) -> None:
        self.plan, self.w, self.h = plan, *size
        self.template = Reader(plan.template)
        self.fps = float(plan.fps) if plan.fps and plan.fps > 0 else min(30.0, self.template.fps)
        self.t0 = min(max(plan.trim_start or 0.0, 0.0), max(0.0, self.template.duration - 0.2))
        self.t1 = min(plan.trim_end, self.template.duration) if plan.trim_end else self.template.duration
        self.t1 = max(self.t1, self.t0 + 0.2) if self.template.duration >= self.t0 + 0.2 else self.template.duration
        self.meme_duration = self.t1 - self.t0                    # the meme's own length (a part of the template)
        self.last_alpha: np.ndarray | None = None                 # opacity of the meme in the last frame drawn (None = the whole picture)
        self.mask = Reader(plan.mask) if plan.mask else None
        self.bg_video = Reader(plan.background, loop=True) if plan.keyed and plan.background and plan.background_is_video else None
        self._bg_raw: np.ndarray | None = None
        if plan.keyed and plan.background and not plan.background_is_video:
            self._bg_raw = cv2.imread(str(plan.background))
        self._bg_cache: tuple | None = None                      # (scale, dx, dy, picture) of a still background
        self._checker = checkerboard(self.w, self.h)
        self._patches: dict[tuple, tuple[int, int, np.ndarray]] = {}
        self.segments = self._build_segments()
        self.duration = sum(sg.dur for sg in self.segments)       # the finished video: the meme + the clips that follow or precede it
        meme = next(sg for sg in self.segments if sg.spec.kind == "meme")
        self.meme_start = meme.start

    def _build_segments(self) -> list[Segment]:
        out, start = [], 0.0
        for spec in (self.plan.clips or [ClipSpec("meme")]):
            if spec.kind == "meme":
                sg = Segment(spec, start, self.meme_duration)
            elif spec.kind == "video":
                r = Reader(spec.path)
                a = min(max(spec.trim_start or 0.0, 0.0), max(0.0, r.duration - 0.2))
                b = min(spec.trim_end, r.duration) if spec.trim_end else r.duration
                sg = Segment(spec, start, max(0.2, b - a), r)
            else:
                img = cv2.imread(str(spec.path))
                sg = Segment(spec, start, max(0.2, spec.duration or 3.0), None, img if img is not None else np.zeros((8, 8, 3), np.uint8))
            out.append(sg)
            start += sg.dur
        return out

    @property
    def frames(self) -> int:
        return max(1, int(self.duration * self.fps))

    def active_layers(self, t: float) -> list[Layer]:
        return [l for l in self.plan.layers if l.start is None or (l.start <= t <= (l.end if l.end is not None else 1e9))]

    def segment_at(self, t: float) -> tuple[int, Segment, float]:
        """(index, segment, time inside it) at video time t."""
        t = min(max(t, 0.0), self.duration)
        for i, sg in enumerate(self.segments):
            if t < sg.start + sg.dur or i == len(self.segments) - 1:
                return i, sg, min(max(t - sg.start, 0.0), sg.dur)
        raise AssertionError("no segments")

    def meme_time(self, t: float) -> float:
        """The template time shown at video time t (the meme's first / last picture outside the meme's part of the sequence)."""
        return self.t0 + min(max(t - self.meme_start, 0.0), self.meme_duration)

    def _background(self, t: float) -> np.ndarray:
        p = self.plan
        if self.bg_video is not None:
            f = self.bg_video.frame(t)
            if f is not None:
                return transform(f, self.w, self.h, p.bg_scale, p.bg_dx, p.bg_dy, blur_fill=True)[0]
        if self._bg_raw is not None:
            if self._bg_cache is None or self._bg_cache[:3] != (p.bg_scale, p.bg_dx, p.bg_dy):
                self._bg_cache = (p.bg_scale, p.bg_dx, p.bg_dy, transform(self._bg_raw, self.w, self.h, p.bg_scale, p.bg_dx, p.bg_dy, blur_fill=True)[0])
            return self._bg_cache[3]
        return self._checker

    def _meme_frame(self, lt: float) -> np.ndarray:
        """The meme at `lt` seconds into its own part (no text, no fade)."""
        tt = self.t0 + min(max(lt, 0.0), self.meme_duration)       # the same moment in the template
        src = self.template.frame(tt)
        if src is None:
            return np.zeros((self.h, self.w, 3), np.uint8)
        p = self.plan
        pic, region = transform(src, self.w, self.h, p.scale, p.dx, p.dy, blur_fill=not p.keyed)
        if p.keyed:
            if self.mask is not None:                            # the stored background removal: its mask moves with the picture
                m = self.mask.frame(tt)
                alpha = transform(cv2.merge([mask_alpha(m, src.shape[1], src.shape[0])] * 3), self.w, self.h, p.scale, p.dx, p.dy, blur_fill=False)[0][:, :, 0]
            else:
                alpha, pic = chroma_key(pic)
            if region is not None:
                alpha = cv2.multiply(alpha, region, scale=1 / 255)
            self.last_alpha = alpha
            w = alpha.astype(np.float32) / 255.0
            return cv2.blendLinear(pic, self._background(lt), w, 1.0 - w)
        self.last_alpha = None
        return pic

    def _clip_frame(self, sg: Segment, lt: float) -> np.ndarray:
        spec = sg.spec
        if sg.image is not None:
            return transform(sg.image, self.w, self.h, spec.scale, spec.dx, spec.dy, blur_fill=True)[0]
        a = min(max(spec.trim_start or 0.0, 0.0), max(0.0, sg.reader.duration - 0.2))
        f = sg.reader.frame(a + lt)
        return transform(f, self.w, self.h, spec.scale, spec.dx, spec.dy, blur_fill=True)[0] if f is not None else np.zeros((self.h, self.w, 3), np.uint8)

    def _fade(self, i: int, sg: Segment, lt: float) -> float:
        """1 = fully visible; below 1 = fading through black at the start / end of a clip (not at the very ends unless asked for)."""
        f = min(self.plan.fade_sec, sg.dur / 2)
        if f <= 0:
            return 1.0
        m = 1.0
        if lt < f and (i > 0 or self.plan.fade_in):
            m = min(m, lt / f)
        if sg.dur - lt < f and (i < len(self.segments) - 1 or self.plan.fade_out):
            m = min(m, max(sg.dur - lt, 0.0) / f)
        return m

    def frame_at(self, t: float) -> np.ndarray:
        """BGR frame (h, w, 3) at time t seconds of the finished video."""
        t = min(max(t, 0.0), self.duration)
        i, sg, lt = self.segment_at(t)
        if sg.spec.kind == "meme":
            out = self._meme_frame(lt)
        else:
            self.last_alpha = None
            out = self._clip_frame(sg, lt)
        m = self._fade(i, sg, lt)
        if m < 0.999:
            out = cv2.convertScaleAbs(out, alpha=m)
        for layer in self.active_layers(t):                       # texts are on top of everything, across the fades
            self._blend_text(out, layer, t)
        return out

    # ---- where things are, for dragging and snapping (fractions of the frame)
    def meme_box(self) -> tuple[float, float, float, float]:
        """The meme: the keyed subject (greenscreen or background removal), else the whole picture."""
        p = self.plan
        sub = subject_bbox(Path(p.template), p.mask) if p.keyed else None
        if sub:
            s = min(max(p.scale, MIN_SCALE), MAX_SCALE)
            x0, x1, y0, y1 = (0.5 + (u - 0.5) * s for u in sub)
            return x0 + p.dx, y0 + p.dy, x1 + p.dx, y1 + p.dy
        return picture_box(self.template.width, self.template.height, self.w, self.h, p.scale, p.dx, p.dy)

    def clip_box(self, i: int) -> tuple[float, float, float, float]:
        """Where a video / image clip lands in the frame (fractions)."""
        sg = self.segments[i]
        if sg.image is not None:
            ih, iw = sg.image.shape[:2]
        else:
            iw, ih = sg.reader.width, sg.reader.height
        return picture_box(iw, ih, self.w, self.h, sg.spec.scale, sg.spec.dx, sg.spec.dy)

    def bg_box(self) -> tuple[float, float, float, float] | None:
        p = self.plan
        if self.bg_video is not None:
            iw, ih = self.bg_video.width, self.bg_video.height
        elif self._bg_raw is not None:
            ih, iw = self._bg_raw.shape[:2]
        else:
            return None
        return picture_box(iw, ih, self.w, self.h, p.bg_scale, p.bg_dx, p.bg_dy)

    def _patch(self, layer: Layer, t: float | None = None) -> tuple[int, int, np.ndarray]:
        p = self.plan
        center = layer.pos or ((layer.motion[0][1], layer.motion[0][2]) if layer.motion else None)       # a moving original starts where it started
        if center is None and layer.anchor_x is not None and p.text_position == "detected":
            center = (layer.anchor_x, layer.anchor)                                                       # as in the Pyro video: both coordinates
        anim = layer.animation or "none"
        anim_t = None
        if anim != "none" and t is not None:
            dt = max(0.0, t - (layer.start or 0.0))
            max_dur = max(0.6, min(2.2, len(layer.text) * 0.045)) if anim == "typewriter" else meme_text.ANIM_DURATION
            if dt < max_dur:
                anim_t = round(dt, 2)
        key = (layer.text, layer.anchor, center, p.text_position, layer.scale, layer.font_name, layer.text_color,
               layer.stroke_color, layer.bg_color, anim, anim_t)
        if key not in self._patches:
            if len(self._patches) > 96:                              # dragging / animating creates one picture per state
                self._patches.clear()
            self._patches[key] = meme_text.draw_text(
                layer.text, self.w, self.h, layer.anchor, p.text_position, layer.scale, center,
                font_name=layer.font_name, text_color=layer.text_color, stroke_color=layer.stroke_color,
                bg_color=layer.bg_color, animation=anim, anim_t=anim_t,
            )
        return self._patches[key]

    def _shift(self, layer: Layer, t: float | None) -> tuple[int, int]:
        """Pixels a text is moved by at video time t: along the original's movement and / or with the object it follows."""
        if t is None or (layer.track is None and not layer.motion):
            return 0, 0
        sx = sy = 0
        if layer.track is not None:
            ox, oy = layer.track.offset(self.meme_time(t))
            k = max(self.w / self.template.width, self.h / self.template.height) * min(max(self.plan.scale, MIN_SCALE), MAX_SCALE)
            sx, sy = round(ox * self.template.width * k), round(oy * self.template.height * k)
        if layer.motion:
            a = np.asarray(layer.motion, np.float64)
            dt = t - (layer.start or 0.0)
            sx += round((float(np.interp(dt, a[:, 0], a[:, 1])) - a[0, 1]) * self.w)
            sy += round((float(np.interp(dt, a[:, 0], a[:, 2])) - a[0, 2]) * self.h)
        return sx, sy

    def _placed(self, layer: Layer, t: float | None) -> tuple[int, int, np.ndarray]:
        x, y, patch = self._patch(layer, t)
        sx, sy = self._shift(layer, t)
        return x + sx, y + sy, patch

    def text_box(self, layer: Layer, t: float | None = None) -> tuple[float, float, float, float]:
        """Where a text lands (at video time t if it follows an object), whether or not it is visible right now."""
        x, y, patch = self._placed(layer, t)
        return x / self.w, y / self.h, (x + patch.shape[1]) / self.w, (y + patch.shape[0]) / self.h

    def text_at(self, t: float, fx: float, fy: float, reach: int = 3) -> Layer | None:
        """The topmost visible text whose LETTERS (not its bounding box) are under the point, else None."""
        px, py = int(fx * self.w), int(fy * self.h)
        for layer in reversed(self.active_layers(t)):
            x, y, patch = self._placed(layer, t)
            ph, pw = patch.shape[:2]
            x0, x1, y0, y1 = max(px - reach - x, 0), min(px + reach + 1 - x, pw), max(py - reach - y, 0), min(py + reach + 1 - y, ph)
            if x1 > x0 and y1 > y0 and patch[y0:y1, x0:x1, 3].max() > 40:
                return layer
        return None

    def object_at(self, t: float, fx: float, fy: float) -> tuple[str, Layer | None] | None:
        """What is under a point of the preview, judged by pixels: a text's letters, else the meme (where it is opaque), else the background."""
        layer = self.text_at(t, fx, fy)
        if layer is not None:
            return "text", layer
        i, sg, _lt = self.segment_at(t)
        if sg.spec.kind != "meme":
            return "clip", None
        if not self.plan.keyed or self.last_alpha is None:
            return "meme", None
        px, py = min(max(int(fx * self.w), 0), self.w - 1), min(max(int(fy * self.h), 0), self.h - 1)
        if self.last_alpha[py, px] > 128:
            return "meme", None
        return ("bg", None) if self.bg_box() else None

    def text_boxes(self, t: float) -> list[tuple[Layer, tuple[float, float, float, float]]]:
        return [(layer, self.text_box(layer, t)) for layer in self.active_layers(t)]

    # ---- between the template picture and the frame
    def _cover_k(self) -> float:
        return max(self.w / self.template.width, self.h / self.template.height) * min(max(self.plan.scale, MIN_SCALE), MAX_SCALE)

    def template_to_canvas(self, ux: float, uy: float) -> tuple[float, float]:
        """A point of the template picture (fractions) -> where it is in the frame (fractions)."""
        k = self._cover_k()
        return (self.w / 2 + self.plan.dx * self.w + (ux - 0.5) * self.template.width * k) / self.w, \
               (self.h / 2 + self.plan.dy * self.h + (uy - 0.5) * self.template.height * k) / self.h

    def canvas_to_template(self, fx: float, fy: float) -> tuple[float, float]:
        k = self._cover_k()
        return 0.5 + (fx * self.w - self.w / 2 - self.plan.dx * self.w) / (self.template.width * k), \
               0.5 + (fy * self.h - self.h / 2 - self.plan.dy * self.h) / (self.template.height * k)

    def _blend_text(self, out: np.ndarray, layer: Layer, t: float | None = None) -> None:
        x, y, patch = self._placed(layer, t)
        ph, pw = patch.shape[:2]
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + pw), min(self.h, y + ph)
        if x1 <= x0 or y1 <= y0:
            return
        p = patch[y0 - y:y1 - y, x0 - x:x1 - x]
        a = p[:, :, 3:4].astype(np.float32) / 255.0
        region = out[y0:y1, x0:x1]
        region[:] = (p[:, :, :3] * a + region * (1.0 - a)).astype(np.uint8)

    def close(self) -> None:
        self.template.close()
        for sg in self.segments:
            if sg.reader is not None:
                sg.reader.close()
        if self.mask:
            self.mask.close()
        if self.bg_video:
            self.bg_video.close()
