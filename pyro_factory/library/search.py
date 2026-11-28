"""Finding the ORIGINAL template of a Pyro meme: query generation, a replaceable search connector, honest candidate scoring, history.

Nothing here verifies a match. `score` is a text-and-rank estimate and `ai_match` an AI look-alike estimate from the thumbnails; both
come with plain-language reasons. Only the user can mark a candidate as the correct source.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Callable, Protocol

from pyro_factory.ai.client import AiError, available
from pyro_factory.library import identify
from pyro_factory.util import iso

log = logging.getLogger("pyro_factory")
STOP = set("the a an and or of in on at to for with from by is are was were be as it its this that scene clip video original meme "
           "der die das und oder von mit im in am an zu für ist sind war ein eine einen den dem des auf aus bei nach wie ich mein meine".split())


@dataclass
class Candidate:
    platform: str
    video_id: str
    url: str
    title: str
    channel: str = ""
    duration: float | None = None
    thumbnail_url: str = ""


class SearchConnector(Protocol):
    platform: str

    def search(self, query: str, limit: int) -> list[Candidate]: ...


class YouTubeSearch:
    """YouTube search through yt-dlp (no API key, no login). Flat extraction: titles, durations, thumbnails and (when YouTube includes
    it in that layout) the channel; a missing channel is filled in from the download metadata later."""
    platform = "youtube"

    def search(self, query: str, limit: int) -> list[Candidate]:
        try:
            import yt_dlp
        except ImportError as e:
            raise RuntimeError("yt-dlp is not installed (pip install yt-dlp)") from e
        opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "socket_timeout": 20, "cachedir": False}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
        out = []
        for e in (info or {}).get("entries") or []:
            if not e.get("id"):
                continue
            thumbs = e.get("thumbnails") or []
            out.append(Candidate("youtube", e["id"], e.get("url") or f"https://www.youtube.com/watch?v={e['id']}", e.get("title") or "",
                                 e.get("channel") or e.get("uploader") or e.get("uploader_id") or "", e.get("duration"),
                                 thumbs[-1]["url"] if thumbs else f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg"))
        return out


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[\wäöüß]+", text.lower()) if len(w) > 2 and w not in STOP]


# ------------------------------------------------------------------ queries
def _clean_reference(ref: str) -> str:
    ref = re.sub(r"^(possibly|maybe|probably)\s+", "", ref.strip(), flags=re.I)
    return re.sub(r"\s*\(.*?\)", "", ref).strip(" .")


def rule_queries(meme: dict) -> list[tuple[str, str]]:
    """(query, why) from what the pipeline already knows. Only uses what is there; nothing is invented."""
    out: list[tuple[str, str]] = []
    for ref in meme.get("references_unverified", [])[:2]:
        name = _clean_reference(ref)
        if name:
            out.append((f"{name} original scene", f"AI guess in the analysis: “{ref[:80]}” (unverified)"))
            out.append((f"{name} meme", "same guess, meme versions"))
    text = " ".join(" ".join(meme.get("on_screen_text_ai") or []).split())
    if text:
        out.append((" ".join(text.split()[:8]) + " meme template", "the overlay text itself (German; may not match the original's wording)"))
    for fmt in meme.get("formats", [])[:1]:
        if fmt in ("movie_tv_reference", "cutout_over_footage", "reaction_clip"):
            desc = " ".join((meme.get("description") or "").split()[:7])
            if desc:
                out.append((desc, f"format “{fmt.replace('_', ' ')}” and the visual description"))
    seen, uniq = set(), []
    for q, why in out:
        if q.lower() not in seen:
            seen.add(q.lower())
            uniq.append((q, why))
    return uniq[:5]


def with_meme(query: str) -> str:
    """YouTube finds the original meme clips much more reliably when the query says "meme"."""
    query = " ".join(query.split())
    return query if not query or re.search(r"\bmemes?\b", query, re.I) else f"{query} meme"


def suggest_queries(conn, cfg: dict, project_id: int, meme: dict, frames: list[bytes] | None = None,
                    ai: Callable | None = None) -> list[tuple[str, str]]:
    """Automatic initial queries: the AI looks at frames of the meme (identify.py) when a key is configured, rules always add to it.
    Stores the AI's template estimate on the project. Every query ends in "meme". Returns [(query, why)]."""
    out: list[tuple[str, str]] = []
    if ai is not None or available(cfg):
        try:
            guess = (ai or identify.identify)(meme, frames or [], cfg)
            with conn:
                conn.execute("UPDATE projects SET template_guess=?, template_confidence=?, template_reasoning=?, updated_at=? WHERE project_id=?",
                             (guess["template_guess"], guess["confidence"],
                              f"{guess.get('shown', '')} {guess['reasoning']}".strip(), iso(), project_id))
            out += [(q, f"AI query (template guess: {guess['template_guess']}, estimate {guess['confidence']:.0%})") for q in guess["queries"]]
        except (AiError, KeyError, TypeError) as e:
            log.warning("AI query suggestion failed: %s", e)
    out += rule_queries(meme)
    seen, uniq = set(), []
    for q, why in out:
        q = with_meme(q)
        if q.lower() not in seen:
            seen.add(q.lower())
            uniq.append((q, why))
    return uniq[:7]


