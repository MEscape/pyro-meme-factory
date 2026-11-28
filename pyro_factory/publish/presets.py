"""Deutsche One-Click Hashtag-, Keyword-, Titel- und Beschreibungs-Vorlagen + automatischer Upload-Metadata-Builder.

- Hashtags (#...) und YouTube-Tags/Keywords (snippet.tags ohne #) bleiben sauber getrennt.
- Erfindet niemals Performance-Zahlen; Quellenhinweis & Datum bleiben transparent gespeichert.
- Rein deutschsprachige Pyro-Nischen-Datenbank (inkl. automatischer Bereinigung alter englischer Built-in-Einträge).
"""

from __future__ import annotations

import json
import random

from pyro_factory.publish.validation import (
    MAX_HASHTAGS_POLICY,
    MAX_TAGS_TOTAL_CHARS,
    MAX_TITLE_CHARS,
    append_hashtags_to_description,
    build_overlay_title,
    dedupe_hashtags,
    normalize_hashtag,
    parse_tags_input,
    trim_tags_to_limit,
)
from pyro_factory.util import iso

SEED_DATE = "2026-11-26"
CURATED_SOURCE = "Pyro Factory Nischen-Bibliothek (DE)"

# ------------------------------------------------------------------ 6 fokussierte deutsche Hashtag-Gruppen
BUILTIN_HASHTAG_GROUPS: list[dict] = [
    {
        "name": "Pyro Allgemein",
        "category": "pyro_general",
        "language": "de",
        "description": "Kern-Hashtags für Feuerwerk, Pyrotechnik und Silvester.",
        "tags": [
            "pyro", "feuerwerk", "pyrotechnik", "pyrolife", "pyros", "silvester",
            "feuerwerksliebe", "pyro4life", "pyroforlife", "feuerwerk2026", "silvester2026",
            "boeller", "raketen", "feuerwerksbatterie", "leuchtfeuerwerk", "fireworks",
        ],
    },
    {
        "name": "Pyro Humor",
        "category": "pyro_humor",
        "language": "de",
        "description": "Pyro-Memes, lustige Silvester-Momente und Relatable-Humor.",
        "tags": [
            "pyromemes", "pyromeme", "pyrohumor", "feuerwerkmemes", "feuerwerkmeme",
            "silvestermemes", "pyromoments", "lustig", "witzig", "relatable",
            "deutschermeme", "memesdeutsch", "pyroprobleme", "pyroalltag", "nurpyrosverstehendas",
        ],
    },
    {
        "name": "Silvester & Einkauf",
        "category": "silvester_shopping",
        "language": "de",
        "description": "29.12., Discounter-Einkaufstour, Lidl, Aldi, Einkaufsliste & Countdown.",
        "tags": [
            "einkaufstour", "feuerwerkeinkaufstour", "einkaufsliste", "lidlfeuerwerk",
            "aldifeuerwerk", "silvestervorfreude", "silvestercountdown", "verkaufstage",
            "29dezember", "prospekte", "silvestereinkauf", "kofferraumvoll", "pyroeinkauf",
        ],
    },
    {
        "name": "Pyro Community",
        "category": "community",
        "language": "de",
        "description": "Pyro-Szene, Community, Pyro-Bros und Feuerwerker.",
        "tags": [
            "pyrocommunity", "pyrofans", "feuerwerkcommunity", "pyrotechniker",
            "pyrofamily", "pyroszene", "feuerwerker", "pyrofreunde", "pyrobro",
            "pyrobruder", "pyrocrew", "pyrodeutschland", "pyroherz", "keinboellerverbot",
        ],
    },
    {
        "name": "Shorts & Viral",
        "category": "shorts",
        "language": "de",
        "description": "YouTube Shorts Reichweiten-Hashtags für den deutschen Feed.",
        "tags": [
            "shorts", "youtubeshorts", "viralshorts", "deutschshorts", "shortsdeutsch",
            "memes", "funnymemes", "viral", "trending", "fyp", "fürdich", "meme",
        ],
    },
    {
        "name": "POV, Marken & Dark",
        "category": "pov_insider",
        "language": "de",
        "description": "POV, Reaction, MemeCut, Marken (Funke, Weco, Nico) & schwarzer Humor.",
        "tags": [
            "pov", "povmeme", "reaction", "memecut", "funke", "weco", "nico", "lesli",
            "verbundfeuerwerk", "f2feuerwerk", "darkhumor", "savagememes", "kontostand",
            "eltern", "nachbarn", "pyrosucht",
        ],
    },
]

