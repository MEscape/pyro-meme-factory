"""Temporal OCR: what text is on screen, *when*, and what kind of text it is.

Pipeline (all adaptive, no fixed per-frame loop):
 1. OCR a baseline subset of the probe frames (every Nth + scene cuts + first/last). Probes that look identical to the
    last OCR'd probe reuse its result instead of running OCR again.
 2. Wherever two neighbouring OCR'd frames disagree about their overlay text, bisect between them and OCR the
    frames in between, until the change is localised to one probe step (or the frame budget is used up).
 3. Raw boxes -> lines -> blocks (reading order + line breaks preserved).
 4. Blocks are tracked across frames (fuzzy match on whitespace-free text, because OCR often drops spaces):
    unchanged text = one observation with start/end; changed text = a new observation.
 5. Each observation is labelled caption / scene_text / ui_text / watermark (heuristic, features stored).
Exact OCR strings are stored verbatim (best-confidence variant); a normalised key is stored separately.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np

from pyro_factory.scoring.classifier import lex
from pyro_factory.video.frames import Probe, baseline_indices, text_trigger_indices
from pyro_factory.util import squash


@dataclass
class Box:
    text: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def h(self) -> float:
        return max(1.0, self.y1 - self.y0)

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Block:
    lines: list[str]
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float          # relative 0..1
    line_h: float      # relative, median line height
    white_frac: float = 0.0

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Observation:
    start_ts: float
    end_ts: float
    text: str
    text_norm: str
    confidence: float
    kind: str
    line_count: int
    x: float
    y: float
    w: float
    h: float
    white_frac: float
    frames_seen: int
    ts_precision: float
    variants: int
    persist_frac: float = 0.0
    path: list = field(default_factory=list)       # [[t, cx, cy], ...] where the text was seen, only when it MOVED (more than 3 % of the frame)


class OcrEngine:
    """RapidOCR (ONNX, CPU). Lazy so importing this module is free."""

    def __init__(self, min_conf: float = 0.5, min_chars: int = 2) -> None:
        self.min_conf, self.min_chars, self._eng = min_conf, min_chars, None

    def read(self, path: Path) -> tuple[list[Box], int, int, np.ndarray]:
        img = cv2.imread(str(path))
        if img is None:
            return [], 0, 0, np.zeros((1, 1, 3), np.uint8)
        return self.read_frame(img)

    def read_frame(self, img: np.ndarray) -> tuple[list[Box], int, int, np.ndarray]:
        if self._eng is None:
            from rapidocr_onnxruntime import RapidOCR
            self._eng = RapidOCR()
        res, _ = self._eng(img)
        H, W = img.shape[:2]
        boxes = []
        for poly, text, conf in res or []:
            conf = float(conf)
            xs, ys = [p[0] for p in poly], [p[1] for p in poly]
            if conf >= self.min_conf and len(squash(text)) >= self.min_chars:
                boxes.append(Box(text.strip(), conf, min(xs), min(ys), max(xs), max(ys)))
        return boxes, W, H, img


# --------------------------------------------------------------------------- boxes -> lines -> blocks
def boxes_to_blocks(boxes: list[Box], W: int, H: int, img: np.ndarray | None = None) -> list[Block]:
    if not boxes or not W or not H:
        return []
    lines: list[list[Box]] = []
    for b in sorted(boxes, key=lambda b: b.yc):
        for ln in lines:
            ref = ln[0]
            # same text line = same height band AND horizontally adjacent (a product label far to the left is NOT part of a caption)
            gap = min(abs(b.x0 - o.x1) if b.x0 >= o.x1 else abs(o.x0 - b.x1) if o.x0 >= b.x1 else 0.0 for o in ln)
            if abs(b.yc - ref.yc) < 0.5 * min(b.h, ref.h) and gap < 1.5 * max(b.h, ref.h):
                ln.append(b)
                break
        else:
            lines.append([b])
    L = []
    for ln in lines:
        ln.sort(key=lambda b: b.x0)
        x0, y0, x1, y1 = min(b.x0 for b in ln), min(b.y0 for b in ln), max(b.x1 for b in ln), max(b.y1 for b in ln)
        chars = sum(len(b.text) for b in ln)
        L.append({"text": " ".join(b.text for b in ln), "x0": x0, "y0": y0, "x1": x1, "y1": y1, "h": y1 - y0,
                  "conf": sum(b.conf * len(b.text) for b in ln) / max(1, chars), "chars": chars})
    L.sort(key=lambda l: (l["y0"], l["x0"]))
    blocks: list[dict] = []
    for l in L:
        best, gap_best = None, 1e9
        for b in blocks:
            gap = l["y0"] - b["y1"]
            hr = l["h"] / b["h_avg"]
            aligned = abs((l["x0"] + l["x1"]) / 2 - b["cx"]) < 0.06 * W or abs(l["x0"] - b["x0"]) < 0.03 * W
            if -0.2 * l["h"] <= gap < 1.0 * b["h_avg"] and 0.65 <= hr <= 1.55 and aligned and gap < gap_best:
                best, gap_best = b, gap
        if best is None:
            blocks.append({"lines": [l], "x0": l["x0"], "y0": l["y0"], "x1": l["x1"], "y1": l["y1"], "h_avg": l["h"],
                           "cx": (l["x0"] + l["x1"]) / 2})
        else:
            best["lines"].append(l)
            best["x0"], best["y0"] = min(best["x0"], l["x0"]), min(best["y0"], l["y0"])
            best["x1"], best["y1"] = max(best["x1"], l["x1"]), max(best["y1"], l["y1"])
            best["h_avg"] = sum(x["h"] for x in best["lines"]) / len(best["lines"])
            best["cx"] = (best["x0"] + best["x1"]) / 2
    out = []
    for b in blocks:
        chars = sum(x["chars"] for x in b["lines"])
        blk = Block([x["text"] for x in b["lines"]], sum(x["conf"] * x["chars"] for x in b["lines"]) / max(1, chars),
                    b["x0"] / W, b["y0"] / H, b["x1"] / W, b["y1"] / H, float(np.median([x["h"] for x in b["lines"]])) / H)
        if img is not None:
            blk.white_frac = _white_fraction(img, b["x0"], b["y0"], b["x1"], b["y1"])
        out.append(blk)
    return out


def _white_fraction(img: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> float:
    """Share of near-white pixels inside the text box. Subtitle/caption fonts are usually white with a dark outline;
    packaging and signs are usually coloured. Heuristic feature, never a verdict on its own."""
    H, W = img.shape[:2]
    c = img[max(0, int(y0)):min(H, int(y1) + 1), max(0, int(x0)):min(W, int(x1) + 1)]
    if c.size == 0:
        return 0.0
    return float((c.min(axis=2) >= 225).mean())


# --------------------------------------------------------------------------- comparing frames
def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def overlay_like(b: Block) -> bool:
    return abs(b.cx - 0.5) < 0.25 and (b.white_frac >= 0.05 or b.line_h > 0.02) and len(squash(b.text)) >= 3


def _differs(A: list[Block], B: list[Block], thr: float) -> bool:
    ta = [squash(b.text) for b in A if overlay_like(b)]
    tb = [squash(b.text) for b in B if overlay_like(b)]
    return any(all(_ratio(x, y) < thr for y in tb) for x in ta) or any(all(_ratio(y, x) < thr for x in ta) for y in tb)


@dataclass
class OcrStats:
    ocr_calls: int = 0
    reused: int = 0
    refined: int = 0
    budget_hit: bool = False


def run_ocr_plan(probes: list[Probe], engine, fcfg: dict, ocfg: dict) -> tuple[dict[int, list[Block]], OcrStats, dict[int, tuple[int, int]]]:
    """Returns ({probe idx: blocks}, stats, {probe idx: (W, H)})."""
    results: dict[int, list[Block]] = {}
    sizes: dict[int, tuple[int, int]] = {}
    st = OcrStats()
    budget = ocfg["max_frames"]

    def get(idx: int) -> bool:
        if idx in results:
            return True
        prev = max((k for k in results if k < idx), default=None)
        if prev is not None and float(np.abs(probes[idx].sig - probes[prev].sig).mean()) < fcfg["static_skip_diff"]:
            results[idx] = results[prev]
            st.reused += 1
            return True
        if st.ocr_calls >= budget:
            st.budget_hit = True
            return False
        boxes, W, H, img = engine.read(probes[idx].path)
        results[idx] = boxes_to_blocks(boxes, W, H, img)
        sizes[idx] = (W, H)
        st.ocr_calls += 1
        return True

    plan = set(baseline_indices(probes, fcfg["ocr_stride_probes"]))
    plan |= set(text_trigger_indices(probes, fcfg["text_trigger_jump"], fcfg["text_trigger_max"]))   # brief overlays between regular samples
    for idx in sorted(plan):
        if not get(idx):
            break
    work = list(zip(sorted(results), sorted(results)[1:]))
    while work:
        a, b = work.pop()
        if b - a <= 1 or not _differs(results[a], results[b], ocfg["match_ratio"]):
            continue
        mid = (a + b) // 2
        if not get(mid):
            continue
        st.refined += 1
        work += [(a, mid), (mid, b)]
    return results, st, sizes


# --------------------------------------------------------------------------- tracking
@dataclass
class _Track:
    first: int
    last: int
    last_idx_pos: int
    key: str
    cx: float
    cy: float
    variants: dict = field(default_factory=lambda: defaultdict(float))
    confs: list = field(default_factory=list)
    n: int = 1
    geom: list = field(default_factory=list)
    path: list = field(default_factory=list)
    white: list = field(default_factory=list)
    lines: dict = field(default_factory=dict)


def track_observations(results: dict[int, list[Block]], probes: list[Probe], duration: float, ocfg: dict) -> list[Observation]:
    order = sorted(results)
    thr = ocfg["match_ratio"]
    tracks: list[_Track] = []
    open_: list[_Track] = []
    max_missed = 1                                   # one OCR dropout inside a text is tolerated
    for pos, idx in enumerate(order):
        used: set[int] = set()
        for blk in results[idx]:
            key = squash(blk.text)
            if len(key) < ocfg["min_chars"]:
                continue
            best, best_r = None, 0.0
            for tr in open_:
                if id(tr) in used:
                    continue
                r = _ratio(key, tr.key)
                need = 0.95 if min(len(key), len(tr.key)) < 5 else thr
                near = abs(blk.cx - tr.cx) < 0.25 and abs(blk.cy - tr.cy) < 0.25
                if r >= need and (near or r >= 0.95) and r > best_r:
                    best, best_r = tr, r
            if best is None:
                best = _Track(first=idx, last=idx, last_idx_pos=pos, key=key, cx=blk.cx, cy=blk.cy)
                tracks.append(best)
                open_.append(best)
            else:
                best.last, best.last_idx_pos, best.n = idx, pos, best.n + 1
            used.add(id(best))
            best.variants[blk.text] += blk.conf * max(1, len(key))
            best.lines[blk.text] = len(blk.lines)
            best.confs.append(blk.conf)
            best.geom.append((blk.x0, blk.y0, blk.x1, blk.y1))
            best.path.append((probes[idx].t, blk.cx, blk.cy))
            best.white.append(blk.white_frac)
        open_ = [t for t in open_ if pos - t.last_idx_pos <= max_missed]
    obs = []
    times = [probes[i].t for i in order]
    for tr in tracks:
        text = max(tr.variants.items(), key=lambda kv: kv[1])[0]
        g = np.mean(tr.geom, axis=0)
        p0, p1 = order.index(tr.first), order.index(tr.last)
        t0, t1 = probes[tr.first].t, probes[tr.last].t
        before = t0 - times[p0 - 1] if p0 > 0 else t0
        after = times[p1 + 1] - t1 if p1 + 1 < len(order) else max(0.0, duration - t1)
        obs.append(Observation(
            start_ts=round(t0, 2), end_ts=round(t1, 2), text=text, text_norm=squash(text), confidence=round(float(np.mean(tr.confs)), 3),
            kind="", line_count=tr.lines.get(text, 1), x=round(float(g[0]), 3), y=round(float(g[1]), 3),
            w=round(float(g[2] - g[0]), 3), h=round(float(g[3] - g[1]), 3), white_frac=round(float(np.mean(tr.white)), 3),
            frames_seen=tr.n, ts_precision=round(float(max(before, after)), 2), variants=len(tr.variants)))
    for o, tr in zip(obs, tracks):
        o.persist_frac = round(min(1.0, (o.end_ts - o.start_ts + 0.01) / duration), 3) if duration > 0 else 0.0
        o.kind = classify_kind(o, duration)
        o.path = movement_path(tr.path)
    obs.sort(key=lambda o: (o.start_ts, o.y, o.x))
    return obs


def movement_path(samples: list[tuple[float, float, float]], threshold: float = 0.03, keep: int = 40) -> list[list[float]]:
    """The positions of a text over time, or [] when it stayed where it was (a text that never moved has no path, only a position)."""
    if len(samples) < 2:
        return []
    xs, ys = [s[1] for s in samples], [s[2] for s in samples]
    if max(max(xs) - min(xs), max(ys) - min(ys)) <= threshold:
        return []
    step = max(1, len(samples) // keep)
    picked = samples[::step] + ([samples[-1]] if (len(samples) - 1) % step else [])
    return [[round(t, 2), round(x, 3), round(y, 3)] for t, x, y in picked]


# --------------------------------------------------------------------------- kinds
def classify_kind(o: Observation, duration: float) -> str:
    """caption (meme overlay), scene_text (packaging, signs, price tags), ui_text (platform UI in a screenshot), watermark.
    Heuristic on position, size, whiteness, persistence. Treat as a hint; features are stored for review."""
    L = lex()
    low = re.sub(r"\s+", " ", o.text.strip().lower())
    sq = o.text_norm
    cx, cy = o.x + o.w / 2, o.y + o.h / 2
    line_h = o.h / max(1, o.line_count)
    if any(rx.search(low) for rx in L["_wm"]) or ("tiktok" in sq and len(sq) < 18):
        return "watermark"
    if any(w.replace(" ", "") in sq for w in L["ui_words"]) and len(sq) < 40 and o.white_frac < 0.35 and any(
            w.replace(" ", "") == sq or sq.startswith(w.replace(" ", "")) or sq.endswith(w.replace(" ", "")) for w in L["ui_words"]):
        return "ui_text"
    centered = abs(cx - 0.5) < 0.2
    if cy > 0.93 or (cy < 0.04 and line_h < 0.015):
        return "watermark" if o.persist_frac > 0.7 and line_h < 0.015 else "scene_text"
    words = len(re.findall(r"\w+", low))
    punchline = 1 <= words <= 25 and o.line_count <= 4 and len(sq) >= 3
    if centered and punchline and line_h >= 0.011 and (o.white_frac >= 0.06 or line_h >= 0.022):
        return "caption"
    return "scene_text"


def split_texts(obs: list[Observation]) -> tuple[str, str]:
    """(overlay/caption text in time order, scene text) - duplicates collapsed, line breaks kept."""
    cap, scene = [], []
    seen_c, seen_s = set(), set()
    for o in obs:
        if o.kind == "caption" and o.text_norm not in seen_c:
            seen_c.add(o.text_norm)
            cap.append(o.text)
        elif o.kind == "scene_text" and o.text_norm not in seen_s:
            seen_s.add(o.text_norm)
            scene.append(o.text)
    return "\n".join(cap), "\n".join(scene)
