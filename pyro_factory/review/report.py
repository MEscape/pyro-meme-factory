"""Terminal reports. Every number comes from the database / the run counters."""

from __future__ import annotations

import sqlite3


def _table(headers: list[str], rows: list[tuple]) -> str:
    if not rows:
        return "  (nothing yet)"
    cells = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) for i, h in enumerate(headers)]
    line = lambda r: "  " + "  ".join(c.ljust(w) for c, w in zip(r, widths))
    return "\n".join([line(headers), line(["-" * w for w in widths]), *map(line, cells)])


def keywords_table(conn: sqlite3.Connection, limit: int = 25) -> str:
    rows = conn.execute("SELECT keyword, status, source, relevance_score, videos_found, relevant_videos, times_searched, "
                        "CASE WHEN analyzed_videos>0 THEN meme_videos||'/'||analyzed_videos ELSE '-' END "
                        "FROM keywords WHERE active=1 AND times_searched>0 "
                        "ORDER BY relevance_score DESC, relevant_videos DESC LIMIT ?", (limit,)).fetchall()
    return _table(["keyword", "status", "origin", "precision%", "found", "relevant", "searched", "verified memes"], [tuple(r) for r in rows])


def hashtags_table(conn: sqlite3.Connection, limit: int = 25) -> str:
    rows = conn.execute("SELECT '#'||hashtag, status, source, relevance_score, videos_found, relevant_videos, times_searched, "
                        "CASE WHEN analyzed_videos>0 THEN meme_videos||'/'||analyzed_videos ELSE '-' END "
                        "FROM hashtags WHERE active=1 AND times_searched>0 "
                        "ORDER BY relevance_score DESC, relevant_videos DESC LIMIT ?", (limit,)).fetchall()
    return _table(["hashtag", "status", "origin", "precision%", "found", "relevant", "searched", "verified memes"], [tuple(r) for r in rows])


def creators_table(conn: sqlite3.Connection, limit: int = 25) -> str:
    rows = conn.execute("SELECT '@'||username, category, status, relevance_score, relevant_videos, total_videos, "
                        "posting_frequency, COALESCE(last_checked,'-') FROM creators WHERE total_videos>0 AND active=1 "
                        "ORDER BY relevance_score DESC, relevant_videos DESC LIMIT ?", (limit,)).fetchall()
    return _table(["creator", "category", "status", "score", "relevant", "seen", "per30d", "last checked"],
                  [tuple(r) for r in rows])


def top_videos(conn: sqlite3.Connection, limit: int = 25, min_score: float = 50) -> str:
    rows = conn.execute(
        "SELECT ROUND(relevance_score + 2*MIN(3, MAX(path_count-1,0)),1) AS rank, meme_class, '@'||creator, "
        "CASE WHEN user_label<>'' THEN user_label WHEN analysis_status='done' THEN 'analysed' ELSE 'metadata only' END, "
        "substr(replace(COALESCE(NULLIF(overlay_text,''),caption),char(10),' / '),1,60), url FROM memes WHERE corpus='pyro_de' "
        "AND curation IN ('high','potential') AND relevance_score>=? AND user_label NOT IN ('not_meme','footage') "
        "ORDER BY rank DESC LIMIT ?", (min_score, limit)).fetchall()
    return _table(["rank", "class", "creator", "evidence", "text", "url"], [tuple(r) for r in rows])


