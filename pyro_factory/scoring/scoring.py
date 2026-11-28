"""Explainable scoring.

score (0-100) = weighted mean of KNOWN components, times a topic gate, then caps.

Components (each 0..1 or unknown): fireworks, german, meme, insider, visual, humor, text_overlay, creator,
engagement (engagement + recency, deliberately tiny weight: a viral recording must not rank high), taste (learned from the
owner's labels, see scoring/taste.py; unknown until enough labels exist).
Unknown components (e.g. visual before the video was analysed) are left out and the weights renormalised, and the
confidence drops accordingly. Every component is stored with value, weight, contribution and evidence.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter

from pyro_factory.scoring.classifier import Classification
from pyro_factory.util import iso

SCORE_VERSION = 3
MEME_CLASSES = {"feuerwerk_meme", "pyro_insider", "feuerwerker_humor", "silvester_meme"}


def engagement_recency(views: int, likes: int, comments: int, shares: int, upload_ts: float) -> tuple[float, list[str]]:
    rate = (likes + 2 * comments + 3 * shares) / max(views, 1)
    rate_s = min(1.0, rate / 0.12)
    size_s = min(1.0, math.log10(views + 1) / 6)
    age_days = max(0.0, (time.time() - upload_ts) / 86400) if upload_ts else None
    rec_s = 0.5 ** (age_days / 180) if age_days is not None else 0.3
    return 0.5 * rate_s + 0.2 * size_s + 0.3 * rec_s, [f"rate={rate:.3f}", f"views={views}", f"age_d={age_days:.0f}" if age_days is not None else "age=?"]


def video_score(cl: Classification, *, views: int = 0, likes: int = 0, comments: int = 0, shares: int = 0,
                upload_ts: float = 0.0, creator_score: float | None = None, cfg: dict, analyzed: bool = False,
                label: str = "", taste: tuple[float, list[str]] | None = None) -> tuple[float, dict, str]:
    sc = cfg["scoring"]
    weights = dict(sc["weights"])
    eng, eng_ev = engagement_recency(views, likes, comments, shares, upload_ts)
    values: dict[str, tuple[float | None, list[str]]] = {
        "fireworks": (cl.fireworks, [s for s in cl.signals if s.startswith(("fireworks:", "tag:", "shop:", "ai:fireworks"))][:4]),
        "german": (cl.german if cl.german_evidence else None, ["no text with enough words to judge language"] if not cl.german_evidence else []),
        "meme": (cl.meme_like, [s for s in cl.signals if s.startswith(("pattern:", "ai:is_meme"))][:4]),
        "insider": (cl.insider, [s for s in cl.signals if s.startswith("insider:")][:4]),
        "visual": (cl.visual, [] if cl.visual is not None else ["not analysed yet"]),
        "humor": (cl.humor, list(cl.mechanisms)[:4] if cl.humor is not None else ["no text/visual evidence yet"]),
        "text_overlay": (cl.text_overlay, [] if cl.text_overlay is not None else ["no overlay text read yet"]),
        "creator": (creator_score / 100 if creator_score is not None else None, []),
        "engagement": (eng, eng_ev),
        "taste": taste if taste else (None, []),
    }
    known = {k: v for k, (v, _) in values.items() if v is not None}
    wsum = sum(weights[k] for k in known) or 1.0
    raw = sum(weights[k] * v for k, v in known.items()) / wsum * 100
    topic = max(cl.fireworks, cl.insider * 0.8)
    gate = max(0.35, min(1.0, 0.35 + 0.65 * topic / 0.5))
    score = raw * gate

    caps: list[str] = []

    def cap(limit: float, why: str) -> None:
        nonlocal score
        if score > limit:
            score = limit
            caps.append(f"{why} (cap {limit:g})")

    cap_cfg = sc["caps"]
    if cl.meme_class in cap_cfg:
        cap(cap_cfg[cl.meme_class], f"class={cl.meme_class}")
    if cl.german_evidence and cl.german < sc["german_gate"]:
        cap(cap_cfg["not_german"], "text is not German")
    if cl.meme_like < 0.3:
        cap(49, "meme likelihood < 0.3")
    if not analyzed:
        cap(sc["unanalysed_cap"], "not analysed (metadata only)")
    if label:                                   # a manual label never changes the automatic score; it is shown next to it
        caps.append(f"manual label: {label}")

    score = round(max(0.0, min(100.0, score)), 1)
    curation = "high" if score >= sc["high"] else "potential" if score >= sc["potential"] else "low"
    comps = {k: {"value": None if v is None else round(v, 3), "weight": round(weights[k], 3),
                 "contribution": round(weights[k] * v / wsum * 100 * gate, 2) if v is not None else None,
                 "evidence": ev} for k, (v, ev) in values.items()}
    confidence = round(min(1.0, 0.55 * sum(weights[k] for k in known) / (sum(weights.values()) or 1) + 0.45 * cl.confidence), 3)
    comps["_meta"] = {"raw": round(raw, 1), "topic_gate": round(gate, 3), "caps": caps, "confidence": confidence,
                      "analyzed": analyzed, "score_version": SCORE_VERSION, "scored_at": iso()}
    return score, comps, curation


def explain(comps: dict, limit: int = 6) -> list[str]:
    """Human-readable reasons, strongest contributions first."""
    meta = comps.get("_meta", {})
    rows = [(k, v) for k, v in comps.items() if k != "_meta" and v.get("contribution") is not None]
    rows.sort(key=lambda kv: -kv[1]["contribution"])
    out = [f"{k}={v['value']:.2f} (+{v['contribution']:.1f}){' [' + ', '.join(v['evidence'][:3]) + ']' if v['evidence'] else ''}"
           for k, v in rows[:limit]]
    unknown = [k for k, v in comps.items() if k != "_meta" and v.get("value") is None]
    if unknown:
        out.append("unknown: " + ", ".join(unknown))
    out += [f"cap: {c}" for c in meta.get("caps", [])]
    return out


# --------------------------------------------------------------------------- creators
def creator_stats(rows: list[dict], bio: str, cfg: dict) -> dict:
    """rows: dicts with meme_class, relevance_score, upload_ts, user_label (optional). Manual labels beat automatic ones."""
    pot = cfg["scoring"]["potential"]
    n = len(rows)
    rel = 0
    cls: Counter = Counter()
    for r in rows:
        lab = r.get("user_label") or ""
        is_rel = lab == "meme" or (lab == "" and r["meme_class"] in MEME_CLASSES and r["relevance_score"] >= pot)
        rel += is_rel
        cls["meme" if is_rel else (lab or r["meme_class"])] += 1
    ts = sorted((r["upload_ts"] for r in rows if r.get("upload_ts")), reverse=True)
    last = ts[0] if ts else 0.0
    recent = [t for t in ts if t >= time.time() - 30 * 86400]
    freq = float(len(recent))
    precision = rel / n if n else 0.0
    # shrink toward 0.2 for tiny samples so one lucky video does not crown a creator
    shrunk = (rel + 0.2 * 3) / (n + 3) if n else 0.0
    score = 100 * (0.8 * shrunk + 0.2 * min(1.0, freq / 8))
    bio_l = (bio or "").lower()
    if any(w in bio_l for w in ("meme", "humor", "comedy")) and any(w in bio_l for w in ("pyro", "feuerwerk")):
        score += 5
    score = round(min(100.0, score), 1)
    top = cls.most_common(1)[0][0] if cls else ""
    dom = Counter(r["meme_class"] for r in rows if r["meme_class"] in MEME_CLASSES)
    if n == 0:
        category = ""
    elif precision >= 0.5:
        k = dom.most_common(1)[0][0] if dom else "feuerwerk_meme"
        category = {"feuerwerk_meme": "A_pyro_meme", "pyro_insider": "B_pyro_insider", "feuerwerker_humor": "D_feuerwerker_humor",
                    "silvester_meme": "E_silvester_humor"}.get(k, "A_pyro_meme")
    elif precision >= 0.2:
        category = "C_mixed_content"
    elif top == "promo":
        category = "G_promo_shop"
    elif top in ("normal_footage",):
        category = "F_general_footage"
    elif top == "unrelated":
        category = "H_unrelated"
    else:
        category = "F_general_footage"
    return {"score": score, "total": n, "relevant": rel, "freq": freq, "category": category, "last_ts": last, "precision": round(precision, 3)}


# --------------------------------------------------------------------------- calibration from manual labels
def load_calibration(conn, cfg: dict) -> bool:
    """If `python main.py calibrate --apply` was run, use the learned weights/thresholds. Returns True if applied."""
    if not cfg["scoring"].get("use_calibration"):
        return False
    row = conn.execute("SELECT json FROM calibration WHERE applied=1 ORDER BY cal_id DESC LIMIT 1").fetchone()
    if not row:
        return False
    data = json.loads(row[0])
    if data.get("weights"):
        cfg["scoring"]["weights"] = {**cfg["scoring"]["weights"], **data["weights"]}
    if data.get("potential"):
        cfg["scoring"]["potential"] = data["potential"]
    return True


def recompute_creator(conn, cfg: dict, cid: int) -> None:
    rows = [dict(r) for r in conn.execute(
        "SELECT meme_class, relevance_score, meme_format, upload_ts, view_count, like_count, comment_count, share_count, user_label "
        "FROM memes WHERE creator_id=? AND corpus='pyro_de'", (cid,))]
    bio = conn.execute("SELECT bio FROM creators WHERE creator_id=?", (cid,)).fetchone()[0] or ""
    s = creator_stats(rows, bio, cfg)
    with conn:
        conn.execute("UPDATE creators SET relevance_score=?, total_videos=?, relevant_videos=?, posting_frequency=?, category=?, "
                     "last_video_ts=? WHERE creator_id=?",
                     (s["score"], s["total"], s["relevant"], s["freq"], s["category"], s["last_ts"], cid))
