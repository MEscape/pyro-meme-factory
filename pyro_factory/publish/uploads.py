"""Upload records, batch queue, duplicate upload detection, unified rendered-video catalog and analytics."""

from __future__ import annotations

import json
from pathlib import Path

from pyro_factory.library import assets
from pyro_factory.publish.presets import project_overlay_text
from pyro_factory.publish.validation import dedupe_hashtags, parse_tags_input
from pyro_factory.util import iso


# ------------------------------------------------------------------ Connected YouTube Channels
def save_channel(conn, info: dict, set_default: bool = False) -> None:
    now = iso()
    has_any = conn.execute("SELECT COUNT(*) FROM youtube_channels").fetchone()[0] > 0
    is_def = 1 if (set_default or not has_any) else 0
    with conn:
        if is_def:
            conn.execute("UPDATE youtube_channels SET is_default=0")
        conn.execute(
            "INSERT INTO youtube_channels(channel_id,title,handle,thumbnail_url,subscriber_count,video_count,view_count,"
            "is_default,connected_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(channel_id) DO UPDATE SET title=excluded.title, handle=excluded.handle, "
            "thumbnail_url=excluded.thumbnail_url, subscriber_count=excluded.subscriber_count, "
            "video_count=excluded.video_count, view_count=excluded.view_count, updated_at=excluded.updated_at",
            (
                info["channel_id"], info.get("title", ""), info.get("handle", ""), info.get("thumbnail_url", ""),
                int(info.get("subscriber_count") or 0), int(info.get("video_count") or 0),
                int(info.get("view_count") or 0), is_def, now, now,
            ),
        )


