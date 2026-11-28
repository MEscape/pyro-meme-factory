"""Original template sources: duplicate detection BEFORE downloading, acquisition into the permanent library, and linking to projects.

Unlike the temporary analysis download of a Pyro video, a source chosen here is kept on purpose (your reference library).
If the file cannot be acquired (platform refuses, removed, too large) the source link is still kept with status `link_only`
and the reason, so the research is not lost and the download can be retried.

Adding is in two steps so that the template can be PREPARED before it is persisted: `stage()` checks for duplicates and downloads into a private
folder; you then choose the section of the video to keep and whether to remove its background; `commit()` cuts, removes the background,
and only then writes the library entry (the cut file, its stored cut-out mask, the database row). `discard()` throws a staged download away.
`add_to_library()` = stage + commit with the whole video, for callers that do not prepare.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from pyro_factory.library import assets, cutout, media
from pyro_factory.library.search import Candidate
from pyro_factory.util import iso
from pyro_factory.video.fetch import AcquireError, download, tool_options

log = logging.getLogger("pyro_factory")
YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}


def normalize_source_url(platform: str, url: str, video_id: str = "") -> str:
    """One canonical URL per video, so youtu.be / shorts / playlist-parameter variants are recognised as the same video."""
    if platform == "youtube":
        u = urlparse(url)
        vid = video_id
        if u.netloc.lower() in YT_HOSTS:
            if u.netloc.lower().endswith("youtu.be"):
                vid = u.path.strip("/").split("/")[0] or vid
            elif u.path == "/watch":
                vid = (parse_qs(u.query).get("v") or [vid])[0]
            else:
                m = re.match(r"^/(?:shorts|embed|live|v)/([\w-]{6,})", u.path)
                vid = m.group(1) if m else vid
        return f"https://www.youtube.com/watch?v={vid}" if vid else url.strip()
    u = urlparse(url.strip())
    return f"{u.scheme}://{u.netloc.lower()}{u.path.rstrip('/')}"


def video_id_from_url(url: str) -> str:
    n = normalize_source_url("youtube", url)
    return (parse_qs(urlparse(n).query).get("v") or [""])[0] if "watch?v=" in n else ""


@dataclass
class Match:
    source: object                       # sources row
    reasons: list[str] = field(default_factory=list)
    kind: str = "similar"                # duplicate | similar


@dataclass
class DuplicateResult:
    outcome: str                         # new | duplicate | similar
    matches: list[Match] = field(default_factory=list)

    @property
    def reasons(self) -> list[str]:
        return [r for m in self.matches for r in m.reasons]


@dataclass
class Prepared:
    """What you decided in the preparation step. start / end = the section of the video to keep (None = all), remove_background = cut the meme out."""
    start: float | None = None
    end: float | None = None
    remove_background: bool = False
    model: str = cutout.DEFAULT_MODEL


@dataclass
class Staged:
    """A downloaded template waiting in a private folder for its preparation (not in the library yet)."""
    cand: Candidate
    project_id: int
    path: Path
    work: Path
    info: dict
    fingerprint: list
    thumb_hash: str
    check: DuplicateResult
    duration: float | None = None
    new_section: bool = False


@dataclass
class AddResult:
    status: str                          # added | duplicate | similar | link_only | failed
    source_id: int | None = None
    check: DuplicateResult | None = None
    error: str = ""


# ------------------------------------------------------------------ fingerprints
def phash_bytes(data: bytes) -> str:
    import io

    import imagehash
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        return str(imagehash.phash(im))


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def fingerprint_video(path: Path, count: int) -> list[str]:
    import imagehash
    from PIL import Image
    out = []
    for _t, frame in assets.frames_at(path, count):
        out.append(str(imagehash.phash(Image.fromarray(frame[:, :, ::-1]))))
    return out


def similar_fingerprints(a: list[str], b: list[str], max_bits: int, min_frames: int) -> int:
    """Number of frames of `a` that have a near-identical frame in `b` (order-independent: re-encodes and trims shift frames)."""
    return sum(1 for x in a if any(hamming(x, y) <= max_bits for y in b))


# ------------------------------------------------------------------ duplicate check
def source_by_ids(conn, platform: str, video_id: str, url: str):
    """The entry of the WHOLE video (sections of it have their own entries)."""
    return conn.execute("SELECT * FROM sources WHERE ((platform=? AND platform_video_id=?) OR normalized_url=?) AND section_start IS NULL",
                        (platform, video_id, normalize_source_url(platform, url, video_id))).fetchone()


def check_duplicate(conn, cfg: dict, cand: Candidate, project_id: int | None = None,
                    fetch_thumb: Callable[[str], bytes | None] | None = None) -> DuplicateResult:
    """Everything that can be checked BEFORE downloading: platform ID, normalised URL, same title+channel, thumbnail similarity.
    (After the download the video fingerprint is compared as well, see add_to_library.) The result is stored."""
    res = DuplicateResult("new")
    exact = conn.execute("SELECT * FROM sources WHERE platform=? AND platform_video_id=?", (cand.platform, cand.video_id)).fetchone()
    by_url = conn.execute("SELECT * FROM sources WHERE normalized_url=?", (normalize_source_url(cand.platform, cand.url, cand.video_id),)).fetchone()
    for row, why in ((exact, "same platform video ID"), (by_url, "same normalised URL")):
        if row:
            m = next((m for m in res.matches if m.source["source_id"] == row["source_id"]), None)
            if m is None:
                m = Match(row, kind="duplicate")
                res.matches.append(m)
            m.reasons.append(why)
    if res.matches:
        res.outcome = "duplicate"
        for m in res.matches:
            used = conn.execute("SELECT COUNT(*) FROM projects WHERE source_id=?", (m.source["source_id"],)).fetchone()[0]
            m.reasons.append(f"already the template of {used} Pyro meme project{'s' if used != 1 else ''}" if used else "in the library, not yet linked to a Pyro meme")
    else:
        same = conn.execute("SELECT * FROM sources WHERE lower(title)=lower(?) AND lower(channel)=lower(?) AND title<>''",
                            (cand.title, cand.channel)).fetchall()
        for row in same:
            res.matches.append(Match(row, ["same title and channel (possible re-upload under another ID)"]))
        if cand.thumbnail_url and fetch_thumb:
            data = fetch_thumb(cand.thumbnail_url)
            if data:
                try:
                    h = phash_bytes(data)
                except Exception:                      # unreadable image: the check is skipped, not failed
                    h = ""
                for row in conn.execute("SELECT * FROM sources WHERE thumb_phash<>''").fetchall():
                    d = hamming(h, row["thumb_phash"]) if h else 99
                    if d <= cfg["library"]["thumb_similar_max_bits"]:
                        m = next((m for m in res.matches if m.source["source_id"] == row["source_id"]), None) or Match(row)
                        if m not in res.matches:
                            res.matches.append(m)
                        m.reasons.append(f"similar thumbnail (perceptual hash distance {d})")
        if res.matches:
            res.outcome = "similar"
    with conn:
        conn.execute("INSERT INTO duplicate_checks(project_id,platform,platform_video_id,outcome,matched_source_id,reasons_json,checked_at)"
                     " VALUES(?,?,?,?,?,?,?)", (project_id, cand.platform, cand.video_id, res.outcome,
                                                res.matches[0].source["source_id"] if res.matches else None, json.dumps(res.reasons), iso()))
    return res


# ------------------------------------------------------------------ acquisition
def default_download(url: str, dest: Path, cfg: dict) -> tuple[Path, dict]:
    lib = cfg["library"]
    fmt = lib["download_format"] if "ffmpeg_location" in tool_options() else lib["download_format_no_ffmpeg"]
    return download(url, dest, cfg, fmt=fmt, limits=(lib["max_video_mb"], lib["max_duration_sec"]))


def _section_url(platform: str, url: str, video_id: str, start: float | None, end: float | None) -> str:
    base = normalize_source_url(platform, url, video_id)
    return base if start is None else f"{base}#t={start:.1f}-{end:.1f}"


def link_source(conn, project_id: int, source_id: int) -> None:
    """Make `source_id` the template of the project (one template may serve many projects)."""
    from pyro_factory.library import projects
    projects.select_source(conn, project_id, source_id)


def _link_only(conn, cand: Candidate, thumb_hash: str, error: str, status: str = "link_only"):
    """Keep the link (and the reason) when the file cannot be acquired, so the research is not lost."""
    now = iso()
    row = source_by_ids(conn, cand.platform, cand.video_id, cand.url)
    with conn:
        if row:
            conn.execute("UPDATE sources SET download_status=?, download_error=?, updated_at=? WHERE source_id=?", (status, error[:300], now, row["source_id"]))
        else:
            conn.execute("INSERT INTO sources(platform,platform_video_id,url,normalized_url,title,channel,duration_sec,thumbnail_url,thumb_phash,"
                         "download_status,download_error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (cand.platform, cand.video_id, cand.url, normalize_source_url(cand.platform, cand.url, cand.video_id), cand.title,
                          cand.channel, cand.duration, cand.thumbnail_url, thumb_hash, status, error[:300], now, now))
    return source_by_ids(conn, cand.platform, cand.video_id, cand.url)


def stage(conn, cfg: dict, project_id: int, cand: Candidate, download_fn: Callable | None = None,
          fetch_thumb: Callable[[str], bytes | None] | None = None, accept_similar: bool = False, new_section: bool = False) -> Staged | AddResult:
    """Step 1 of ADD TO LIBRARY: duplicate check -> (stop for duplicate / similar unless accepted) -> download into a private folder ->
    video fingerprint check. Nothing enters the library yet. `new_section` = this video is already in the library; add another part of it."""
    check = check_duplicate(conn, cfg, cand, project_id, fetch_thumb)
    if check.outcome == "duplicate" and not new_section:
        return AddResult("duplicate", check.matches[0].source["source_id"], check)
    if check.outcome == "similar" and not accept_similar:
        return AddResult("similar", None, check)
    thumb_hash = ""
    if fetch_thumb and cand.thumbnail_url:
        data = fetch_thumb(cand.thumbnail_url)
        try:
            thumb_hash = phash_bytes(data) if data else ""
        except Exception:
            thumb_hash = ""
    work = assets.root(cfg) / ".incoming" / uuid.uuid4().hex
    work.mkdir(parents=True, exist_ok=True)
    try:
        path, info = (download_fn or default_download)(cand.url, work, cfg)
        fp = fingerprint_video(path, cfg["library"]["frames"])
        if not accept_similar and not new_section and fp:
            lib = cfg["library"]
            for other in conn.execute("SELECT * FROM sources WHERE fingerprint_json<>''").fetchall():
                n = similar_fingerprints(fp, json.loads(other["fingerprint_json"]), lib["similar_max_bits"], lib["similar_min_frames"])
                if n >= lib["similar_min_frames"]:
                    res = DuplicateResult("similar", [Match(other, [f"{n} of {len(fp)} sampled frames are visually near-identical"])])
                    with conn:
                        conn.execute("INSERT INTO duplicate_checks(project_id,platform,platform_video_id,outcome,matched_source_id,reasons_json,"
                                     "checked_at) VALUES(?,?,?,?,?,?,?)", (project_id, cand.platform, cand.video_id, "similar",
                                                                          other["source_id"], json.dumps(res.reasons), iso()))
                    shutil.rmtree(work, ignore_errors=True)
                    return AddResult("similar", None, res)
        return Staged(cand, project_id, path, work, info, fp, thumb_hash, check, media.duration(path), new_section)
    except AcquireError as e:
        shutil.rmtree(work, ignore_errors=True)
        if new_section:
            return AddResult("failed", None, check, str(e))
        src = _link_only(conn, cand, thumb_hash, str(e))
        link_source(conn, project_id, src["source_id"])
        return AddResult("link_only", src["source_id"], check, str(e))
    except BaseException as e:
        shutil.rmtree(work, ignore_errors=True)
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            if not new_section:
                _link_only(conn, cand, thumb_hash, "interrupted while downloading", "interrupted")
            raise
        error = f"{type(e).__name__}: {e}"
        src = None if new_section else _link_only(conn, cand, thumb_hash, error, "failed")
        return AddResult("failed", src["source_id"] if src else None, check, error)


def discard(staged: Staged) -> None:
    """Throw a staged download away (the preparation was cancelled)."""
    shutil.rmtree(staged.work, ignore_errors=True)


def commit(conn, cfg: dict, staged: Staged, prepared: Prepared | None = None, progress: Callable[[str, float], None] = lambda *_: None,
           cancel: threading.Event | None = None) -> AddResult:
    """Step 2: cut the section, remove the background, and only then write the library entry. `progress(what, 0..1)`."""
    cand, path, work = staged.cand, staged.path, staged.work
    prepared = prepared or Prepared()
    try:
        start = end = None
        dur = staged.duration or 0
        if prepared.start is not None and prepared.end is not None and (prepared.start > 0.05 or (dur and prepared.end < dur - 0.05)):
            start, end = round(prepared.start, 2), round(prepared.end, 2)
            progress("Cutting the section", 0.0)
            path = media.trim(path, work / "section.mp4", start, end, lambda f: progress("Cutting the section", f), cancel)
        mask_path = None
        if prepared.remove_background:
            mask_path = cutout.make_mask(path, work / "mask.mp4", prepared.model,
                                         lambda d, n: progress(f"Removing the background (frame {d} of {n})", d / max(1, n)), cancel)
        progress("Saving to the library", 1.0)
        title = cand.title or staged.info.get("title") or cand.video_id
        asset, _created = assets.import_file(conn, cfg, path, "template_video", filename=f"{title}{'' if start is None else f' [{start:.1f}-{end:.1f}s]'}.mp4")
        mask_asset = assets.import_file(conn, cfg, mask_path, "cutout_mask", filename=f"{title} (cut-out).mp4")[0] if mask_path else None
        fp = fingerprint_video(path, cfg["library"]["frames"]) if start is not None else staged.fingerprint
        now = iso()
        row = source_by_ids(conn, cand.platform, cand.video_id, cand.url) if start is None else None
        fields = (asset["asset_id"], now, json.dumps(fp), asset["duration_sec"], staged.info.get("title") or "",
                  staged.info.get("channel") or staged.info.get("uploader") or "", start, end,
                  mask_asset["asset_id"] if mask_asset else None, prepared.model if mask_asset else "", now)
        with conn:
            if row and row["download_status"] != "done":             # a link-only entry of this video becomes the real one
                conn.execute("UPDATE sources SET file_asset_id=?, download_status='done', download_error='', downloaded_at=?, fingerprint_json=?, "
                             "duration_sec=COALESCE(?, duration_sec), title=CASE WHEN title='' THEN ? ELSE title END, "
                             "channel=CASE WHEN channel='' THEN ? ELSE channel END, section_start=?, section_end=?, cutout_asset_id=?, cutout_model=?, "
                             "updated_at=? WHERE source_id=?", (*fields, row["source_id"]))
                sid = row["source_id"]
            else:
                sid = conn.execute(
                    "INSERT INTO sources(platform,platform_video_id,url,normalized_url,title,channel,duration_sec,thumbnail_url,thumb_phash,file_asset_id,"
                    "download_status,downloaded_at,fingerprint_json,section_start,section_end,cutout_asset_id,cutout_model,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,'done',?,?,?,?,?,?,?,?)",
                    (cand.platform, cand.video_id, cand.url, _section_url(cand.platform, cand.url, cand.video_id, start, end), cand.title or fields[4],
                     cand.channel or fields[5], asset["duration_sec"], cand.thumbnail_url, staged.thumb_hash, asset["asset_id"], now, json.dumps(fp),
                     start, end, fields[8], fields[9], now, now)).lastrowid
        link_source(conn, staged.project_id, sid)
        return AddResult("added", sid, staged.check)
    except (KeyboardInterrupt, SystemExit):
        raise
    except sqlite3.IntegrityError:
        return AddResult("failed", None, staged.check, "this exact section of the video is already in the library")
    except Exception as e:                                           # unreadable file, cut-out failed, cancelled ...
        error = f"{type(e).__name__}: {e}"
        src = None if staged.new_section else _link_only(conn, cand, staged.thumb_hash, error, "failed")
        return AddResult("failed", src["source_id"] if src else None, staged.check, error)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def add_cutout(conn, cfg: dict, source_id: int, model: str = cutout.DEFAULT_MODEL, progress: Callable[[int, int], None] = lambda *_: None,
               cancel: threading.Event | None = None) -> int:
    """Remove the background of a template that is already in the library and store the result with it (every project that uses this template
    benefits). Returns the mask asset id."""
    file = source_file(conn, cfg, source_id)
    if file is None:
        raise cutout.CutoutError("this template has no file")
    work = assets.root(cfg) / ".incoming" / uuid.uuid4().hex
    work.mkdir(parents=True, exist_ok=True)
    try:
        mask = cutout.make_mask(file, work / "mask.mp4", model, progress, cancel)
        asset = assets.import_file(conn, cfg, mask, "cutout_mask", filename="cut-out.mp4")[0]
        with conn:
            conn.execute("UPDATE sources SET cutout_asset_id=?, cutout_model=?, updated_at=? WHERE source_id=?", (asset["asset_id"], model, iso(), source_id))
        return asset["asset_id"]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cutout_file(conn, cfg: dict, source_id: int | None) -> Path | None:
    """The stored mask video of a template, if it has one."""
    row = conn.execute("SELECT cutout_asset_id FROM sources WHERE source_id=?", (source_id,)).fetchone() if source_id else None
    a = assets.get(conn, row["cutout_asset_id"]) if row and row["cutout_asset_id"] else None
    p = assets.abs_path(cfg, a) if a else None
    return p if p and p.exists() else None


def add_to_library(conn, cfg: dict, project_id: int, cand: Candidate, download_fn: Callable | None = None,
                   fetch_thumb: Callable[[str], bytes | None] | None = None, accept_similar: bool = False, new_section: bool = False,
                   prepared: Prepared | None = None) -> AddResult:
    """ADD TO LIBRARY in one go (stage + commit): whole video unless `prepared` says otherwise. Whatever happens, the private folder is removed."""
    staged = stage(conn, cfg, project_id, cand, download_fn, fetch_thumb, accept_similar, new_section)
    if isinstance(staged, AddResult):
        return staged
    return commit(conn, cfg, staged, prepared)


def retry_download(conn, cfg: dict, source_id: int, download_fn: Callable | None = None) -> AddResult:
    """Try again to acquire the file of a link_only / failed / interrupted source."""
    row = conn.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    cand = Candidate(row["platform"], row["platform_video_id"], row["url"], row["title"], row["channel"], row["duration_sec"], row["thumbnail_url"])
    # no duplicate check here: it would match the row itself
    with conn:
        conn.execute("UPDATE sources SET download_status='downloading', download_error='', updated_at=? WHERE source_id=?", (iso(), source_id))
    work = assets.root(cfg) / ".incoming" / uuid.uuid4().hex
    work.mkdir(parents=True, exist_ok=True)
    try:
        path, info = (download_fn or default_download)(cand.url, work, cfg)
        asset, _ = assets.import_file(conn, cfg, path, "template_video", filename=f"{cand.title or cand.video_id}.mp4")
        with conn:
            conn.execute("UPDATE sources SET file_asset_id=?, download_status='done', download_error='', downloaded_at=?, fingerprint_json=?, "
                         "updated_at=? WHERE source_id=?", (asset["asset_id"], iso(), json.dumps(fingerprint_video(path, cfg["library"]["frames"])),
                                                           iso(), source_id))
        return AddResult("added", source_id)
    except AcquireError as e:
        with conn:
            conn.execute("UPDATE sources SET download_status='link_only', download_error=?, updated_at=? WHERE source_id=?", (str(e)[:300], iso(), source_id))
        return AddResult("link_only", source_id, error=str(e))
    except (KeyboardInterrupt, SystemExit):
        with conn:
            conn.execute("UPDATE sources SET download_status='interrupted', updated_at=? WHERE source_id=?", (iso(), source_id))
        raise
    except Exception as e:
        with conn:
            conn.execute("UPDATE sources SET download_status='failed', download_error=?, updated_at=? WHERE source_id=?",
                         (f"{type(e).__name__}: {e}"[:300], iso(), source_id))
        return AddResult("failed", source_id, error=f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def source_file(conn, cfg: dict, source_id: int | None) -> Path | None:
    row = conn.execute("SELECT file_asset_id FROM sources WHERE source_id=?", (source_id,)).fetchone() if source_id else None
    a = assets.get(conn, row["file_asset_id"]) if row and row["file_asset_id"] else None
    p = assets.abs_path(cfg, a) if a else None
    return p if p and p.exists() else None