# ------------------------------------------------------------------ 3 deutsche YouTube-Keyword-Presets (KEINE Hashtags)
BUILTIN_KEYWORD_PRESETS: list[dict] = [
    {
        "name": "Pyro Memes Deutsch",
        "category": "pyro_humor",
        "language": "de",
        "keywords": [
            "pyro meme", "pyro memes deutsch", "feuerwerk meme", "silvester meme", "pyro humor",
            "feuerwerk lustig", "pyro community deutschland", "silvester memes deutsch",
            "nur pyros verstehen das", "pyro shorts", "feuerwerk shorts", "lustige feuerwerk videos",
        ],
    },
    {
        "name": "Silvester & Einkaufstour",
        "category": "silvester_shopping",
        "language": "de",
        "keywords": [
            "feuerwerk einkaufstour", "silvester einkaufstour", "lidl feuerwerk", "aldi feuerwerk",
            "feuerwerk einkaufsliste", "lidl am 29.12", "silvester countdown", "feuerwerk prospekte",
            "pyro einkauf meme", "silvester vorfreude", "feuerwerk verkauf",
        ],
    },
    {
        "name": "Pyro Szene, POV & Marken",
        "category": "community",
        "language": "de",
        "keywords": [
            "pov pyro", "pov feuerwerk", "pyro reaction meme", "memecut pyro", "funke feuerwerk",
            "weco feuerwerk", "nico feuerwerk", "lesli feuerwerk", "verbundfeuerwerk",
            "boeller meme", "f2 feuerwerk", "pyro szene", "pyro bro",
        ],
    },
]

# ------------------------------------------------------------------ Deutsche Titel-Vorlagen (alle 14 gewünschten + 5 weitere)
BUILTIN_TITLE_PRESETS: list[dict] = [
    {"text": "Like wenn du das auch so siehst 😂", "category": "engagement", "language": "de", "groups": ["Pyro Humor", "Shorts & Viral"]},
    {"text": "Schicke das deinem Bro 💀", "category": "engagement", "language": "de", "groups": ["Pyro Humor", "Pyro Community", "Shorts & Viral"]},
    {"text": "So true. Jeder Pyro kennt das.", "category": "relatable", "language": "de", "groups": ["Pyro Allgemein", "Pyro Humor", "Shorts & Viral"]},
    {"text": "Wer kennt es? 😂", "category": "engagement", "language": "de", "groups": ["Pyro Humor", "Shorts & Viral"]},
    {"text": "Nur echte Pyros verstehen das.", "category": "insider", "language": "de", "groups": ["Pyro Community", "Pyro Humor", "Shorts & Viral"]},
    {"text": "POV: Du bist in der Pyro-Community.", "category": "pov", "language": "de", "groups": ["POV, Marken & Dark", "Pyro Community", "Shorts & Viral"]},
    {"text": "Das ist einfach zu real 💀", "category": "savage", "language": "de", "groups": ["POV, Marken & Dark", "Pyro Humor", "Shorts & Viral"]},
    {"text": "Jeder kennt diesen Moment.", "category": "relatable", "language": "de", "groups": ["Pyro Humor", "Shorts & Viral"]},
    {"text": "Markiere deinen Pyro-Bro.", "category": "engagement", "language": "de", "groups": ["Pyro Community", "Pyro Humor", "Shorts & Viral"]},
    {"text": "Wenn du weißt, weißt du.", "category": "insider", "language": "de", "groups": ["Pyro Community", "POV, Marken & Dark", "Shorts & Viral"]},
    {"text": "Dieser Moment ist einfach anders.", "category": "relatable", "language": "de", "groups": ["Pyro Allgemein", "Pyro Humor", "Shorts & Viral"]},
    {"text": "Pyro-Community in a nutshell.", "category": "insider", "language": "de", "groups": ["Pyro Community", "Pyro Humor", "Shorts & Viral"]},
    {"text": "Das passiert jedes Mal.", "category": "relatable", "language": "de", "groups": ["Pyro Humor", "Silvester & Einkauf", "Shorts & Viral"]},
    {"text": "Ich kann nicht der Einzige sein 😂", "category": "engagement", "language": "de", "groups": ["Pyro Humor", "Shorts & Viral"]},
    {"text": "29.12. um 06:59 Uhr vor Lidl 💀", "category": "shopping", "language": "de", "groups": ["Silvester & Einkauf", "Pyro Humor", "Shorts & Viral"]},
    {"text": "Mein Kontostand nach der Einkaufstour 😂", "category": "shopping", "language": "de", "groups": ["Silvester & Einkauf", "POV, Marken & Dark", "Shorts & Viral"]},
    {"text": "Sobald meine Eltern die Bestellung sehen 💀", "category": "relatable", "language": "de", "groups": ["Pyro Humor", "POV, Marken & Dark", "Shorts & Viral"]},
    {"text": "Warum ist das einfach 100% wahr 😭", "category": "relatable", "language": "de", "groups": ["Pyro Humor", "Shorts & Viral"]},
    {"text": "Normalster Tag in der Pyro-Szene 🔥", "category": "insider", "language": "de", "groups": ["Pyro Community", "Pyro Allgemein", "Shorts & Viral"]},
]

