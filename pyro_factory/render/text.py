"""Meme text for a short-format (9:16) frame: bold customizable text with outline, optional pill box, and animations.

The size depends on how much text there is: short lines get the big default size, long text first wraps (within 88 % of the width) and,
when the block would still be taller than allowed, shrinks until it fits. Words wider than the frame are broken. The same function
draws the live preview and the final render, so what you see is what gets rendered.
"""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_NAMES = ("arialbd.ttf", "segoeuib.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf")
FONT_CATALOG: list[tuple[str, tuple[str, ...]]] = [
    ("Arial Bold", ("arialbd.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf")),
    ("Segoe UI Bold", ("segoeuib.ttf", "DejaVuSans-Bold.ttf", "NotoSans-Bold.ttf")),
    ("Impact", ("impact.ttf", "Impact.ttf", "arialbd.ttf")),
    ("Verdana Bold", ("verdanab.ttf", "Verdana Bold.ttf", "DejaVuSans-Bold.ttf")),
    ("Tahoma Bold", ("tahomabd.ttf", "Tahoma Bold.ttf", "arialbd.ttf")),
    ("Trebuchet Bold", ("trebucbd.ttf", "Trebuchet MS Bold.ttf", "arialbd.ttf")),
    ("Comic Sans Bold", ("comicbd.ttf", "Comic Sans MS Bold.ttf", "arialbd.ttf")),
    ("Consolas Bold", ("consolab.ttf", "DejaVuSansMono-Bold.ttf", "arialbd.ttf")),
]
FONT_DIRS = ("C:/Windows/Fonts", "/mnt/c/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation",
             "/usr/share/fonts/truetype/noto", "/Library/Fonts", "/System/Library/Fonts/Supplemental", str(Path.home() / ".fonts"))

WIDTH_FRACTION = 0.88          # text block width relative to the frame
START_SIZE = 0.048             # default font size relative to the frame height
MIN_SIZE = 0.028
MAX_BLOCK_HEIGHT = 0.26        # the block may be at most this tall (relative to the frame height) before the font shrinks
POSITIONS = ("detected", "top", "center", "bottom")
ANIM_DURATION = 0.45           # entrance animation duration in seconds


def _find_font_file(candidates: tuple[str, ...]) -> str | None:
    for d in FONT_DIRS:
        for name in candidates:
            p = Path(d) / name
            if p.exists():
                return str(p)
    return None


@functools.lru_cache(maxsize=32)
def font_path(font_name: str = "") -> str | None:
    if font_name:
        for label, files in FONT_CATALOG:
            if label.lower() == font_name.strip().lower():
                found = _find_font_file(files)
                if found:
                    return found
        direct = _find_font_file((font_name,))
        if direct:
            return direct
    return _find_font_file(FONT_NAMES)


def available_fonts() -> list[str]:
    """List font names from FONT_CATALOG that exist on this system (always at least one)."""
    out = [label for label, files in FONT_CATALOG if _find_font_file(files)]
    return out or ["Arial Bold"]


@functools.lru_cache(maxsize=128)
def _font(size: int, font_name: str = ""):
    path = font_path(font_name)
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def parse_hex_rgba(color: str, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Parse #RRGGBB or #RRGGBBAA into an (R, G, B, A) tuple."""
    c = (color or "").strip().lstrip("#")
    if len(c) == 6:
        try:
            return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), 255
        except ValueError:
            return default
    if len(c) == 8:
        try:
            return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), int(c[6:8], 16)
        except ValueError:
            return default
    return default


@dataclass
class Fitted:
    lines: list[str]
    size: int
    width: int
    height: int
    stroke: int


def _break_word(word: str, font, stroke: int, max_w: int) -> list[str]:
    parts, cur = [], ""
    for ch in word:
        if cur and font.getlength(cur + ch) + 2 * stroke > max_w:
            parts.append(cur)
            cur = ch
        else:
            cur += ch
    return parts + [cur]


