"""Finding out what the ORIGINAL clip under a Pyro meme is. Two cheap vision calls (Haiku 5.5, about 0.05 ct each).

* identify()    - looks at a few frames of the Pyro meme (not just a text description) and names the template if it recognises it,
                  describes the original clip neutrally, and writes short YouTube queries.
* visual_rank() - shows the same frames next to the thumbnails of the search results and asks which results look like the same
                  original clip. This is the only part of the search that actually LOOKS at the videos.

Both are estimates. The model does not identify real people by their face, so it often cannot NAME a template ("unknown" is a valid
answer); what it can do is compare looks, which is why the ranking, not the name, finds the original most of the time. A real run
with a web-search model was tried and did not help (it searched the German caption), so there is none.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from pyro_factory.ai.client import _post, chat_json, jpeg_part

log = logging.getLogger("pyro_factory")


def sample_frames(source: str | Path, count: int, max_side: int) -> list[bytes]:
    """`count` evenly spaced JPEGs from a video file or a (local proxy) URL. Empty when the video cannot be read."""
    cap = cv2.VideoCapture(str(source))
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            return []
        out = []
        for k in range(count):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (k + 0.5) / count))
            ok, img = cap.read()
            if not ok:
                continue
            big = max(img.shape[:2])
            if big > max_side:
                img = cv2.resize(img, None, fx=max_side / big, fy=max_side / big, interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok:
                out.append(buf.tobytes())
        return out
    finally:
        cap.release()


def shrink(jpeg: bytes, max_side: int) -> bytes | None:
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    big = max(img.shape[:2])
    if big > max_side:
        img = cv2.resize(img, None, fx=max_side / big, fy=max_side / big, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return buf.tobytes() if ok else None


def _context(meme: dict) -> str:
    return (f"overlay text added by the German creator: {' | '.join(meme.get('on_screen_text_ai') or []) or '(none)'}\n"
            f"earlier description: {meme.get('description', '')}\n"
            f"earlier unverified guess: {'; '.join(meme.get('references_unverified', [])) or 'none'}")


def identify(meme: dict, frames: list[bytes], cfg: dict, post: Callable = _post) -> dict:
    """{template_guess, confidence, shown, kind, queries[], reasoning, cost}. 'unknown' is a valid template_guess."""
    r = cfg["ai"]["research"]
    seen = f"You see {len(frames)} frames of" if frames else "You get the description of"
    prompt = f"""{seen} a German Pyro/fireworks TikTok meme. Under the creator's overlay text and any cut-out
figures there is usually an ORIGINAL clip (a viral video, movie/series scene, game, ad...). Find out what it is so a person can look for
the original on YouTube.

{_context(meme)}

Rules:
- Name the template only if you recognise it: the meme's usual name, the scene, show or game. Otherwise template_name = "unknown".
- Never identify a real person from their face. A real person may be named only if their name is visible in the frames or the clip is a
  famous internet meme that you recognise from the scene itself.
- "shown": one neutral sentence about the ORIGINAL clip (who/what, action, setting), ignoring the German overlay.
- "queries": up to {r['max_queries']} YouTube searches, each at most 6 words, most likely first. First the meme's usual name in English
  (e.g. "Hasbulla filming phone"), then a plain description of the action. No German caption, no "TikTok", no "Pyro"/"Feuerwerk" unless the
  original itself is about that. Do not add the word "meme" (it is added automatically). If the figure looks cut out of its background,
  make one query a green-screen variant (Pyro creators mostly use green-screen meme clips), e.g. "boy filming phone green screen".
Answer with ONE JSON object only:
{{"template_name": str, "confidence": number 0-1, "kind": "viral_video|movie|series|game|cartoon|ad|other|unknown", "shown": str, "queries": [str], "reasoning": str}}"""
    res = chat_json(cfg, [{"type": "text", "text": prompt}] + [jpeg_part(f) for f in frames], r["max_tokens"], post, model=r["model"])
    d = res.data
    try:
        conf = max(0.0, min(1.0, float(d.get("confidence") or 0)))
    except (TypeError, ValueError):
        conf = 0.0
    qs = [" ".join(str(q).split()) for q in (d.get("queries") or []) if 3 <= len(str(q).strip()) <= 100][:r["max_queries"]]
    return {"template_guess": str(d.get("template_name") or "unknown")[:160], "confidence": conf, "kind": str(d.get("kind") or "unknown")[:20],
            "shown": str(d.get("shown") or "")[:300], "queries": qs, "reasoning": str(d.get("reasoning") or "")[:300], "cost": res.cost}


def visual_rank(frames: list[bytes], thumbs: list[tuple[str, bytes]], cfg: dict, post: Callable = _post) -> list[tuple[float, str]]:
    """One (match 0..1, short reason) per thumbnail, in the order given. `thumbs` = [(title, jpeg bytes)]. Raises AiError."""
    r = cfg["ai"]["research"]
    content: list[dict] = [{"type": "text", "text":
                            "These are frames of a TikTok meme. It is built from an ORIGINAL clip (a person, character or scene) that the creator "
                            "pasted over a fireworks-shop backdrop with German overlay text. IGNORE the fireworks backdrop, the packaging and the text; "
                            "look only at the original figure or clip: who/what it is, what it does, clothes, pose, props.\n"
                            "Then follow the thumbnails of YouTube search results. For each, how likely is it the same original clip or the same "
                            "meme (same figure, outfit, action; the thumbnail may show another moment, a different background or a crop)? "
                            "Do not identify real people by face; compare what you see. 0.8+ only when it clearly looks like the same figure and clip, "
                            "0.4-0.7 for similar but unsure, below 0.2 for unrelated.\n\nMEME FRAMES:"}]
    content += [jpeg_part(f) for f in frames]
    for i, (title, jpg) in enumerate(thumbs, 1):
        content += [{"type": "text", "text": f"\nRESULT {i} — title: {title[:90]!r}"}, jpeg_part(jpg)]
    content.append({"type": "text", "text": 'Answer with ONE JSON object only: {"results": [{"n": 1, "match": 0..1, "why": "max 12 words"}, ...]} '
                    f"with exactly {len(thumbs)} entries."})
    d = chat_json(cfg, content, 200 + 60 * len(thumbs), post, model=r["model"]).data
    out: list[tuple[float, str]] = [(0.0, "")] * len(thumbs)
    for item in d.get("results") or []:
        try:
            n, m = int(item["n"]), max(0.0, min(1.0, float(item["match"])))
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= n <= len(thumbs):
            out[n - 1] = (m, str(item.get("why") or "")[:120])
    return out
