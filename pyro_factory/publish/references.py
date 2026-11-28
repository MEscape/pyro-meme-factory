"""Multi-platform Pyro Meme Research & Saved Reference Library.

Collects public meme inspiration metadata (URL, platform, description, category, engagement, caption, hashtags,
keywords, video structure, humor style, visual elements) WITHOUT automatically downloading or reproducing
copyrighted videos. References can be saved from discovered TikTok memes, searched via public metadata APIs
(Reddit JSON / YouTube Shorts yt-dlp metadata-only), or added manually, and turned into new original projects.
"""

from __future__ import annotations

import json
import re
from typing import Any

import requests

from pyro_factory.library import projects
from pyro_factory.publish.validation import dedupe_hashtags, parse_tags_input
from pyro_factory.util import extract_hashtags, iso

PLATFORMS = [
    ("tiktok", "TikTok"),
    ("youtube_shorts", "YouTube Shorts"),
    ("instagram_reels", "Instagram Reels"),
    ("reddit", "Reddit"),
    ("community", "Pyro Community / Forum"),
]

HUMOR_STYLES = [
    "Relatable Situation",
    "POV",
    "Reaction Clip",
    "Dark / Savage Humor",
    "Exaggeration",
    "Community Insider",
    "Expectation vs Reality",
    "Nostalgia / Countdown",
    "Parody / Irony",
]

VIDEO_STRUCTURES = [
    "Cutout / Greenscreen over Fireworks",
    "Single Caption + Reaction Clip",
    "POV Setup + Punchline",
    "Multi-Clip Sequence with Fade",
    "Countdown / Text Overlay",
    "Before vs After / Split Screen",
    "Image Slideshow / Carousel",
]

# Curated research seed entries representing recurring public pyro meme formats & trends (inspiration only, no downloaded media)
CURATED_REFERENCE_IDEAS: list[dict] = [
    {
        "platform": "tiktok",
        "source_url": "https://www.tiktok.com/tag/pyromemes",
        "title": "Lidl am 29.12. um 07:00 Uhr Ansturm",
        "description": "Klassisches POV/Reaction-Meme über den Ansturm am ersten Feuerwerks-Verkaufstag bei Lidl/Aldi.",
        "category": "silvester_shopping",
        "humor_style": "POV",
        "video_structure": "Cutout / Greenscreen over Fireworks",
        "visual_elements": "Lidl-Eingang oder Feuerwerksregal als Hintergrund, hektische Lauf-/Affen-Reaction im Vordergrund, fette weiße Caption oben.",
        "original_caption": "POV: Lidl am 29.12. um 06:59 Uhr 💀 #pyro #feuerwerk #lidl #silvester",
        "hashtags": ["#pyro", "#feuerwerk", "#lidl", "#silvester", "#pyromemes"],
        "keywords": ["lidl feuerwerk", "29.12", "einkaufstour", "pov silvester"],
    },
    {
        "platform": "youtube_shorts",
        "source_url": "https://www.youtube.com/hashtag/pyromemes/shorts",
        "title": "Eltern sehen die Feuerwerks-Einkaufsliste",
        "description": "Reaction-Format: Schockierter Film-/Streamer-Ausschnitt als Reaktion auf eine riesige Silvester-Bestellung.",
        "category": "parents_family",
        "humor_style": "Exaggeration",
        "video_structure": "Single Caption + Reaction Clip",
        "visual_elements": "Greenscreen-Charakter oder Reaction-Video über einem Tisch voller Feuerwerksbatterien.",
        "original_caption": "Sobald meine Eltern meine Einkaufsliste für Silvester sehen 😂 #pyromemes #silvester #shorts",
        "hashtags": ["#pyromemes", "#silvester", "#shorts", "#feuerwerk"],
        "keywords": ["einkaufsliste", "eltern reaktion", "pyro meme", "feuerwerk bestellung"],
    },
    {
        "platform": "instagram_reels",
        "source_url": "https://www.instagram.com/explore/tags/pyromemes/",
        "title": "Nachbar vs. Pyro um 00:01 Uhr",
        "description": "Kontrast-Meme zwischen genervtem Nachbarn und übermotiviertem Pyro-Fan an Silvester.",
        "category": "dark_pyro",
        "humor_style": "Dark / Savage Humor",
        "video_structure": "Multi-Clip Sequence with Fade",
        "visual_elements": "Zwei kurze Reaktionsclips getrennt durch einen harten Cut oder 0.3s Black Fade + Sound-Drop.",
        "original_caption": "Der Nachbar um 00:01 Uhr wenn die erste Verbundbatterie zündet 💀 #pyro #nachbarn #feuerwerk",
        "hashtags": ["#pyro", "#nachbarn", "#feuerwerk", "#pyrohumor"],
        "keywords": ["nachbarn feuerwerk", "verbundbatterie", "silvester 00 uhr", "pyro humor"],
    },
    {
        "platform": "reddit",
        "source_url": "https://www.reddit.com/r/fireworks/",
        "title": "Expectation vs Reality: Discounter vs Fachhandel",
        "description": "Vergleichs-Meme zwischen Standard-Sortiment und Premium-Verbund/Funke-Effekten.",
        "category": "community_insider",
        "humor_style": "Community Insider",
        "video_structure": "Before vs After / Split Screen",
        "visual_elements": "Kurzer Vergleichstext oben, starker Kontrast in Lautstärke und Effektgröße.",
        "original_caption": "When your friend says all fireworks are the same 🔥 #fireworks #pyrocommunity #pyromemes",
        "hashtags": ["#fireworks", "#pyrocommunity", "#pyromemes", "#shorts"],
        "keywords": ["fireworks memes", "pyro insider", "funke", "fachhandel"],
    },
]


