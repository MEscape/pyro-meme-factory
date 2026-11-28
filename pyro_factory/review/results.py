"""results/latest.json: every video the engine knows, in one readable file, rewritten after each run.

Layout of one video (keys you will actually read are first):
  score, auto_verdict, class, why[]            - the ranking and the reasons
  url, creator, caption, overlay[]             - what it is; overlay = the creator's text with start/end seconds
  on_screen_text[]                             - every raw OCR text incl. packaging/background (kind: caption | scene_text | ui_text | watermark)
  description, joke, categories, formats, humor_mechanisms
  ai{triage, model, cost_usd}, possible_reuploads, discovery_paths
  review{label, note}                          - EDIT THIS: label = meme | not_meme | footage | unsure, then run `python main.py import-labels`
auto_verdict: meme (score>=high) | maybe (>=potential) | not_meme | rejected_by_ai | failed | not_analysed
"""

from __future__ import annotations

import csv
import io
import json
from difflib import SequenceMatcher
from pathlib import Path

from pyro_factory.config import resolve
from pyro_factory.review.labels import LABELS, find_video, set_label
from pyro_factory.scoring.scoring import explain
from pyro_factory.util import iso, squash


def _json(text: str, default):
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def _verdict(r, va) -> str:
    st = r["analysis_status"]
    if st == "rejected":
        return "rejected_by_ai"
    if st == "done":
        return {"high": "meme", "potential": "maybe"}.get(r["curation"], "not_meme")
    return "failed" if st == "failed" else "not_analysed"


def _explained(fragment: str, target: str) -> bool:
    """True if (almost) every character of the OCR fragment is found, in order, inside the target text."""
    if len(fragment) < 4:
        return False
    blocks = SequenceMatcher(None, fragment, target, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) >= 0.75 * len(fragment)


def _union(boxes: list[tuple]) -> tuple | None:
    """Bounding box (x, y, w, h; fractions of the frame) of the OCR boxes that make up one overlay text."""
    boxes = [b for b in boxes if b and None not in b]
    if not boxes:
        return None
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
    return (round(x0, 3), round(y0, 3), round(x1 - x0, 3), round(y1 - y0, 3))


def overlay_timeline(obs: list[dict], ai_texts: list[str]) -> list[dict]:
    """The text the creator put on the video (not packaging, signs, price tags in the picture), with start/end seconds.
    With AI text: the AI says WHAT the overlay says; the OCR observations that are part of that text say WHEN.
    Without AI: the OCR observations classified as caption. `from`/`to` are None when no OCR observation backs an AI line."""
    if not ai_texts:
        return [{"from": o["from"], "to": o["to"], "text": o["text"].replace("\n", " "), "source": "ocr", "box": o.get("box"), "path": o.get("path") or []}
                for o in obs if o["kind"] == "caption"]
    out = []
    for text in ai_texts:
        clean = " ".join(text.split())
        target = squash(clean)
        hits = [o for o in obs if o["kind"] != "watermark" and _explained(squash(o["text"]), target)] if target else []
        out.append({"from": min((o["from"] for o in hits), default=None), "to": max((o["to"] for o in hits), default=None),
                    "text": clean, "source": "ai", "ocr_matches": len(hits), "box": _union([o["box"] for o in hits if o.get("box")]),
                    "path": max((o.get("path") or [] for o in hits), key=len, default=[])})      # how it moved, when it moved
    out.sort(key=lambda r: (r["from"] is None, r["from"] or 0.0))
    return out


def video_record(conn, r, new_ids: set[str]) -> dict:
    va = conn.execute("SELECT * FROM video_analysis WHERE video_id=?", (r["id"],)).fetchone()
    comps = _json(r["score_components_json"], {})
    ev = _json(va["ai_evidence_json"], {}) if va else {}
    rows = conn.execute("SELECT * FROM ocr_observations WHERE video_id=? ORDER BY start_ts, y", (r["id"],)).fetchall()
    obs = [{"from": o["start_ts"], "to": o["end_ts"], "kind": o["kind"], "text": o["text"], "ocr_confidence": o["confidence"],
            "box": (o["x"], o["y"], o["w"], o["h"]), "path": _json(o["path_json"], [])} for o in rows]
    paths = conn.execute("SELECT discovery_method, source_ref FROM discovery_history WHERE video_id=?", (r["id"],)).fetchall()
    links = conn.execute("SELECT other_id FROM reupload_links WHERE video_id=?", (r["id"],)).fetchall()
    note = conn.execute("SELECT note FROM label_history WHERE video_id=? ORDER BY label_id DESC LIMIT 1", (r["id"],)).fetchone()
    return {
        "id": r["id"], "score": round(r["relevance_score"], 1), "auto_verdict": _verdict(r, va), "class": r["meme_class"],
        "confidence": (comps.get("_meta") or {}).get("confidence", 0), "why": explain(comps, 8) if comps else [],
        "components": {k: {"value": v.get("value"), "weight": v.get("weight"), "contribution": v.get("contribution"),
                           "evidence": v.get("evidence", [])} for k, v in comps.items() if k != "_meta"},
        "caps": (comps.get("_meta") or {}).get("caps", []),
        "url": r["url"], "platform": r["platform"], "creator": r["creator"], "caption": (r["caption"] or "").strip(),
        "overlay": overlay_timeline(obs, ev.get("overlay_text_ai", [])), "on_screen_text": obs,
        "on_screen_text_ai": ev.get("overlay_text_ai", []),
        "description": va["description"] if va else "", "joke": ev.get("joke", ""),
        "categories": _json(va["categories_json"], []) if va else [], "formats": _json(va["formats_json"], []) if va else [],
        "humor_mechanisms": _json(va["humor_json"], []) if va else [], "references_unverified": ev.get("references", []),
        "proposed_new_labels": _json(va["proposed_labels_json"], {}) if va else {},
        "ai": {"triage": _json(va["triage_json"], {}) if va else {}, "status": va["ai_status"] if va else "", "model": va["ai_model"] if va else "",
               "cost_usd": round(va["ai_cost_usd"], 6) if va else 0},
        "views": r["view_count"], "likes": r["like_count"], "upload_date": iso(r["upload_ts"])[:10] if r["upload_ts"] else "",
        "possible_reuploads": [x[0] for x in links], "discovery_paths": [f"{p[0]}:{p[1]}" for p in paths],
        "new_this_run": r["id"] in new_ids, "error": va["error"] if va and va["status"] == "failed" else "",
        "review": {"label": r["user_label"], "note": note[0] if note else ""},
    }