# ------------------------------------------------------------------ Deutsche Beschreibungs-Vorlagen
BUILTIN_DESCRIPTION_TEMPLATES: list[dict] = [
    {
        "name": "Pyro-Bro Engagement",
        "category": "engagement",
        "language": "de",
        "body": "Kennst du diesen Moment? 😂\n\nMarkiere deinen Pyro-Bro!\n\n{hashtags}",
        "pinned_comment": "Schick das deinem Pyro-Bro 😂🔥",
    },
    {
        "name": "Overlay-Text + CTA",
        "category": "relatable",
        "language": "de",
        "body": "{overlay_text}\n\nJeder echte Pyro kennt es 😂 Abonnieren für mehr Pyro-Memes!\n\n{hashtags}",
        "pinned_comment": "1–10: Wie real ist das? 💀🔥",
    },
    {
        "name": "Minimal Clean",
        "category": "minimal",
        "language": "de",
        "body": "{hook}\n\n{hashtags}",
        "pinned_comment": "Wer kennt es noch? 😂",
    },
    {
        "name": "Silvester Einkaufstour",
        "category": "shopping",
        "language": "de",
        "body": "Bald ist es wieder so weit! 🔥\n{overlay_text}\n\nLidl, Aldi oder Fachhandel am 29.12.?\n\n{hashtags}",
        "pinned_comment": "Team Lidl oder Team Fachhandel? 👇🔥",
    },
]

_ACTIVE_GROUP_NAMES = {g["name"] for g in BUILTIN_HASHTAG_GROUPS}
_ACTIVE_KW_NAMES = {k["name"] for k in BUILTIN_KEYWORD_PRESETS}
_ACTIVE_TITLE_TEXTS = {t["text"] for t in BUILTIN_TITLE_PRESETS}
_ACTIVE_DESC_NAMES = {d["name"] for d in BUILTIN_DESCRIPTION_TEMPLATES}


def seed_all_presets(conn) -> dict[str, int]:
    """Seed built-in German presets (idempotent) and remove obsolete built-in English entries without touching user rows."""
    now = iso()
    counts = {"groups": 0, "hashtags": 0, "keywords": 0, "titles": 0, "descriptions": 0}
    with conn:
        # Clean up obsolete built-in EN/old entries while keeping all user-created (builtin=0) entries untouched
        old_groups = conn.execute("SELECT group_id, name FROM hashtag_groups WHERE builtin=1").fetchall()
        for r in old_groups:
            if r["name"] not in _ACTIVE_GROUP_NAMES:
                conn.execute("DELETE FROM hashtag_items WHERE group_id=?", (r["group_id"],))
                conn.execute("DELETE FROM hashtag_groups WHERE group_id=?", (r["group_id"],))
        for r in conn.execute("SELECT preset_id, name FROM keyword_presets WHERE builtin=1").fetchall():
            if r["name"] not in _ACTIVE_KW_NAMES:
                conn.execute("DELETE FROM keyword_presets WHERE preset_id=?", (r["preset_id"],))
        for r in conn.execute("SELECT preset_id, text FROM title_presets WHERE builtin=1").fetchall():
            if r["text"] not in _ACTIVE_TITLE_TEXTS:
                conn.execute("DELETE FROM title_presets WHERE preset_id=?", (r["preset_id"],))
        for r in conn.execute("SELECT template_id, name FROM description_templates WHERE builtin=1").fetchall():
            if r["name"] not in _ACTIVE_DESC_NAMES:
                conn.execute("DELETE FROM description_templates WHERE template_id=?", (r["template_id"],))

        for g in BUILTIN_HASHTAG_GROUPS:
            row = conn.execute("SELECT group_id FROM hashtag_groups WHERE name=?", (g["name"],)).fetchone()
            if row:
                gid = row["group_id"]
            else:
                gid = conn.execute(
                    "INSERT INTO hashtag_groups(name,category,language,description,builtin,source_note,source_date,created_at,updated_at) "
                    "VALUES(?,?,?,?,1,?,?,?,?)",
                    (g["name"], g["category"], "de", g["description"], CURATED_SOURCE, SEED_DATE, now, now),
                ).lastrowid
                counts["groups"] += 1
            for raw_tag in g["tags"]:
                clean = raw_tag.strip().lstrip("#").lower()
                if not clean:
                    continue
                exists = conn.execute("SELECT 1 FROM hashtag_items WHERE group_id=? AND tag=?", (gid, clean)).fetchone()
                if not exists:
                    conn.execute(
                        "INSERT INTO hashtag_items(group_id,tag,display_tag,language,source_note,source_date,created_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (gid, clean, f"#{clean}", "de", CURATED_SOURCE, SEED_DATE, now),
                    )
                    counts["hashtags"] += 1

        for kp in BUILTIN_KEYWORD_PRESETS:
            if not conn.execute("SELECT 1 FROM keyword_presets WHERE name=?", (kp["name"],)).fetchone():
                conn.execute(
                    "INSERT INTO keyword_presets(name,category,language,keywords_json,builtin,created_at,updated_at) "
                    "VALUES(?,?,?,?,1,?,?)",
                    (kp["name"], kp["category"], "de", json.dumps(kp["keywords"]), now, now),
                )
                counts["keywords"] += 1

        for tp in BUILTIN_TITLE_PRESETS:
            if not conn.execute("SELECT 1 FROM title_presets WHERE text=?", (tp["text"],)).fetchone():
                conn.execute(
                    "INSERT INTO title_presets(text,category,language,suggested_groups_json,builtin,created_at,updated_at) "
                    "VALUES(?,?,?,?,1,?,?)",
                    (tp["text"], tp["category"], "de", json.dumps(tp["groups"]), now, now),
                )
                counts["titles"] += 1

        for dt in BUILTIN_DESCRIPTION_TEMPLATES:
            if not conn.execute("SELECT 1 FROM description_templates WHERE name=?", (dt["name"],)).fetchone():
                conn.execute(
                    "INSERT INTO description_templates(name,category,language,body,pinned_comment,builtin,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,1,?,?)",
                    (dt["name"], dt["category"], "de", dt["body"], dt["pinned_comment"], now, now),
                )
                counts["descriptions"] += 1
    return counts


