"""Thin OpenRouter client used by every AI task (triage, analysis, term suggestion).

The API key comes from the environment (`.env` is loaded at start-up). It is never logged, stored in the database, or put
in a URL; error texts are scrubbed before they are raised or logged.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2

log = logging.getLogger("pyro_factory")


class AiError(Exception):
    pass


@dataclass
class AiResult:
    data: dict
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    extra: dict = field(default_factory=dict)       # e.g. labels the model proposed that are not in the taxonomy


def api_key(cfg: dict) -> str | None:
    key = os.environ.get(cfg["ai"]["env_var"], "").strip()
    return key or None


def available(cfg: dict) -> bool:
    return bool(cfg["ai"]["enabled"] and api_key(cfg))


def frame_b64(path: Path, max_side: int) -> str | None:
    img = cv2.imread(str(path))
    if img is None:                                  # unreadable/missing frame: skipped by the caller
        return None
    big = max(img.shape[:2])
    if big > max_side:
        img = cv2.resize(img, None, fx=max_side / big, fy=max_side / big, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return base64.b64encode(buf.tobytes()).decode()


def jpeg_part(data: bytes) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()}}


def image_parts(paths: list[Path], max_side: int) -> list[dict]:
    parts = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}} for b in (frame_b64(p, max_side) for p in paths) if b]
    if paths and not parts:
        raise AiError("no readable frames to send")
    return parts


def pick(items: list, count: int) -> list:
    """Evenly spaced, always including first and last."""
    n = len(items)
    if n <= count:
        return list(items)
    return [items[i] for i in sorted({round(k * (n - 1) / max(1, count - 1)) for k in range(count)})]


def _post(url: str, headers: dict, payload: dict, timeout: int):
    import requests
    return requests.post(url, headers=headers, json=payload, timeout=timeout)


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text.strip(), re.S)
    if not m:
        raise AiError("no JSON object in model answer")
    return json.loads(m.group(0))


def chat_json(cfg: dict, content: list[dict], max_tokens: int | None = None, post: Callable = _post, model: str | None = None) -> AiResult:
    """One user message (text + optional images) -> parsed JSON object. Tries `model` (default ai.model), then the fallbacks."""
    a = cfg["ai"]
    key = api_key(cfg)
    if not key:
        raise AiError("no API key (set OPENROUTER_API_KEY in .env)")
    last = ""
    for model in dict.fromkeys([model or a["model"], a["model"], a.get("fallback_model")]):
        if not model:
            continue
        payload = {"model": model, "messages": [{"role": "user", "content": content}], "temperature": 0.1,
                   "max_tokens": max_tokens or a["max_tokens"], "usage": {"include": True}}
        if a.get("reasoning") is not None:
            payload["reasoning"] = a["reasoning"]
        try:
            r = post(a["base_url"].rstrip("/") + "/chat/completions",
                     {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, payload, a["timeout_sec"])
            if r.status_code != 200:
                last = f"{model}: HTTP {r.status_code} {r.text[:160]}".replace(key, "***")
                log.warning("AI call failed: %s", last)
                continue
            body = r.json()
            choice = body["choices"][0]
            text = choice["message"].get("content")
            if not text:
                raise AiError(f"empty answer (finish={choice.get('finish_reason')})")
            if choice.get("finish_reason") == "length":
                raise AiError("answer truncated (raise ai.max_tokens)")
            u = body.get("usage") or {}
            return AiResult(_parse_json(text), model, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)),
                            float(u.get("cost", 0) or 0))
        except (AiError, ValueError, KeyError, IndexError) as e:
            last = f"{model}: unusable answer ({e})".replace(key, "***")
            log.warning("AI answer unusable: %s", last)
        except Exception as e:                              # network, timeout
            last = f"{model}: {type(e).__name__}"
            log.warning("AI call error: %s", last)
    raise AiError(last or "AI call failed")
