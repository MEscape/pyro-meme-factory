"""The three AI tasks. All share ai.client.chat_json and the model configured in `ai.model`.

* triage   - cheap first-line verdict on a few frames + caption; a confident "no" discards the video before OCR/analysis.
* analyze  - what the meme consists of, humor, formats, categories, corrected on-screen text, verdict.
* suggest  - search phrases / hashtags to find more memes like the verified ones (stored as experimental terms).
Labels outside research/taxonomy are kept as *proposed* labels for a human, never silently accepted.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from pyro_factory.ai.client import AiResult, _post, chat_json, image_parts
from pyro_factory.config import load_taxonomy

TASK_VERSION = 3

SCENE = """German Pyro scene = people who love fireworks (Feuerwerk, Boeller, Batterien, Silvester, Einkaufsliste/Einkaufstour, Lidl/Aldi/Norma/Tedi
shelves, WECO/Nico/Lesli, "Pyros"). A German Pyro MEME is a short joke video: a setup line of German on-screen text (Sobald/Wie ich/Wenn/POV/
quote/countdown) plus something acting out the punchline (cut-out character, reaction clip, inset clip) usually over fireworks footage or
shelves. It is NOT: an ordinary fireworks recording, show, test, unboxing, haul/Einkaufstour vlog, news, shop promo, a Team Fortress 2 'Pyro',
football-ultra 'Pyrotechnik', or a meme whose on-screen language is not German. Product names/prices on packaging are scene text, not jokes.
Visual cues: a wall, shelf or cart of colourful boxes with product artwork is FIREWORK PACKAGING (not DVDs/games). A cut-out character (person, cat, cartoon
figure) acting out or dancing over that kind of background with a German setup line IS the typical meme format, including the daily countdown
series "IN n TAGEN IST SILVESTER" and fake error messages ("Es gab Probleme bei deiner Bestellung"). Be careful: wrongly discarding a real meme is worse
than keeping a doubtful one."""


# ------------------------------------------------------------------------------------------------- triage
def triage(frames: list[Path], caption: str, tags: list[str], cfg: dict, post: Callable = _post) -> AiResult:
    t = cfg["ai"]["triage"]
    prompt = f"""{SCENE}

Look at {len(frames)} frames of ONE short video and decide if it is a German Pyro meme.
caption: {caption[:300]!r}  hashtags: {tags[:8]}
Answer with ONE JSON object only:
{{"verdict": "yes|no|maybe", "confidence": 0..1, "kind": "meme|footage|promo|news|unrelated|other",
 "fireworks_related": true|false, "german": true|false|null, "reason": "max 20 words"}}
Use "no" only when you are sure it is not a German Pyro meme (confidence = how sure). Use "maybe" when text is unreadable or unclear."""
    r = chat_json(cfg, [{"type": "text", "text": prompt}] + image_parts(frames, t["frame_max_side"]), t["max_tokens"], post)
    d = r.data
    v = str(d.get("verdict", "maybe")).lower()
    r.data = {"verdict": v if v in ("yes", "no", "maybe") else "maybe", "confidence": _num(d.get("confidence")),
              "kind": str(d.get("kind", "other"))[:20], "fireworks_related": d.get("fireworks_related"),
              "german": d.get("german") if isinstance(d.get("german"), bool) else None, "reason": str(d.get("reason", ""))[:200]}
    return r


def should_reject(data: dict, cfg: dict) -> bool:
    return data["verdict"] == "no" and data["confidence"] >= cfg["ai"]["triage"]["reject_confidence"]


# ------------------------------------------------------------------------------------------------- analysis
def _ids(tax: dict, group: str) -> str:
    return ", ".join(tax[group])


def analyze(frames: list[Path], times: list[float], caption: str, tags: list[str], timeline: str, scene: str, cfg: dict,
            post: Callable = _post) -> AiResult:
    tax = load_taxonomy()
    a = cfg["ai"]["analysis"]
    prompt = f"""{SCENE}

You see {len(frames)} frames of ONE short German TikTok video at t = {', '.join(f'{t:.1f}s' for t in times)}.
Automatic OCR (may contain errors; spaces are often missing, product labels may be mixed in):
- caption: {caption[:300]!r}
- hashtags: {tags[:10]}
- on-screen text over time: {timeline or '(none)'}
- other scene text: {scene[:300]!r}

