"""Keyword / hashtag lifecycle.

Researched terms come from research/lexicon.json (with provenance). Learned terms are written to the DB with
source='extracted'. A learned term is only promoted to a search keyword when several *different* creators used it
in videos that scored as relevant with decent precision, never because it is frequent. Real search results then
decide: precision is tracked per keyword and hashtag, measured on analysed / manually labelled videos when available.
"""

from __future__ import annotations

import logging
import re
import sqlite3

from pyro_factory.config import load_examples, load_lexicon
from pyro_factory.scoring.scoring import MEME_CLASSES
from pyro_factory.util import iso, norm_kw, norm_tag, strip_accents_lower

log = logging.getLogger("pyro_factory")

HASHTAG_STOP = {
    "fyp", "foryou", "foryoupage", "fy", "fypage", "viral", "trending", "tiktok", "tiktokgermany", "deutschland", "germany",
    "capcut", "xyzbca", "fypシ", "fypシ゚viral", "parati", "explore", "video", "reels", "shorts", "für", "dich", "neu",
    "new", "2025", "2026", "2027", "lustig", "funny",   # generic: never evidence, never learned
}
STOPWORDS = set("""der die das den dem des ein eine einen einem einer eines und oder aber wenn wie als dass ist sind war waren
 hat haben hatte wird werden wurde nicht kein keine mit von zu zum zur auf aus bei nach vor für fuer über ueber unter um an im in am
 es er sie wir ihr ich du mir mich dir dich uns euch sich mein meine meinen deine dein sein seine noch nur auch schon mal doch
 so da dann nun hier dort jetzt immer wieder mehr sehr ganz alle alles wer was wo wann warum man kann muss will soll""".split())


def seed_database(conn: sqlite3.Connection, cfg: dict) -> None:
    L = load_lexicon()
    now = iso()
    with conn:
        for k in L["keywords"]:
            conn.execute("INSERT OR IGNORE INTO keywords(keyword,category,status,source,created_at,provenance,confidence) "
                         "VALUES(?,?,?,?,?,?,?)", (norm_kw(k["term"]), k["category"], k["status"], "researched", now,
                                                   k["evidence"], k["confidence"]))
        for h in L["hashtags"]:
            conn.execute("INSERT OR IGNORE INTO hashtags(hashtag,status,source,created_at,provenance,confidence,generic) "
                         "VALUES(?,?,?,?,?,?,?)", (norm_tag(h["tag"]), h["status"], "researched", now, h["evidence"],
                                                   h["confidence"], int(h.get("generic", False))))
        seeds = [(c["username"], "config", c["evidence"]) for c in L["creators"]]
        seeds += [(u, "config", "config.json seed_creators") for u in cfg.get("seed_creators", [])]
        for u, src, ev in seeds:
            u = u.lower().lstrip("@")
            conn.execute("INSERT OR IGNORE INTO creators(username,profile_url,status,source,first_seen,provenance) "
                         "VALUES(?,?,?,?,?,?)", (u, f"https://www.tiktok.com/@{u}", "monitored", src, now, ev))
    seed_research_examples(conn)


def seed_research_examples(conn: sqlite3.Connection) -> None:
    """Keep the researched real examples (URL, creator, visible text, confidence) queryable next to the analysed videos."""
    with conn:
        for e in load_examples():
            vt = " | ".join(f"[{v['t']}] {v['text']!r} ({v['kind']})" for v in e.get("visible_text", []))
            conn.execute(
                "INSERT OR REPLACE INTO research_examples(example_id,platform,creator,url,video_id,caption,visible_text,visual,category,"
                "formats,mechanisms,why,confidence,source,label,labeler,inspected_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (e["id"], e["platform"], e["creator"], e["url"], e["url"].rstrip("/").split("/")[-1].split("=")[-1], e["caption"], vt,
                 e["visual"], e.get("category", ""), e.get("formats", ""), e.get("mechanisms", ""), e.get("why", ""), e["confidence"],
                 e["source"], e["label"], e["labeler"], "2026-11-21"))


# --------------------------------------------------------------------------- source precision
def _precision(found: int, relevant: int, analyzed: int, memes: int) -> float:
    """Measured precision if enough analysed/labelled videos exist, otherwise a smoothed metadata precision."""
    if analyzed >= 3:
        return (memes + 0.5) / (analyzed + 1.0)
    return (relevant + 1.0) / (found + 4.0)


def record_source_result(conn: sqlite3.Connection, table: str, c, cfg: dict, sid: int) -> None:
    idcol = "keyword_id" if table == "keywords" else "hashtag_id"
    with conn:
        conn.execute(f"UPDATE {table} SET videos_found=videos_found+?, relevant_videos=relevant_videos+?, "
                     f"times_searched=times_searched+1, last_searched=? WHERE {idcol}=?", (c.returned, c.relevant, iso(), sid))
    _rescore_source(conn, table, idcol, sid, cfg)


def _rescore_source(conn: sqlite3.Connection, table: str, idcol: str, sid: int, cfg: dict) -> None:
    r = conn.execute(f"SELECT status, source, videos_found, relevant_videos, analyzed_videos, meme_videos FROM {table} WHERE {idcol}=?",
                     (sid,)).fetchone()
    if not r:
        return
    p = _precision(r["videos_found"], r["relevant_videos"], r["analyzed_videos"], r["meme_videos"])
    status, active, ex = r["status"], 1, cfg["expansion"]
    n = r["analyzed_videos"] if r["analyzed_videos"] >= 3 else r["videos_found"]
    if status == "candidate" and r["videos_found"] >= ex["validate_after_found"] and p >= ex["validate_min_precision"]:
        status = "validated"
    elif status == "candidate" and n >= ex["drop_after_found"] and p < ex["drop_below_precision"]:
        status, active = "dropped", 0                 # learned/hypothesis terms that proved useless; seeds are never auto-dropped
    with conn:
        conn.execute(f"UPDATE {table} SET relevance_score=?, status=?, active=? WHERE {idcol}=?", (round(100 * p, 1), status, active, sid))