# ------------------------------------------------------------------ Hashtag Groups & Items CRUD
def list_hashtag_groups(conn, query: str = "", language: str = "", favorites_only: bool = False) -> list[dict]:
    seed_all_presets(conn)
    sql = "SELECT * FROM hashtag_groups WHERE 1=1"
    params: list = []
    if favorites_only:
        sql += " AND favorite=1"
    sql += " ORDER BY favorite DESC, usage_count DESC, builtin DESC, group_id ASC"
    groups = conn.execute(sql, params).fetchall()
    words = (query or "").lower().split()
    out: list[dict] = []
    for g in groups:
        items = conn.execute(
            "SELECT * FROM hashtag_items WHERE group_id=? ORDER BY favorite DESC, usage_count DESC, tag ASC",
            (g["group_id"],),
        ).fetchall()
        tags = [r["display_tag"] or f"#{r['tag']}" for r in items]
        hay = f"{g['name']} {g['category']} {g['description']} {' '.join(tags)}".lower()
        if words and not all(w in hay for w in words):
            continue
        d = dict(g)
        d["items"] = [dict(i) for i in items]
        d["tags"] = tags
        out.append(d)
    return out


def list_hashtags(
    conn,
    query: str = "",
    group_id: int | None = None,
    favorites_only: bool = False,
    recent_only: bool = False,
    limit: int = 300,
) -> list[dict]:
    seed_all_presets(conn)
    sql = (
        "SELECT i.*, g.name AS group_name FROM hashtag_items i "
        "LEFT JOIN hashtag_groups g ON g.group_id=i.group_id WHERE 1=1"
    )
    params: list = []
    if group_id is not None:
        sql += " AND i.group_id=?"
        params.append(group_id)
    if favorites_only:
        sql += " AND i.favorite=1"
    if recent_only:
        sql += " AND i.last_used_at IS NOT NULL ORDER BY i.last_used_at DESC, i.usage_count DESC"
    else:
        sql += " ORDER BY i.favorite DESC, i.usage_count DESC, i.tag ASC"
    rows = conn.execute(sql, params).fetchall()
    words = [w.lstrip("#") for w in (query or "").lower().split()]
    out = []
    for r in rows:
        hay = f"{r['tag']} {r['group_name'] or ''}".lower()
        if words and not all(w in hay for w in words):
            continue
        out.append(dict(r))
        if len(out) >= limit:
            break
    return out