Describe what is actually visible; do not invent. Name TV/film/meme characters only as "possibly ..." unless unmistakable.
Answer with ONE JSON object only, keys:
"description": 2-4 sentences: what the meme consists of (background, foreground, text placement, structure),
"background","foreground","people_reactions","pyro_objects": short strings,
"cutout_or_greenscreen": bool, "references": [str], "scene_changes": str, "text_placement": str,
"overlay_text": [str] (the joke/caption text blocks as they really read, correct German spelling and spacing, line breaks as \\n; NOT product labels),
"formats": subset of [{_ids(tax, 'visual_formats')}],
"humor_mechanisms": subset of [{_ids(tax, 'humor_mechanisms')}],
"categories": subset of [{_ids(tax, 'content_categories')}],
"proposed_labels": [{{"group": "formats|humor_mechanisms|categories", "label": str, "why": str}}] (only if no known id fits),
"is_meme": 0..1, "fireworks_related": 0..1, "german_text": true|false|null, "insider_level": 0..1,
"humor_strength": 0..1, "structure_quality": 0..1,
"joke_explained": one English sentence why it is funny to the Pyro community ("n/a" if it is not a joke), "confidence": 0..1"""
    r = chat_json(cfg, [{"type": "text", "text": prompt}] + image_parts(frames, a["frame_max_side"]), None, post)
    r.data, r.extra = validate_analysis(r.data, tax)
    return r


def validate_analysis(d: dict, tax: dict) -> tuple[dict, dict]:
    out, proposed = dict(d), {}
    for k in ("is_meme", "fireworks_related", "insider_level", "humor_strength", "structure_quality", "confidence"):
        out[k] = _num(d.get(k))
    for key, group in (("formats", "visual_formats"), ("humor_mechanisms", "humor_mechanisms"), ("categories", "content_categories")):
        vals = [str(x) for x in (d.get(key) or [])]
        out[key] = [v for v in vals if v in tax[group]]
        if len(out[key]) != len(vals):
            proposed.setdefault(key, []).extend(v for v in vals if v not in tax[group])
    for p in d.get("proposed_labels") or []:
        if isinstance(p, dict) and p.get("label"):
            proposed.setdefault(str(p.get("group", "?")), []).append(f"{p['label']} ({p.get('why', '')})"[:200])
    out["german_text"] = d.get("german_text") if isinstance(d.get("german_text"), bool) else None
    out["cutout_or_greenscreen"] = bool(d.get("cutout_or_greenscreen"))
    out["references"] = [str(x)[:80] for x in (d.get("references") or [])][:6]
    ot = d.get("overlay_text") or []
    out["overlay_text"] = [str(x)[:300] for x in ([ot] if isinstance(ot, str) else ot) if str(x).strip()][:8]
    out["description"] = str(d.get("description") or "")[:900]
    out["joke_explained"] = str(d.get("joke_explained") or "")[:300]
    if out["is_meme"] == 0 and out["joke_explained"].strip().lower() not in ("", "n/a"):
        out["is_meme"] = None                    # contradictory answer (explains a joke but says 0): do not let it veto the rules
        proposed.setdefault("notes", []).append("is_meme=0 contradicted the joke explanation and was ignored")
    return out, proposed


# ------------------------------------------------------------------------------------------------- suggestions
def suggest(examples: list[dict], known: set[str], cfg: dict, post: Callable = _post) -> AiResult:
    s = cfg["ai"]["suggest"]
    shown = json.dumps(examples[:20], ensure_ascii=False)
    prompt = f"""{SCENE}

These German Pyro memes were verified (overlay text, categories, formats):
{shown}

Suggest at most {s['max_terms']} NEW German TikTok search phrases and at most 8 hashtags (no #) that would find MORE memes of this kind
(not ordinary fireworks footage). Phrases are 2-5 words, hashtags single words. Do not repeat these known terms: {sorted(known)[:60]}.
Answer with ONE JSON object only: {{"keywords": [str], "hashtags": [str]}}"""
    r = chat_json(cfg, [{"type": "text", "text": prompt}], 600, post)
    r.data = {"keywords": [str(x).strip().lower() for x in (r.data.get("keywords") or []) if 2 <= len(str(x).strip()) <= 60][: s["max_terms"]],
              "hashtags": [str(x).strip().lstrip("#").lower().replace(" ", "") for x in (r.data.get("hashtags") or []) if str(x).strip()][:8]}
    return r


def _num(v) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.0