def refresh_source_precision(conn: sqlite3.Connection, cfg: dict) -> None:
    """Recompute measured precision for every keyword/hashtag from analysed + manually labelled videos.
    A video counts as a verified meme if a human said 'meme', or (no human label) analysis class is a meme class
    with score >= potential. Human 'not_meme'/'footage' always count as misses."""
    pot = cfg["scoring"]["potential"]
    cls = ",".join(f"'{c}'" for c in MEME_CLASSES)
    verdict = "(m.user_label<>'' OR m.analysis_status='done')"
    is_meme = (f"(m.user_label='meme' OR (m.user_label='' AND m.meme_class IN ({cls}) AND m.relevance_score>={pot}))")
    for table, idcol in (("keywords", "keyword_id"), ("hashtags", "hashtag_id")):
        rows = conn.execute(
            f"SELECT h.{idcol} AS sid, COUNT(DISTINCT m.id) AS n, "
            f"COUNT(DISTINCT CASE WHEN {is_meme} THEN m.id END) AS k FROM discovery_history h JOIN memes m ON m.id=h.video_id "
            f"WHERE h.{idcol} IS NOT NULL AND {verdict} GROUP BY h.{idcol}").fetchall()
        with conn:
            conn.execute(f"UPDATE {table} SET analyzed_videos=0, meme_videos=0")
            for r in rows:
                conn.execute(f"UPDATE {table} SET analyzed_videos=?, meme_videos=? WHERE {idcol}=?", (r["n"], r["k"], r["sid"]))
        for (sid,) in conn.execute(f"SELECT {idcol} FROM {table}").fetchall():
            _rescore_source(conn, table, idcol, sid, cfg)


# --------------------------------------------------------------------------- learning
def candidate_terms(text: str) -> list[str]:
    toks = re.findall(r"[A-Za-zÄÖÜäöüß0-9']+|[.!?,;:\n]", re.sub(r"https?://\S+|[@#]\S+", " ", text or "").lower())
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        for w in run:
            if len(w) >= 5:
                out.append(w)
        for a, b in zip(run, run[1:]):
            out.append(f"{a} {b}")
        run.clear()

    for t in toks:
        punct = len(t) == 1 and not t.isalnum()
        if punct or t in STOPWORDS:
            flush()                      # phrases never span punctuation or stopwords
        elif not t.isdigit() and len(t) >= 3:
            run.append(t)
    flush()
    return list(dict.fromkeys(out))


def record_terms(conn: sqlite3.Connection, cfg: dict, text: str, creator_id: int, good: bool, weight: int = 1) -> None:
    """Count candidate terms of one video. `good` = the video scored as relevant (so the term co-occurs with relevance);
    `weight` > 1 lets a human correction count more than an automatic guess."""
    now = iso()
    with conn:
        for t in candidate_terms(text):
            conn.execute("INSERT INTO term_stats(term,seen_total,seen_relevant,first_seen,last_seen) VALUES(?,?,?,?,?) "
                         "ON CONFLICT(term) DO UPDATE SET seen_total=seen_total+excluded.seen_total, "
                         "seen_relevant=seen_relevant+excluded.seen_relevant, last_seen=excluded.last_seen",
                         (t, weight, weight * int(good), now, now))
            if good:
                conn.execute("INSERT OR IGNORE INTO term_creators(term,creator_id) VALUES(?,?)", (t, creator_id))


def promote_terms(conn: sqlite3.Connection, cfg: dict) -> list[str]:
    ex = cfg["expansion"]
    fw = set(load_lexicon()["fireworks_terms"])
    rows = conn.execute(
        "SELECT t.term, t.seen_total, t.seen_relevant, COUNT(DISTINCT c.creator_id) AS creators FROM term_stats t "
        "JOIN term_creators c ON c.term=t.term GROUP BY t.term HAVING creators>=? AND t.seen_relevant>=?",
        (ex["min_creators"], ex["min_relevant"])).fetchall()
    known = {r[0] for r in conn.execute("SELECT keyword FROM keywords")}
    cands = []
    for r in rows:
        term = norm_kw(r["term"])
        if term in known or r["seen_relevant"] / max(1, r["seen_total"]) < ex["min_precision"]:
            continue
        if term in HASHTAG_STOP:
            continue
        has_fw = any(w in fw for w in strip_accents_lower(term).split())
        cands.append((-r["creators"], -int(has_fw), -len(term), term))
    cands.sort()
    added = [c[3] for c in cands[: ex["max_new_per_cycle"]]]
    with conn:
        for term in added:
            conn.execute("INSERT OR IGNORE INTO keywords(keyword,category,status,source,created_at,provenance,confidence) "
                         "VALUES(?,'learned','candidate','extracted',?,?,?)",
                         (term, iso(), "co-occurred with relevant videos from >= %d creators" % ex["min_creators"], "learned"))
    return added


def prune_terms(conn: sqlite3.Connection, cutoff_iso: str) -> None:
    with conn:
        conn.execute("DELETE FROM term_stats WHERE last_seen<? AND seen_relevant=0", (cutoff_iso,))
        conn.execute("DELETE FROM term_creators WHERE term NOT IN (SELECT term FROM term_stats)")
