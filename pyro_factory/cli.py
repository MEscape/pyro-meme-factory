"""Command line interface (entry: `python main.py ...`)."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

from pyro_factory import db
from pyro_factory.analyzer import AnalysisResult, Analyzer
from pyro_factory.config import ROOT, load_config, load_env, resolve
from pyro_factory.discovery.connector import NullConnector, make_connector
from pyro_factory.discovery.engine import Engine
from pyro_factory.discovery.suggest import suggest_terms
from pyro_factory.review import report
from pyro_factory.review.cards import cmd_inspect, cmd_review
from pyro_factory.review.labels import LABELS, calibrate, find_video, set_label
from pyro_factory.review.results import export_csv, import_labels, results_path, write_results
from pyro_factory.util import SingleInstanceLock, extract_hashtags, iso, normalize_url, setup_logging, tiktok_video_id

_STOP = False


def _on_signal(signum, _frame) -> None:
    global _STOP
    _STOP = True
    print("\nShutdown requested - finishing the current unit...")


def _on_term(signum, _frame) -> None:
    """SIGTERM: unwind through `finally` blocks so temporary video files are removed."""
    raise SystemExit(128 + signum)


# --------------------------------------------------------------------------- run helpers
def _analyze_and_report(conn, cfg, results: list[AnalysisResult], started: str, command: str) -> Path:
    """Print the per-video lines, suggest new terms, and write results/latest.json."""
    for r in results:
        if r.status in ("ok", "rejected"):
            row = conn.execute("SELECT meme_class, creator FROM memes WHERE id=?", (r.video_id,)).fetchone()
            tag = "REJECTED by AI" if r.status == "rejected" else f"{r.curation:<9}"
            print(f"  {r.video_id}  {'(cached) ' if r.cached else ''}score {r.score:3.0f} {tag} {row['meme_class']:<18} @{row['creator']}")
        else:
            print(f"  {r.video_id}  {r.status.upper()}: {r.error}")
        for n in r.notes:
            print(f"      note: {n}")
    added = suggest_terms(conn, cfg)
    if added:
        print("AI suggested new search terms (experimental): " + ", ".join(added))
    cost = conn.execute("SELECT COALESCE(SUM(ai_cost_usd),0) FROM video_analysis WHERE finished_at>=?", (started,)).fetchone()[0]
    run = {"command": command, "started_at": started, "finished_at": iso(), "analysed": sum(r.status == "ok" and not r.cached for r in results),
           "rejected_by_ai": sum(r.status == "rejected" and not r.cached for r in results), "failed": sum(r.status == "failed" for r in results),
           "from_cache": sum(r.cached for r in results), "ai_cost_usd": round(cost, 5)}
    path = write_results(conn, cfg, run, started)
    print(f"Results written to {path}  (edit review.label in it, then: python main.py import-labels)")
    return path


def cmd_discover(conn, cfg, args, log) -> int:
    engine = Engine(conn, cfg, make_connector(cfg), should_stop=lambda: _STOP)
    if engine.recovered:
        print(f"(recovered from {engine.recovered} interrupted run)")
    single = [(k, v) for k, v in (("creator", args.creator), ("keyword", args.keyword), ("hashtag", args.hashtag)) if v]
    cycles = 0
    while True:
        started = iso()
        stats = engine.run_single(*single[0]) if single else engine.run_cycle()
        print(report.run_report(conn, stats, started))
        results = []
        if cfg["analysis"]["enabled"] and cfg["analysis"]["auto_after_discovery"] and not _STOP:
            results = Analyzer(conn, cfg, should_stop=lambda: _STOP).analyze_pending(cfg["analysis"]["max_per_run"])
        _analyze_and_report(conn, cfg, results, started, "discover")
        cycles += 1
        if single or not args.continuous or _STOP or (args.max_cycles and cycles >= args.max_cycles):
            return 0
        log.info("Next cycle in %d min (Ctrl+C to stop).", cfg["limits"]["cycle_interval_minutes"])
        for _ in range(int(cfg["limits"]["cycle_interval_minutes"] * 60)):
            if _STOP:
                return 0
            time.sleep(1)


def _video_from_url(conn, cfg, url: str) -> str | None:
    """Duplicate check first (id, then normalised URL); only unknown videos are added, through the normal ingest path."""
    existing = find_video(conn, url)
    if existing:
        print(f"Already in database as {existing['id']} (duplicate not re-added).")
        return existing["id"]
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "cachedir": False}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        print(f"Could not read video metadata: {str(e).splitlines()[-1][:200]}")
        return None
    user, vid = str(info.get("uploader") or info.get("channel") or "").lower(), str(info.get("id") or tiktok_video_id(url) or "")
    if not user or not vid:
        print("Metadata incomplete (no uploader / id).")
        return None
    caption = info.get("description") or info.get("title") or ""
    raw = {"video_id": vid, "username": user, "caption": caption, "hashtags": extract_hashtags(caption), "views": info.get("view_count") or 0,
           "likes": info.get("like_count") or 0, "comments": info.get("comment_count") or 0, "shares": info.get("repost_count") or 0,
           "create_ts": float(info.get("timestamp") or 0), "cover_url": info.get("thumbnail") or "", "duration": info.get("duration") or 0,
           "url": normalize_url(info.get("webpage_url") or url)}
    Engine(conn, cfg, NullConnector()).ingest([raw], "manual_url", "manual:url")
    with conn:
        conn.execute("UPDATE memes SET analysis_status='pending' WHERE id=?", (f"tt_{vid}",))
    return f"tt_{vid}"


def cmd_analyze(conn, cfg, args) -> int:
    if not cfg["analysis"]["enabled"]:
        print("analysis.enabled is false in the config.")
        return 1
    started = iso()
    an = Analyzer(conn, cfg, should_stop=lambda: _STOP)
    an.skip_triage = args.skip_triage
    if not an.ai_on:
        print("(AI is off: no OPENROUTER_API_KEY in .env - running OCR + rules only)")
    if args.url or args.video:
        vid = _video_from_url(conn, cfg, args.url) if args.url else (find_video(conn, args.video) or {"id": None})["id"]
        if vid is None:
            print(f"Video not found: {args.video}  (use --url to add and analyse a new video)")
            return 1
        results = [an.analyze(vid, force=args.force)]
    else:
        results = an.analyze_pending(args.limit or cfg["analysis"]["max_per_run"], args.stale)
        if not results:
            print("No pending videos (discover queues candidates; or analyze --url URL).")
    _analyze_and_report(conn, cfg, results, started, "analyze")
    return 0 if all(r.status != "failed" for r in results) else 2


def cmd_db_restore(cfg, args) -> int:
    path = resolve(cfg, "database")
    found = db.backups(path)
    if not found:
        print("No backups found next to", path)
        return 1
    print("Backups (newest first):")
    for b in found:
        print("  ", b.name)
    if not args.yes:
        print("Re-run with --yes to restore the newest one (the current file is kept as .corrupt-<time>).")
        return 0
    print("Restored from", db.restore_backup(path).name)
    return 0


def cmd_calibrate(conn, cfg, args) -> int:
    r = calibrate(conn, cfg, args.apply)
    print(f"Labelled videos: meme={r['n_pos']}  not_meme/footage={r['n_neg']}")
    if not r["ready"]:
        print("Need at least 5 'meme' and 5 'not_meme'/'footage' labels (python main.py label <id> meme|not_meme|footage).")
        return 0
    for name, key in (("current 'potential' threshold %s" % r["current_threshold"], "current_prf"), ("best threshold %s" % r["best_threshold"], "best_prf")):
        p, rc, f = r[key]
        print(f"At {name}: precision {p:.2f}  recall {rc:.2f}  F1 {f:.2f}")
    print("Component separation (mean meme - mean other; higher = more useful):")
    for k, v in sorted(r["component_separation"].items(), key=lambda kv: -kv[1]):
        print(f"    {k:<13} {v:+.2f}   weight {cfg['scoring']['weights'][k]:.2f} -> {r['weights'][k]:.2f}")
    print("Applied: weights and threshold now used for new scoring." if args.apply else "Dry run. Add --apply to use these weights.")
    if r["n_pos"] + r["n_neg"] < 30:
        print("Warning: fewer than 30 labels - treat this calibration as indicative only.")
    return 0


# --------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="main.py", description="German Pyro meme discovery and analysis (TikTok)")
    p.add_argument("--config", default="config.json")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover", help="find videos (one cycle), then analyse the queue and write results/latest.json")
    g = d.add_mutually_exclusive_group()
    g.add_argument("--continuous", action="store_true")
    g.add_argument("--creator", metavar="USERNAME")
    g.add_argument("--keyword", metavar="TEXT")
    g.add_argument("--hashtag", metavar="TAG")
    d.add_argument("--max-cycles", type=int, default=0, help=argparse.SUPPRESS)
    a = sub.add_parser("analyze", help="analyse queued candidates (or one video); the downloaded video is deleted afterwards")
    a.add_argument("video", nargs="?", help="video id (tt_123 / 123) or URL already in the database")
    a.add_argument("--url", help="add + analyse a public video URL")
    a.add_argument("--limit", type=int, default=0)
    a.add_argument("--force", action="store_true", help="ignore the analysis cache")
    a.add_argument("--stale", action="store_true", help="also re-analyse videos analysed under different settings/prompts")
    a.add_argument("--skip-triage", action="store_true", help="do not let the AI triage discard it (to re-check a rejection)")
    r = sub.add_parser("review", help="ranked cards in the terminal; label interactively")
    r.add_argument("--min-score", type=float, default=0.0)
    r.add_argument("--limit", type=int, default=20)
    r.add_argument("--status", choices=["unreviewed", "reviewed", "all"], default="unreviewed")
    r.add_argument("--analyzed-only", action="store_true")
    r.add_argument("--class", dest="klass")
    r.add_argument("--creator")
    r.add_argument("--no-prompt", action="store_true")
    sub.add_parser("inspect", help="everything known about one video").add_argument("video")
    sub.add_parser("ui", help="review window: video, texts, score reasons, one key per label (needs PySide6)")
    sub.add_parser("results", help="rewrite results/latest.json from the database")
    x = sub.add_parser("export", help="CSV export (JSON is results/latest.json)")
    x.add_argument("--out", help="file path or - for stdout (default results/export.csv)")
    x.add_argument("--min-score", type=float, default=0.0)
    sub.add_parser("import-labels", help="apply review.label values you typed into results/latest.json").add_argument("file", nargs="?")
    lb = sub.add_parser("label", help="manual label; history is kept, nothing is deleted")
    lb.add_argument("video")
    lb.add_argument("label", choices=list(LABELS))
    lb.add_argument("--note")
    sub.add_parser("calibrate", help="thresholds + weights learned from your labels").add_argument("--apply", action="store_true")
    sub.add_parser("suggest", help="ask the AI for new search terms based on verified memes")
    for name in ("creators", "keywords", "hashtags", "top"):
        sub.add_parser(name).add_argument("--limit", type=int, default=25)
    sub.add_parser("stats")
    sub.add_parser("inspect-db", help="tables, columns, row counts")
    sub.add_parser("db-restore", help="list / restore database backups").add_argument("--yes", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_env()
    cfg_path = Path(args.config)
    cfg = load_config(cfg_path if cfg_path.is_absolute() else ROOT / cfg_path)
    log = setup_logging(resolve(cfg, "logs"))
    if args.cmd == "db-restore":
        return cmd_db_restore(cfg, args)
    db_path = resolve(cfg, "database")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = db.connect(db_path)
    except db.DatabaseCorrupt as e:
        print(f"ERROR: {e}")
        return 3
    try:
        if args.cmd in ("discover", "analyze"):
            lock = SingleInstanceLock(db_path.parent / "pyro_factory.lock")
            if not lock.acquire():
                log.error("Another discovery/analysis process is already running.")
                return 1
            signal.signal(signal.SIGINT, _on_signal)
            signal.signal(signal.SIGTERM, _on_term)
            try:
                return cmd_discover(conn, cfg, args, log) if args.cmd == "discover" else cmd_analyze(conn, cfg, args)
            finally:
                lock.release()
        simple = {"creators": report.creators_table, "keywords": report.keywords_table, "hashtags": report.hashtags_table,
                  "top": report.top_videos}
        if args.cmd in simple:
            print(simple[args.cmd](conn, args.limit))
        elif args.cmd == "stats":
            print(report.stats_text(conn))
        elif args.cmd == "inspect-db":
            for name, cols, n in db.inspect_db(conn):
                print(f"{name}  ({n} rows)\n    {', '.join(cols)}")
        elif args.cmd == "review":
            return cmd_review(conn, cfg, args)
        elif args.cmd == "inspect":
            return cmd_inspect(conn, args)
        elif args.cmd == "ui":
            try:
                from pyro_factory.ui.window import run
            except ImportError:
                print("The review window needs PySide6:  pip install PySide6-Essentials PySide6-Addons")
                return 1
            return run(conn, cfg)
        elif args.cmd == "label":
            row = find_video(conn, args.video)
            if not row:
                print(f"Video not found: {args.video}")
                return 1
            set_label(conn, cfg, row["id"], args.label, args.note or "")
            print(f"Labelled {row['id']} as {args.label} (score {row['relevance_score']:.0f}, class {row['meme_class']}).")
        elif args.cmd == "import-labels":
            path = Path(args.file) if args.file else results_path(cfg)
            if not path.exists():
                print(f"{path} not found (run discover/analyze/results first).")
                return 1
            applied, problems = import_labels(conn, cfg, path)
            print(f"Applied {applied} label(s).")
            for pr in problems:
                print("  skipped:", pr)
            write_results(conn, cfg)
        elif args.cmd == "results":
            print("Wrote", write_results(conn, cfg))
        elif args.cmd == "export":
            text = export_csv(conn, cfg, args.min_score)
            if args.out == "-":
                sys.stdout.write(text)
            else:
                out = Path(args.out) if args.out else resolve(cfg, "results") / "export.csv"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8-sig", newline="")
                print("Exported to", out)
        elif args.cmd == "calibrate":
            return cmd_calibrate(conn, cfg, args)
        elif args.cmd == "suggest":
            added = suggest_terms(conn, cfg, force=True)
            print("Added experimental terms: " + (", ".join(added) or "(none - need >= %d verified memes, or the AI proposed nothing new)" % cfg["ai"]["suggest"]["min_verified"]))
        return 0
    finally:
        conn.close()
