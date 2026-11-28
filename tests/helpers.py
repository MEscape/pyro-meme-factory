"""Shared test helpers.

SYNTHETIC data lives here: OpenCV-generated videos, fake fetchers, fake AI functions. They test code paths (timestamps, cleanup,
rejection, JSON output) and say NOTHING about real-world OCR/classification/AI accuracy.
"""

from __future__ import annotations

import atexit
import random
import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from pyro_factory import db
from pyro_factory.ai.client import AiResult
from pyro_factory.analyzer import Analyzer
from pyro_factory.config import load_config
from pyro_factory.discovery.connector import NullConnector
from pyro_factory.discovery.engine import Engine
from pyro_factory.util import extract_hashtags
from pyro_factory.video.fetch import work_root

CHANGING = [("Wenn der Pyro\nPost bekommt", 0.0, 4.0, 200), ("Nach Silvester\nkommt Silvester", 4.0, 8.0, 200), ("BOOM", 9.0, 9.7, 500)]


def make_video(path: Path, segments, dur: float = 12.0, fps: int = 30, W: int = 576, H: int = 1024, seed_color=(40, 60, 90),
               moving: bool = True, cut_at: float | None = None) -> Path:
    """segments: (text, start_s, end_s, y_pixel). White text with dark outline, centered, like a meme caption."""
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    for i in range(int(dur * fps)):
        t = i / fps
        f = np.full((H, W, 3), seed_color if cut_at is None or t < cut_at else (225, 225, 225), np.uint8)
        if moving:
            cv2.circle(f, (int(W / 2 + 200 * np.sin(t * 2)), int(H * 0.7 + 80 * np.cos(t * 3))), 70, (30, 200, 240), -1)
        for text, a, b, y in segments:
            if a <= t < b:
                for k, line in enumerate(text.split("\n")):
                    sz = cv2.getTextSize(line, cv2.FONT_HERSHEY_DUPLEX, 1.4, 6)[0]
                    org = ((W - sz[0]) // 2, y + k * 70)
                    cv2.putText(f, line, org, cv2.FONT_HERSHEY_DUPLEX, 1.4, (0, 0, 0), 8, cv2.LINE_AA)
                    cv2.putText(f, line, org, cv2.FONT_HERSHEY_DUPLEX, 1.4, (255, 255, 255), 3, cv2.LINE_AA)
        vw.write(f)
    vw.release()
    return path


def pattern_video(path: Path, seed: int, seconds: float = 4.0, fps: int = 10, W: int = 160, H: int = 90, green: float = 0.0) -> Path:
    """Small video of random coarse blocks (distinct seeds give distinct perceptual hashes); `green` = fraction of the frame that is
    chroma green. SYNTHETIC: used by the library tests."""
    rng = np.random.RandomState(seed)
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    scenes = [rng.randint(0, 255, (6, 8, 3), np.uint8) for _ in range(4)]
    for i in range(int(seconds * fps)):
        f = cv2.resize(scenes[min(3, i * 4 // int(seconds * fps))], (W, H), interpolation=cv2.INTER_NEAREST)
        if green:
            f[:, : int(W * green)] = (40, 220, 40)
        vw.write(f)
    vw.release()
    return path


def reencode(src: Path, dst: Path) -> Path:
    """Same pictures, different bytes (a re-upload)."""
    cap = cv2.VideoCapture(str(src))
    fps = cap.get(cv2.CAP_PROP_FPS)
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    vw = cv2.VideoWriter(str(dst), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        vw.write(cv2.GaussianBlur(fr, (3, 3), 0))
    vw.release()
    cap.release()
    return dst


_SRC: dict = {}


def source_videos() -> dict[str, Path]:
    """Generated once per test process (OCR is the slow part)."""
    if not _SRC:
        d = Path(tempfile.mkdtemp(prefix="pyro_test_src_"))
        atexit.register(shutil.rmtree, d, True)
        _SRC["changing"] = make_video(d / "changing.mp4", CHANGING)
        _SRC["other"] = make_video(d / "other.mp4", [("Ganz anderes Video", 0, 6, 300)], dur=6, seed_color=(200, 30, 30))
    return _SRC


def cfg_for(tmp: Path, **over) -> dict:
    cfg = load_config(None)
    cfg["limits"].update(min_delay_sec=0, max_delay_sec=0)
    cfg["paths"].update(temp=str(tmp / "work"), results=str(tmp / "results"), database=str(tmp / "t.db"), logs=str(tmp / "logs"),
                        library=str(tmp / "library"))
    for k, v in over.items():
        cfg[k].update(v)
    return cfg


def raw(vid, user="fake_meme_a", caption="\U0001f525 #pyro #silvester #feuerwerk #Meme #MemeCut", views=3000):
    return {"video_id": str(vid), "username": user, "caption": caption, "hashtags": extract_hashtags(caption), "views": views,
            "likes": 300, "comments": 10, "shares": 20, "create_ts": 1.7e9, "cover_url": "", "duration": 12,
            "url": f"https://www.tiktok.com/@{user}/video/{vid}"}


def fake_triage(verdict="yes", confidence=0.9, kind="meme", reason="SYNTHETIC verdict"):
    def fn(frames, caption, tags, cfg):
        return AiResult({"verdict": verdict, "confidence": confidence, "kind": kind, "fireworks_related": True, "german": True,
                         "reason": reason}, "fake/jev", 50, 20, 0.0001)
    return fn


def fake_analyze(frames, times, caption, tags, timeline, scene, cfg):
    return AiResult(
        {"description": "SYNTHETIC: caption over moving circle.", "is_meme": 0.9, "fireworks_related": 0.8, "insider_level": 0.4,
         "humor_strength": 0.7, "structure_quality": 0.8, "confidence": 0.8, "german_text": True, "formats": ["cutout_over_footage"],
         "humor_mechanisms": ["relatable_situation"], "categories": ["shopping_spending"], "references": [],
         "joke_explained": "SYNTHETIC joke", "overlay_text": ["Wenn der Pyro Post bekommt", "Nach Silvester kommt Silvester"]},
        "fake/jev", 100, 50, 0.0001)


class RangeFileServer:
    """Local HTTP server for one file with byte ranges and a required request header (what TikTok's CDN does). Context manager."""

    def __init__(self, data: bytes, need: tuple[str, str] = ("X-Need", "yes")) -> None:
        import http.server
        import threading
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.headers.get(need[0]) != need[1]:
                    return self.send_error(403)
                rng, body = self.headers.get("Range"), data
                if rng:
                    a, _, b = rng.removeprefix("bytes=").partition("-")
                    a, b = int(a), int(b) if b else len(data) - 1
                    body = data[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionError):
                    pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.need = {need[0]: need[1]}

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v.mp4"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class Base(unittest.TestCase):
    """tmp dir + migrated DB + Engine for ingesting rows + Analyzer factory with fake fetcher/AI."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pyro_test_"))
        self.cfg = cfg_for(self.tmp)
        self.conn = db.connect(self.tmp / "t.db")
        self.eng = Engine(self.conn, self.cfg, NullConnector(), sleep=lambda s: None, rng=random.Random(1))

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, vid, **kw) -> str:
        self.eng.ingest([raw(vid, **kw)], "manual", f"t:{vid}")
        return f"tt_{vid}"

    @staticmethod
    def copy_fetcher(which: str = "changing"):
        def f(url, d):
            dst = Path(d) / "video.mp4"
            shutil.copy(source_videos()[which], dst)
            return dst, {}
        return f

    def analyzer(self, fetcher=None, **kw) -> Analyzer:
        return Analyzer(self.conn, self.cfg, fetcher=fetcher or self.copy_fetcher(), triage_fn=kw.pop("triage_fn", fake_triage()),
                        analyze_fn=kw.pop("analyze_fn", fake_analyze), **kw)

    def leftovers(self) -> list[Path]:
        return list(work_root(self.cfg).iterdir())
