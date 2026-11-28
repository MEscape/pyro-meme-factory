"""Reusable visual & humor style presets for the Meme Factory + style preference learning."""

from __future__ import annotations

import json
from collections import Counter

from pyro_factory.util import iso

TEXT_ANIMATIONS = [
    ("none", "None (Static)"),
    ("fade", "Fade In"),
    ("pop", "Pop Bounce"),
    ("slide_up", "Slide Up"),
    ("slide_down", "Slide Down"),
    ("typewriter", "Typewriter"),
]
VALID_ANIMATIONS = {k for k, _ in TEXT_ANIMATIONS}

MEME_CATEGORIES = [
    ("relatable_pyro", "Relatable Pyro Moments"),
    ("classic_pyro", "Classic Pyro Humor"),
    ("dark_pyro", "Dark Pyro Humor"),
    ("savage", "Savage Memes"),
    ("pov", "POV Memes"),
    ("reaction", "Reaction Memes"),
    ("community_insider", "Community Inside Jokes"),
    ("viral_shorts", "Viral Shorts Style"),
    ("silvester_shopping", "Silvester & Einkaufstour"),
    ("parents_family", "Eltern & Familie"),
]

BUILTIN_STYLES: list[dict] = [
    {
        "name": "Classic Pyro Humor",
        "category": "classic_pyro",
        "description": "Clean bold white meme text with crisp black outline at top — classic TikTok/Shorts pyro format.",
        "font_name": "Arial Bold",
        "text_color": "#FFFFFF",
        "stroke_color": "#000000",
        "bg_color": "",
        "text_position": "top",
        "text_scale": 1.0,
        "animation": "none",
        "fade_sec": 0.4,
        "default_fps": 30.0,
        "default_hashtag_groups": ["Pyro General (DE)", "Pyro Humor (DE)", "Shorts & Viral (DE)"],
        "default_title_category": "relatable",
    },
    {
        "name": "Dark Pyro Humor",
        "category": "dark_pyro",
        "description": "High-contrast amber/gold headline with heavy stroke and subtle fade-in for edgy pyro jokes.",
        "font_name": "Impact",
        "text_color": "#FFD166",
        "stroke_color": "#000000",
        "bg_color": "#0D0E12CC",
        "text_position": "top",
        "text_scale": 1.05,
        "animation": "fade",
        "fade_sec": 0.5,
        "default_hashtag_groups": ["Pyro Humor (DE)", "Dark & Savage Pyro", "Shorts & Viral (DE)"],
        "default_title_category": "savage",
    },
    {
        "name": "Savage Memes",
        "category": "savage",
        "description": "Punchy ember-red/white Impact look with pop-in entrance for roast and savage pyro punchlines.",
        "font_name": "Impact",
        "text_color": "#FF6B35",
        "stroke_color": "#000000",
        "bg_color": "",
        "text_position": "top",
        "text_scale": 1.12,
        "animation": "pop",
        "fade_sec": 0.25,
        "default_hashtag_groups": ["Dark & Savage Pyro", "Pyro Humor (DE)", "Shorts & Viral (EN)"],
        "default_title_category": "savage",
    },
    {
        "name": "Relatable Pyro Moments",
        "category": "relatable_pyro",
        "description": "Clean rounded white caption pill with dark text (classic TikTok/Reels relatable caption style).",
        "font_name": "Segoe UI Bold",
        "text_color": "#111318",
        "stroke_color": "#FFFFFF",
        "bg_color": "#FFFFFFEB",
        "text_position": "top",
        "text_scale": 0.95,
        "animation": "slide_down",
        "fade_sec": 0.35,
        "default_hashtag_groups": ["Pyro General (DE)", "Silvester & Einkaufstour", "Pyro Humor (DE)"],
        "default_title_category": "relatable",
    },
    {
        "name": "POV Memes",
        "category": "pov",
        "description": "Centered/top POV caption with soft dark translucent box and typewriter/fade reveal.",
        "font_name": "Segoe UI Bold",
        "text_color": "#FFFFFF",
        "stroke_color": "#000000",
        "bg_color": "#111318B8",
        "text_position": "top",
        "text_scale": 1.0,
        "animation": "fade",
        "fade_sec": 0.3,
        "default_hashtag_groups": ["POV & Reaction", "Pyro General (DE)", "Shorts & Viral (DE)"],
        "default_title_category": "pov",
    },
    {
        "name": "Reaction Memes",
        "category": "reaction",
        "description": "Upper caption leaving the lower 70% clear for the greenscreen or cut-out reaction clip.",
        "font_name": "Arial Bold",
        "text_color": "#FFFFFF",
        "stroke_color": "#000000",
        "bg_color": "",
        "text_position": "top",
        "text_scale": 1.0,
        "animation": "pop",
        "fade_sec": 0.3,
        "default_hashtag_groups": ["POV & Reaction", "Pyro Humor (DE)", "Shorts & Viral (DE)"],
        "default_title_category": "engagement",
    },
    {
        "name": "Community Inside Jokes",
        "category": "community_insider",
        "description": "Clean pyro-orange accent pill for Lidl 29.12, Funke, Weco & community insider memes.",
        "font_name": "Segoe UI Bold",
        "text_color": "#FFF7ED",
        "stroke_color": "#1C0A00",
        "bg_color": "#EA580CD9",
        "text_position": "top",
        "text_scale": 0.96,
        "animation": "slide_up",
        "fade_sec": 0.4,
        "default_hashtag_groups": ["Pyro Community (DE)", "Pyro Brands & Tech", "Silvester & Einkaufstour"],
        "default_title_category": "insider",
    },
    {
        "name": "Viral Shorts Style",
        "category": "viral_shorts",
        "description": "High-retention 60 FPS Shorts aesthetic with bright yellow-white pop text for instant scroll-stopping.",
        "font_name": "Arial Bold",
        "text_color": "#FFF04D",
        "stroke_color": "#000000",
        "bg_color": "",
        "text_position": "center",
        "text_scale": 1.15,
        "animation": "pop",
        "fade_sec": 0.2,
        "default_fps": 60.0,
        "default_hashtag_groups": ["Shorts & Viral (DE)", "Shorts & Viral (EN)", "Pyro General (EN)"],
        "default_title_category": "engagement",
    },
]


