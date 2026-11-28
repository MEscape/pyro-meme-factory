"""Turn a project (template source, text layers, greenscreen, background, render options) into a render Plan."""

from __future__ import annotations

import json
from pathlib import Path

from pyro_factory.library import assets, projects, sources
from pyro_factory.render.compose import DEFAULT_ANCHOR, ClipSpec, Layer, Plan, TrackData


def _vol(v) -> float:
    return 1.0 if v is None else float(v)


def build_plan(conn, cfg: dict, project_id: int) -> Plan | None:
    """None when the project has no template file yet."""
    p = projects.get(conn, project_id)
    template = sources.source_file(conn, cfg, p["source_id"])
    if template is None:
        return None
    layers = [Layer(l["text"], l["start_ts"], l["end_ts"], l["y"] + l["h"] / 2 if l["y"] is not None and l["h"] is not None else DEFAULT_ANCHOR,
                    (l["pos_x"], l["pos_y"]) if l["pos_x"] is not None and l["pos_y"] is not None else None, l["layer_id"], l["scale"] or 1.0,
                    anchor_x=l["x"] + l["w"] / 2 if l["x"] is not None and l["w"] is not None else None,
                    font_name=l["font_name"] or "", text_color=l["text_color"] or "#FFFFFF",
                    stroke_color=l["stroke_color"] or "#000000", bg_color=l["bg_color"] or "",
                    animation=l["animation"] or "none")
              for l in projects.layers(conn, project_id)]
    mask = sources.cutout_file(conn, cfg, p["source_id"]) if p["use_cutout"] else None
    bg = assets.get(conn, p["background_asset_id"]) if (p["greenscreen"] or mask) else None
    music = assets.get(conn, p["music_asset_id"])
    fps_val = p["render_fps"] if "render_fps" in p.keys() and p["render_fps"] and float(p["render_fps"]) != 30.0 else None
    plan = Plan(template, layers, bool(p["greenscreen"]), assets.abs_path(cfg, bg) if bg else None, bool(bg) and bg["kind"] == "background_video",
                p["meme_scale"] or 1.0, p["meme_dx"] or 0.0, p["meme_dy"] or 0.0, bool(p["mute_template"]), bool(p["mute_background"]),
                p["text_position"] or "detected", mask, assets.abs_path(cfg, music) if music else None, bool(p["mute_music"]),
                _vol(p["vol_template"]), _vol(p["vol_background"]), _vol(p["vol_music"]),
                bg_scale=p["bg_scale"] or 1.0, bg_dx=p["bg_dx"] or 0.0, bg_dy=p["bg_dy"] or 0.0, trim_start=p["trim_start"], trim_end=p["trim_end"],
                fps=fps_val)
    specs = []
    for r in projects.clips(conn, project_id):                        # the sequence: the meme and the videos / images before or after it
        if r["kind"] == "meme":
            specs.append(ClipSpec("meme", r["clip_id"]))
            continue
        a = assets.get(conn, r["asset_id"])
        path = assets.abs_path(cfg, a) if a else None
        if path is not None and path.exists():
            specs.append(ClipSpec(r["kind"], r["clip_id"], path, r["trim_start"], r["trim_end"], r["duration"], r["scale"] or 1.0, r["dx"] or 0.0,
                                  r["dy"] or 0.0, bool(r["mute"]), _vol(r["volume"])))
    plan.clips = specs if len(specs) > 1 else []
    plan.fade_sec, plan.fade_in, plan.fade_out = 0.5 if p["fade_sec"] is None else p["fade_sec"], bool(p["fade_in"]), bool(p["fade_out"])
    detected = (p["text_position"] or "detected") == "detected"
    for layer, row in zip(plan.layers, projects.layers(conn, project_id)):      # texts that move like the original did
        if detected and row["use_motion"] and row["motion_json"]:
            layer.motion = json.loads(row["motion_json"])
    for layer in plan.layers:                                         # texts that follow an object
        tr = projects.track_of(conn, layer.id)
        if tr and json.loads(tr["samples_json"]):
            layer.track = TrackData(json.loads(tr["samples_json"]), tr["t_ref"])
    return plan


def render_path(cfg: dict, meme_id: str, stamp: str) -> Path:
    return assets.root(cfg) / "renders" / f"{meme_id}_{stamp}.mp4"