def build_results(conn, cfg: dict, run: dict | None = None, since: str = "") -> dict:
    new_ids = {x[0] for x in conn.execute("SELECT id FROM memes WHERE corpus='pyro_de' AND (discovered_at>=? OR updated_at>=?)",
                                          (since or "9", since or "9"))} if since else set()
    rows = conn.execute("SELECT * FROM memes WHERE corpus='pyro_de'").fetchall()
    vids = [video_record(conn, r, new_ids) for r in rows]
    rank = {"meme": 0, "maybe": 0, "not_meme": 0, "rejected_by_ai": 1, "failed": 2, "not_analysed": 2}
    vids.sort(key=lambda v: (rank[v["auto_verdict"]], -v["score"]))
    counts: dict[str, int] = {}
    for v in vids:
        counts[v["auto_verdict"]] = counts.get(v["auto_verdict"], 0) + 1
    cost = conn.execute("SELECT COALESCE(SUM(ai_cost_usd),0) FROM video_analysis").fetchone()[0]
    return {"generated_at": iso(), "how_to_review": "Set videos[].review.label to meme | not_meme | footage | unsure, then run: python main.py import-labels",
            "run": run or {}, "summary": {"videos": len(vids), "by_auto_verdict": counts,
                                          "labeled_by_you": sum(1 for v in vids if v["review"]["label"]), "ai_cost_usd_total": round(cost, 4)},
            "videos": vids}


def results_path(cfg: dict) -> Path:
    return resolve(cfg, "results") / "latest.json"


def write_results(conn, cfg: dict, run: dict | None = None, since: str = "") -> Path:
    path = results_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build_results(conn, cfg, run, since), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def import_labels(conn, cfg: dict, path: Path | None = None) -> tuple[int, list[str]]:
    """Apply review.label values from the JSON file. Only changed, valid labels are applied (history is appended, nothing deleted)."""
    p = path or results_path(cfg)
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    applied, problems = 0, []
    for v in data.get("videos", []):
        rv = v.get("review") or {}
        label = (rv.get("label") or "").strip().lower()
        if not label:
            continue
        r = find_video(conn, v["id"])
        if r is None:
            problems.append(f"{v['id']}: not in database")
        elif label not in LABELS:
            problems.append(f"{v['id']}: unknown label {label!r} (use {', '.join(LABELS)})")
        elif label != r["user_label"]:
            set_label(conn, cfg, r["id"], label, rv.get("note") or "")
            applied += 1
    return applied, problems


CSV_FIELDS = ["id", "score", "auto_verdict", "class", "creator", "url", "caption", "on_screen_text", "description", "categories",
              "formats", "humor_mechanisms", "why", "label"]


def export_csv(conn, cfg: dict, min_score: float = 0.0) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_FIELDS)
    w.writeheader()
    for v in build_results(conn, cfg)["videos"]:
        if v["score"] < min_score:
            continue
        text = " | ".join((f"[{o['from']:.1f}-{o['to']:.1f}s] " if o["from"] is not None else "") + o["text"] for o in v["overlay"])
        w.writerow({"id": v["id"], "score": v["score"], "auto_verdict": v["auto_verdict"], "class": v["class"], "creator": v["creator"],
                    "url": v["url"], "caption": v["caption"].replace("\n", " "), "on_screen_text": text, "description": v["description"],
                    "categories": ", ".join(v["categories"]), "formats": ", ".join(v["formats"]),
                    "humor_mechanisms": ", ".join(v["humor_mechanisms"]), "why": " ; ".join(v["why"][:5]), "label": v["review"]["label"]})
    return buf.getvalue()