def seed_styles(conn) -> int:
    """Insert built-in style presets once (idempotent; preserves any user edits)."""
    now = iso()
    added = 0
    with conn:
        for s in BUILTIN_STYLES:
            exists = conn.execute("SELECT 1 FROM style_presets WHERE name=?", (s["name"],)).fetchone()
            if exists:
                continue
            conn.execute(
                "INSERT INTO style_presets(name,category,description,builtin,font_name,text_color,stroke_color,bg_color,"
                "text_position,text_scale,animation,fade_sec,default_fps,default_hashtag_groups_json,default_title_category,"
                "created_at,updated_at) VALUES(?,?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    s["name"], s["category"], s["description"], s["font_name"], s["text_color"], s["stroke_color"],
                    s["bg_color"], s["text_position"], s["text_scale"], s["animation"], s["fade_sec"], s.get("default_fps", 30.0),
                    json.dumps(s["default_hashtag_groups"]), s["default_title_category"], now, now,
                ),
            )
            added += 1
    return added


def list_styles(conn, query: str = "", category: str = "", favorites_only: bool = False) -> list:
    seed_styles(conn)
    sql = "SELECT * FROM style_presets WHERE 1=1"
    params: list = []
    if category:
        sql += " AND category=?"
        params.append(category)
    if favorites_only:
        sql += " AND favorite=1"
    sql += " ORDER BY favorite DESC, usage_count DESC, builtin DESC, name ASC"
    rows = conn.execute(sql, params).fetchall()
    words = (query or "").lower().split()
    if not words:
        return rows
    return [r for r in rows if all(w in f"{r['name']} {r['description']} {r['category']}".lower() for w in words)]


def get_style(conn, style_id: int):
    return conn.execute("SELECT * FROM style_presets WHERE style_id=?", (style_id,)).fetchone()


