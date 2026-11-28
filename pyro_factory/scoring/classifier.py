"""Rule-based classifier. Stage 1 (metadata) and stage 2 (after video analysis) use the same code.

It separates the concepts the score needs instead of producing one blurry number:
fireworks relevance, German relevance, meme likelihood, insider relevance, humor structure, text-overlay
relevance. Each is 0..1 or None (= unknown, e.g. no on-screen text seen yet), with evidence strings.

Text roles matter: *caption/overlay* text can carry a joke; *scene* text (product packaging, shelf labels,
price tags) only proves "this is about fireworks". The classifier never counts scene text as a joke.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from pyro_factory.config import load_lexicon
from pyro_factory.util import squash, strip_accents_lower

CLASSIFIER_VERSION = 3


@lru_cache(maxsize=1)
def lex() -> dict:
    L = load_lexicon()
    L["_excl"] = [re.compile(e["re"]) for e in L["exclusion_patterns"]]
    L["_memepat"] = [(re.compile(p["re"], re.M), p) for p in L["meme_patterns"]]
    L["_fw"] = set(L["fireworks_terms"])
    L["_ins"] = [squash(t) for t in L["insider_terms"]]
    L["_de"] = set(L["german_markers"])
    L["_en"] = set(L["english_markers"])
    L["_wm"] = [re.compile(p) for p in L["watermark_patterns"]]
    return L


@dataclass
class Classification:
    meme_class: str = "unrelated"
    meme_format: str = ""
    confidence: float = 0.0
    # components, 0..1 or None when unknown
    fireworks: float = 0.0
    german: float = 0.0
    meme_like: float = 0.0
    insider: float = 0.0
    humor: float | None = None
    text_overlay: float | None = None
    visual: float | None = None         # set by the analyzer from OCR structure + AI; None until analysed
    # legacy aliases used by engine/scoring
    pyro_rel: float = 0.0
    mechanisms: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)
    needs_analysis: bool = False
    german_evidence: bool = False       # True when there was enough text to judge the language
    excluded: str = ""

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", strip_accents_lower(text))


def german_score(text: str) -> tuple[float, bool]:
    """(0..1, enough_evidence). Counts German vs English function words; OCR text often has no spaces, so long
    German markers are also looked for as substrings of the squashed text."""
    L = lex()
    words = _words(text)
    if not words:
        return 0.0, False
    de = sum(w in L["_de"] for w in words)
    en = sum(w in L["_en"] for w in words if w not in L["_de"])
    if any(c in text.lower() for c in "äöüß"):
        de += 2
    sq = squash(text)
    de += sum(1 for m in L["_de"] if len(m) >= 6 and m in sq and m not in words)   # only for run-together OCR text
    total = de + en
    if total == 0:
        return 0.5, False          # no function words either way (names, numbers, product nouns): language unknown, never a penalty
    return de / total, total >= 2


def fireworks_score(text: str, tags: list[str]) -> tuple[float, list[str]]:
    L = lex()
    words = set(_words(text))
    sq = squash(text)
    hit = sorted(w for w in L["_fw"] if w in words or (len(w) >= 6 and w in sq))
    tag_hit = sorted(t for t in (strip_accents_lower(x) for x in tags) if any(f in t for f in ("feuerwerk", "pyro", "boeller", "silvester", "kugelbombe")))
    shops = [s for s in L["shops"] if s in words]
    brands = [b for b in L["brands"] if b in words]
    # independent pieces of evidence: each strong term halves the doubt, tags/shops/brands are weaker evidence
    s = 1 - (0.5 ** len(hit)) * (0.8 ** len(tag_hit)) * (0.9 ** len(shops)) * (0.8 ** len(brands))
    ev = [f"fireworks:{w}" for w in hit[:4]] + [f"tag:{t}" for t in tag_hit[:3]] + [f"shop:{x}" for x in shops[:2]]
    return s, ev


def insider_score(text: str) -> tuple[float, list[str]]:
    L = lex()
    sq = squash(text)
    hits = [t for t in L["_ins"] if len(t) >= 4 and t in sq]
    hits += [t for t in L["_ins"] if len(t) < 4 and re.search(rf"\b{t}\b", strip_accents_lower(text))]
    hits = list(dict.fromkeys(hits))
    return min(1.0, 0.4 * len(hits)), [f"insider:{h}" for h in hits[:4]]


def _meme_patterns(text: str) -> tuple[float, list[dict]]:
    ml = strip_accents_lower(text)                               # '^' openers match at EVERY line start (caption, each overlay block)
    flat = re.sub(r"\s+", " ", ml)                                # OCR text has line breaks where a pattern has spaces
    got = [p for rx, p in lex()["_memepat"] if rx.search(ml) or rx.search(flat)]
    return (min(1.0, max((p["weight"] for p in got), default=0) + 0.1 * (len(got) - 1) if got else 0.0), got)


def classify(caption: str, tags: list[str] | None = None, creator_prior: float | None = None, *,
             overlay_text: str | None = None, scene_text: str = "", ai: dict | None = None) -> Classification:
    """Stage 1: classify(caption, tags). Stage 2: pass overlay_text / scene_text (temporal OCR, ideally AI-corrected) and the
    AI analysis dict. Overlay text may carry a joke; scene text (packaging, prices) only proves the topic."""
    L = lex()
    tags = [strip_accents_lower(t) for t in (tags or [])]
    caption = caption or ""
    overlay = overlay_text or ""
    scene = scene_text or ""
    joke_text = f"{caption}\n{overlay}".strip()         # text that may carry a joke (newline keeps line starts for '^' openers)
    all_text = f"{joke_text} {scene}".strip()           # text that proves topic
    folded_all = strip_accents_lower(all_text)
    c = Classification()
    sig = c.signals

    # ---- exclusions (TF2/gaming, K-pop flash transitions, Diwali) -----------------------------------------------
    for rx in L["_excl"]:
        m = rx.search(folded_all) or rx.search(" ".join(tags))
        if m:
            c.excluded = m.group(0)
            sig.append(f"excluded:{m.group(0)}")
            c.meme_class, c.confidence = "unrelated", 0.9
            return c

    # ---- topic components ----------------------------------------------------------------------------------------
    fw, ev = fireworks_score(all_text, tags)
    ins, ev_i = insider_score(all_text)
    de, de_ok = german_score(joke_text if joke_text else scene)
    if not joke_text and not scene:
        de, de_ok = (0.5 if any(t in ("deutsch", "germany", "german") for t in tags) else 0.0), False
    c.fireworks, c.insider, c.german, c.german_evidence = fw, ins, de, de_ok
    c.pyro_rel = max(fw, ins * 0.8)
    sig += ev + ev_i
    if ai and isinstance(ai.get("fireworks_related"), (int, float)):
        v = float(ai["fireworks_related"])
        c.fireworks = max(c.fireworks, v) if v >= 0.5 else min(c.fireworks, v + 0.2) if c.fireworks else v
        c.pyro_rel = max(c.pyro_rel, c.fireworks * 0.9)
        sig.append(f"ai:fireworks={v:.2f}")

    # ---- meme likelihood -----------------------------------------------------------------------------------------
    pat, pats = _meme_patterns(joke_text)
    weak_tag = [t for t in tags if t in L["weak_meme_tags"] or t.endswith("meme") or t.endswith("memes")]
    if re.search(r"\bmemes?\b", strip_accents_lower(caption)):
        weak_tag.append("word:meme")        # the caption itself says 'Meme' (still weak evidence)
    strong_tag = [t for t in tags if t == "memecut" or (t.endswith("meme") or t.endswith("memes")) and any(k in t for k in ("pyro", "feuerwerk", "silvester", "boeller"))]
    laugh = any(e in caption for e in L["laugh_emoji"])
    meme = pat
    if strong_tag:
        meme = max(meme, 0.45) + 0.1
    elif weak_tag:
        meme = max(meme, 0.25) + 0.05     # #meme alone proves nothing about THIS video
    if laugh:
        meme += 0.08
    if creator_prior is not None:
        meme += 0.12 * (creator_prior - 0.4)
    if ai and isinstance(ai.get("is_meme"), (int, float)):
        v = float(ai["is_meme"])
        meme = 0.4 * meme + 0.6 * v
        sig.append(f"ai:is_meme={v:.2f}")
    c.meme_like = max(0.0, min(1.0, meme))
    sig += [f"pattern:{p['id']}" for p in pats[:3]] + [f"tag:{t}" for t in (strong_tag or weak_tag)[:2]]
    c.mechanisms = list(dict.fromkeys(p["mechanism"] for p in pats))
    c.formats = list(dict.fromkeys(p["format"] for p in pats))
    if "memecut" in tags and overlay:
        c.formats.append("cutout_over_footage")
    if ai:
        c.mechanisms = list(dict.fromkeys(c.mechanisms + list(ai.get("humor_mechanisms") or [])))
        c.formats = list(dict.fromkeys(c.formats + list(ai.get("formats") or [])))

    # ---- humor / text overlay (unknown until on-screen text was read) --------------------------------------------
    if overlay or ai:
        c.text_overlay = _overlay_relevance(overlay, fw, pats)
        c.humor = min(1.0, 0.3 * len(c.mechanisms) + 0.3 * (pat > 0) + (0.3 * float(ai.get("humor_strength", 0)) if ai else 0))
    elif caption.strip():
        c.humor = min(1.0, 0.3 * len(c.mechanisms) + 0.3 * (pat > 0)) if pats else None

    # ---- promo / footage -----------------------------------------------------------------------------------------
    folded_cap = strip_accents_lower(caption)
    promo = any(p in folded_cap for p in L["promo_patterns"]) or any(t in L["promo_tags"] for t in tags)
    footage_words = sorted({w for w in L["footage_patterns"] if re.search(rf"\b{re.escape(w)}\b", folded_all)})
    sig += [f"footage:{w}" for w in footage_words[:3]]

    # ---- decision ------------------------------------------------------------------------------------------------
    topic = max(c.fireworks, c.insider * 0.8)
    funny = c.meme_like >= 0.35
    if promo and not (funny and c.meme_like >= 0.6):
        c.meme_class, c.confidence = "promo", 0.7
    elif topic >= 0.2 and funny:
        c.meme_class = _meme_subclass(folded_all, c)
        c.confidence = min(0.95, 0.35 + 0.4 * c.meme_like + 0.2 * topic)
    elif topic >= 0.2 and (footage_words or not funny):
        c.meme_class = "normal_footage"
        c.confidence = 0.6 if footage_words else 0.45
    elif funny and topic < 0.2:
        c.meme_class, c.confidence = "funny_clip", 0.4
    elif joke_text == "" and tags and topic >= 0.15 and ("memecut" in tags or "meme" in tags):
        # empty caption, generic fireworks hashtags + #meme/#memecut: this is exactly the reference creator's pattern.
        c.meme_class, c.confidence, c.needs_analysis = "feuerwerk_meme", 0.3, True
    else:
        c.meme_class, c.confidence = "unrelated", 0.7 if joke_text else 0.4
    c.needs_analysis = c.needs_analysis or (c.meme_class not in ("unrelated", "promo") and overlay_text is None and ai is None
                                            and (topic >= 0.15 or (creator_prior or 0) >= 0.5))
    c.meme_format = (c.formats[0] if c.formats else "")
    return c


def _overlay_relevance(overlay: str, fw: float, pats: list[dict]) -> float:
    if not overlay.strip():
        return 0.0
    words = _words(overlay)
    s = 0.25 + 0.4 * (1 if pats else 0) + 0.25 * min(1.0, fw)
    if 3 <= len(words) <= 16:                 # punchline-sized caption
        s += 0.1
    return min(1.0, s)


def _meme_subclass(folded: str, c: Classification) -> str:
    if re.search(r"\bfeuerwerker\b|batterie|zuend|knallbombe|kugelbombe", folded):
        return "feuerwerker_humor"
    if re.search(r"nur pyros|pyro suchti|\bpyros\b|einkaufsliste|einkaufstour", folded) or c.insider >= 0.5:
        return "pyro_insider"
    if re.search(r"silvester|neujahr|nachbar|midnight|countdown", folded):
        return "silvester_meme"
    return "feuerwerk_meme"