def run_report(conn: sqlite3.Connection, stats, since_iso: str) -> str:
    t = stats.tiers
    kw_new = [r[0] for r in conn.execute("SELECT keyword FROM keywords WHERE source='extracted' AND created_at>=?", (since_iso,))]
    tag_new = [r[0] for r in conn.execute("SELECT hashtag FROM hashtags WHERE source='extracted' AND created_at>=?", (since_iso,))]
    top = lambda sql: [r[0] for r in conn.execute(sql)]
    kws = top("SELECT keyword FROM keywords WHERE active=1 AND times_searched>0 ORDER BY relevance_score DESC LIMIT 5")
    tags = top("SELECT '#'||hashtag FROM hashtags WHERE active=1 AND times_searched>0 ORDER BY relevance_score DESC LIMIT 5")
    cr = top("SELECT '@'||username FROM creators WHERE total_videos>0 AND active=1 ORDER BY relevance_score DESC LIMIT 5")
    cls = stats.classes
    num = lambda lst: "\n".join(f"{i}. {x}" for i, x in enumerate(lst, 1)) or "(none yet)"
    out = [
        "=" * 56, "PYRO FACTORY — DEUTSCHE PYRO DISCOVERY", "=" * 56,
        f"Searches performed:      {stats.searches}  (failed: {stats.failures})",
        f"Videos returned:         {stats.returned}",
        f"New videos discovered:   {stats.new_videos}",
        f"Duplicates skipped:      {stats.duplicates}",
        f"New creators found:      {stats.new_creators}",
        f"High priority (>=80):    {t['high']}",
        f"Potentially relevant:    {t['potential']}",
        f"Low priority:            {t['low']}",
        f"Filtered - footage:      {cls['normal_footage']}   promo: {cls['promo']}   unrelated: {cls['unrelated']}",
    ]
    if stats.note:
        out.append(f"Note: {stats.note}")
    out += ["", "TOP KEYWORDS:", num(kws), "", "TOP HASHTAGS:", num(tags), "", "TOP CREATORS:", num(cr), "",
            "NEWLY LEARNED KEYWORDS:", "\n".join(f"- {k}" for k in kw_new) or "- (none this run)",
            "NEWLY EXTRACTED HASHTAGS:", "\n".join(f"- #{h}" for h in tag_new[:15]) or "- (none this run)"]
    return "\n".join(out)


def stats_text(conn: sqlite3.Connection) -> str:
    q = lambda sql, *a: conn.execute(sql, a).fetchall()
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    classes = q("SELECT meme_class, COUNT(*) FROM memes WHERE corpus='pyro_de' GROUP BY meme_class ORDER BY 2 DESC")
    cur = q("SELECT curation, COUNT(*) FROM memes WHERE corpus='pyro_de' GROUP BY curation ORDER BY 2 DESC")
    cats = q("SELECT category, COUNT(*) FROM creators WHERE total_videos>0 GROUP BY category ORDER BY 2 DESC")
    cst = q("SELECT status, COUNT(*) FROM creators GROUP BY status")
    kst = q("SELECT status, COUNT(*) FROM keywords GROUP BY status")
    ok, bad = one("SELECT COUNT(*) FROM search_log WHERE ok=1"), one("SELECT COUNT(*) FROM search_log WHERE ok=0")
    multi = one("SELECT COUNT(*) FROM memes WHERE corpus='pyro_de' AND path_count>1")
    fmt = lambda rows: ", ".join(f"{a or '-'}={b}" for a, b in rows) or "-"
    return "\n".join([
        "PYRO FACTORY — STATISTICS", "-" * 40,
        f"Pyro videos in database:  {one('SELECT COUNT(*) FROM memes WHERE corpus=?', 'pyro_de')}"
        f"   (legacy rows kept untouched: {one('SELECT COUNT(*) FROM memes WHERE corpus=?', 'legacy')})",
        f"  by class:      {fmt(classes)}", f"  by curation:   {fmt(cur)}",
        f"  found via >1 path: {multi}",
        f"Creators:        {one('SELECT COUNT(*) FROM creators')}   by status: {fmt(cst)}",
        f"  by category:   {fmt(cats)}",
        f"Keywords:        {one('SELECT COUNT(*) FROM keywords')}   by status: {fmt(kst)}   learned: "
        f"{one('SELECT COUNT(*) FROM keywords WHERE source=?', 'extracted')}",
        f"Hashtags:        {one('SELECT COUNT(*) FROM hashtags')}   extracted: "
        f"{one('SELECT COUNT(*) FROM hashtags WHERE source=?', 'extracted')}",
        f"Analysis:       {fmt(q('SELECT status, COUNT(*) FROM video_analysis GROUP BY status'))}   pending: "
        f"{one('SELECT COUNT(*) FROM memes WHERE analysis_status=?', 'pending')}   OCR lines: {one('SELECT COUNT(*) FROM ocr_observations')}",
        f"Manual labels:   {fmt(q('SELECT user_label, COUNT(*) FROM memes WHERE user_label<>? GROUP BY user_label', ''))}",
        f"Searches logged: {ok} ok / {bad} failed",
        f"Runs:            {fmt(q('SELECT status, COUNT(*) FROM runs GROUP BY status'))}",
    ])