def save_style(
    conn,
    *,
    name: str,
    category: str = "relatable_pyro",
    description: str = "",
    font_name: str = "Arial Bold",
    text_color: str = "#FFFFFF",
    stroke_color: str = "#000000",
    bg_color: str = "",
    text_position: str = "top",
    text_scale: float = 1.0,
    animation: str = "none",
    fade_sec: float = 0.4,
    default_fps: float = 30.0,
    default_hashtag_groups: list[str] | None = None,
    default_title_category: str = "",
    style_id: int | None = None,
) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("Style name cannot be empty.")
    if animation not in VALID_ANIMATIONS:
        animation = "none"
    now = iso()
    groups_json = json.dumps(default_hashtag_groups or [])
    with conn:
        if style_id is not None:
            conn.execute(
                "UPDATE style_presets SET name=?,category=?,description=?,font_name=?,text_color=?,stroke_color=?,bg_color=?,"
                "text_position=?,text_scale=?,animation=?,fade_sec=?,default_fps=?,default_hashtag_groups_json=?,"
                "default_title_category=?,updated_at=? WHERE style_id=?",
                (
                    name, category, description, font_name, text_color, stroke_color, bg_color, text_position,
                    float(text_scale), animation, float(fade_sec), float(default_fps), groups_json, default_title_category,
                    now, style_id,
                ),
            )
            return style_id
        existing = conn.execute("SELECT style_id FROM style_presets WHERE name=?", (name,)).fetchone()
        if existing:
            return save_style(
                conn, name=name, category=category, description=description, font_name=font_name,
                text_color=text_color, stroke_color=stroke_color, bg_color=bg_color, text_position=text_position,
                text_scale=text_scale, animation=animation, fade_sec=fade_sec, default_fps=default_fps,
                default_hashtag_groups=default_hashtag_groups, default_title_category=default_title_category,
                style_id=existing["style_id"],
            )
        cur = conn.execute(
            "INSERT INTO style_presets(name,category,description,builtin,font_name,text_color,stroke_color,bg_color,"
            "text_position,text_scale,animation,fade_sec,default_fps,default_hashtag_groups_json,default_title_category,"
            "created_at,updated_at) VALUES(?,?,?,0,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                name, category, description, font_name, text_color, stroke_color, bg_color, text_position,
                float(text_scale), animation, float(fade_sec), float(default_fps), groups_json, default_title_category,
                now, now,
            ),
        )
        return cur.lastrowid