def seed_references(conn) -> int:
    """Seed initial inspiration references if the library is completely empty."""
    if conn.execute("SELECT COUNT(*) FROM meme_references").fetchone()[0] > 0:
        return 0
    now = iso()
    added = 0
    with conn:
        for r in CURATED_REFERENCE_IDEAS:
            conn.execute(
                "INSERT INTO meme_references(source_url,platform,title,description,category,humor_style,video_structure,"
                "visual_elements,original_caption,hashtags_json,keywords_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    r["source_url"], r["platform"], r["title"], r["description"], r["category"], r["humor_style"],
                    r["video_structure"], r["visual_elements"], r["original_caption"],
                    json.dumps(r["hashtags"]), json.dumps(r["keywords"]), now, now,
                ),
            )
            added += 1
    return added


def list_references(
    conn,
    query: str = "",
    platform: str = "",
    category: str = "",
    favorites_only: bool = False,
) -> list[dict]:
    seed_references(conn)
    sql = "SELECT * FROM meme_references WHERE 1=1"
    params: list = []
    if platform:
        sql += " AND platform=?"
        params.append(platform)
    if category:
        sql += " AND category=?"
        params.append(category)
    if favorites_only:
        sql += " AND favorite=1"
    sql += " ORDER BY favorite DESC, ref_id DESC"
    rows = conn.execute(sql, params).fetchall()
    words = (query or "").lower().split()
    out = []
    for r in rows:
        d = dict(r)
        d["hashtags"] = json.loads(r["hashtags_json"] or "[]")
        d["keywords"] = json.loads(r["keywords_json"] or "[]")
        hay = (
            f"{d['title']} {d['description']} {d['original_caption']} {d['category']} {d['humor_style']} "
            f"{d['video_structure']} {d['visual_elements']} {' '.join(d['hashtags'])} {' '.join(d['keywords'])} {d['platform']}"
        ).lower()
        if words and not all(w in hay for w in words):
            continue
        out.append(d)
    return out