# ------------------------------------------------------------------ scoring
def score_candidate(query: str, c: Candidate, rank: int, total: int) -> tuple[float, str]:
    """(0-100 estimate, reasons). Text overlap with the query 60 %, plausible clip length 15 %, search rank 25 %."""
    q = set(words(query))
    hay = set(words(c.title + " " + c.channel))
    hit = sorted(q & hay)
    overlap = len(hit) / len(q) if q else 0.0
    dur = c.duration or 0
    dscore = 1.0 if 3 <= dur <= 600 else 0.4 if dur <= 1800 and dur else 0.0
    rscore = 1 - rank / max(1, total)
    score = round(100 * (0.60 * overlap + 0.15 * dscore + 0.25 * rscore), 1)
    reasons = [f"title/channel contains {len(hit)} of {len(q)} query words" + (f" ({', '.join(hit[:6])})" if hit else ""),
               f"search rank #{rank + 1}"]
    if dur:
        reasons.append(f"{'short clip' if dur <= 600 else 'long video'} ({int(dur)} s)")
    return score, "; ".join(reasons)


# ------------------------------------------------------------------ running and history
def _merge(results: list[tuple[str, list[Candidate]]]) -> list[tuple[Candidate, str]]:
    """Interleave the results of several queries by rank, drop repeats. Returns [(candidate, query that found it)]."""
    seen, out = set(), []
    for rank in range(max((len(r) for _q, r in results), default=0)):
        for query, found in results:
            if rank < len(found) and found[rank].video_id not in seen:
                seen.add(found[rank].video_id)
                out.append((found[rank], query))
    return out


