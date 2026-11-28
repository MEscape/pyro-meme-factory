"""Terminal cards for review / inspect."""

from __future__ import annotations

import json
import sys
import textwrap

from pyro_factory.review.labels import find_video, set_label
from pyro_factory.scoring.scoring import explain

def _w(text: str, indent: str = "    ", width: int = 100) -> str:
    return "\n".join(textwrap.fill(line, width, initial_indent=indent, subsequent_indent=indent) if line.strip() else ""
                     for line in (text or "").splitlines()) or indent + "-"


def _obs(conn, vid: str) -> list:
    return conn.execute("SELECT * FROM ocr_observations WHERE video_id=? ORDER BY start_ts, y", (vid,)).fetchall()


def card(conn, r, full: bool = False) -> str:
    va = conn.execute("SELECT * FROM video_analysis WHERE video_id=?", (r["id"],)).fetchone()
    comps = json.loads(r["score_components_json"] or "{}") if (r["score_components_json"] or "").startswith("{") else {}
    meta = comps.get("_meta", {})
    status = va["status"] if va else "not analysed"
    lines = [
        "=" * 100,
        f"{r['id']}   score {r['relevance_score']:.0f} ({r['curation'] or '-'})   class {r['meme_class'] or '-'}   "
        f"confidence {meta.get('confidence', r['score_confidence'] or 0):.2f}   analysis: {status}"
        + (f"   LABEL: {r['user_label'].upper()}" if r["user_label"] else ""),
        f"creator @{r['creator']}   platform {r['platform']}   {r['view_count']} views / {r['like_count']} likes   {r['url']}",
        f"caption: {(r['caption'] or '').strip()[:300] or '-'}",
    ]
    obs = _obs(conn, r["id"])
    if obs:
        lines.append("on-screen text (start-end, kind, OCR confidence):")
        for o in obs:
            if o["kind"] in ("caption", "ui_text") or full:
                lines.append(f"  [{o['start_ts']:5.1f}-{o['end_ts']:5.1f}s ±{o['ts_precision']:.1f}] {o['kind']:<10} conf {o['confidence']:.2f}")
                lines.append(_w(o["text"], "      "))
    elif va and va["status"] == "ok":
        lines.append("on-screen text: none detected")
    else:
        lines.append("on-screen text: (video not analysed yet: python main.py analyze " + r["id"] + ")")
    if va and va["status"] == "ok":
        lines += ["visual description (%s):" % (json.loads(va["visual_json"] or "{}").get("source", "?")), _w(va["description"])]
        lines.append("categories: %s   formats: %s   humor: %s" % (
            ", ".join(json.loads(va["categories_json"])) or "-", ", ".join(json.loads(va["formats_json"])) or "-",
            ", ".join(json.loads(va["humor_json"])) or "-"))
        prop = json.loads(va["proposed_labels_json"] or "{}")
        if prop:
            lines.append("proposed new labels (needs your decision): " + json.dumps(prop, ensure_ascii=False))
        ev = json.loads(va["ai_evidence_json"] or "{}")
        if ev.get("overlay_text_ai"):
            lines.append("text as read by AI: " + " | ".join(x.replace("\n", " / ") for x in ev["overlay_text_ai"]))
        if ev.get("joke") and ev["joke"] != "n/a":
            lines.append("joke (AI): " + ev["joke"])
        if ev.get("references"):
            lines.append("references (unverified): " + "; ".join(ev["references"]))
    if comps:
        lines.append("why this score:")
        lines += ["    " + x for x in explain(comps, 8)]
    if va and va["status"] == "failed":
        lines.append(f"analysis error: {va['error']}")
    if full:
        lines += _full_extra(conn, r, va, comps)
    return "\n".join(lines)