def create_hashtag_group(
    conn,
    name: str,
    tags: list[str],
    category: str = "custom",
    language: str = "de",
    description: str = "",
    group_id: int | None = None,
) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Gruppenname darf nicht leer sein.")
    cleaned_tags = dedupe_hashtags(tags)
    now = iso()
    with conn:
        if group_id is not None:
            conn.execute(
                "UPDATE hashtag_groups SET name=?,category=?,language='de',description=?,updated_at=? WHERE group_id=?",
                (name, category, description, now, group_id),
            )
            conn.execute("DELETE FROM hashtag_items WHERE group_id=?", (group_id,))
            gid = group_id
        else:
            gid = conn.execute(
                "INSERT INTO hashtag_groups(name,category,language,description,builtin,source_note,source_date,created_at,updated_at) "
                "VALUES(?,?,'de',?,0,'Eigene Gruppe',?,?,?)",
                (name, category, description, now[:10], now, now),
            ).lastrowid
        for h in cleaned_tags:
            raw = h.lstrip("#").lower()
            conn.execute(
                "INSERT OR IGNORE INTO hashtag_items(group_id,tag,display_tag,language,source_note,source_date,created_at) "
                "VALUES(?,?,?,'de','Eigene Gruppe',?,?)",
                (gid, raw, h, now[:10], now),
            )
    return gid