def get_reference(conn, ref_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM meme_references WHERE ref_id=?", (ref_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["hashtags"] = json.loads(r["hashtags_json"] or "[]")
    d["keywords"] = json.loads(r["keywords_json"] or "[]")
    return d


def save_reference(
    conn,
    *,
    title: str,
    platform: str = "tiktok",
    source_url: str = "",
    description: str = "",
    category: str = "relatable_pyro",
    humor_style: str = "",
    video_structure: str = "",
    visual_elements: str = "",
    original_caption: str = "",
    hashtags: list[str] | str = (),
    keywords: list[str] | str = (),
    views: int = 0,
    likes: int = 0,
    comments: int = 0,
    shares: int = 0,
    linked_meme_id: str = "",
    notes: str = "",
    favorite: bool = False,
    ref_id: int | None = None,
) -> int:
    title = (title or "").strip()
    if not title:
        raise ValueError("Reference title is required.")
    tag_list = re.split(r"[\s,;]+", hashtags) if isinstance(hashtags, str) else list(hashtags)
    clean_tags = dedupe_hashtags(tag_list + [f"#{t}" for t in extract_hashtags(original_caption)])
    clean_kws = parse_tags_input(keywords)
    now = iso()
    with conn:
        if ref_id is not None:
            conn.execute(
                "UPDATE meme_references SET source_url=?,platform=?,title=?,description=?,category=?,humor_style=?,"
                "video_structure=?,visual_elements=?,original_caption=?,hashtags_json=?,keywords_json=?,views=?,likes=?,"
                "comments=?,shares=?,favorite=?,notes=?,updated_at=? WHERE ref_id=?",
                (
                    source_url.strip(), platform, title, description.strip(), category, humor_style, video_structure,
                    visual_elements.strip(), original_caption.strip(), json.dumps(clean_tags), json.dumps(clean_kws),
                    int(views or 0), int(likes or 0), int(comments or 0), int(shares or 0), int(bool(favorite)),
                    notes.strip(), now, ref_id,
                ),
            )
            return ref_id
        return conn.execute(
            "INSERT INTO meme_references(source_url,platform,title,description,category,humor_style,video_structure,"
            "visual_elements,original_caption,hashtags_json,keywords_json,views,likes,comments,shares,favorite,"
            "linked_meme_id,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                source_url.strip(), platform, title, description.strip(), category, humor_style, video_structure,
                visual_elements.strip(), original_caption.strip(), json.dumps(clean_tags), json.dumps(clean_kws),
                int(views or 0), int(likes or 0), int(comments or 0), int(shares or 0), int(bool(favorite)),
                linked_meme_id, notes.strip(), now, now,
            ),
        ).lastrowid


