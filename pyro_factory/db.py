"""SQLite layer: schema, additive migrations, backups, integrity check.

Migrations are *additive and defensive*: every expected table/column is created if missing and nothing is
dropped or rewritten, so databases created by earlier versions (whatever their exact shape) keep all data.
The whole migration runs in one transaction; a failure rolls back and leaves the file untouched.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from pathlib import Path

from pyro_factory.util import iso

log = logging.getLogger("pyro_factory")
SCHEMA_VERSION = 11   # 1 = discovery, 2 = + video analysis, 3 = + AI triage/analysis, label history, calibration, research provenance,
                     # 4 = + research studio: projects, template sources, searches, assets, overlay layers
                     # 5 = + AI look-alike estimate on search candidates
                     # 6 = + render settings on projects (placement of meme and background, sound, text), text positions, rendered videos
                     # 7 = + template sections and stored background removal, music and volumes
                     # 8 = + meme length (trim), own memes, text tracking, done / discarded projects
                     # 9 = + clip sequence (meme + videos / images) with black fades
                     # 10 = + the movement of the original text (observations and text layers)
                     # 11 = + meme references, style presets, hashtag/keyword/title/description libraries, YouTube channels & upload history


class DatabaseCorrupt(Exception):
    pass


# --------------------------------------------------------------------------- schema
# table -> {column: DDL fragment}. First entry of each dict is created with the table; the rest are added if missing.
TABLES: dict[str, dict[str, str]] = {
    "memes": {
        "id": "TEXT PRIMARY KEY", "source_key": "TEXT UNIQUE NOT NULL", "source_video_id": "TEXT NOT NULL",
        "platform": "TEXT NOT NULL", "url": "TEXT NOT NULL", "normalized_url": "TEXT NOT NULL",
        "creator": "TEXT DEFAULT ''", "creator_id": "INTEGER", "title": "TEXT DEFAULT ''", "caption": "TEXT DEFAULT ''",
        "hashtags_json": "TEXT DEFAULT '[]'", "meme_format": "TEXT DEFAULT ''", "overlay_text": "TEXT DEFAULT ''",
        "relevance_score": "REAL DEFAULT 0", "stage": "TEXT NOT NULL DEFAULT 'DISCOVERED'",
        "corpus": "TEXT NOT NULL DEFAULT 'legacy'", "language": "TEXT DEFAULT ''", "meme_class": "TEXT DEFAULT ''",
        "class_confidence": "REAL DEFAULT 0", "score_components_json": "TEXT DEFAULT ''", "curation": "TEXT DEFAULT ''",
        "view_count": "INTEGER DEFAULT 0", "like_count": "INTEGER DEFAULT 0", "comment_count": "INTEGER DEFAULT 0",
        "share_count": "INTEGER DEFAULT 0", "upload_ts": "REAL DEFAULT 0", "cover_url": "TEXT DEFAULT ''",
        "path_count": "INTEGER DEFAULT 0", "discovered_at": "TEXT", "metadata_json": "TEXT DEFAULT ''",
        "created_at": "TEXT NOT NULL DEFAULT ''", "updated_at": "TEXT NOT NULL DEFAULT ''",
        "user_label": "TEXT DEFAULT ''", "label_at": "TEXT",
        "analysis_status": "TEXT DEFAULT 'none'",   # none|pending|running|done|rejected(by AI triage)|failed|interrupted
        "prescore": "REAL DEFAULT 0", "score_confidence": "REAL DEFAULT 0",
    },
    "creators": {
        "creator_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "username": "TEXT UNIQUE NOT NULL", "nickname": "TEXT DEFAULT ''",
        "bio": "TEXT DEFAULT ''", "profile_url": "TEXT DEFAULT ''", "sec_uid": "TEXT DEFAULT ''",
        "tiktok_user_id": "TEXT DEFAULT ''", "follower_count": "INTEGER DEFAULT 0", "profile_fetched_at": "TEXT",
        "status": "TEXT DEFAULT 'candidate'", "active": "INTEGER DEFAULT 1", "source": "TEXT DEFAULT ''",
        "first_seen": "TEXT", "relevance_score": "REAL DEFAULT 0", "total_videos": "INTEGER DEFAULT 0",
        "relevant_videos": "INTEGER DEFAULT 0", "posting_frequency": "REAL DEFAULT 0", "category": "TEXT DEFAULT ''",
        "last_video_ts": "REAL DEFAULT 0", "last_checked": "TEXT", "next_check_at": "TEXT",
        "provenance": "TEXT DEFAULT ''",
    },
    "keywords": {
        "keyword_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "keyword": "TEXT UNIQUE NOT NULL", "category": "TEXT DEFAULT ''",
        "status": "TEXT DEFAULT 'candidate'", "source": "TEXT DEFAULT ''", "active": "INTEGER DEFAULT 1",
        "relevance_score": "REAL DEFAULT 0", "videos_found": "INTEGER DEFAULT 0", "relevant_videos": "INTEGER DEFAULT 0",
        "times_searched": "INTEGER DEFAULT 0", "last_searched": "TEXT", "created_at": "TEXT",
        "analyzed_videos": "INTEGER DEFAULT 0", "meme_videos": "INTEGER DEFAULT 0",   # precision measured on analysed/labelled videos
        "provenance": "TEXT DEFAULT ''", "confidence": "TEXT DEFAULT ''",
    },
    "hashtags": {
        "hashtag_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "hashtag": "TEXT UNIQUE NOT NULL", "status": "TEXT DEFAULT 'candidate'",
        "source": "TEXT DEFAULT ''", "active": "INTEGER DEFAULT 1", "relevance_score": "REAL DEFAULT 0",
        "videos_found": "INTEGER DEFAULT 0", "relevant_videos": "INTEGER DEFAULT 0", "times_searched": "INTEGER DEFAULT 0",
        "last_searched": "TEXT", "created_at": "TEXT", "analyzed_videos": "INTEGER DEFAULT 0",
        "meme_videos": "INTEGER DEFAULT 0", "provenance": "TEXT DEFAULT ''", "confidence": "TEXT DEFAULT ''",
        "generic": "INTEGER DEFAULT 0",
    },
    "discovery_history": {
        "history_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "video_id": "TEXT NOT NULL", "creator_id": "INTEGER",
        "keyword_id": "INTEGER", "hashtag_id": "INTEGER", "discovery_method": "TEXT", "source_ref": "TEXT NOT NULL",
        "discovered_at": "TEXT",
    },
    "runs": {
        "run_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "started_at": "TEXT NOT NULL", "finished_at": "TEXT",
        "status": "TEXT NOT NULL DEFAULT 'running'", "searches": "INTEGER DEFAULT 0", "failures": "INTEGER DEFAULT 0",
        "new_videos": "INTEGER DEFAULT 0", "note": "TEXT DEFAULT ''",
    },
    "search_log": {
        "log_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "run_id": "INTEGER", "source_type": "TEXT", "source_ref": "TEXT",
        "label": "TEXT DEFAULT ''", "started_at": "TEXT", "finished_at": "TEXT", "ok": "INTEGER", "returned": "INTEGER DEFAULT 0",
        "new_videos": "INTEGER DEFAULT 0", "relevant": "INTEGER DEFAULT 0", "error": "TEXT",
    },
    "term_stats": {"term": "TEXT PRIMARY KEY", "seen_total": "INTEGER DEFAULT 0", "seen_relevant": "INTEGER DEFAULT 0",
                   "first_seen": "TEXT", "last_seen": "TEXT"},
    "term_creators": {"term": "TEXT NOT NULL", "creator_id": "INTEGER NOT NULL"},
    "state": {"key": "TEXT PRIMARY KEY", "value": "TEXT"},
    # ---- v2: full video analysis -------------------------------------------------------------------------
    "video_analysis": {
        "video_id": "TEXT PRIMARY KEY", "status": "TEXT NOT NULL DEFAULT 'pending'", "analysis_version": "INTEGER DEFAULT 0",
        "cache_key": "TEXT DEFAULT ''", "attempts": "INTEGER DEFAULT 0", "started_at": "TEXT", "finished_at": "TEXT",
        "error": "TEXT DEFAULT ''", "duration_sec": "REAL DEFAULT 0", "width": "INTEGER DEFAULT 0", "height": "INTEGER DEFAULT 0",
        "fps": "REAL DEFAULT 0", "frames_probed": "INTEGER DEFAULT 0", "frames_ocr": "INTEGER DEFAULT 0",
        "scene_changes": "INTEGER DEFAULT 0", "scene_times_json": "TEXT DEFAULT '[]'", "description": "TEXT DEFAULT ''",
        "visual_json": "TEXT DEFAULT ''", "ai_status": "TEXT DEFAULT 'not_run'", "ai_model": "TEXT DEFAULT ''",
        "ai_tokens_in": "INTEGER DEFAULT 0", "ai_tokens_out": "INTEGER DEFAULT 0", "ai_cost_usd": "REAL DEFAULT 0",
        "triage_verdict": "TEXT DEFAULT ''", "triage_json": "TEXT DEFAULT ''", "formats_json": "TEXT DEFAULT '[]'",
        "humor_json": "TEXT DEFAULT '[]'", "categories_json": "TEXT DEFAULT '[]'", "proposed_labels_json": "TEXT DEFAULT '[]'",
        "classification_json": "TEXT DEFAULT ''", "components_json": "TEXT DEFAULT ''", "final_score": "REAL DEFAULT 0",
        "confidence": "REAL DEFAULT 0", "summary": "TEXT DEFAULT ''", "reasons_json": "TEXT DEFAULT '[]'",
        "ai_evidence_json": "TEXT DEFAULT ''",
    },
    "ocr_observations": {
        "obs_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "video_id": "TEXT NOT NULL", "start_ts": "REAL", "end_ts": "REAL",
        "text": "TEXT NOT NULL", "text_norm": "TEXT DEFAULT ''", "confidence": "REAL", "kind": "TEXT DEFAULT ''",
        "line_count": "INTEGER DEFAULT 1", "x": "REAL", "y": "REAL", "w": "REAL", "h": "REAL", "white_frac": "REAL",
        "frames_seen": "INTEGER DEFAULT 1", "ts_precision": "REAL DEFAULT 0", "variants": "INTEGER DEFAULT 1",
        "persist_frac": "REAL DEFAULT 0", "path_json": "TEXT DEFAULT ''",     # path_json: where the text moved to (only for text that moves)
    },
    "frame_fingerprints": {"video_id": "TEXT NOT NULL", "idx": "INTEGER NOT NULL", "t": "REAL", "phash": "TEXT NOT NULL"},
    "reupload_links": {"video_id": "TEXT NOT NULL", "other_id": "TEXT NOT NULL", "matched": "INTEGER", "compared": "INTEGER",
                       "created_at": "TEXT"},
    # ---- v3: human review history, calibration, research provenance ------------------------------------------
    "label_history": {
        "label_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "video_id": "TEXT NOT NULL", "label": "TEXT NOT NULL",
        "labeled_at": "TEXT NOT NULL", "note": "TEXT DEFAULT ''", "score_at_label": "REAL", "class_at_label": "TEXT DEFAULT ''",
        "components_json": "TEXT DEFAULT ''", "source": "TEXT DEFAULT 'human'",
    },
    "calibration": {"cal_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "created_at": "TEXT", "n_pos": "INTEGER", "n_neg": "INTEGER",
                    "json": "TEXT", "applied": "INTEGER DEFAULT 0"},
    "research_examples": {
        "example_id": "TEXT PRIMARY KEY", "platform": "TEXT", "creator": "TEXT", "url": "TEXT", "video_id": "TEXT",
        "caption": "TEXT DEFAULT ''", "visible_text": "TEXT DEFAULT ''", "visual": "TEXT DEFAULT ''", "category": "TEXT DEFAULT ''",
        "formats": "TEXT DEFAULT ''", "mechanisms": "TEXT DEFAULT ''", "why": "TEXT DEFAULT ''", "confidence": "TEXT DEFAULT ''",
        "source": "TEXT DEFAULT ''", "label": "TEXT DEFAULT ''", "labeler": "TEXT DEFAULT ''", "inspected_at": "TEXT",
    },
    # ---- research studio (v4): one project per discovered Pyro meme; sources and assets are shared between projects
    "assets": {   # every file in the personal library; path is relative to the library folder; one row per (content, kind)
        "asset_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "kind": "TEXT NOT NULL",   # template_video|background_image|background_video|thumbnail
        "path": "TEXT NOT NULL", "filename": "TEXT DEFAULT ''", "size_bytes": "INTEGER DEFAULT 0", "duration_sec": "REAL",
        "width": "INTEGER", "height": "INTEGER", "content_hash": "TEXT NOT NULL", "parent_asset_id": "INTEGER",
        "thumb_asset_id": "INTEGER", "created_at": "TEXT",
    },
    "sources": {  # original template videos (YouTube etc.); file_asset_id is NULL until the file is acquired
        "source_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "platform": "TEXT NOT NULL", "platform_video_id": "TEXT NOT NULL",
        "url": "TEXT NOT NULL", "normalized_url": "TEXT NOT NULL", "title": "TEXT DEFAULT ''", "channel": "TEXT DEFAULT ''",
        "duration_sec": "REAL", "thumbnail_url": "TEXT DEFAULT ''", "thumb_phash": "TEXT DEFAULT ''", "file_asset_id": "INTEGER",
        "download_status": "TEXT DEFAULT 'none'",    # none|downloading|done|failed|interrupted|link_only
        "download_error": "TEXT DEFAULT ''", "downloaded_at": "TEXT", "fingerprint_json": "TEXT DEFAULT ''",
        # the prepared template: the file is only the section [section_start, section_end] of the original (NULL = the whole video), and
        # cutout_asset_id is the stored background removal (a grey mask video, same length, see library/cutout.py) of exactly this file
        "section_start": "REAL", "section_end": "REAL", "cutout_asset_id": "INTEGER", "cutout_model": "TEXT DEFAULT ''",
        "created_at": "TEXT", "updated_at": "TEXT",
    },
    "projects": {
        "project_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "meme_id": "TEXT UNIQUE NOT NULL",
        "review_status": "TEXT DEFAULT 'new'",       # new|researching|source_selected|no_source|ready
        "source_id": "INTEGER", "greenscreen": "INTEGER", "greenscreen_suggested": "REAL",   # greenscreen: NULL = undecided
        "background_asset_id": "INTEGER", "background_assigned_at": "TEXT", "notes": "TEXT DEFAULT ''",
        "template_guess": "TEXT DEFAULT ''", "template_confidence": "REAL", "template_reasoning": "TEXT DEFAULT ''",   # AI estimate, never verified
        # how the video is rendered: meme placement (scale 1 = fills the frame; dx/dy = fractions of the frame; auto = found by the system, not
        # touched by hand), sound (1 = muted), text
        "meme_scale": "REAL", "meme_dx": "REAL", "meme_dy": "REAL", "meme_auto": "INTEGER DEFAULT 1",
        "bg_scale": "REAL", "bg_dx": "REAL", "bg_dy": "REAL",       # the background's size / position (NULL = fills the frame)
        "mute_template": "INTEGER DEFAULT 0", "mute_background": "INTEGER DEFAULT 1",
        "vol_template": "REAL DEFAULT 1", "vol_background": "REAL DEFAULT 1", "vol_music": "REAL DEFAULT 1",   # 1 = 100 %
        "music_asset_id": "INTEGER", "mute_music": "INTEGER DEFAULT 0",
        "use_cutout": "INTEGER DEFAULT 1",          # use the template's stored background removal when it has one
        "trim_start": "REAL", "trim_end": "REAL",   # the part of the template the meme uses (NULL = all); everything else follows this length
        "own": "INTEGER DEFAULT 0", "title": "TEXT DEFAULT ''",   # own = a meme made here, not copied from a discovered Pyro meme
        "fade_sec": "REAL DEFAULT 0.5", "fade_in": "INTEGER DEFAULT 0", "fade_out": "INTEGER DEFAULT 0",   # black fade between clips / at the start / at the end
        "text_position": "TEXT DEFAULT 'detected'",
        "style_preset_id": "INTEGER", "category": "TEXT DEFAULT ''", "render_fps": "REAL DEFAULT 30", "reference_id": "INTEGER",
        "created_at": "TEXT", "updated_at": "TEXT",
    },
    "clips": {   # the sequence of the finished video: the meme (a row of kind 'meme', its settings live on the project) and other videos / images
        "clip_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "project_id": "INTEGER NOT NULL", "idx": "INTEGER NOT NULL",
        "kind": "TEXT NOT NULL",                     # meme | video | image
        "asset_id": "INTEGER", "trim_start": "REAL", "trim_end": "REAL", "duration": "REAL",   # video: the part used; image: how long it is shown
        "scale": "REAL DEFAULT 1", "dx": "REAL DEFAULT 0", "dy": "REAL DEFAULT 0", "mute": "INTEGER DEFAULT 0", "volume": "REAL DEFAULT 1",
        "created_at": "TEXT",
    },
    "text_tracks": {   # a text that follows an object of the meme: positions of the object over time (template time, fractions of the template frame)
        "track_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "layer_id": "INTEGER NOT NULL", "label": "TEXT DEFAULT ''", "t_ref": "REAL",
        "bbox_json": "TEXT DEFAULT ''", "samples_json": "TEXT DEFAULT '[]'", "created_at": "TEXT",
    },
    "renders": {   # finished short-format videos (files live in library/renders/)
        "render_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "project_id": "INTEGER NOT NULL", "path": "TEXT NOT NULL",
        "width": "INTEGER", "height": "INTEGER", "duration_sec": "REAL", "size_bytes": "INTEGER", "settings_json": "TEXT DEFAULT ''",
        "title": "TEXT DEFAULT ''", "category": "TEXT DEFAULT ''", "favorite": "INTEGER DEFAULT 0",
        "content_hash": "TEXT DEFAULT ''", "fps": "REAL DEFAULT 30", "notes": "TEXT DEFAULT ''",
        "created_at": "TEXT",
    },
    "search_queries": {
        "query_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "project_id": "INTEGER NOT NULL", "query": "TEXT NOT NULL",
        "platform": "TEXT DEFAULT 'youtube'", "origin": "TEXT DEFAULT 'manual'",    # auto|manual
        "result_count": "INTEGER DEFAULT 0", "error": "TEXT DEFAULT ''", "created_at": "TEXT",
        "also_queries": "TEXT DEFAULT ''", "note": "TEXT DEFAULT ''",     # extra queries merged into this search; what the AI ranking did
    },
    "search_candidates": {
        "candidate_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "query_id": "INTEGER NOT NULL", "project_id": "INTEGER NOT NULL",
        "platform": "TEXT NOT NULL", "platform_video_id": "TEXT NOT NULL", "url": "TEXT NOT NULL", "title": "TEXT DEFAULT ''",
        "channel": "TEXT DEFAULT ''", "duration_sec": "REAL", "thumbnail_url": "TEXT DEFAULT ''", "reason": "TEXT DEFAULT ''",
        "score": "REAL DEFAULT 0", "rank": "INTEGER DEFAULT 0",
        "ai_match": "REAL", "ai_reason": "TEXT DEFAULT ''",       # AI look-alike estimate from comparing thumbnails with the meme frames
    },
    "source_decisions": {   # the human decision about a candidate, per project; survives new searches
        "decision_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "project_id": "INTEGER NOT NULL", "platform": "TEXT NOT NULL",
        "platform_video_id": "TEXT NOT NULL", "verdict": "TEXT NOT NULL",   # selected|incorrect|uncertain
        "note": "TEXT DEFAULT ''", "decided_at": "TEXT",
    },
    "overlay_layers": {   # the Pyro text over the template. original_* never change; text is the manual correction
        "layer_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "project_id": "INTEGER NOT NULL", "idx": "INTEGER NOT NULL",
        "start_ts": "REAL", "end_ts": "REAL", "original_text": "TEXT NOT NULL", "text": "TEXT NOT NULL", "origin": "TEXT DEFAULT 'ai'",
        "x": "REAL", "y": "REAL", "w": "REAL", "h": "REAL", "edited_at": "TEXT",
        "pos_x": "REAL", "pos_y": "REAL",           # where YOU put the text block's centre (fractions of the frame); NULL = automatic
        "scale": "REAL",                            # the text's own size factor; NULL = 1
        "motion_json": "TEXT DEFAULT ''",           # how the ORIGINAL text moved: [[seconds since it appeared, cx, cy], ...] (fractions of the Pyro frame)
        "use_motion": "INTEGER DEFAULT 1",          # move like the original (when it did)
        "font_name": "TEXT DEFAULT ''", "text_color": "TEXT DEFAULT '#FFFFFF'", "stroke_color": "TEXT DEFAULT '#000000'",
        "bg_color": "TEXT DEFAULT ''", "animation": "TEXT DEFAULT 'none'",
    },
    "duplicate_checks": {
        "check_id": "INTEGER PRIMARY KEY AUTOINCREMENT", "project_id": "INTEGER", "platform": "TEXT", "platform_video_id": "TEXT",
        "outcome": "TEXT NOT NULL",                  # new|duplicate|similar
        "matched_source_id": "INTEGER", "reasons_json": "TEXT DEFAULT '[]'", "resolution": "TEXT DEFAULT ''", "checked_at": "TEXT",
    },
    # ---- v11: meme references, style presets, hashtag/keyword/title/description libraries, YouTube publishing & analytics
    "meme_references": {
        "ref_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "source_url": "TEXT DEFAULT ''", "platform": "TEXT DEFAULT 'tiktok'", "title": "TEXT DEFAULT ''",
        "description": "TEXT DEFAULT ''", "category": "TEXT DEFAULT ''", "humor_style": "TEXT DEFAULT ''",
        "video_structure": "TEXT DEFAULT ''", "visual_elements": "TEXT DEFAULT ''",
        "original_caption": "TEXT DEFAULT ''", "hashtags_json": "TEXT DEFAULT '[]'", "keywords_json": "TEXT DEFAULT '[]'",
        "views": "INTEGER DEFAULT 0", "likes": "INTEGER DEFAULT 0", "comments": "INTEGER DEFAULT 0", "shares": "INTEGER DEFAULT 0",
        "favorite": "INTEGER DEFAULT 0", "linked_meme_id": "TEXT DEFAULT ''", "notes": "TEXT DEFAULT ''",
        "created_at": "TEXT", "updated_at": "TEXT",
    },
    "style_presets": {
        "style_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "name": "TEXT UNIQUE NOT NULL", "category": "TEXT DEFAULT ''", "description": "TEXT DEFAULT ''",
        "builtin": "INTEGER DEFAULT 0", "favorite": "INTEGER DEFAULT 0", "usage_count": "INTEGER DEFAULT 0",
        "font_name": "TEXT DEFAULT ''", "text_color": "TEXT DEFAULT '#FFFFFF'", "stroke_color": "TEXT DEFAULT '#000000'",
        "bg_color": "TEXT DEFAULT ''", "text_position": "TEXT DEFAULT 'top'", "text_scale": "REAL DEFAULT 1.0",
        "animation": "TEXT DEFAULT 'none'", "fade_sec": "REAL DEFAULT 0.5", "default_fps": "REAL DEFAULT 30",
        "default_hashtag_groups_json": "TEXT DEFAULT '[]'", "default_title_category": "TEXT DEFAULT ''",
        "created_at": "TEXT", "updated_at": "TEXT",
    },
    "hashtag_groups": {
        "group_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "name": "TEXT UNIQUE NOT NULL", "category": "TEXT DEFAULT ''", "language": "TEXT DEFAULT 'de'",
        "description": "TEXT DEFAULT ''", "builtin": "INTEGER DEFAULT 0", "favorite": "INTEGER DEFAULT 0",
        "usage_count": "INTEGER DEFAULT 0", "source_note": "TEXT DEFAULT ''", "source_date": "TEXT DEFAULT ''",
        "created_at": "TEXT", "updated_at": "TEXT",
    },
    "hashtag_items": {
        "item_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "group_id": "INTEGER", "tag": "TEXT NOT NULL", "display_tag": "TEXT DEFAULT ''",
        "language": "TEXT DEFAULT 'de'", "favorite": "INTEGER DEFAULT 0", "usage_count": "INTEGER DEFAULT 0",
        "last_used_at": "TEXT", "source_note": "TEXT DEFAULT ''", "source_date": "TEXT DEFAULT ''",
        "created_at": "TEXT",
    },
    "keyword_presets": {
        "preset_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "name": "TEXT UNIQUE NOT NULL", "category": "TEXT DEFAULT ''", "language": "TEXT DEFAULT 'de'",
        "keywords_json": "TEXT DEFAULT '[]'", "builtin": "INTEGER DEFAULT 0", "favorite": "INTEGER DEFAULT 0",
        "usage_count": "INTEGER DEFAULT 0", "created_at": "TEXT", "updated_at": "TEXT",
    },
    "saved_hashtag_combos": {
        "combo_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "name": "TEXT UNIQUE NOT NULL", "hashtags_json": "TEXT DEFAULT '[]'", "keywords_json": "TEXT DEFAULT '[]'",
        "favorite": "INTEGER DEFAULT 0", "usage_count": "INTEGER DEFAULT 0", "created_at": "TEXT", "updated_at": "TEXT",
    },
    "title_presets": {
        "preset_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "text": "TEXT UNIQUE NOT NULL", "category": "TEXT DEFAULT ''", "language": "TEXT DEFAULT 'de'",
        "suggested_groups_json": "TEXT DEFAULT '[]'", "builtin": "INTEGER DEFAULT 0", "favorite": "INTEGER DEFAULT 0",
        "usage_count": "INTEGER DEFAULT 0", "created_at": "TEXT", "updated_at": "TEXT",
    },
    "description_templates": {
        "template_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "name": "TEXT UNIQUE NOT NULL", "category": "TEXT DEFAULT ''", "language": "TEXT DEFAULT 'de'",
        "body": "TEXT NOT NULL", "pinned_comment": "TEXT DEFAULT ''", "builtin": "INTEGER DEFAULT 0",
        "favorite": "INTEGER DEFAULT 0", "created_at": "TEXT", "updated_at": "TEXT",
    },
    "youtube_channels": {
        "channel_id": "TEXT PRIMARY KEY", "title": "TEXT DEFAULT ''", "handle": "TEXT DEFAULT ''",
        "thumbnail_url": "TEXT DEFAULT ''", "subscriber_count": "INTEGER DEFAULT 0", "video_count": "INTEGER DEFAULT 0",
        "view_count": "INTEGER DEFAULT 0", "is_default": "INTEGER DEFAULT 0", "connected_at": "TEXT", "updated_at": "TEXT",
    },
    "uploads": {
        "upload_id": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "render_id": "INTEGER", "project_id": "INTEGER", "file_path": "TEXT NOT NULL", "file_hash": "TEXT DEFAULT ''",
        "channel_id": "TEXT DEFAULT ''", "channel_title": "TEXT DEFAULT ''",
        "title": "TEXT NOT NULL", "description": "TEXT DEFAULT ''", "hashtags_json": "TEXT DEFAULT '[]'",
        "tags_json": "TEXT DEFAULT '[]'", "category_id": "TEXT DEFAULT '23'",
        "meme_category": "TEXT DEFAULT ''", "style_name": "TEXT DEFAULT ''",
        "privacy_status": "TEXT DEFAULT 'private'", "publish_at": "TEXT DEFAULT ''",
        "thumbnail_path": "TEXT DEFAULT ''", "pinned_comment": "TEXT DEFAULT ''",
        "status": "TEXT NOT NULL DEFAULT 'queued'",  # draft|queued|uploading|published|scheduled|failed|cancelled
        "progress": "REAL DEFAULT 0", "youtube_video_id": "TEXT DEFAULT ''", "youtube_url": "TEXT DEFAULT ''",
        "error_message": "TEXT DEFAULT ''", "attempts": "INTEGER DEFAULT 0",
        "views": "INTEGER DEFAULT 0", "likes": "INTEGER DEFAULT 0", "comments": "INTEGER DEFAULT 0",
        "analytics_updated_at": "TEXT", "created_at": "TEXT", "uploaded_at": "TEXT", "updated_at": "TEXT",
    },
}

# composite constraints / indexes (created after the columns exist)
INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_history ON discovery_history(video_id, source_ref)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_term_creators ON term_creators(term, creator_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_fingerprint ON frame_fingerprints(video_id, idx)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_reupload ON reupload_links(video_id, other_id)",
    # duplicate prevention by normalised URL, ignoring legacy rows whose URLs were never normalised
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_memes_norm_url ON memes(normalized_url) WHERE corpus <> 'legacy'",
    "CREATE INDEX IF NOT EXISTS ix_memes_corpus ON memes(corpus, curation, relevance_score)",
    "CREATE INDEX IF NOT EXISTS ix_memes_creator ON memes(creator_id)",
    "CREATE INDEX IF NOT EXISTS ix_obs_video ON ocr_observations(video_id, start_ts)",
    "CREATE INDEX IF NOT EXISTS ix_fp_phash ON frame_fingerprints(phash)",
    "CREATE INDEX IF NOT EXISTS ix_labels_video ON label_history(video_id)",
    "CREATE INDEX IF NOT EXISTS ix_history_video ON discovery_history(video_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_assets_hash ON assets(content_hash, kind)",
    "CREATE INDEX IF NOT EXISTS ix_assets_kind ON assets(kind, created_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_sources_section ON sources(platform, platform_video_id, COALESCE(section_start, -1), COALESCE(section_end, -1))",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_sources_url ON sources(normalized_url)",
    "CREATE INDEX IF NOT EXISTS ix_projects_source ON projects(source_id)",
    "CREATE INDEX IF NOT EXISTS ix_projects_bg ON projects(background_asset_id)",
    "CREATE INDEX IF NOT EXISTS ix_renders_project ON renders(project_id, render_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_tracks_layer ON text_tracks(layer_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_clips_order ON clips(project_id, idx)",
    "CREATE INDEX IF NOT EXISTS ix_queries_project ON search_queries(project_id, query_id)",
    "CREATE INDEX IF NOT EXISTS ix_candidates_query ON search_candidates(query_id, rank)",
    "CREATE INDEX IF NOT EXISTS ix_candidates_video ON search_candidates(project_id, platform, platform_video_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_decisions ON source_decisions(project_id, platform, platform_video_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_layers ON overlay_layers(project_id, idx)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_hashtag_item ON hashtag_items(group_id, tag)",
    "CREATE INDEX IF NOT EXISTS ix_hashtag_items_tag ON hashtag_items(tag)",
    "CREATE INDEX IF NOT EXISTS ix_meme_refs_platform ON meme_references(platform, category)",
    "CREATE INDEX IF NOT EXISTS ix_uploads_status ON uploads(status, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_uploads_hash ON uploads(file_hash)",
    "CREATE INDEX IF NOT EXISTS ix_uploads_render ON uploads(render_id)",
]


def _cols(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _backup(conn: sqlite3.Connection, path: Path, tag: str) -> Path | None:
    dest = path.with_suffix(f"{path.suffix}.{tag}.bak")
    if dest.exists():
        return dest                                # keep the OLDEST backup of that kind; never overwrite
    dst = sqlite3.connect(dest)
    try:
        conn.backup(dst)
    finally:
        dst.close()
    log.info("Database backup written: %s", dest.name)
    return dest


def _db_path(conn: sqlite3.Connection) -> Path | None:
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(row[2]) if row and row[2] else None


def migrate(conn: sqlite3.Connection) -> None:
    """Bring any earlier database up to SCHEMA_VERSION. Idempotent; atomic; never drops data."""
    existing = _tables(conn)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION and set(TABLES) <= existing:
        return                                       # already current: no write lock, so a second connection never collides with the window's
    path = _db_path(conn)
    has_rows = "memes" in existing and conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0] > 0
    legacy = "memes" in existing and "corpus" not in _cols(conn, "memes")
    if path and has_rows and (legacy or version < SCHEMA_VERSION):
        _backup(conn, path, "pre-discovery" if legacy else f"pre-v{SCHEMA_VERSION}")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN")
    try:
        for table, cols in TABLES.items():
            if table not in existing:
                defs = ", ".join(f"{c} {d}" for c, d in cols.items())
                conn.execute(f"CREATE TABLE {table} ({defs})")
            else:
                have = set(_cols(conn, table))
                for c, d in cols.items():
                    if c not in have:
                        # ALTER cannot add PRIMARY KEY/UNIQUE columns; strip those (only matters for odd partial DBs)
                        ddl = d.replace("PRIMARY KEY AUTOINCREMENT", "").replace("PRIMARY KEY", "").replace("UNIQUE", "")
                        ddl = ddl.replace("NOT NULL", "NOT NULL" if "DEFAULT" in ddl else "")
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {c} {ddl}")
        conn.execute("DROP INDEX IF EXISTS ux_sources_platform_id")       # replaced by ux_sources_section (one entry per video AND section)
        for stmt in INDEXES:
            try:
                conn.execute(stmt)
            except sqlite3.IntegrityError:   # existing duplicate rows: keep the data, skip the uniqueness guard
                log.warning("Could not create unique index (duplicates already present): %s", stmt)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def integrity_ok(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


def connect(path: Path | str) -> sqlite3.Connection:
    p = str(path)
    conn = sqlite3.connect(p, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("PRAGMA busy_timeout=30000")
        if p != ":memory:" and not integrity_ok(conn):
            raise DatabaseCorrupt(f"{p} failed the SQLite integrity check. Restore with: python main.py db-restore")
    except sqlite3.DatabaseError as e:                 # e.g. 'file is not a database'
        conn.close()
        raise DatabaseCorrupt(f"{p} is not a usable SQLite database ({e}). Restore with: python main.py db-restore") from e
    except DatabaseCorrupt:
        conn.close()
        raise
    try:
        migrate(conn)                                   # a failing migration is NOT corruption: it rolls back and re-raises as is
    except Exception:
        conn.close()
        raise
    return conn


def backups(path: Path | str) -> list[Path]:
    p = Path(path)
    return sorted(p.parent.glob(p.name + ".*.bak"), key=lambda x: x.stat().st_mtime, reverse=True)


def restore_backup(path: Path | str, which: Path | None = None) -> Path:
    """Replace the live database with a backup. The damaged file is kept as <name>.corrupt-<time>."""
    p = Path(path)
    found = backups(p)
    src = which or (found[0] if found else None)
    if src is None:
        raise FileNotFoundError("no backup found next to " + str(p))
    if p.exists():
        shutil.move(str(p), str(p) + f".corrupt-{iso().replace(':', '')}")
    shutil.copy2(src, p)
    return src


# --------------------------------------------------------------------------- helpers
def get_state(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return row[0] if row and row[0] is not None else default


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def inspect_db(conn: sqlite3.Connection) -> list[tuple[str, list[str], int]]:
    out = []
    for name in sorted(_tables(conn)):
        if name.startswith("sqlite_"):
            continue
        out.append((name, _cols(conn, name), conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]))
    return out
