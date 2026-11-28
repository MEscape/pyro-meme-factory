"""Configuration. Every option and its default lives here; config.json holds only overrides and `.env` only secrets.

Researched vocabulary (keywords, hashtags, creators, patterns) is NOT config: it lives in pyro_factory/data/lexicon.json with
provenance. Terms learned at run time live in the SQLite database.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # project root (parent of the package)
DATA_DIR = Path(__file__).resolve().parent / "data"

DEFAULTS: dict = {
    "paths": {"database": "runtime/pyro_factory.db", "logs": "runtime/logs", "results": "results", "temp": "", "library": "library"},
    # personal reference library (selected original template videos and your backgrounds are KEPT here, unlike analysed Pyro videos)
    "library": {"max_video_mb": 1000, "max_duration_sec": 3600,
                # video + audio merged to mp4 (needs ffmpeg: pip `imageio-ffmpeg`); without ffmpeg only ready-made single files work
                "download_format": "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4][vcodec^=avc1][height<=1080]/b[ext=mp4][height<=1080]/bv*[height<=1080]+ba/b",
                "download_format_no_ffmpeg": "b[ext=mp4][vcodec^=avc1][height<=1080]/b[ext=mp4][height<=1080]/b",
                "search_results": 8, "similar_max_bits": 8, "similar_min_frames": 5, "thumb_similar_max_bits": 6, "frames": 8,
                "greenscreen_min_fraction": 0.2},
    "tiktok": {"connector": "ytdlp", "headless": False, "browser": "chromium", "ms_token_env": "ms_token",
               "request_timeout_sec": 60, "videos_per_request": 30},
    "limits": {"searches_per_cycle": 40, "min_delay_sec": 3.0, "max_delay_sec": 7.0, "cycle_interval_minutes": 45,
               "connector_cooldown_minutes": 120, "max_consecutive_failures": 4, "max_consecutive_empty": 6},
    "cooldowns": {"keyword_hours": 72, "hashtag_hours": 48, "creator_high_hours": 12, "creator_mid_hours": 36,
                  "creator_low_hours": 24 * 7, "failure_retry_hours": 6},
    "mix": {"proven_creators": 0.35, "proven_keywords": 0.25, "hashtags": 0.15, "new_creators": 0.15,
            "experimental_keywords": 0.10},
    "creators": {"profile_refresh_days": 7, "videos_per_check": 30, "monitor_min_score": 45,
                 "reject_after_videos": 12, "mentions_per_video": 3},
    "expansion": {"min_video_score": 50, "min_creators": 3, "min_relevant": 3, "min_precision": 0.6,
                  "max_new_per_cycle": 5, "validate_after_found": 12, "validate_min_precision": 0.30,
                  "drop_after_found": 30, "drop_below_precision": 0.08},
    "scoring": {
        # components of the explainable score; weights are normalised over the components that are KNOWN.
        "weights": {"fireworks": 0.10, "german": 0.12, "meme": 0.22, "insider": 0.14, "visual": 0.10,
                    "humor": 0.14, "text_overlay": 0.10, "creator": 0.05, "engagement": 0.03, "taste": 0.12},
        "high": 80, "potential": 50,
        "unanalysed_cap": 74,          # metadata-only scores can never reach 'high'
        "caps": {"normal_footage": 45, "promo": 30, "unrelated": 15, "funny_clip": 70, "not_german": 45},
        "german_gate": 0.25,           # below this (with evidence of non-German text) the video is capped
        "use_calibration": True,       # weights learned from manual labels (python main.py calibrate --apply)
    },
    "analysis": {"enabled": True, "auto_after_discovery": True, "min_prescore": 20, "max_per_run": 40,
                 "max_video_mb": 60, "max_duration_sec": 180, "download_format": "best[height<=720]/best",
                 "download_timeout_sec": 60, "version": 4},
    "frames": {
        "probe_interval_sec": 0.5,      # regular probe grid (probes are decoded and kept as small JPEGs in the temp dir)
        "max_probe_frames": 160,
        "ocr_stride_probes": 4,         # baseline: OCR every Nth probe, plus scene cuts
        "scene_cut_threshold": 22.0,    # mean abs gray diff (0-255) between probes that counts as a cut
        "static_skip_diff": 1.5,        # probe nearly identical to the last OCR'd one -> reuse its result
        "text_trigger_jump": 0.05,      # isolated edge-density spike that triggers an extra OCR (heuristic)
        "text_trigger_max": 6,
        "jpeg_quality": 80, "max_side": 1280, "fingerprint_frames": 5,
    },
    "ocr": {"enabled": True, "min_confidence": 0.5, "min_chars": 2, "match_ratio": 0.82, "max_frames": 90},
    "ai": {
        "enabled": True, "base_url": "https://openrouter.ai/api/v1", "env_var": "OPENROUTER_API_KEY",
        # Measured on 3 real memes (same frames, same prompts): Haiku 5.5 read the text and described the scene as well as the JEV router,
        # at $0.00065 per analysis and $0.00025 per triage vs $0.010 and $0.0028 for JEV, and 3-5x faster. Haiku is therefore the default;
        # the JEV router is the fallback (its price depends on what it routes to, so re-measure before switching back).
        "model": "anthropic/claude-haiku-5.5",
        "fallback_model": "typesafe/jev-router",
        "timeout_sec": 90, "max_tokens": 3000, "reasoning": {"enabled": False},
        # 1) triage: a few frames + caption -> "is this a German Pyro meme?". A confident "no" discards the video early, unless
        #    the metadata still signals a meme (e.g. #MemeCut): then OCR + full analysis decide.
        "triage": {"enabled": True, "frames": 4, "frame_max_side": 640, "reject_confidence": 0.8, "max_tokens": 900},
        # 2) analysis: description, formats, humor, corrected on-screen text, verdict (survivors only)
        "analysis": {"frames": 6, "frame_max_side": 640, "max_calls_per_run": 80},
        # 3) term suggestions from verified memes -> experimental keywords/hashtags whose precision is then measured
        "suggest": {"enabled": True, "min_verified": 5, "max_terms": 10, "cooldown_hours": 24},
        # 4) research studio: name the original template, build YouTube queries, rank the search results by looking at their thumbnails.
        #    `model` falls back to ai.model, then ai.fallback_model, when unavailable.
        "research": {"model": "anthropic/claude-haiku-5.5", "frames": 4, "frame_max_side": 512, "thumb_max_side": 256,
                     "visual_rank": True, "max_queries": 4, "max_tokens": 900},
    },
    # what your labels teach the discovery: meme labels reinforce hashtags/terms/creators, not_meme labels weaken them;
    # wrong calls of the algorithm count `correction_weight` times as much as confirmations.
    "learning": {"correction_weight": 3, "calibrate_min_each": 5},
    # review window: look for new memes by itself once everything worth reviewing is labelled (at most once per limits.cycle_interval_minutes)
    "ui": {"auto_discover": True},
    "seed_creators": [],
}


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: Path | str | None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path and Path(path).exists():
        _merge(cfg, json.loads(Path(path).read_text(encoding="utf-8")))
    return cfg


def load_env(path: Path | None = None) -> None:
    """Read KEY=VALUE lines from .env into os.environ. Real environment variables win. Values are never logged."""
    p = path or ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def resolve(cfg: dict, key: str) -> Path:
    p = Path(cfg["paths"][key])
    return p if p.is_absolute() else ROOT / p


def load_lexicon() -> dict:
    return json.loads((DATA_DIR / "lexicon.json").read_text(encoding="utf-8"))


def load_taxonomy() -> dict:
    return json.loads((DATA_DIR / "taxonomy.json").read_text(encoding="utf-8"))


def load_examples() -> list[dict]:
    return json.loads((DATA_DIR / "examples.json").read_text(encoding="utf-8"))["examples"]
