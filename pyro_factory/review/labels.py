"""Manual labels (append-only history) and calibration of weights/thresholds from those labels."""

from __future__ import annotations

import json

from pyro_factory.discovery.keywords import refresh_source_precision
from pyro_factory.review import learning
from pyro_factory.scoring.scoring import recompute_creator
from pyro_factory.util import iso, normalize_url, tiktok_video_id

LABELS = ("meme", "not_meme", "footage", "unsure")
POSITIVE = {"meme"}


def find_video(conn, key: str):
    key = key.strip()
    vid = tiktok_video_id(key)
    return conn.execute("SELECT * FROM memes WHERE id=? OR id=? OR source_video_id=? OR url=? OR normalized_url=? OR source_key=?",
                        (key, f"tt_{key}", vid or key, key, normalize_url(key), f"tiktok:{vid or key}")).fetchone()


def set_label(conn, cfg, video_id: str, label: str, note: str = "", source: str = "human") -> dict:
    """Store the label (history kept) and let the discovery learn from it. Returns what was learned (see learning.learn)."""
    r = conn.execute("SELECT relevance_score, meme_class, score_components_json, creator_id FROM memes WHERE id=?", (video_id,)).fetchone()
    now = iso()
    with conn:
        conn.execute("INSERT INTO label_history(video_id,label,labeled_at,note,score_at_label,class_at_label,components_json,source) "
                     "VALUES(?,?,?,?,?,?,?,?)", (video_id, label, now, note, r["relevance_score"], r["meme_class"],
                                                 r["score_components_json"], source))
        conn.execute("UPDATE memes SET user_label=?, label_at=?, updated_at=? WHERE id=?", (label, now, now, video_id))
    if r["creator_id"]:
        recompute_creator(conn, cfg, r["creator_id"])
    refresh_source_precision(conn, cfg)
    return learning.learn(conn, cfg, video_id, label)


def _labeled(conn, cfg) -> list[tuple[int, float, dict]]:
    rows = conn.execute("SELECT user_label, relevance_score, score_components_json FROM memes WHERE corpus='pyro_de' AND user_label IN "
                        "('meme','not_meme','footage')").fetchall()
    out = []
    for r in rows:
        comps = json.loads(r["score_components_json"] or "{}") if (r["score_components_json"] or "").startswith("{") else {}
        out.append((1 if r["user_label"] in POSITIVE else 0, r["relevance_score"], {k: v["value"] for k, v in comps.items() if k != "_meta"}))
    return out


def _prf(data, thr):
    tp = sum(1 for y, s, _ in data if y and s >= thr)
    fp = sum(1 for y, s, _ in data if not y and s >= thr)
    fn = sum(1 for y, s, _ in data if y and s < thr)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def calibrate(conn, cfg, apply: bool = False, min_each: int = 5) -> dict:
    data = _labeled(conn, cfg)
    pos, neg = [d for d in data if d[0]], [d for d in data if not d[0]]
    res = {"n_pos": len(pos), "n_neg": len(neg), "ready": len(pos) >= min_each and len(neg) >= min_each}
    if not res["ready"]:
        return res
    cur = cfg["scoring"]["potential"]
    best = max(range(30, 95, 5), key=lambda t: (_prf(data, t)[2], -abs(t - cur)))
    res.update(current_threshold=cur, current_prf=_prf(data, cur), best_threshold=best, best_prf=_prf(data, best))
    w = {k: v for k, v in cfg["scoring"]["weights"].items() if k != "taste"}     # taste is trained on the same labels: no learning from itself
    diffs = {}
    for k in w:
        a = [d[2][k] for d in pos if d[2].get(k) is not None]
        b = [d[2][k] for d in neg if d[2].get(k) is not None]
        diffs[k] = (sum(a) / len(a) - sum(b) / len(b)) if a and b else 0.0
    # blend 50/50 with the current weights: labels nudge the weights, they do not replace the research
    raw = {k: max(0.02, 0.5 * w[k] + 0.5 * (max(0.0, diffs[k]) / (sum(max(0.0, x) for x in diffs.values()) or 1))) for k in w}
    tot = sum(raw.values())
    res["weights"] = {k: round(v / tot, 3) for k, v in raw.items()}
    res["component_separation"] = {k: round(v, 3) for k, v in diffs.items()}
    res["potential"] = best
    if apply:
        with conn:
            conn.execute("UPDATE calibration SET applied=0")
            conn.execute("INSERT INTO calibration(created_at,n_pos,n_neg,json,applied) VALUES(?,?,?,?,1)",
                         (iso(), len(pos), len(neg), json.dumps({"weights": res["weights"], "potential": best})))
    return res