def run_search(conn, cfg: dict, project_id: int, query: str, connector: SearchConnector, origin: str = "manual",
               limit: int | None = None, also: tuple[str, ...] = (), frames: list[bytes] | None = None,
               fetch_thumb: Callable[[str], bytes | None] | None = None, rank_fn: Callable | None = None) -> tuple[int, list]:
    """Search `query` (plus the `also` queries, merged by rank), store the search and its candidates (history is never deleted),
    optionally let the AI rank them by how much their thumbnails look like the meme's frames, return (query_id, candidate rows).
    A connector failure is stored with the query and re-raised so the UI can say what went wrong."""
    query = " ".join(query.split())
    if not query:
        raise ValueError("empty search query")
    n = limit or cfg["library"]["search_results"]
    also = tuple(dict.fromkeys(" ".join(q.split()) for q in also if q.strip() and q.strip().lower() != query.lower()))
    with conn:
        qid = conn.execute("INSERT INTO search_queries(project_id,query,platform,origin,created_at,also_queries) VALUES(?,?,?,?,?,?)",
                           (project_id, query, connector.platform, origin, iso(), " | ".join(also))).lastrowid
    results, errors = [], []
    for q in (query, *also):
        try:
            results.append((q, connector.search(q, n)))
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}"[:300])
    if errors and not results:                                    # nothing worked: report the failure
        with conn:
            conn.execute("UPDATE search_queries SET error=? WHERE query_id=?", (errors[0], qid))
        raise RuntimeError(errors[0])
    merged = _merge(results)
    with conn:
        for rank, (c, q) in enumerate(merged):
            score, why = score_candidate(q, c, rank, len(merged))
            if q != query:
                why += f"; found by the extra query “{q}”"
            conn.execute("INSERT INTO search_candidates(query_id,project_id,platform,platform_video_id,url,title,channel,duration_sec,"
                         "thumbnail_url,reason,score,rank) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                         (qid, project_id, c.platform, c.video_id, c.url, c.title, c.channel, c.duration, c.thumbnail_url, why, score, rank))
        conn.execute("UPDATE search_queries SET result_count=? WHERE query_id=?", (len(merged), qid))
    if frames and fetch_thumb and merged and cfg["ai"]["research"]["visual_rank"] and (rank_fn or available(cfg)):
        _rank_visually(conn, cfg, qid, frames, fetch_thumb, rank_fn or identify.visual_rank)
    return qid, candidates(conn, qid)


def _rank_visually(conn, cfg: dict, qid: int, frames: list[bytes], fetch_thumb: Callable, rank_fn: Callable) -> None:
    """Fill `ai_match`/`ai_reason` for the candidates of one search. Failure only leaves a note; the text estimate stays."""
    from concurrent.futures import ThreadPoolExecutor
    r = cfg["ai"]["research"]
    rows = conn.execute("SELECT candidate_id, title, thumbnail_url FROM search_candidates WHERE query_id=? ORDER BY rank", (qid,)).fetchall()
    with ThreadPoolExecutor(8) as pool:
        imgs = list(pool.map(lambda row: fetch_thumb(row["thumbnail_url"]), rows))
    pairs = [(row, identify.shrink(img, r["thumb_max_side"])) for row, img in zip(rows, imgs) if img]
    pairs = [(row, jpg) for row, jpg in pairs if jpg]
    shots = [j for f in frames[:3] if (j := identify.shrink(f, 384))]
    if not pairs or not shots:
        return _note(conn, qid, "AI ranking skipped: thumbnails or frames unavailable")
    try:
        ranked = []
        for i in range(0, len(pairs), 16):                        # a few small images per call keeps it cheap and exact
            chunk = pairs[i:i + 16]
            ranked += list(zip((row for row, _ in chunk), rank_fn(shots, [(row["title"], jpg) for row, jpg in chunk], cfg)))
    except (AiError, TypeError, ValueError) as e:
        log.warning("AI ranking failed: %s", e)
        return _note(conn, qid, f"AI ranking failed ({e}); showing the text estimate only")
    with conn:
        for row, (match, why) in ranked:
            conn.execute("UPDATE search_candidates SET ai_match=?, ai_reason=? WHERE candidate_id=?", (match, why, row["candidate_id"]))
    _note(conn, qid, f"AI compared {len(ranked)} thumbnails with the meme’s frames (an estimate, it can be wrong)")


def _note(conn, qid: int, text: str) -> None:
    with conn:
        conn.execute("UPDATE search_queries SET note=? WHERE query_id=?", (text, qid))


def history(conn, project_id: int) -> list:
    return conn.execute("SELECT * FROM search_queries WHERE project_id=? ORDER BY query_id DESC", (project_id,)).fetchall()


def candidates(conn, query_id: int) -> list:
    """Candidates of one search with the user's decision and whether the video is already in the library."""
    return conn.execute(
        "SELECT c.*, d.verdict AS verdict, s.source_id AS source_id, s.download_status AS download_status FROM search_candidates c "
        "LEFT JOIN source_decisions d ON d.project_id=c.project_id AND d.platform=c.platform AND d.platform_video_id=c.platform_video_id "
        "LEFT JOIN sources s ON s.platform=c.platform AND s.platform_video_id=c.platform_video_id "
        "WHERE c.query_id=? ORDER BY c.ai_match IS NULL, c.ai_match DESC, c.rank", (query_id,)).fetchall()


def to_candidate(row) -> Candidate:
    return Candidate(row["platform"], row["platform_video_id"], row["url"], row["title"], row["channel"], row["duration_sec"],
                     row["thumbnail_url"])