def _full_extra(conn, r, va, comps) -> list[str]:
    out = ["-" * 100]
    if comps:
        out.append("score components (value x weight -> contribution):")
        for k, v in comps.items():
            if k != "_meta":
                out.append(f"    {k:<13} {('-' if v['value'] is None else format(v['value'], '.2f')):>5} x {v['weight']:.2f} -> "
                           f"{('-' if v['contribution'] is None else format(v['contribution'], '+.1f')):>6}   {', '.join(v['evidence'][:4])}")
        out.append(f"    raw {comps['_meta'].get('raw')}  topic gate {comps['_meta'].get('topic_gate')}  caps: {comps['_meta'].get('caps') or 'none'}")
    paths = conn.execute("SELECT discovery_method, source_ref, discovered_at FROM discovery_history WHERE video_id=?", (r["id"],)).fetchall()
    out.append("discovery paths: " + ("; ".join(f"{p['discovery_method']}:{p['source_ref']}" for p in paths) or "-"))
    if va and va["status"] == "ok":
        out.append(f"video: {va['duration_sec']:.1f}s {va['width']}x{va['height']}, {va['frames_probed']} probe frames, "
                   f"{va['frames_ocr']} OCR calls, {va['scene_changes']} cuts, AI {va['ai_status']} {va['ai_model']} "
                   f"({va['ai_tokens_in']}+{va['ai_tokens_out']} tokens, ${va['ai_cost_usd']:.5f})")
        tri = json.loads(va["triage_json"] or "{}")
        if tri:
            out.append(f"AI triage: {tri['verdict']} ({tri['confidence']:.2f}) {tri['kind']} - {tri['reason']}")
        links = conn.execute("SELECT other_id, matched, compared FROM reupload_links WHERE video_id=?", (r["id"],)).fetchall()
        if links:
            out.append("possible re-upload / same footage as: " + ", ".join(f"{l['other_id']} ({l['matched']}/{l['compared']} frames)" for l in links))
    hist = conn.execute("SELECT labeled_at, label, note, score_at_label FROM label_history WHERE video_id=? ORDER BY label_id", (r["id"],)).fetchall()
    if hist:
        out.append("label history: " + "; ".join(f"{h['labeled_at']} {h['label']} (score then {h['score_at_label']}){' - ' + h['note'] if h['note'] else ''}" for h in hist))
    return out


def select(conn, min_score: float = 0.0, limit: int = 20, status: str = "unreviewed", analyzed_only: bool = False,
           klass: str = "", creator: str = ""):
    q = "SELECT * FROM memes WHERE corpus='pyro_de' AND relevance_score>=?"
    a: list = [min_score]
    if status == "unreviewed":
        q += " AND user_label=''"
    elif status == "reviewed":
        q += " AND user_label<>''"
    if analyzed_only:
        q += " AND analysis_status='done'"
    if klass:
        q += " AND meme_class=?"
        a.append(klass)
    if creator:
        q += " AND creator=?"
        a.append(creator.lower().lstrip("@"))
    return conn.execute(q + " ORDER BY relevance_score DESC, view_count DESC LIMIT ?", a + [limit]).fetchall()


def cmd_review(conn, cfg, args) -> int:
    rows = select(conn, args.min_score, args.limit, args.status, args.analyzed_only, args.klass or "", args.creator or "")
    if not rows:
        print("Nothing to review with these filters (try --status all, or run: python main.py analyze).")
        return 0
    interactive = sys.stdin.isatty() and not args.no_prompt
    print(f"{len(rows)} result(s). " + ("Labels: [m]eme  [n]ot meme  [f]ootage  [u]nsure  [s]kip  [i]nspect  [q]uit" if interactive
                                       else "(non-interactive; tip: edit results/latest.json and run `python main.py import-labels`)"))
    for r in rows:
        print(card(conn, r))
        while interactive:
            ans = input("label> ").strip().lower()
            if ans in ("q", "quit"):
                return 0
            if ans in ("s", ""):
                break
            if ans in ("i", "inspect"):
                print(card(conn, find_video(conn, r["id"]), full=True))
                continue
            lab = {"m": "meme", "n": "not_meme", "f": "footage", "u": "unsure"}.get(ans)
            if lab:
                set_label(conn, cfg, r["id"], lab)
                print(f"  -> {lab}")
                break
    return 0


def cmd_inspect(conn, args) -> int:
    r = find_video(conn, args.video)
    if not r:
        print(f"Video not found: {args.video}")
        return 1
    print(card(conn, r, full=True))
    return 0