def delete_reference(conn, ref_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM meme_references WHERE ref_id=?", (ref_id,))


def toggle_reference_favorite(conn, ref_id: int) -> bool:
    row = conn.execute("SELECT favorite FROM meme_references WHERE ref_id=?", (ref_id,)).fetchone()
    if not row:
        return False
    val = 0 if row["favorite"] else 1
    with conn:
        conn.execute("UPDATE meme_references SET favorite=?, updated_at=? WHERE ref_id=?", (val, iso(), ref_id))
    return bool(val)


def save_from_discovered_meme(conn, video_record: dict) -> int:
    """Save a discovered Review meme record into the Meme Reference Library (updates if already linked)."""
    mid = str(video_record.get("id") or "")
    existing = conn.execute("SELECT ref_id FROM meme_references WHERE linked_meme_id=? AND linked_meme_id<>''", (mid,)).fetchone()
    overlay = " — ".join(video_record.get("on_screen_text_ai") or []) or video_record.get("caption") or mid
    title = overlay[:90]
    cats = video_record.get("categories") or []
    formats = video_record.get("formats") or []
    humors = video_record.get("humor_mechanisms") or []
    caption = video_record.get("caption") or ""
    tags = [f"#{h}" for h in extract_hashtags(caption)]
    return save_reference(
        conn,
        title=title,
        platform=video_record.get("platform") or "tiktok",
        source_url=video_record.get("url") or "",
        description=video_record.get("description") or video_record.get("joke") or "",
        category=cats[0] if cats else "relatable_pyro",
        humor_style=", ".join(humors),
        video_structure=", ".join(formats),
        visual_elements=video_record.get("joke") or "",
        original_caption=caption,
        hashtags=tags,
        keywords=cats + formats + humors,
        views=int(video_record.get("views") or 0),
        likes=int(video_record.get("likes") or 0),
        linked_meme_id=mid,
        favorite=True,
        ref_id=existing["ref_id"] if existing else None,
    )


def create_project_from_reference(conn, ref_id: int, source_id: int | None = None) -> tuple[int, str]:
    """Create a new original meme project inspired by a saved reference (does NOT copy copyrighted media)."""
    ref = get_reference(conn, ref_id)
    if ref is None:
        raise ValueError(f"Reference {ref_id} not found")
    pid = projects.create_own(conn, ref["title"], source_id=source_id)
    with conn:
        conn.execute(
            "UPDATE projects SET category=?, reference_id=?, notes=?, updated_at=? WHERE project_id=?",
            (ref["category"] or "relatable_pyro", ref_id, f"Inspired by reference #{ref_id}: {ref['title']} ({ref['platform']})", iso(), pid),
        )
    # Seed an editable starting overlay text from the reference title so the user can customize immediately
    projects.add_layer(conn, pid, ref["title"][:120])
    row = projects.get(conn, pid)
    return pid, row["meme_id"]


# ------------------------------------------------------------------ Public Metadata-Only Research Connectors (No video downloads!)
def search_public_reddit(query: str, limit: int = 12, get_fn=None) -> list[dict[str, Any]]:
    """Search public Reddit posts (metadata only) for pyro/fireworks memes and trends."""
    q = (query or "fireworks meme").strip()
    getter = get_fn or requests.get
    resp = getter(
        "https://www.reddit.com/search.json",
        params={"q": q, "sort": "relevance", "limit": min(max(limit, 1), 25), "t": "year"},
        headers={"User-Agent": "PyroMemeFactory/1.0 (public research)"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    out = []
    for child in (data.get("data") or {}).get("children") or []:
        d = child.get("data") or {}
        permalink = d.get("permalink") or ""
        title = (d.get("title") or "").strip()
        if not title:
            continue
        sub = d.get("subreddit") or ""
        selftext = (d.get("selftext") or "")[:300]
        out.append({
            "platform": "reddit",
            "source_url": f"https://www.reddit.com{permalink}" if permalink else (d.get("url") or ""),
            "title": title,
            "description": f"r/{sub}: {selftext}".strip(": "),
            "original_caption": title,
            "hashtags": dedupe_hashtags([f"#{sub}"] + [f"#{t}" for t in extract_hashtags(title + " " + selftext)]),
            "keywords": parse_tags_input([sub, q]),
            "views": 0,
            "likes": int(d.get("ups") or d.get("score") or 0),
            "comments": int(d.get("num_comments") or 0),
            "shares": 0,
            "category": "relatable_pyro",
            "humor_style": "Relatable Situation",
            "video_structure": "Single Caption + Reaction Clip",
            "visual_elements": f"Reddit post in r/{sub} ({'video' if d.get('is_video') else 'image/link'})",
        })
    return out


def search_public_youtube_shorts(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search public YouTube Shorts metadata via yt-dlp flat extraction (NO video downloading)."""
    import yt_dlp

    q = (query or "pyro meme shorts").strip()
    if "short" not in q.lower():
        q = f"{q} #shorts"
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "cachedir": False}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{min(max(limit, 1), 20)}:{q}", download=False)
    out = []
    for e in (info or {}).get("entries") or []:
        if not e:
            continue
        vid = e.get("id") or ""
        title = (e.get("title") or "").strip()
        if not vid or not title:
            continue
        dur = e.get("duration") or 0
        url = f"https://www.youtube.com/shorts/{vid}" if dur and dur <= 180 else f"https://www.youtube.com/watch?v={vid}"
        ch = e.get("channel") or e.get("uploader") or ""
        out.append({
            "platform": "youtube_shorts",
            "source_url": url,
            "title": title,
            "description": f"YouTube Shorts by {ch}" + (f" ({int(dur)}s)" if dur else ""),
            "original_caption": title,
            "hashtags": dedupe_hashtags([f"#{t}" for t in extract_hashtags(title)] + ["#shorts"]),
            "keywords": parse_tags_input([query, ch]),
            "views": int(e.get("view_count") or 0),
            "likes": 0,
            "comments": 0,
            "shares": 0,
            "category": "viral_shorts",
            "humor_style": "Relatable Situation",
            "video_structure": "Cutout / Greenscreen over Fireworks",
            "visual_elements": f"Public YouTube Short ({int(dur)}s)" if dur else "Public YouTube Short",
        })
    return out
