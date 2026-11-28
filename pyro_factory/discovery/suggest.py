"""AI term suggestions: from memes you (or a high score) verified, ask the model for search phrases/hashtags that would find
more of the same. They enter as experimental 'candidate' terms (source 'ai_suggested'); their real precision is measured like
any other term and weak ones are dropped automatically."""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Callable

from pyro_factory.ai import tasks as ai_tasks
from pyro_factory.ai.client import AiError
from pyro_factory.db import get_state, set_state
from pyro_factory.discovery.keywords import HASHTAG_STOP
from pyro_factory.util import iso, iso_in, norm_kw, norm_tag

log = logging.getLogger("pyro_factory")


def verified_examples(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT m.overlay_text, m.caption, va.categories_json, va.formats_json FROM memes m JOIN video_analysis va ON va.video_id=m.id "
        "WHERE m.corpus='pyro_de' AND (m.user_label='meme' OR (m.user_label='' AND m.analysis_status='done' AND m.curation='high')) "
        "ORDER BY m.user_label='meme' DESC, m.relevance_score DESC LIMIT 20").fetchall()
    return [{"overlay_text": r["overlay_text"], "caption": (r["caption"] or "")[:120], "categories": json.loads(r["categories_json"] or "[]"),
             "formats": json.loads(r["formats_json"] or "[]")} for r in rows]


def suggest_terms(conn: sqlite3.Connection, cfg: dict, suggest_fn: Callable = ai_tasks.suggest, force: bool = False) -> list[str]:
    s = cfg["ai"]["suggest"]
    if not s["enabled"] and not force:
        return []
    if not force and get_state(conn, "last_suggest_at", "") > iso_in(-s["cooldown_hours"]):
        return []
    ex = verified_examples(conn)
    if len(ex) < s["min_verified"]:
        return []
    known = {r[0] for r in conn.execute("SELECT keyword FROM keywords")} | {r[0] for r in conn.execute("SELECT hashtag FROM hashtags")}
    try:
        r = suggest_fn(ex, known, cfg)
    except AiError as e:
        log.warning("term suggestion failed: %s", e)
        return []
    added, now = [], iso()
    prov = f"AI suggestion from {len(ex)} verified memes ({r.model})"
    with conn:
        for k in r.data["keywords"]:
            k = norm_kw(k)
            if k and k not in known and conn.execute("INSERT OR IGNORE INTO keywords(keyword,category,status,source,created_at,provenance,confidence) "
                                                    "VALUES(?,'ai','candidate','ai_suggested',?,?,'hypothesis')", (k, now, prov)).rowcount:
                added.append(k)
        for h in r.data["hashtags"]:
            h = norm_tag(h)
            if 3 <= len(h) <= 30 and h not in HASHTAG_STOP and h not in known and conn.execute(
                    "INSERT OR IGNORE INTO hashtags(hashtag,status,source,created_at,provenance,confidence) "
                    "VALUES(?,'candidate','ai_suggested',?,?,'hypothesis')", (h, now, prov)).rowcount:
                added.append("#" + h)
    set_state(conn, "last_suggest_at", now)
    if added:
        log.info("AI suggested %d new term(s): %s", len(added), ", ".join(added))
    return added
