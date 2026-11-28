"""Full video analysis: acquire -> probe frames -> AI triage -> temporal OCR -> AI analysis -> classify/score -> store -> delete the video.

* AI triage (a few frames + caption, ~$0.0002) runs first. A confident "not a German Pyro meme" discards the video right there:
  no OCR, no full analysis. The row is KEPT with status 'rejected' and the AI's reason, so you can review and override it.
* The downloaded video and every frame live in a Workspace that is removed in `finally` (exception, Ctrl+C, SIGTERM).
  Stale workspaces from a hard kill are swept at start-up. DB writes happen after that and contain derived data only.
* Finished analyses are cached (video id + analysis version + model/prompt/OCR/score settings). A failed AI call is retried.
* Without an API key the same pipeline runs on OCR + rules only.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from pyro_factory.ai import client as ai_client
from pyro_factory.ai import tasks as ai_tasks
from pyro_factory.ai.client import AiError, AiResult
from pyro_factory.discovery.keywords import record_terms, refresh_source_precision
from pyro_factory.scoring.classifier import CLASSIFIER_VERSION, classify
from pyro_factory.scoring import taste
from pyro_factory.scoring.scoring import SCORE_VERSION, explain, recompute_creator, video_score
from pyro_factory.util import iso
from pyro_factory.video.fetch import AcquireError, Workspace, download, sweep_stale
from pyro_factory.video.frames import VideoError, fingerprints, hamming_hex, probe_video
from pyro_factory.video.ocr import OcrEngine, run_ocr_plan, split_texts, track_observations

log = logging.getLogger("pyro_factory")
REJECT_CLASS = {"footage": "normal_footage", "news": "normal_footage", "promo": "promo", "meme": "funny_clip"}


@dataclass
class AnalysisResult:
    video_id: str
    status: str                      # ok | rejected | failed | interrupted
    cached: bool = False
    score: float = 0.0
    curation: str = ""
    error: str = ""
    notes: list[str] = field(default_factory=list)


class Analyzer:
    def __init__(self, conn, cfg: dict, *, fetcher: Callable | None = None, ocr_engine=None, triage_fn: Callable | None = None,
                 analyze_fn: Callable | None = None, should_stop: Callable[[], bool] = lambda: False) -> None:
        self.conn, self.cfg, self.should_stop = conn, cfg, should_stop
        self.fetcher = fetcher or (lambda url, d: download(url, d, cfg))
        self.ocr = ocr_engine or OcrEngine(cfg["ocr"]["min_confidence"], cfg["ocr"]["min_chars"])
        self.triage_fn = triage_fn or ai_tasks.triage
        self.analyze_fn = analyze_fn or ai_tasks.analyze
        injected = triage_fn is not None or analyze_fn is not None
        self.ai_on = bool(cfg["ai"]["enabled"] and (injected or ai_client.available(cfg)))
        self.ai_calls = 0
        self.skip_triage = False
        self.taste = taste.load(conn, cfg)          # what the owner's labels taught the ranking (None until enough labels)
        self.recovered = self._recover()
        sweep_stale(cfg)

    # ------------------------------------------------------------------ housekeeping
    def _recover(self) -> int:
        with self.conn:
            n = self.conn.execute("UPDATE video_analysis SET status='interrupted', finished_at=? WHERE status='running'", (iso(),)).rowcount
            self.conn.execute("UPDATE memes SET analysis_status='interrupted' WHERE analysis_status='running'")
        if n:
            log.info("Recovered %d interrupted analysis run(s); they will be retried.", n)
        return n

    def cache_key(self) -> str:
        c = self.cfg
        blob = json.dumps([c["analysis"]["version"], CLASSIFIER_VERSION, SCORE_VERSION, ai_tasks.TASK_VERSION, c["frames"], c["ocr"],
                           c["ai"]["model"] if self.ai_on else "", c["ai"]["triage"], c["scoring"]["weights"], c["scoring"]["potential"]],
                          sort_keys=True, default=str)
        return hashlib.sha1(blob.encode()).hexdigest()[:16]

    def _mark(self, vid: str, status: str, error: str = "") -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO video_analysis(video_id,status,attempts,started_at,error) VALUES(?,?,1,?,?) "
                "ON CONFLICT(video_id) DO UPDATE SET status=excluded.status, error=excluded.error, "
                "attempts=attempts+CASE WHEN excluded.status='running' THEN 1 ELSE 0 END, "
                "started_at=CASE WHEN excluded.status='running' THEN excluded.started_at ELSE started_at END, "
                "finished_at=CASE WHEN excluded.status='running' THEN NULL ELSE ? END", (vid, status, iso(), error[:500], iso()))
            self.conn.execute("UPDATE memes SET analysis_status=?, updated_at=? WHERE id=?",
                              ("done" if status == "ok" else status, iso(), vid))

    # ------------------------------------------------------------------ public API
    def analyze(self, video_id: str, force: bool = False) -> AnalysisResult:
        row = self.conn.execute("SELECT * FROM memes WHERE id=?", (video_id,)).fetchone()
        if row is None:
            raise KeyError(video_id)
        key = self.cache_key()
        va = self.conn.execute("SELECT status, cache_key, ai_status FROM video_analysis WHERE video_id=?", (video_id,)).fetchone()
        retry_ai = bool(va and self.ai_on and va["ai_status"] == "failed")      # a failed AI call is not a finished analysis
        if va and va["status"] in ("ok", "rejected") and va["cache_key"] == key and not force and not retry_ai:
            return AnalysisResult(video_id, va["status"], cached=True, score=row["relevance_score"], curation=row["curation"])
        self._mark(video_id, "running")
        try:
            with Workspace(self.cfg) as ws:                       # <- directory deleted on ANY exit from this block
                path, _info = self.fetcher(row["url"], ws.path)
                res = self._process(row, path, ws.path)
            self._store(row, res, key)
            return AnalysisResult(video_id, res["status"], score=res["score"], curation=res["curation"], notes=res["notes"])
        except (KeyboardInterrupt, SystemExit):
            self._mark(video_id, "interrupted", "interrupted")
            raise
        except (AcquireError, VideoError) as e:
            self._mark(video_id, "failed", f"acquire: {e}")
            log.warning("analysis of %s failed: %s", video_id, e)
            return AnalysisResult(video_id, "failed", error=str(e))
        except Exception as e:                                    # never let one video stop a batch
            self._mark(video_id, "failed", f"{type(e).__name__}: {e}")
            log.exception("analysis of %s crashed", video_id)
            return AnalysisResult(video_id, "failed", error=f"{type(e).__name__}: {e}")

    def analyze_pending(self, limit: int, stale: bool = False, on_progress: Callable[[int, int, str], None] = lambda *_: None) -> list[AnalysisResult]:
        """Queued candidates, interrupted ones, and failed ones with < 3 attempts (transient 403s/timeouts); with stale=True also videos
        analysed under different settings (prompt/model/OCR/score changed)."""
        q = ("SELECT id FROM memes WHERE corpus='pyro_de' AND (analysis_status IN ('pending','interrupted') OR (analysis_status='failed' AND id IN "
             "(SELECT video_id FROM video_analysis WHERE attempts<3))")
        args: list = []
        if stale:
            q += (" OR id IN (SELECT video_id FROM video_analysis WHERE status IN ('ok','rejected') AND cache_key<>?)")
            args.append(self.cache_key())
        rows = self.conn.execute(q + ") ORDER BY prescore DESC, discovered_at DESC LIMIT ?", args + [limit]).fetchall()
        out = []
        for i, r in enumerate(rows):
            if self.should_stop():
                break
            on_progress(i, len(rows), r["id"])
            out.append(self.analyze(r["id"]))
        return out

    # ------------------------------------------------------------------ the pipeline (files exist only here)
    def _process(self, row, path: Path, workdir: Path) -> dict:
        cfg = self.cfg
        caption, tags = row["caption"] or "", json.loads(row["hashtags_json"] or "[]")
        vinfo, probes = probe_video(path, workdir, cfg["frames"])
        res = {"vinfo": vinfo, "probes_n": len(probes), "fps": fingerprints(probes, cfg["frames"]["fingerprint_frames"]), "obs": [],
               "ocr_stats": None, "overlay": "", "scene": "", "ai": None, "ai_status": "not_run", "triage": None, "ai_cost": 0.0,
               "tokens": [0, 0], "notes": [], "status": "ok", "ai_text": []}

        creator = self.conn.execute("SELECT relevance_score, total_videos FROM creators WHERE creator_id=?", (row["creator_id"],)).fetchone()
        prior = creator["relevance_score"] / 100 if creator and creator["total_videos"] >= 5 else None
        cscore = creator["relevance_score"] if creator and creator["total_videos"] >= 3 else None

        # ---- 1. AI triage: a confident "not a German Pyro meme" ends the analysis here ----
        t = cfg["ai"]["triage"]
        if self.ai_on and t["enabled"] and not self.skip_triage:
            frames = ai_client.pick(probes, t["frames"])
            try:
                r = self.triage_fn([p.path for p in frames], caption, tags, cfg)
                self._account(res, r)
                res["triage"] = r.data
                if ai_tasks.should_reject(r.data, cfg):
                    meta = classify(caption, tags, prior)
                    if meta.meme_like >= 0.3:      # safety net: metadata still says "meme" -> let OCR + full analysis decide
                        r.data["overruled"] = True
                        res["notes"].append(f"AI triage said no ({r.data['reason']}) but metadata signals a meme; analysing anyway")
                    else:
                        return self._rejected(row, res)
            except AiError as e:
                res["notes"].append(f"triage failed: {e}")

        # ---- 2. temporal OCR ----
        obs = []
        if cfg["ocr"]["enabled"]:
            results, stats, _ = run_ocr_plan(probes, self.ocr, cfg["frames"], cfg["ocr"])
            obs = track_observations(results, probes, vinfo.duration, cfg["ocr"])
            res["ocr_stats"] = stats
            if stats.budget_hit:
                res["notes"].append("OCR frame budget reached; late text may be missing")
        overlay, scene = split_texts(obs)

        def score_it(cl):
            t = taste.value(self.taste, self.conn, cfg, row["id"], row["user_label"] or "",
                            taste.features(caption, tags, overlay, row["creator"] or "", cl.meme_format))
            return video_score(cl, views=row["view_count"], likes=row["like_count"], comments=row["comment_count"], shares=row["share_count"],
                               upload_ts=row["upload_ts"], creator_score=cscore, cfg=cfg, analyzed=True, label=row["user_label"] or "",
                               taste=t)

        cl = classify(caption, tags, prior, overlay_text=overlay, scene_text=scene)
        heur = visual_heuristic(obs, vinfo, cl)
        cl.visual = heur

        # ---- 3. AI analysis (survivors only) ----
        ai = None
        if not self.ai_on:
            res["ai_status"] = "disabled"
        elif cl.excluded:
            res["ai_status"] = "skipped_excluded"
        elif self.ai_calls >= cfg["ai"]["analysis"]["max_calls_per_run"]:
            res["ai_status"] = "skipped_budget"
        else:
            picks = ai_client.pick(probes, cfg["ai"]["analysis"]["frames"])
            timeline = "\n".join(f"[{o.start_ts:.1f}-{o.end_ts:.1f}s] {o.text!r}" for o in obs if o.kind == "caption")
            try:
                self.ai_calls += 1
                r = self.analyze_fn([p.path for p in picks], [p.t for p in picks], caption, tags, timeline, scene, cfg)
                self._account(res, r)
                res["ai"], ai, res["ai_status"] = r, r.data, "ok"
            except AiError as e:
                res["ai_status"] = "failed"
                res["notes"].append(f"AI analysis failed: {e}")
        if ai:
            res["ai_text"] = ai.get("overlay_text") or []
            if res["ai_text"]:                                    # AI-corrected caption text beats raw OCR (dropped spaces etc.)
                overlay = "\n".join(res["ai_text"])
            cl = classify(caption, tags, prior, overlay_text=overlay, scene_text=scene, ai=ai)
            cl.visual = 0.5 * heur + 0.5 * ai.get("structure_quality", heur)
            if ai.get("german_text") is False and not cl.german_evidence:
                cl.german, cl.german_evidence = 0.0, True         # the model read the on-screen language as not German
            if ai.get("insider_level") is not None:
                cl.insider = max(cl.insider, float(ai["insider_level"]) * 0.8)
        res["score"], res["comps"], res["curation"] = score_it(cl)
        res.update(obs=obs, overlay=overlay, scene=scene, cl=cl)
        if ai and ai.get("description"):
            res["description"], res["dsrc"] = ai["description"], "ai"
        else:
            res["description"], res["dsrc"] = rule_description(obs, vinfo), "ocr-rules"
        return res

    def _account(self, res: dict, r: AiResult) -> None:
        res["ai_cost"] += r.cost
        res["tokens"][0] += r.tokens_in
        res["tokens"][1] += r.tokens_out
        res["model"] = r.model

    def _rejected(self, row, res: dict) -> dict:
        """Triage said 'not a German Pyro meme' with high confidence: store a low-ranked, explained, reviewable record."""
        tri = res["triage"]
        caption, tags = row["caption"] or "", json.loads(row["hashtags_json"] or "[]")
        cl = classify(caption, tags)
        cl.meme_class = REJECT_CLASS.get(tri["kind"], "unrelated")
        cl.meme_like, cl.confidence = min(cl.meme_like, 0.1), tri["confidence"]
        cl.visual = 0.0
        score, comps, curation = video_score(cl, views=row["view_count"], likes=row["like_count"], comments=row["comment_count"],
                                             shares=row["share_count"], upload_ts=row["upload_ts"], cfg=self.cfg, analyzed=True,
                                             label=row["user_label"] or "")
        comps["_meta"]["caps"].append(f"AI triage rejected ({tri['kind']}, confidence {tri['confidence']:.2f}): {tri['reason']}")
        res.update(status="rejected", cl=cl, score=min(score, 20.0), comps=comps, curation="low", ai_status="triage_rejected",
                   description=f"Rejected by AI triage: {tri['reason']}", dsrc="ai-triage")
        return res

    # ------------------------------------------------------------------ persistence (derived data only)
    def _store(self, row, r: dict, key: str) -> None:
        vid, cl, vinfo, ai = row["id"], r["cl"], r["vinfo"], r["ai"]
        reasons = explain(r["comps"])
        now = iso()
        a = ai.data if ai else {}
        formats, humor = list(dict.fromkeys(cl.formats)), list(dict.fromkeys(cl.mechanisms))
        stats = r["ocr_stats"]
        summary = f"{cl.meme_class} | score {r['score']:.0f} ({r['curation']}) | {'; '.join(reasons[:3])}"
        evidence = {"joke": a.get("joke_explained", ""), "ai_confidence": a.get("confidence"), "references": a.get("references", []),
                    "overlay_text_ai": r["ai_text"], "ocr_calls": stats.ocr_calls if stats else 0,
                    "ocr_reused": stats.reused if stats else 0, "ocr_refined": stats.refined if stats else 0}
        with self.conn:
            prev = self.conn.execute("SELECT attempts, started_at FROM video_analysis WHERE video_id=?", (vid,)).fetchone()
            rec = {
                "video_id": vid, "status": r["status"], "analysis_version": self.cfg["analysis"]["version"], "cache_key": key,
                "attempts": prev["attempts"] if prev else 1, "started_at": prev["started_at"] if prev else now, "finished_at": now,
                "error": "", "duration_sec": vinfo.duration, "width": vinfo.width, "height": vinfo.height, "fps": vinfo.fps,
                "frames_probed": r["probes_n"], "frames_ocr": stats.ocr_calls if stats else 0, "scene_changes": len(vinfo.cuts),
                "scene_times_json": json.dumps([round(c, 2) for c in vinfo.cuts][:50]), "description": r["description"],
                "visual_json": json.dumps({"source": r["dsrc"], **a}, ensure_ascii=False), "ai_status": r["ai_status"],
                "ai_model": r.get("model", ""), "ai_tokens_in": r["tokens"][0], "ai_tokens_out": r["tokens"][1], "ai_cost_usd": r["ai_cost"],
                "triage_verdict": (r["triage"] or {}).get("verdict", ""), "triage_json": json.dumps(r["triage"] or {}, ensure_ascii=False),
                "formats_json": json.dumps(formats), "humor_json": json.dumps(humor), "categories_json": json.dumps(a.get("categories", [])),
                "proposed_labels_json": json.dumps(ai.extra if ai else {}, ensure_ascii=False),
                "classification_json": json.dumps(cl.as_dict(), ensure_ascii=False, default=str),
                "components_json": json.dumps(r["comps"], ensure_ascii=False), "final_score": r["score"],
                "confidence": r["comps"]["_meta"]["confidence"], "summary": summary, "reasons_json": json.dumps(reasons, ensure_ascii=False),
                "ai_evidence_json": json.dumps(evidence, ensure_ascii=False),
            }
            self.conn.execute(f"INSERT OR REPLACE INTO video_analysis({','.join(rec)}) VALUES({','.join('?' * len(rec))})", list(rec.values()))
            self.conn.execute("DELETE FROM ocr_observations WHERE video_id=?", (vid,))
            self.conn.executemany(
                "INSERT INTO ocr_observations(video_id,start_ts,end_ts,text,text_norm,confidence,kind,line_count,x,y,w,h,white_frac,"
                "frames_seen,ts_precision,variants,persist_frac,path_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(vid, o.start_ts, o.end_ts, o.text, o.text_norm, o.confidence, o.kind, o.line_count, o.x, o.y, o.w, o.h, o.white_frac,
                  o.frames_seen, o.ts_precision, o.variants, o.persist_frac, json.dumps(o.path) if o.path else "") for o in r["obs"]])
            self.conn.execute("DELETE FROM frame_fingerprints WHERE video_id=?", (vid,))
            self.conn.executemany("INSERT INTO frame_fingerprints(video_id,idx,t,phash) VALUES(?,?,?,?)", [(vid, k, t, h) for k, t, h in r["fps"]])
            lang = "de" if cl.german >= 0.5 else ("other" if cl.german_evidence else "")
            meta = json.loads(row["metadata_json"]) if (row["metadata_json"] or "").startswith("{") else {}
            meta.update({"duration": round(vinfo.duration, 1), "analysis_version": self.cfg["analysis"]["version"]})
            self.conn.execute(
                "UPDATE memes SET overlay_text=?, meme_class=?, meme_format=?, relevance_score=?, curation=?, class_confidence=?, "
                "score_components_json=?, score_confidence=?, language=?, analysis_status=?, metadata_json=?, updated_at=? WHERE id=?",
                (r["overlay"][:1000], cl.meme_class, cl.meme_format, r["score"], r["curation"], cl.confidence, json.dumps(r["comps"], ensure_ascii=False),
                 r["comps"]["_meta"]["confidence"], lang, "done" if r["status"] == "ok" else "rejected", json.dumps(meta), now, vid))
        links = self._link_reuploads(vid, r["fps"])
        if links:
            r["notes"].append(f"possible re-upload of: {', '.join(links)}")
        if r["status"] == "ok":
            record_terms(self.conn, self.cfg, f"{row['caption']} {r['overlay']}", row["creator_id"] or 0,
                         r["curation"] in ("high", "potential") and r["score"] >= self.cfg["expansion"]["min_video_score"])
        refresh_source_precision(self.conn, self.cfg)
        if row["creator_id"]:
            recompute_creator(self.conn, self.cfg, row["creator_id"])

    def _link_reuploads(self, vid: str, fps: list[tuple[int, float, str]]) -> list[str]:
        """Likely re-uploads: another video whose sampled frames ALL match ours (<=5 bit difference) at the same positions."""
        if len(fps) < 3:
            return []
        own = {k: h for k, _, h in fps}
        others: dict[str, dict[int, str]] = {}
        for r in self.conn.execute("SELECT video_id, idx, phash FROM frame_fingerprints WHERE video_id<>?", (vid,)):
            others.setdefault(r["video_id"], {})[r["idx"]] = r["phash"]
        found = []
        with self.conn:
            self.conn.execute("DELETE FROM reupload_links WHERE video_id=? OR other_id=?", (vid, vid))
            for other, hs in others.items():
                common = [k for k in own if k in hs]
                if len(common) >= 3 and all(hamming_hex(own[k], hs[k]) <= 5 for k in common):
                    self.conn.execute("INSERT OR REPLACE INTO reupload_links(video_id,other_id,matched,compared,created_at) VALUES(?,?,?,?,?)",
                                      (vid, other, len(common), len(common), iso()))
                    found.append(other)
        return found


# --------------------------------------------------------------------------- heuristics without AI
def visual_heuristic(obs, vinfo, cl) -> float:
    """Structure score from what OCR + cuts can see. Deliberately modest: it knows nothing about the picture."""
    caps = [o for o in obs if o.kind == "caption"]
    v = 0.2
    if caps:
        v += 0.3 + (0.05 if all(1 <= o.line_count <= 3 for o in caps) else 0)
    if vinfo.cuts:
        v += 0.1
    if cl.fireworks >= 0.3:
        v += 0.15
    if 3 <= vinfo.duration <= 30:
        v += 0.1
    return round(min(1.0, v), 3)


def rule_description(obs, vinfo) -> str:
    """Fallback description when no AI ran. Says only what OCR/cut detection actually observed."""
    caps = [o for o in obs if o.kind == "caption"]
    parts = [f"{vinfo.duration:.0f}s clip, {vinfo.width}x{vinfo.height}, {len(vinfo.cuts)} hard cut(s)."]
    if caps:
        parts.append("Overlay text: " + " -> ".join(f"„{o.text.replace(chr(10), ' / ')}“ [{o.start_ts:.1f}-{o.end_ts:.1f}s]" for o in caps[:4]) + ".")
    else:
        parts.append("No overlay caption detected.")
    st = [o.text.replace("\n", " ") for o in obs if o.kind == "scene_text"][:6]
    if st:
        parts.append("Scene text (labels/packaging): " + ", ".join(st) + ".")
    parts.append("(Picture content not described: no AI ran.)")
    return " ".join(parts)