def wrap(text: str, font, stroke: int, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        for piece in _break_word(word, font, stroke, max_w) if font.getlength(word) + 2 * stroke > max_w else [word]:
            trial = f"{cur} {piece}".strip()
            if cur and font.getlength(trial) + 2 * stroke > max_w:
                lines.append(cur)
                cur = piece
            else:
                cur = trial
    return lines + ([cur] if cur else [])


def fit_text(text: str, frame_w: int, frame_h: int, scale: float = 1.0, font_name: str = "") -> Fitted:
    """Wrap and size `text` for a frame of frame_w x frame_h. `scale` (0.3-2.0) is the user's size preference."""
    max_w = int(frame_w * WIDTH_FRACTION)
    max_h = frame_h * MAX_BLOCK_HEIGHT
    size = max(8, int(frame_h * START_SIZE * scale))
    floor = max(8, int(frame_h * MIN_SIZE))
    while True:
        stroke = max(2, round(size * 0.09))
        font = _font(size, font_name)
        lines = wrap(text, font, stroke, max_w)
        line_h = int(size * 1.16)
        height = line_h * len(lines) + 2 * stroke
        if height <= max_h or size <= floor:
            width = max((int(font.getlength(l)) for l in lines), default=0) + 2 * stroke
            return Fitted(lines, size, width, height, stroke)
        size = max(floor, int(size * 0.92))


def draw_text(
    text: str,
    frame_w: int,
    frame_h: int,
    anchor_y: float,
    position: str = "detected",
    scale: float = 1.0,
    center: tuple[float, float] | None = None,
    *,
    font_name: str = "",
    text_color: str = "#FFFFFF",
    stroke_color: str = "#000000",
    bg_color: str = "",
    animation: str = "none",
    anim_t: float | None = None,
) -> tuple[int, int, np.ndarray]:
    """(x, y, BGRA patch) of the text block with optional font, colours, pill box, and entrance animation."""
    eff_scale = scale
    alpha_mul = 1.0
    dy_px = 0
    display_text = text

    if animation and animation != "none" and anim_t is not None and anim_t >= 0:
        if animation == "typewriter":
            dur = max(0.6, min(2.2, len(text) * 0.045))
            if anim_t < dur and text:
                n_chars = max(1, int(math.ceil(len(text) * (anim_t / dur))))
                display_text = text[:n_chars]
        elif anim_t < ANIM_DURATION:
            p = max(0.0, min(1.0, anim_t / ANIM_DURATION))
            ease = 1.0 - (1.0 - p) ** 3  # cubic ease-out
            if animation == "fade":
                alpha_mul = ease
            elif animation == "pop":
                # Quick overshoot bounce 0.65 -> 1.08 -> 1.0
                if p < 0.7:
                    eff_scale = scale * (0.65 + (1.08 - 0.65) * (p / 0.7))
                else:
                    eff_scale = scale * (1.08 - 0.08 * ((p - 0.7) / 0.3))
                alpha_mul = min(1.0, p * 2.5)
            elif animation == "slide_up":
                dy_px = int((1.0 - ease) * frame_h * 0.06)
                alpha_mul = ease
            elif animation == "slide_down":
                dy_px = -int((1.0 - ease) * frame_h * 0.06)
                alpha_mul = ease

    f = fit_text(display_text, frame_w, frame_h, eff_scale, font_name)
    pad_x = int(f.size * 0.45) if bg_color else 0
    pad_y = int(f.size * 0.28) if bg_color else 0
    patch_w = max(1, f.width + 2 * pad_x)
    patch_h = max(1, f.height + 2 * pad_y)

    margin = int(frame_h * 0.04)
    cy = {"top": margin + patch_h / 2, "center": frame_h / 2, "bottom": frame_h - margin - patch_h / 2}.get(position, anchor_y * frame_h)
    if center is not None:
        cy = center[1] * frame_h
    y = int(min(max(cy - patch_h / 2, margin), max(margin, frame_h - margin - patch_h))) + dy_px

    img = Image.new("RGBA", (patch_w, patch_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if bg_color:
        bg_rgba = parse_hex_rgba(bg_color, (17, 19, 24, 190))
        radius = max(8, int(f.size * 0.32))
        d.rounded_rectangle([0, 0, patch_w - 1, patch_h - 1], radius=radius, fill=bg_rgba)

    fill_rgba = parse_hex_rgba(text_color, (255, 255, 255, 255))
    stroke_rgba = parse_hex_rgba(stroke_color, (0, 0, 0, 255))
    font = _font(f.size, font_name)
    line_h = int(f.size * 1.16)
    stroke_w = f.stroke if not bg_color else max(1, f.stroke // 2)
    for i, line in enumerate(f.lines):
        lx = pad_x + (f.width - font.getlength(line)) / 2
        d.text(
            (lx, pad_y + f.stroke + i * line_h),
            line,
            font=font,
            fill=fill_rgba,
            stroke_width=stroke_w,
            stroke_fill=stroke_rgba,
        )

    rgba = np.asarray(img).copy()
    if alpha_mul < 0.999:
        rgba[:, :, 3] = (rgba[:, :, 3].astype(np.float32) * alpha_mul).astype(np.uint8)
    bgra = rgba[:, :, [2, 1, 0, 3]].copy()
    x = (frame_w - patch_w) // 2 if center is None else int(min(max(center[0] * frame_w - patch_w / 2, 0), max(0, frame_w - patch_w)))
    return x, y, bgra
