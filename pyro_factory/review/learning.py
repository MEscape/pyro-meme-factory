"""Every label teaches the discovery. Called by `labels.set_label`, so the review window, the terminal cards, the JSON import and
`main.py label` all learn the same way.

* terms     - the words of the video count as good (meme) or bad (not meme) for the keyword learner; a correction of the
              algorithm counts `learning.correction_weight` times as much as a confirmation. Only the first label of a video counts,
              so changing your mind does not double-count.
* hashtags  - the non-generic hashtags of a video you called a meme become search candidates; a hashtag the system had already
              given up on is reactivated. Their precision is then measured on real results like every other hashtag.
* weights   - with enough labels the component weights and the threshold are re-calibrated automatically.
* taste     - the taste model (scoring/taste.py) is retrained and every stored score is recomputed, so the ranking you see
              changes with what you taught it. Nothing is deleted; the automatic score of a labelled video never uses its own label.
"""

from __future__ import annotations

import json
import logging

from pyro_factory.discovery.keywords import HASHTAG_STOP, record_terms
from pyro_factory.scoring import taste
from pyro_factory.scoring.classifier import Classification, classify
from pyro_factory.scoring.scoring import load_calibration, recompute_creator, video_score
from pyro_factory.util import iso, norm_tag

log = logging.getLogger("pyro_factory")


def learn(conn, cfg: dict, video_id: str, label: str) -> dict:
    """Returns what happened, for the window's status line: {"hashtags": [new candidates], "rescored": n}."""
    from pyro_factory.review.labels import calibrate                      # labels imports this module
    row = conn.execute("SELECT * FROM memes WHERE id=?", (video_id,)).fetchone()
    own = taste.own_weight(conn, cfg, video_id, label)
    learned = {"hashtags": [], "rescored": 0}
    if row is None or row["corpus"] != "pyro_de" or own is None:         # unsure teaches nothing
        return learned
    positive, weight = own
    first = conn.execute("SELECT COUNT(*) FROM label_history WHERE video_id=?", (video_id,)).fetchone()[0] == 1
    if first:
        record_terms(conn, cfg, f"{row['caption']} {row['overlay_text']}", row["creator_id"] or 0, positive, int(weight))
    if positive:
        learned["hashtags"] = _learn_hashtags(conn, row)
    if calibrate(conn, cfg, apply=True, min_each=2 * cfg["learning"]["calibrate_min_each"])["ready"]:
        load_calibration(conn, cfg)
    learned["rescored"] = rescore(conn, cfg)
    return learned


def _learn_hashtags(conn, row) -> list[str]:
    """New or revived hashtag candidates from one video you called a meme."""
    now, out = iso(), []
    with conn:
        for h in json.loads(row["hashtags_json"] or "[]"):
            h = norm_tag(h)
            if not (3 <= len(h) <= 30) or h in HASHTAG_STOP or h.isdigit():
                continue
            new = conn.execute("INSERT OR IGNORE INTO hashtags(hashtag,status,source,created_at,provenance,confidence) "
                               "VALUES(?,'candidate','extracted',?,'on a video you labelled as meme','learned')", (h, now)).rowcount
            revived = conn.execute("UPDATE hashtags SET status='candidate', active=1 WHERE hashtag=? AND status='dropped'", (h,)).rowcount
            if new or revived:
                out.append(h)
    return out


def rescore(conn, cfg: dict) -> int:
    """Recompute the stored score of every video with the current weights and the current taste model (no video is touched,
    nothing is re-analysed). Returns how many scores changed."""
    model = taste.load(conn, cfg)
    creators = {r["creator_id"]: r for r in conn.execute("SELECT creator_id, relevance_score, total_videos FROM creators")}
    changed = 0
    for m in conn.execute("SELECT m.*, va.classification_json FROM memes m LEFT JOIN video_analysis va ON va.video_id=m.id "
                          "WHERE m.corpus='pyro_de' AND m.score_components_json LIKE '{%' AND m.analysis_status<>'rejected'").fetchall():
        analysed = m["analysis_status"] == "done" and bool(m["classification_json"])
        tags = json.loads(m["hashtags_json"] or "[]")
        cr = creators.get(m["creator_id"])
        if analysed:
            cl = Classification(**json.loads(m["classification_json"]))
        else:
            cl = classify(m["caption"] or "", tags, cr["relevance_score"] / 100 if cr and cr["total_videos"] >= 5 else None)
        feats = taste.row_features(m)
        t = taste.value(model, conn, cfg, m["id"], m["user_label"] or "", feats)
        score, comps, curation = video_score(
            cl, views=m["view_count"], likes=m["like_count"], comments=m["comment_count"], shares=m["share_count"], upload_ts=m["upload_ts"],
            creator_score=cr["relevance_score"] if cr and cr["total_videos"] >= 3 else None, cfg=cfg, analyzed=analysed,
            label=m["user_label"] or "", taste=t)
        if score == m["relevance_score"] and curation == m["curation"] and json.loads(m["score_components_json"]).get("taste") == comps["taste"]:
            continue
        changed += 1
        blob = json.dumps(comps, ensure_ascii=False)
        with conn:
            conn.execute("UPDATE memes SET relevance_score=?, curation=?, score_components_json=?, score_confidence=? WHERE id=?",
                         (score, curation, blob, comps["_meta"]["confidence"], m["id"]))
            conn.execute("UPDATE video_analysis SET final_score=?, components_json=?, confidence=? WHERE video_id=?",
                         (score, blob, comps["_meta"]["confidence"], m["id"]))
    if changed:
        for cid in {m["creator_id"] for m in conn.execute("SELECT creator_id FROM memes WHERE corpus='pyro_de' AND creator_id IS NOT NULL")}:
            recompute_creator(conn, cfg, cid)
        log.info("Learning: %d score(s) updated", changed)
    return changed