def delete_style(conn, style_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM style_presets WHERE style_id=?", (style_id,))


def toggle_favorite(conn, style_id: int) -> bool:
    row = get_style(conn, style_id)
    if not row:
        return False
    val = 0 if row["favorite"] else 1
    with conn:
        conn.execute("UPDATE style_presets SET favorite=?, updated_at=? WHERE style_id=?", (val, iso(), style_id))
    return bool(val)


def apply_style_to_project(conn, project_id: int, style_id: int) -> dict:
    """Apply a style preset to a project and all its current overlay text layers."""
    s = get_style(conn, style_id)
    if s is None:
        raise ValueError(f"Style preset {style_id} not found")
    now = iso()
    with conn:
        conn.execute(
            "UPDATE projects SET style_preset_id=?, category=?, text_position=?, fade_sec=?, render_fps=?, updated_at=? WHERE project_id=?",
            (style_id, s["category"] or "", s["text_position"] or "top", s["fade_sec"] if s["fade_sec"] is not None else 0.5,
             s["default_fps"] or 30.0, now, project_id),
        )
        conn.execute(
            "UPDATE overlay_layers SET font_name=?, text_color=?, stroke_color=?, bg_color=?, animation=?, scale=? WHERE project_id=?",
            (s["font_name"] or "", s["text_color"] or "#FFFFFF", s["stroke_color"] or "#000000", s["bg_color"] or "",
             s["animation"] or "none", s["text_scale"] or 1.0, project_id),
        )
        conn.execute("UPDATE style_presets SET usage_count=usage_count+1, updated_at=? WHERE style_id=?", (now, style_id))
    return dict(s)


def learn_preferred_style(conn) -> dict:
    """Learn the user's preferred visual style from rendered, done, and edited projects.

    Inspects overlay layers & project render settings (weighting rendered/favorite projects 3x higher)
    and creates or updates the 'My Learned Style' preset so it can be reused in one click.
    """
    rows = conn.execute(
        "SELECT p.project_id, p.category, p.text_position, p.fade_sec, p.render_fps, p.review_status, "
        "(SELECT COUNT(*) FROM renders r WHERE r.project_id=p.project_id) AS n_renders, "
        "(SELECT COUNT(*) FROM renders r WHERE r.project_id=p.project_id AND r.favorite=1) AS n_fav "
        "FROM projects p WHERE p.review_status IN ('ready','done') OR p.own=1 OR "
        "EXISTS (SELECT 1 FROM overlay_layers l WHERE l.project_id=p.project_id AND l.edited_at IS NOT NULL)"
    ).fetchall()
    if not rows:
        return {"learned": False, "samples": 0, "reason": "Edit or render at least one meme project first so the system can learn your style."}

    fonts: Counter = Counter()
    colors: Counter = Counter()
    strokes: Counter = Counter()
    bgs: Counter = Counter()
    anims: Counter = Counter()
    positions: Counter = Counter()
    categories: Counter = Counter()
    scales: list[float] = []
    fades: list[float] = []
    fps_vals: Counter = Counter()

    for p in rows:
        w = 1 + (2 if p["n_renders"] else 0) + (3 if p["n_fav"] else 0)
        if p["text_position"]:
            positions[p["text_position"]] += w
        if p["category"]:
            categories[p["category"]] += w
        if p["fade_sec"] is not None:
            fades.extend([float(p["fade_sec"])] * w)
        if p["render_fps"]:
            fps_vals[float(p["render_fps"])] += w
        for l in conn.execute("SELECT * FROM overlay_layers WHERE project_id=?", (p["project_id"],)).fetchall():
            if l["font_name"]:
                fonts[l["font_name"]] += w
            if l["text_color"]:
                colors[l["text_color"]] += w
            if l["stroke_color"]:
                strokes[l["stroke_color"]] += w
            bgs[l["bg_color"] or ""] += w
            if l["animation"]:
                anims[l["animation"]] += w
            if l["scale"]:
                scales.extend([float(l["scale"])] * w)

    avg_scale = round(sum(scales) / len(scales), 2) if scales else 1.0
    avg_fade = round(sum(fades) / len(fades), 2) if fades else 0.4
    learned_font = fonts.most_common(1)[0][0] if fonts else "Arial Bold"
    learned_color = colors.most_common(1)[0][0] if colors else "#FFFFFF"
    learned_stroke = strokes.most_common(1)[0][0] if strokes else "#000000"
    learned_bg = bgs.most_common(1)[0][0] if bgs else ""
    learned_anim = anims.most_common(1)[0][0] if anims else "none"
    learned_pos = positions.most_common(1)[0][0] if positions else "top"
    learned_cat = categories.most_common(1)[0][0] if categories else "relatable_pyro"
    learned_fps = fps_vals.most_common(1)[0][0] if fps_vals else 30.0

    sid = save_style(
        conn,
        name="My Learned Style",
        category=learned_cat,
        description=f"Automatically learned from {len(rows)} of your meme project(s) ({learned_font}, {learned_color}, anim={learned_anim}, {int(learned_fps)} FPS).",
        font_name=learned_font,
        text_color=learned_color,
        stroke_color=learned_stroke,
        bg_color=learned_bg,
        text_position=learned_pos,
        text_scale=avg_scale,
        animation=learned_anim,
        fade_sec=avg_fade,
        default_fps=learned_fps,
    )
    with conn:
        conn.execute("UPDATE style_presets SET favorite=1 WHERE style_id=?", (sid,))
    return {
        "learned": True,
        "style_id": sid,
        "samples": len(rows),
        "font_name": learned_font,
        "text_color": learned_color,
        "stroke_color": learned_stroke,
        "bg_color": learned_bg,
        "animation": learned_anim,
        "text_position": learned_pos,
        "text_scale": avg_scale,
        "default_fps": learned_fps,
    }