def list_channels(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM youtube_channels ORDER BY is_default DESC, connected_at ASC").fetchall()]


def set_default_channel(conn, channel_id: str) -> None:
    with conn:
        conn.execute("UPDATE youtube_channels SET is_default=0")
        conn.execute("UPDATE youtube_channels SET is_default=1, updated_at=? WHERE channel_id=?", (iso(), channel_id))


def remove_channel(conn, channel_id: str) -> None:
    with conn:
        conn.execute("DELETE FROM youtube_channels WHERE channel_id=?", (channel_id,))
        remaining = conn.execute("SELECT channel_id FROM youtube_channels ORDER BY connected_at ASC LIMIT 1").fetchone()
        if remaining and not conn.execute("SELECT 1 FROM youtube_channels WHERE is_default=1").fetchone():
            conn.execute("UPDATE youtube_channels SET is_default=1 WHERE channel_id=?", (remaining["channel_id"],))


# ------------------------------------------------------------------ Unified Rendered Videos Catalog
def list_all_renders(
    conn,
    cfg: dict,
    query: str = "",
    category: str = "",
    favorites_only: bool = False,
    upload_filter: str = "",  # "" | "not_uploaded" | "published" | "failed"
) -> list[dict]:
    """Return every rendered video with linked project metadata, overlay text, file status and upload status."""
    rows = conn.execute(
        "SELECT r.*, p.meme_id, p.title AS project_title, p.category AS project_category, p.review_status, "
        "p.style_preset_id, sp.name AS style_name "
        "FROM renders r "
        "LEFT JOIN projects p ON p.project_id=r.project_id "
        "LEFT JOIN style_presets sp ON sp.style_id=p.style_preset_id "
        "ORDER BY r.render_id DESC"
    ).fetchall()
    lib_root = assets.root(cfg)
    words = (query or "").lower().split()
    out: list[dict] = []
    for r in rows:
        d = dict(r)
        full = Path(r["path"]) if Path(r["path"]).is_absolute() else (lib_root / r["path"])
        d["abs_path"] = str(full)
        d["exists"] = full.is_file()
        d["overlay_text"] = project_overlay_text(conn, r["project_id"]) if r["project_id"] else ""
        d["effective_title"] = r["title"] or d["overlay_text"] or r["project_title"] or full.stem
        d["effective_category"] = r["category"] or r["project_category"] or ""
        last_up = conn.execute(
            "SELECT upload_id, status, youtube_url, youtube_video_id, uploaded_at, error_message "
            "FROM uploads WHERE render_id=? ORDER BY upload_id DESC LIMIT 1",
            (r["render_id"],),
        ).fetchone()
        d["upload_status"] = last_up["status"] if last_up else "not_uploaded"
        d["youtube_url"] = last_up["youtube_url"] if last_up else ""
        d["last_upload_id"] = last_up["upload_id"] if last_up else None
        if category and d["effective_category"] != category:
            continue
        if favorites_only and not d["favorite"]:
            continue
        if upload_filter == "not_uploaded" and d["upload_status"] in ("published", "scheduled"):
            continue
        if upload_filter == "published" and d["upload_status"] not in ("published", "scheduled"):
            continue
        if upload_filter == "failed" and d["upload_status"] != "failed":
            continue
        hay = f"{d['effective_title']} {d['overlay_text']} {d['effective_category']} {d['style_name'] or ''} {full.name}".lower()
        if words and not all(w in hay for w in words):
            continue
        out.append(d)
    return out


def toggle_render_favorite(conn, render_id: int) -> bool:
    row = conn.execute("SELECT favorite FROM renders WHERE render_id=?", (render_id,)).fetchone()
    if not row:
        return False
    val = 0 if row["favorite"] else 1
    with conn:
        conn.execute("UPDATE renders SET favorite=? WHERE render_id=?", (val, render_id))
    return bool(val)


def unuploaded_render_count(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM renders r WHERE NOT EXISTS ("
        "SELECT 1 FROM uploads u WHERE u.render_id=r.render_id AND u.status IN ('published','scheduled'))"
    ).fetchone()[0]


# ------------------------------------------------------------------ Duplicate Detection
def file_sha256(path: Path | str) -> str:
    p = Path(path)
    return assets.sha256_file(p) if p.is_file() else ""


def find_duplicate_uploads(
    conn,
    *,
    file_path: Path | str | None = None,
    file_hash: str = "",
    render_id: int | None = None,
    project_id: int | None = None,
) -> list[dict]:
    """Detect previously published or scheduled uploads matching the same file hash, render, or project."""
    digest = file_hash or (file_sha256(file_path) if file_path else "")
    matches: dict[int, dict] = {}
    clauses = []
    params: list = []
    if digest:
        clauses.append("file_hash=?")
        params.append(digest)
    if render_id is not None:
        clauses.append("render_id=?")
        params.append(render_id)
    if project_id is not None:
        clauses.append("project_id=?")
        params.append(project_id)
    if not clauses:
        return []
    sql = f"SELECT * FROM uploads WHERE status IN ('published','scheduled') AND ({' OR '.join(clauses)}) ORDER BY upload_id DESC"
    for r in conn.execute(sql, params).fetchall():
        d = dict(r)
        reasons = []
        if digest and d["file_hash"] == digest:
            reasons.append("identical video file (SHA-256 match)")
        if render_id is not None and d["render_id"] == render_id:
            reasons.append("same rendered video")
        if project_id is not None and d["project_id"] == project_id:
            reasons.append("same meme project")
        d["match_reasons"] = reasons
        matches[d["upload_id"]] = d
    return list(matches.values())


# ------------------------------------------------------------------ Upload Queue & History CRUD
def create_upload(
    conn,
    *,
    file_path: Path | str,
    title: str,
    description: str = "",
    hashtags: list[str] = (),
    tags: list[str] = (),
    category_id: str = "23",
    meme_category: str = "",
    style_name: str = "",
    privacy_status: str = "private",
    publish_at: str = "",
    thumbnail_path: str = "",
    pinned_comment: str = "",
    channel_id: str = "",
    channel_title: str = "",
    render_id: int | None = None,
    project_id: int | None = None,
    status: str = "queued",
) -> int:
    fp = Path(file_path)
    digest = file_sha256(fp)
    now = iso()
    with conn:
        return conn.execute(
            "INSERT INTO uploads(render_id,project_id,file_path,file_hash,channel_id,channel_title,title,description,"
            "hashtags_json,tags_json,category_id,meme_category,style_name,privacy_status,publish_at,thumbnail_path,"
            "pinned_comment,status,progress,attempts,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,?,?)",
            (
                render_id, project_id, str(fp), digest, channel_id, channel_title, title.strip(), description or "",
                json.dumps(dedupe_hashtags(list(hashtags))), json.dumps(parse_tags_input(list(tags))),
                str(category_id or "23"), meme_category or "", style_name or "", privacy_status, publish_at or "",
                thumbnail_path or "", pinned_comment or "", status, now, now,
            ),
        ).lastrowid


def get_upload(conn, upload_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM uploads WHERE upload_id=?", (upload_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["hashtags"] = json.loads(r["hashtags_json"] or "[]")
    d["tags"] = json.loads(r["tags_json"] or "[]")
    return d


def update_upload_state(
    conn,
    upload_id: int,
    *,
    status: str | None = None,
    progress: float | None = None,
    youtube_video_id: str | None = None,
    youtube_url: str | None = None,
    error_message: str | None = None,
    inc_attempts: bool = False,
    uploaded: bool = False,
) -> None:
    fields: dict = {"updated_at": iso()}
    if status is not None:
        fields["status"] = status
    if progress is not None:
        fields["progress"] = float(progress)
    if youtube_video_id is not None:
        fields["youtube_video_id"] = youtube_video_id
    if youtube_url is not None:
        fields["youtube_url"] = youtube_url
    if error_message is not None:
        fields["error_message"] = error_message
    if uploaded:
        fields["uploaded_at"] = iso()
    sets = ", ".join(f"{k}=?" for k in fields)
    if inc_attempts:
        sets += ", attempts=attempts+1"
    with conn:
        conn.execute(f"UPDATE uploads SET {sets} WHERE upload_id=?", (*fields.values(), upload_id))


def list_uploads(conn, status: str = "", query: str = "", category: str = "") -> list[dict]:
    sql = "SELECT * FROM uploads WHERE 1=1"
    params: list = []
    if status:
        sql += " AND status=?"
        params.append(status)
    if category:
        sql += " AND meme_category=?"
        params.append(category)
    sql += " ORDER BY upload_id DESC"
    rows = conn.execute(sql, params).fetchall()
    words = (query or "").lower().split()
    out = []
    for r in rows:
        d = dict(r)
        d["hashtags"] = json.loads(r["hashtags_json"] or "[]")
        d["tags"] = json.loads(r["tags_json"] or "[]")
        hay = f"{d['title']} {d['description']} {d['meme_category']} {d['channel_title']} {d['youtube_url']} {' '.join(d['hashtags'])}".lower()
        if words and not all(w in hay for w in words):
            continue
        out.append(d)
    return out


def delete_upload(conn, upload_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM uploads WHERE upload_id=?", (upload_id,))


# ------------------------------------------------------------------ Analytics Aggregation
def update_video_analytics(conn, stats_by_video_id: dict[str, dict]) -> int:
    now = iso()
    updated = 0
    with conn:
        for vid, st in stats_by_video_id.items():
            cur = conn.execute(
                "UPDATE uploads SET views=?, likes=?, comments=?, analytics_updated_at=?, updated_at=? WHERE youtube_video_id=?",
                (int(st.get("views") or 0), int(st.get("likes") or 0), int(st.get("comments") or 0), now, now, vid),
            )
            updated += cur.rowcount
    return updated


def dashboard_summary(conn) -> dict:
    """High-level KPIs connecting Research, Meme Creation, Rendering and YouTube Publishing."""
    memes_total = conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0]
    refs_total = conn.execute("SELECT COUNT(*) FROM meme_references").fetchone()[0]
    projects_total = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    renders_total = conn.execute("SELECT COUNT(*) FROM renders").fetchone()[0]
    published_row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(views),0) AS views, COALESCE(SUM(likes),0) AS likes, "
        "COALESCE(SUM(comments),0) AS comments FROM uploads WHERE status IN ('published','scheduled')"
    ).fetchone()
    failed_count = conn.execute("SELECT COUNT(*) FROM uploads WHERE status='failed'").fetchone()[0]
    queued_count = conn.execute("SELECT COUNT(*) FROM uploads WHERE status='queued'").fetchone()[0]
    channels_count = conn.execute("SELECT COUNT(*) FROM youtube_channels").fetchone()[0]
    return {
        "discovered_memes": memes_total,
        "saved_references": refs_total,
        "projects": projects_total,
        "renders": renders_total,
        "unuploaded_renders": unuploaded_render_count(conn),
        "published": published_row["n"],
        "failed_uploads": failed_count,
        "queued_uploads": queued_count,
        "connected_channels": channels_count,
        "total_views": published_row["views"],
        "total_likes": published_row["likes"],
        "total_comments": published_row["comments"],
    }


def category_performance(conn) -> list[dict]:
    """Compare YouTube Shorts performance across meme categories and styles."""
    rows = conn.execute(
        "SELECT COALESCE(NULLIF(meme_category,''), 'uncategorized') AS category, "
        "COALESCE(NULLIF(style_name,''), 'Default') AS style_name, "
        "COUNT(*) AS videos, SUM(views) AS views, SUM(likes) AS likes, SUM(comments) AS comments, "
        "ROUND(AVG(views), 1) AS avg_views, ROUND(AVG(likes), 1) AS avg_likes "
        "FROM uploads WHERE status IN ('published','scheduled') "
        "GROUP BY category, style_name ORDER BY avg_views DESC, views DESC"
    ).fetchall()
    return [dict(r) for r in rows]