def delete_hashtag_group(conn, group_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM hashtag_items WHERE group_id=?", (group_id,))
        conn.execute("DELETE FROM hashtag_groups WHERE group_id=?", (group_id,))


def add_hashtag_item(conn, group_id: int, tag: str, language: str = "de") -> int:
    h = normalize_hashtag(tag)
    if not h:
        raise ValueError("Hashtag darf nicht leer sein.")
    raw = h.lstrip("#").lower()
    now = iso()
    with conn:
        existing = conn.execute("SELECT item_id FROM hashtag_items WHERE group_id=? AND tag=?", (group_id, raw)).fetchone()
        if existing:
            return existing["item_id"]
        return conn.execute(
            "INSERT INTO hashtag_items(group_id,tag,display_tag,language,source_note,source_date,created_at) VALUES(?,?,?,'de','Eigener Hashtag',?,?)",
            (group_id, raw, h, now[:10], now),
        ).lastrowid


def delete_hashtag_item(conn, item_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM hashtag_items WHERE item_id=?", (item_id,))


def toggle_hashtag_favorite(conn, item_id: int) -> bool:
    row = conn.execute("SELECT favorite FROM hashtag_items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        return False
    val = 0 if row["favorite"] else 1
    with conn:
        conn.execute("UPDATE hashtag_items SET favorite=? WHERE item_id=?", (val, item_id))
    return bool(val)


def toggle_group_favorite(conn, group_id: int) -> bool:
    row = conn.execute("SELECT favorite FROM hashtag_groups WHERE group_id=?", (group_id,)).fetchone()
    if not row:
        return False
    val = 0 if row["favorite"] else 1
    with conn:
        conn.execute("UPDATE hashtag_groups SET favorite=?, updated_at=? WHERE group_id=?", (val, iso(), group_id))
    return bool(val)


def record_hashtags_used(conn, hashtags: list[str], group_ids: list[int] | None = None) -> None:
    now = iso()
    with conn:
        for h in dedupe_hashtags(hashtags):
            raw = h.lstrip("#").lower()
            conn.execute("UPDATE hashtag_items SET usage_count=usage_count+1, last_used_at=? WHERE tag=?", (now, raw))
        for gid in group_ids or []:
            conn.execute("UPDATE hashtag_groups SET usage_count=usage_count+1, updated_at=? WHERE group_id=?", (now, gid))


def combine_hashtag_groups(conn, group_ids: list[int], extra_hashtags: list[str] | None = None, max_tags: int | None = None) -> list[str]:
    """Merge multiple hashtag groups + extra hashtags automatically without duplicates."""
    collected: list[str] = []
    for gid in group_ids:
        rows = conn.execute(
            "SELECT display_tag, tag FROM hashtag_items WHERE group_id=? ORDER BY favorite DESC, usage_count DESC, item_id ASC",
            (gid,),
        ).fetchall()
        for r in rows:
            collected.append(r["display_tag"] or f"#{r['tag']}")
    collected.extend(extra_hashtags or [])
    merged = dedupe_hashtags(collected)
    return merged[:max_tags] if max_tags is not None else merged


# ------------------------------------------------------------------ Keyword Presets & Saved Combos
def list_keyword_presets(conn, query: str = "", language: str = "") -> list[dict]:
    seed_all_presets(conn)
    rows = conn.execute("SELECT * FROM keyword_presets ORDER BY favorite DESC, usage_count DESC, name ASC").fetchall()
    words = (query or "").lower().split()
    out = []
    for r in rows:
        kws = json.loads(r["keywords_json"] or "[]")
        hay = f"{r['name']} {r['category']} {' '.join(kws)}".lower()
        if words and not all(w in hay for w in words):
            continue
        d = dict(r)
        d["keywords"] = kws
        out.append(d)
    return out


def save_keyword_preset(
    conn,
    name: str,
    keywords: list[str] | str,
    category: str = "custom",
    language: str = "de",
    preset_id: int | None = None,
) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Preset-Name darf nicht leer sein.")
    clean = trim_tags_to_limit(parse_tags_input(keywords), MAX_TAGS_TOTAL_CHARS)
    now = iso()
    with conn:
        if preset_id is not None:
            conn.execute(
                "UPDATE keyword_presets SET name=?,category=?,language='de',keywords_json=?,updated_at=? WHERE preset_id=?",
                (name, category, json.dumps(clean), now, preset_id),
            )
            return preset_id
        return conn.execute(
            "INSERT INTO keyword_presets(name,category,language,keywords_json,builtin,created_at,updated_at) VALUES(?,?,'de',?,0,?,?)",
            (name, category, json.dumps(clean), now, now),
        ).lastrowid


def delete_keyword_preset(conn, preset_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM keyword_presets WHERE preset_id=?", (preset_id,))


def list_saved_combos(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM saved_hashtag_combos ORDER BY favorite DESC, usage_count DESC, name ASC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["hashtags"] = json.loads(r["hashtags_json"] or "[]")
        d["keywords"] = json.loads(r["keywords_json"] or "[]")
        out.append(d)
    return out


def save_hashtag_combo(conn, name: str, hashtags: list[str], keywords: list[str] | None = None) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Name darf nicht leer sein.")
    h = dedupe_hashtags(hashtags)
    k = trim_tags_to_limit(parse_tags_input(keywords or []), MAX_TAGS_TOTAL_CHARS)
    now = iso()
    with conn:
        existing = conn.execute("SELECT combo_id FROM saved_hashtag_combos WHERE name=?", (name,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE saved_hashtag_combos SET hashtags_json=?,keywords_json=?,updated_at=? WHERE combo_id=?",
                (json.dumps(h), json.dumps(k), now, existing["combo_id"]),
            )
            return existing["combo_id"]
        return conn.execute(
            "INSERT INTO saved_hashtag_combos(name,hashtags_json,keywords_json,created_at,updated_at) VALUES(?,?,?,?,?)",
            (name, json.dumps(h), json.dumps(k), now, now),
        ).lastrowid


def delete_saved_combo(conn, combo_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM saved_hashtag_combos WHERE combo_id=?", (combo_id,))


# ------------------------------------------------------------------ Title Presets CRUD
def list_title_presets(
    conn,
    query: str = "",
    category: str = "",
    language: str = "",
    favorites_only: bool = False,
) -> list[dict]:
    seed_all_presets(conn)
    sql = "SELECT * FROM title_presets WHERE 1=1"
    params: list = []
    if category:
        sql += " AND category=?"
        params.append(category)
    if favorites_only:
        sql += " AND favorite=1"
    sql += " ORDER BY favorite DESC, usage_count DESC, builtin DESC, preset_id ASC"
    rows = conn.execute(sql, params).fetchall()
    words = (query or "").lower().split()
    out = []
    for r in rows:
        if words and not all(w in f"{r['text']} {r['category']}".lower() for w in words):
            continue
        d = dict(r)
        d["suggested_groups"] = json.loads(r["suggested_groups_json"] or "[]")
        out.append(d)
    return out


def save_title_preset(
    conn,
    text: str,
    category: str = "relatable",
    language: str = "de",
    suggested_groups: list[str] | None = None,
    preset_id: int | None = None,
) -> int:
    text = " ".join((text or "").split())
    if not text:
        raise ValueError("Titel darf nicht leer sein.")
    if len(text) > MAX_TITLE_CHARS:
        raise ValueError(f"Titel darf maximal {MAX_TITLE_CHARS} Zeichen lang sein.")
    now = iso()
    gj = json.dumps(suggested_groups or [])
    with conn:
        if preset_id is not None:
            conn.execute(
                "UPDATE title_presets SET text=?,category=?,language='de',suggested_groups_json=?,updated_at=? WHERE preset_id=?",
                (text, category, gj, now, preset_id),
            )
            return preset_id
        return conn.execute(
            "INSERT INTO title_presets(text,category,language,suggested_groups_json,builtin,created_at,updated_at) "
            "VALUES(?,?,'de',?,0,?,?)",
            (text, category, gj, now, now),
        ).lastrowid


def delete_title_preset(conn, preset_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM title_presets WHERE preset_id=?", (preset_id,))


def toggle_title_favorite(conn, preset_id: int) -> bool:
    row = conn.execute("SELECT favorite FROM title_presets WHERE preset_id=?", (preset_id,)).fetchone()
    if not row:
        return False
    val = 0 if row["favorite"] else 1
    with conn:
        conn.execute("UPDATE title_presets SET favorite=?, updated_at=? WHERE preset_id=?", (val, iso(), preset_id))
    return bool(val)


def random_title_preset(conn, category: str = "", language: str = "", exclude_text: str = "") -> dict | None:
    items = list_title_presets(conn, category=category)
    pool = [i for i in items if i["text"] != exclude_text] or items
    return random.choice(pool) if pool else None


def record_title_used(conn, text: str) -> None:
    with conn:
        conn.execute("UPDATE title_presets SET usage_count=usage_count+1, updated_at=? WHERE text=?", (iso(), text))


# ------------------------------------------------------------------ Description Templates CRUD
def list_description_templates(conn, language: str = "") -> list[dict]:
    seed_all_presets(conn)
    return [dict(r) for r in conn.execute("SELECT * FROM description_templates ORDER BY favorite DESC, builtin DESC, template_id ASC").fetchall()]


def save_description_template(
    conn,
    name: str,
    body: str,
    category: str = "relatable",
    language: str = "de",
    pinned_comment: str = "",
    template_id: int | None = None,
) -> int:
    name, body = (name or "").strip(), (body or "").strip()
    if not name or not body:
        raise ValueError("Name und Text der Vorlage sind erforderlich.")
    now = iso()
    with conn:
        if template_id is not None:
            conn.execute(
                "UPDATE description_templates SET name=?,category=?,language='de',body=?,pinned_comment=?,updated_at=? WHERE template_id=?",
                (name, category, body, pinned_comment, now, template_id),
            )
            return template_id
        return conn.execute(
            "INSERT INTO description_templates(name,category,language,body,pinned_comment,builtin,created_at,updated_at) "
            "VALUES(?,?,'de',?,?,0,?,?)",
            (name, category, body, pinned_comment, now, now),
        ).lastrowid


def delete_description_template(conn, template_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM description_templates WHERE template_id=?", (template_id,))


def render_description_template(
    body: str,
    *,
    hook: str = "",
    overlay_text: str = "",
    hashtags: list[str] | None = None,
) -> str:
    tags = dedupe_hashtags(hashtags or [])[:MAX_HASHTAGS_POLICY]
    hashtag_str = " ".join(tags)
    text = (body or "").replace("{hook}", hook or overlay_text).replace("{overlay_text}", overlay_text or hook).replace("{hashtags}", hashtag_str)
    lines = [ln.rstrip() for ln in text.splitlines()]
    out = "\n".join(lines).strip()
    if tags and "{hashtags}" not in (body or ""):
        out = append_hashtags_to_description(out, tags)
    return out


# ------------------------------------------------------------------ Smart Suggestions & Automatic Upload Package Builder
CATEGORY_TO_GROUPS = {
    "silvester_shopping": ["Silvester & Einkauf", "Pyro Humor", "Shorts & Viral"],
    "shopping_spending": ["Silvester & Einkauf", "Pyro Humor", "Shorts & Viral"],
    "supermarket_chaos": ["Silvester & Einkauf", "POV, Marken & Dark", "Shorts & Viral"],
    "parents_family": ["Pyro Humor", "POV, Marken & Dark", "Shorts & Viral"],
    "pov": ["POV, Marken & Dark", "Pyro Allgemein", "Shorts & Viral"],
    "reaction": ["POV, Marken & Dark", "Pyro Humor", "Shorts & Viral"],
    "dark_pyro": ["POV, Marken & Dark", "Pyro Humor", "Shorts & Viral"],
    "savage": ["POV, Marken & Dark", "Pyro Humor", "Shorts & Viral"],
    "community_insider": ["Pyro Community", "POV, Marken & Dark", "Shorts & Viral"],
    "pyro_insider": ["Pyro Community", "POV, Marken & Dark", "Shorts & Viral"],
    "viral_shorts": ["Shorts & Viral", "Pyro Humor", "Pyro Allgemein"],
}

CATEGORY_TO_TITLE_CAT = {
    "silvester_shopping": "shopping",
    "shopping_spending": "shopping",
    "pov": "pov",
    "dark_pyro": "savage",
    "savage": "savage",
    "community_insider": "insider",
    "pyro_insider": "insider",
    "reaction": "engagement",
}


def project_overlay_text(conn, project_id: int) -> str:
    """Return the combined cleaned overlay text of a project's layers."""
    rows = conn.execute("SELECT text FROM overlay_layers WHERE project_id=? ORDER BY idx", (project_id,)).fetchall()
    parts = [" ".join((r["text"] or "").split()) for r in rows if (r["text"] or "").strip()]
    return " — ".join(parts)


def infer_category_from_text(text: str, explicit_category: str = "") -> str:
    if explicit_category:
        return explicit_category
    low = (text or "").lower()
    if "pov" in low:
        return "pov"
    if any(w in low for w in ("lidl", "aldi", "einkauf", "29.12", "prospekt", "kofferraum")):
        return "silvester_shopping"
    if any(w in low for w in ("eltern", "mama", "papa", "frau", "nachbar")):
        return "parents_family"
    if any(w in low for w in ("funke", "weco", "nico", "lesli", "verbund", "f2", "kugelbombe")):
        return "community_insider"
    return "relatable_pyro"


def suggest_metadata_for_project(conn, project_id: int | None = None, overlay_text: str = "", category: str = "", language: str = "de") -> dict:
    """Smart German metadata suggestion engine for YouTube Shorts."""
    seed_all_presets(conn)
    proj_cat = category
    style_name = ""
    if project_id is not None:
        p = conn.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if p:
            if not overlay_text:
                overlay_text = project_overlay_text(conn, project_id) or (p["title"] or "")
            if not proj_cat:
                proj_cat = p["category"] or ""
            if p["style_preset_id"]:
                st = conn.execute("SELECT name, category FROM style_presets WHERE style_id=?", (p["style_preset_id"],)).fetchone()
                if st:
                    style_name = st["name"]
                    proj_cat = proj_cat or st["category"] or ""

    inferred = infer_category_from_text(overlay_text, proj_cat)
    group_names = CATEGORY_TO_GROUPS.get(inferred, ["Pyro Allgemein", "Pyro Humor", "Shorts & Viral"])
    all_groups = {g["name"]: g for g in list_hashtag_groups(conn)}
    selected_groups = [all_groups[n] for n in group_names if n in all_groups]
    group_ids = [g["group_id"] for g in selected_groups]

    per_group: list[str] = []
    for g in selected_groups:
        per_group.extend(g["tags"][:2])
    hashtags = dedupe_hashtags(["#pyro", "#pyromemes", "#feuerwerk", "#shorts"] + per_group)[:6]

    kw_presets = list_keyword_presets(conn)
    kw_list: list[str] = []
    for kp in kw_presets:
        if kp["category"] in (inferred, "pyro_humor"):
            kw_list.extend(kp["keywords"])
    if overlay_text:
        for w in overlay_text.split():
            clean = "".join(ch for ch in w if ch.isalnum())
            if len(clean) >= 4 and clean.lower() not in ("wenn", "dass", "mein", "meine", "dein", "aber", "oder", "noch", "schon"):
                kw_list.append(clean.lower())
    tags = trim_tags_to_limit(parse_tags_input(kw_list), MAX_TAGS_TOTAL_CHARS)

    title_cat = CATEGORY_TO_TITLE_CAT.get(inferred, "")
    presets = list_title_presets(conn, category=title_cat) or list_title_presets(conn)
    overlay_title = build_overlay_title(overlay_text, hashtags[:3], max_len=MAX_TITLE_CHARS, include_hashtags=True) if overlay_text else ""
    default_title = overlay_title or (presets[0]["text"] if presets else "So true. Jeder Pyro kennt das. #pyro #shorts")

    desc_templates = list_description_templates(conn)
    chosen_desc = desc_templates[0] if desc_templates else None
    if inferred == "silvester_shopping":
        chosen_desc = next((t for t in desc_templates if t["category"] == "shopping"), chosen_desc)
    elif overlay_text:
        chosen_desc = next((t for t in desc_templates if "{overlay_text}" in t["body"]), chosen_desc)

    description = render_description_template(
        chosen_desc["body"] if chosen_desc else "{hook}\n\n{hashtags}",
        hook=presets[0]["text"] if presets else "",
        overlay_text=overlay_text,
        hashtags=hashtags,
    )
    pinned_comment = chosen_desc["pinned_comment"] if chosen_desc else ""

    return {
        "meme_category": inferred,
        "style_name": style_name,
        "overlay_text": overlay_text,
        "title": default_title,
        "overlay_title_with_hashtags": overlay_title,
        "overlay_title_plain": build_overlay_title(overlay_text, [], max_len=MAX_TITLE_CHARS, include_hashtags=False) if overlay_text else "",
        "suggested_titles": [p["text"] for p in presets[:8]],
        "description": description,
        "description_template_id": chosen_desc["template_id"] if chosen_desc else None,
        "hashtags": hashtags,
        "hashtag_group_ids": group_ids,
        "hashtag_group_names": [g["name"] for g in selected_groups],
        "tags": tags,
        "category_id": "23",
        "privacy_status": "private",
        "pinned_comment": pinned_comment,
    }
