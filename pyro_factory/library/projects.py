"""Meme reference projects: one per discovered Pyro meme. Holds the research decisions, the chosen template source, the overlay text
layers (original OCR/AI text kept separately from your corrections), the greenscreen decision and the background assignment.

Every function commits, so nothing is lost when the window is closed or the process dies.
"""

from __future__ import annotations

import json

from pyro_factory.util import iso

STATUSES = ("new", "researching", "source_selected", "no_source", "ready", "done", "discarded")
HIDDEN = ("done", "discarded")                # leave the lists (nothing is deleted; a discovered meme is never found again because it stays in the database)
VERDICTS = ("selected", "incorrect", "uncertain")


def ensure(conn, meme_id: str):
    row = conn.execute("SELECT * FROM projects WHERE meme_id=?", (meme_id,)).fetchone()
    if row:
        return row
    now = iso()
    with conn:
        conn.execute("INSERT INTO projects(meme_id,review_status,created_at,updated_at) VALUES(?,?,?,?)", (meme_id, "new", now, now))
    return conn.execute("SELECT * FROM projects WHERE meme_id=?", (meme_id,)).fetchone()


def get(conn, project_id: int):
    return conn.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()


def _set(conn, project_id: int, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn:
        conn.execute(f"UPDATE projects SET {cols}, updated_at=? WHERE project_id=?", (*fields.values(), iso(), project_id))


def set_status(conn, project_id: int, status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown review status {status!r}")
    _set(conn, project_id, review_status=status)


def mark_researching(conn, project_id: int) -> None:
    """A search happened: move `new` forward, never backwards from a later state."""
    if get(conn, project_id)["review_status"] == "new":
        set_status(conn, project_id, "researching")


# ------------------------------------------------------------------ decisions on candidates
def decide(conn, project_id: int, platform: str, video_id: str, verdict: str, note: str = "") -> None:
    """Mark a candidate correct / incorrect / uncertain. A previous decision is replaced. Selecting only records the decision;
    the project's template source is set when the video is added to the library (select_source)."""
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    with conn:
        if verdict == "selected":     # one correct source per project
            conn.execute("UPDATE source_decisions SET verdict='uncertain', decided_at=? WHERE project_id=? AND verdict='selected' AND "
                         "NOT (platform=? AND platform_video_id=?)", (iso(), project_id, platform, video_id))
        conn.execute("INSERT INTO source_decisions(project_id,platform,platform_video_id,verdict,note,decided_at) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(project_id,platform,platform_video_id) DO UPDATE SET verdict=excluded.verdict, note=excluded.note, "
                     "decided_at=excluded.decided_at", (project_id, platform, video_id, verdict, note, iso()))
    mark_researching(conn, project_id)


def clear_decision(conn, project_id: int, platform: str, video_id: str) -> None:
    """Take a decision back (clicking the active verdict again). If the candidate was the linked source, the link is removed too;
    the library entry and its file stay."""
    with conn:
        conn.execute("DELETE FROM source_decisions WHERE project_id=? AND platform=? AND platform_video_id=?", (project_id, platform, video_id))
        linked = conn.execute("SELECT 1 FROM projects p JOIN sources s ON s.source_id=p.source_id WHERE p.project_id=? AND s.platform=? "
                              "AND s.platform_video_id=?", (project_id, platform, video_id)).fetchone()
    if linked:
        clear_source(conn, project_id)


def decisions(conn, project_id: int) -> dict[tuple[str, str], str]:
    return {(r["platform"], r["platform_video_id"]): r["verdict"]
            for r in conn.execute("SELECT * FROM source_decisions WHERE project_id=?", (project_id,))}


def select_source(conn, project_id: int, source_id: int) -> None:
    src = conn.execute("SELECT platform, platform_video_id FROM sources WHERE source_id=?", (source_id,)).fetchone()
    decide(conn, project_id, src["platform"], src["platform_video_id"], "selected")
    _set(conn, project_id, source_id=source_id, review_status="source_selected")


def clear_source(conn, project_id: int) -> None:
    _set(conn, project_id, source_id=None, review_status="researching")


def no_source_found(conn, project_id: int, note: str = "") -> None:
    """The user confirms that no matching original exists. Existing source link is kept off; searches stay in the history."""
    _set(conn, project_id, source_id=None, review_status="no_source", notes=note or get(conn, project_id)["notes"])


# ------------------------------------------------------------------ overlay layers
def seed_layers(conn, project_id: int, overlay: list[dict]) -> int:
    """Create the layers from the discovered meme's overlay timeline once. Later calls leave existing layers (and your edits) alone."""
    if conn.execute("SELECT 1 FROM overlay_layers WHERE project_id=?", (project_id,)).fetchone():
        return 0
    with conn:
        for i, o in enumerate(overlay):
            box = o.get("box") or (None, None, None, None)
            path = o.get("path") or []
            motion = json.dumps([[round(t - path[0][0], 2), x, y] for t, x, y in path]) if len(path) >= 2 else ""
            conn.execute("INSERT INTO overlay_layers(project_id,idx,start_ts,end_ts,original_text,text,origin,x,y,w,h,motion_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                         (project_id, i, o.get("from"), o.get("to"), o["text"], o["text"], o.get("source", "ai"), *box, motion))
    return len(overlay)


def layers(conn, project_id: int) -> list:
    return conn.execute("SELECT * FROM overlay_layers WHERE project_id=? ORDER BY idx", (project_id,)).fetchall()


def correct_layer(conn, layer_id: int, text: str) -> None:
    """Store a manual correction; original_text is never touched. An empty text is rejected (use the reset to restore the original)."""
    text = " ".join(text.split())
    if not text:
        raise ValueError("corrected text must not be empty")
    with conn:
        conn.execute("UPDATE overlay_layers SET text=?, edited_at=? WHERE layer_id=?", (text, iso(), layer_id))


def reset_layer(conn, layer_id: int) -> None:
    with conn:
        conn.execute("UPDATE overlay_layers SET text=original_text, edited_at=NULL WHERE layer_id=?", (layer_id,))


def set_layer_time(conn, layer_id: int, start: float | None, end: float | None) -> None:
    with conn:
        conn.execute("UPDATE overlay_layers SET start_ts=?, end_ts=?, edited_at=? WHERE layer_id=?", (start, end, iso(), layer_id))


# ------------------------------------------------------------------ greenscreen + background
def set_greenscreen(conn, project_id: int, value: bool | None, suggested: float | None = None) -> None:
    """value None = undecided. `suggested` (fraction of green pixels) is only a hint; the user's value is what counts.
    Turning greenscreen off also removes the background assignment."""
    fields: dict = {"greenscreen": None if value is None else int(value)}
    if suggested is not None:
        fields["greenscreen_suggested"] = suggested
    if value is not True:
        fields.update(background_asset_id=None, background_assigned_at=None)
    _set(conn, project_id, **fields)


def assign_background(conn, project_id: int, asset_id: int | None) -> None:
    """Assign (or with None remove) the replacement background. Only image/video background assets are accepted."""
    if asset_id is not None:
        a = conn.execute("SELECT kind FROM assets WHERE asset_id=?", (asset_id,)).fetchone()
        if a is None or a["kind"] not in ("background_image", "background_video"):
            raise ValueError("asset is not a background image or video")
    _set(conn, project_id, background_asset_id=asset_id, background_assigned_at=iso() if asset_id else None)


# ------------------------------------------------------------------ overview
def overview(conn) -> dict[str, dict]:
    """meme_id -> {status, source_title, greenscreen, background} for list badges."""
    rows = conn.execute("SELECT p.meme_id, p.review_status, p.greenscreen, p.background_asset_id, s.title AS source_title "
                        "FROM projects p LEFT JOIN sources s ON s.source_id=p.source_id").fetchall()
    return {r["meme_id"]: {"status": r["review_status"], "source_title": r["source_title"], "greenscreen": r["greenscreen"],
                           "background": r["background_asset_id"]} for r in rows}


# ------------------------------------------------------------------ rendering
def set_render_options(conn, project_id: int, text_position: str | None = None, mute_template: bool | None = None,
                       mute_background: bool | None = None, mute_music: bool | None = None, vol_template: float | None = None,
                       vol_background: float | None = None, vol_music: float | None = None, use_cutout: bool | None = None) -> None:
    from pyro_factory.render import text
    fields: dict = {}
    if text_position is not None:
        if text_position not in text.POSITIONS:
            raise ValueError(f"unknown text position {text_position!r}")
        fields["text_position"] = text_position
    if mute_template is not None:
        fields["mute_template"] = int(mute_template)
    if mute_background is not None:
        fields["mute_background"] = int(mute_background)
    if mute_music is not None:
        fields["mute_music"] = int(mute_music)
    for key, v in (("vol_template", vol_template), ("vol_background", vol_background), ("vol_music", vol_music)):
        if v is not None:
            fields[key] = max(0.0, min(2.0, float(v)))
    if use_cutout is not None:
        fields["use_cutout"] = int(use_cutout)
    if fields:
        _set(conn, project_id, **fields)


def set_placement(conn, project_id: int, scale: float, dx: float, dy: float, auto: bool) -> None:
    """Where the meme sits in the 9:16 frame. `auto` = found by the system (it is recomputed when greenscreen changes); a manual move clears it."""
    from pyro_factory.render.compose import MAX_SCALE, MIN_SCALE
    _set(conn, project_id, meme_scale=max(MIN_SCALE, min(MAX_SCALE, float(scale))), meme_dx=float(dx), meme_dy=float(dy), meme_auto=int(auto))


def set_music(conn, project_id: int, asset_id: int | None) -> None:
    """Choose (or with None remove) the background music; it must be an audio asset of the library."""
    if asset_id is not None:
        a = conn.execute("SELECT kind FROM assets WHERE asset_id=?", (asset_id,)).fetchone()
        if a is None or a["kind"] != "audio":
            raise ValueError("music must be an audio file of the library")
    _set(conn, project_id, music_asset_id=asset_id)


def set_bg_placement(conn, project_id: int, scale: float, dx: float, dy: float) -> None:
    from pyro_factory.render.compose import MAX_SCALE, MIN_SCALE
    _set(conn, project_id, bg_scale=max(MIN_SCALE, min(MAX_SCALE, float(scale))), bg_dx=float(dx), bg_dy=float(dy))


def set_layer_pos(conn, layer_id: int, x: float | None, y: float | None) -> None:
    """Put a text block's centre at (x, y) (fractions of the frame); None, None = automatic position again."""
    with conn:
        conn.execute("UPDATE overlay_layers SET pos_x=?, pos_y=? WHERE layer_id=?", (x, y, layer_id))


def set_layer_span(conn, layer_id: int, start: float | None, end: float | None) -> None:
    """When the text is shown (seconds of the finished video; None, None = the whole time). Not a correction of the extracted text."""
    with conn:
        conn.execute("UPDATE overlay_layers SET start_ts=?, end_ts=? WHERE layer_id=?", (start, end, layer_id))


def set_layer_motion(conn, layer_id: int, path: list | None) -> None:
    """How the original text moved: [[seconds since it appeared, cx, cy], ...] (None / [] = it did not move or is unknown)."""
    with conn:
        conn.execute("UPDATE overlay_layers SET motion_json=? WHERE layer_id=?", (json.dumps(path) if path else "", layer_id))


def set_layer_use_motion(conn, layer_id: int, on: bool) -> None:
    with conn:
        conn.execute("UPDATE overlay_layers SET use_motion=? WHERE layer_id=?", (int(on), layer_id))


def set_layer_scale(conn, layer_id: int, scale: float | None) -> None:
    """The text's own size factor (None = 1, the automatic size)."""
    with conn:
        conn.execute("UPDATE overlay_layers SET scale=? WHERE layer_id=?", (None if scale is None else max(0.3, min(2.0, float(scale))), layer_id))


def set_layer_style(conn, layer_id: int, *, font_name: str | None = None, text_color: str | None = None,
                    stroke_color: str | None = None, bg_color: str | None = None, animation: str | None = None) -> None:
    """Update visual style attributes of one overlay text layer."""
    fields: dict = {}
    if font_name is not None:
        fields["font_name"] = font_name
    if text_color is not None:
        fields["text_color"] = text_color
    if stroke_color is not None:
        fields["stroke_color"] = stroke_color
    if bg_color is not None:
        fields["bg_color"] = bg_color
    if animation is not None:
        fields["animation"] = animation
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn:
        conn.execute(f"UPDATE overlay_layers SET {cols} WHERE layer_id=?", (*fields.values(), layer_id))


def set_project_meta(conn, project_id: int, *, category: str | None = None, render_fps: float | None = None,
                     style_preset_id: int | None = None) -> None:
    fields: dict = {}
    if category is not None:
        fields["category"] = category
    if render_fps is not None:
        fields["render_fps"] = max(15.0, min(60.0, float(render_fps)))
    if style_preset_id is not None:
        fields["style_preset_id"] = style_preset_id
    if fields:
        _set(conn, project_id, **fields)


# ------------------------------------------------------------------ own memes, text layers, done / discarded
def create_own(conn, title: str, source_id: int | None = None) -> int:
    """A meme made here (not copied from a discovered one): optionally starting from a template that is already in the library."""
    import uuid
    now = iso()
    with conn:
        pid = conn.execute("INSERT INTO projects(meme_id,review_status,own,title,created_at,updated_at) VALUES(?,?,1,?,?,?)",
                           (f"own:{uuid.uuid4().hex[:12]}", "new", title.strip() or "My meme", now, now)).lastrowid
    if source_id:
        select_source(conn, pid, source_id)
    return pid


def own_projects(conn) -> list:
    return conn.execute("SELECT p.*, s.title AS source_title FROM projects p LEFT JOIN sources s ON s.source_id=p.source_id WHERE p.own=1 "
                        "ORDER BY p.project_id DESC").fetchall()


def own_record(row) -> dict:
    """An own meme in the shape of a discovered one, so the Research list and the composition treat both alike."""
    return {"id": row["meme_id"], "own": True, "score": 100.0, "auto_verdict": "meme", "class": "own", "confidence": 1, "why": [], "components": {}, "caps": [],
            "url": "", "platform": "own", "creator": "you", "caption": row["title"], "overlay": [], "on_screen_text": [], "on_screen_text_ai": [],
            "description": f"Your own meme “{row['title']}”: made in the composition, without a Pyro video to copy.", "joke": "", "categories": [],
            "formats": [], "humor_mechanisms": [], "references_unverified": [], "proposed_new_labels": {}, "ai": {}, "views": 0, "likes": 0,
            "upload_date": str(row["created_at"])[:10], "possible_reuploads": [], "discovery_paths": [], "new_this_run": False, "error": "",
            "review": {"label": "meme", "note": ""}, "title": row["title"]}


def discard(conn, project_id: int, reason: str = "") -> None:
    """Take a meme out of the lists by hand. It stays in the database, so a discovered video is not found and analysed again."""
    _set(conn, project_id, review_status="discarded", notes=reason or get(conn, project_id)["notes"])


def mark_done(conn, project_id: int) -> None:
    _set(conn, project_id, review_status="done")


def restore(conn, project_id: int) -> None:
    """Bring a done / discarded meme back into the lists, in the state its work says."""
    p = get(conn, project_id)
    _set(conn, project_id, review_status="source_selected" if p["source_id"] else "researching")


def add_layer(conn, project_id: int, text: str = "Text", start: float | None = None, end: float | None = None) -> int:
    idx = (conn.execute("SELECT COALESCE(MAX(idx), -1) FROM overlay_layers WHERE project_id=?", (project_id,)).fetchone()[0]) + 1
    with conn:
        return conn.execute("INSERT INTO overlay_layers(project_id,idx,start_ts,end_ts,original_text,text,origin,edited_at) VALUES(?,?,?,?,?,?,?,?)",
                            (project_id, idx, start, end, text, text, "own", iso())).lastrowid


def delete_layer(conn, layer_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM text_tracks WHERE layer_id=?", (layer_id,))
        conn.execute("DELETE FROM overlay_layers WHERE layer_id=?", (layer_id,))


def set_trim(conn, project_id: int, start: float | None, end: float | None) -> None:
    """The part of the template the meme uses. Both None = all of it."""
    if start is not None and end is not None and end - start < 0.2:
        raise ValueError("the meme must be at least 0.2 s long")
    _set(conn, project_id, trim_start=start, trim_end=end)


def set_track(conn, layer_id: int, label: str, t_ref: float, bbox: tuple, samples: list) -> None:
    import json
    with conn:
        conn.execute("DELETE FROM text_tracks WHERE layer_id=?", (layer_id,))
        conn.execute("INSERT INTO text_tracks(layer_id,label,t_ref,bbox_json,samples_json,created_at) VALUES(?,?,?,?,?,?)",
                     (layer_id, label, t_ref, json.dumps(list(bbox)), json.dumps(samples), iso()))


def track_of(conn, layer_id: int):
    return conn.execute("SELECT * FROM text_tracks WHERE layer_id=?", (layer_id,)).fetchone()


def clear_track(conn, layer_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM text_tracks WHERE layer_id=?", (layer_id,))


# ------------------------------------------------------------------ the sequence of clips (the finished video = the meme + other videos / images)
def clips(conn, project_id: int) -> list:
    """The clips in order. Empty = the video is just the meme (nothing was added)."""
    return conn.execute("SELECT * FROM clips WHERE project_id=? ORDER BY idx", (project_id,)).fetchall()


def ensure_sequence(conn, project_id: int) -> list:
    """Make the meme an explicit first clip so that others can be placed before or after it."""
    if not clips(conn, project_id):
        with conn:
            conn.execute("INSERT INTO clips(project_id,idx,kind,created_at) VALUES(?,?,?,?)", (project_id, 0, "meme", iso()))
    return clips(conn, project_id)


def add_clip(conn, project_id: int, asset_id: int, duration: float | None = None, at: int | None = None) -> int:
    """Append a video or image from the library (it follows the others with a black fade; `at` = place it there instead)."""
    a = conn.execute("SELECT kind, duration_sec FROM assets WHERE asset_id=?", (asset_id,)).fetchone()
    if a is None or a["kind"] not in ("background_image", "background_video", "template_video"):
        raise ValueError("a clip must be a video or an image of the library")
    kind = "image" if a["kind"] == "background_image" else "video"
    rows = ensure_sequence(conn, project_id)
    idx = len(rows) if at is None else max(0, min(at, len(rows)))
    with conn:
        conn.execute("UPDATE clips SET idx=idx+1000 WHERE project_id=? AND idx>=?", (project_id, idx))      # make room, then close the gap again
        cid = conn.execute("INSERT INTO clips(project_id,idx,kind,asset_id,duration,created_at) VALUES(?,?,?,?,?,?)",
                           (project_id, idx, kind, asset_id, (duration or 3.0) if kind == "image" else None, iso())).lastrowid
        conn.execute("UPDATE clips SET idx=idx-1000+1 WHERE project_id=? AND idx>=1000", (project_id,))
    return cid


def delete_clip(conn, clip_id: int) -> None:
    c = conn.execute("SELECT * FROM clips WHERE clip_id=?", (clip_id,)).fetchone()
    if c is None or c["kind"] == "meme":
        raise ValueError("the meme itself cannot be removed from its sequence")
    with conn:
        conn.execute("DELETE FROM clips WHERE clip_id=?", (clip_id,))
        conn.execute("UPDATE clips SET idx=idx+1000 WHERE project_id=?", (c["project_id"],))
        for i, r in enumerate(conn.execute("SELECT clip_id FROM clips WHERE project_id=? ORDER BY idx", (c["project_id"],)).fetchall()):
            conn.execute("UPDATE clips SET idx=? WHERE clip_id=?", (i, r["clip_id"]))


def move_clip(conn, clip_id: int, delta: int) -> None:
    """One place earlier (-1) or later (+1) in the sequence."""
    c = conn.execute("SELECT * FROM clips WHERE clip_id=?", (clip_id,)).fetchone()
    order = [r["clip_id"] for r in clips(conn, c["project_id"])]
    i = order.index(clip_id)
    j = max(0, min(len(order) - 1, i + delta))
    if i == j:
        return
    order.insert(j, order.pop(i))
    with conn:
        conn.execute("UPDATE clips SET idx=idx+1000 WHERE project_id=?", (c["project_id"],))
        for k, cid in enumerate(order):
            conn.execute("UPDATE clips SET idx=? WHERE clip_id=?", (k, cid))


def set_clip(conn, clip_id: int, **fields) -> None:
    allowed = {"trim_start", "trim_end", "duration", "scale", "dx", "dy", "mute", "volume"}
    if set(fields) - allowed:
        raise ValueError(f"unknown clip field(s): {sorted(set(fields) - allowed)}")
    if "volume" in fields:
        fields["volume"] = max(0.0, min(2.0, float(fields["volume"])))
    if "duration" in fields and fields["duration"] is not None:
        fields["duration"] = max(0.2, float(fields["duration"]))
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn:
        conn.execute(f"UPDATE clips SET {cols} WHERE clip_id=?", (*fields.values(), clip_id))


def set_fade(conn, project_id: int, seconds: float | None = None, fade_in: bool | None = None, fade_out: bool | None = None) -> None:
    f: dict = {}
    if seconds is not None:
        f["fade_sec"] = max(0.0, min(3.0, float(seconds)))
    if fade_in is not None:
        f["fade_in"] = int(fade_in)
    if fade_out is not None:
        f["fade_out"] = int(fade_out)
    if f:
        _set(conn, project_id, **f)


# ------------------------------------------------------------------ undo / redo of the composition
SNAPSHOT_PROJECT = ("greenscreen", "background_asset_id", "background_assigned_at", "meme_scale", "meme_dx", "meme_dy", "meme_auto",
                    "bg_scale", "bg_dx", "bg_dy", "mute_template", "mute_background", "mute_music", "vol_template", "vol_background", "vol_music",
                    "music_asset_id", "use_cutout", "trim_start", "trim_end", "text_position", "fade_sec", "fade_in", "fade_out",
                    "style_preset_id", "category", "render_fps")
CLIP_COLUMNS = ("clip_id", "project_id", "idx", "kind", "asset_id", "trim_start", "trim_end", "duration", "scale", "dx", "dy", "mute", "volume", "created_at")
LAYER_COLUMNS = ("layer_id", "project_id", "idx", "start_ts", "end_ts", "original_text", "text", "origin", "x", "y", "w", "h", "edited_at",
                 "pos_x", "pos_y", "scale", "motion_json", "use_motion", "font_name", "text_color", "stroke_color", "bg_color", "animation")
TRACK_COLUMNS = ("layer_id", "label", "t_ref", "bbox_json", "samples_json", "created_at")


def snapshot(conn, project_id: int) -> dict:
    """Everything the composition lets you change, as plain values (for undo/redo): the settings, every text (also which ones exist) and its track."""
    p = get(conn, project_id)
    ls = layers(conn, project_id)
    return {"project": {k: p[k] for k in SNAPSHOT_PROJECT},
            "layers": {l["layer_id"]: {k: l[k] for k in LAYER_COLUMNS} for l in ls},
            "tracks": {l["layer_id"]: {k: t[k] for k in TRACK_COLUMNS} for l in ls if (t := track_of(conn, l["layer_id"]))},
            "clips": {c["clip_id"]: {k: c[k] for k in CLIP_COLUMNS} for c in clips(conn, project_id)}}


def restore_snapshot(conn, project_id: int, snap: dict) -> None:
    with conn:
        conn.execute(f"UPDATE projects SET {', '.join(f'{k}=?' for k in SNAPSHOT_PROJECT)}, updated_at=? WHERE project_id=?",
                     (*snap["project"].values(), iso(), project_id))
        keep = list(snap["layers"])
        gone = keep or [-1]                                      # (NOT IN over an empty list would match nothing)
        marks = ",".join("?" * len(gone))
        conn.execute(f"DELETE FROM text_tracks WHERE layer_id IN (SELECT layer_id FROM overlay_layers WHERE project_id=? AND layer_id NOT IN ({marks}))",
                     (project_id, *gone))
        conn.execute(f"DELETE FROM overlay_layers WHERE project_id=? AND layer_id NOT IN ({marks})", (project_id, *gone))
        for lid, v in snap["layers"].items():
            conn.execute(f"INSERT OR REPLACE INTO overlay_layers({','.join(LAYER_COLUMNS)}) VALUES({','.join('?' * len(LAYER_COLUMNS))})",
                         tuple(v[k] for k in LAYER_COLUMNS))
        ckeep = list(snap.get("clips", {})) or [-1]
        conn.execute(f"DELETE FROM clips WHERE project_id=? AND clip_id NOT IN ({','.join('?' * len(ckeep))})", (project_id, *ckeep))
        for cid, v in snap.get("clips", {}).items():
            conn.execute(f"INSERT OR REPLACE INTO clips({','.join(CLIP_COLUMNS)}) VALUES({','.join('?' * len(CLIP_COLUMNS))})", tuple(v[k] for k in CLIP_COLUMNS))
        for lid in keep:
            conn.execute("DELETE FROM text_tracks WHERE layer_id=?", (lid,))
            if lid in snap["tracks"]:
                t = snap["tracks"][lid]
                conn.execute(f"INSERT INTO text_tracks({','.join(TRACK_COLUMNS)}) VALUES({','.join('?' * len(TRACK_COLUMNS))})", tuple(t[k] for k in TRACK_COLUMNS))


def add_render(conn, project_id: int, path: str, width: int, height: int, duration: float, size_bytes: int, settings: dict,
               *, title: str = "", category: str = "", content_hash: str = "", fps: float = 30.0) -> int:
    import json
    with conn:
        return conn.execute(
            "INSERT INTO renders(project_id,path,width,height,duration_sec,size_bytes,settings_json,title,category,content_hash,fps,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (project_id, path, width, height, duration, size_bytes, json.dumps(settings), title, category, content_hash, float(fps), iso()),
        ).lastrowid


def renders(conn, project_id: int) -> list:
    return conn.execute("SELECT * FROM renders WHERE project_id=? ORDER BY render_id DESC", (project_id,)).fetchall()
