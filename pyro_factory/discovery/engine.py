"""Discovery engine: plans a balanced set of searches, ingests results, scores videos,
tracks creators and learns new vocabulary. All state lives in SQLite, so a crash loses
at most the unit in flight; completed units are protected by cooldown timestamps."""

from __future__ import annotations

import json
import logging
import math
import random
import sqlite3
import time
from collections import Counter
from typing import Callable

from pyro_factory.scoring.classifier import classify
from pyro_factory.discovery.connector import BaseConnector, ConnectorError, NotSupported
from pyro_factory.db import get_state, set_state
from pyro_factory.discovery.keywords import (HASHTAG_STOP, promote_terms, prune_terms, record_source_result, record_terms,
                      seed_database)
from pyro_factory.scoring import taste
from pyro_factory.scoring.scoring import load_calibration, recompute_creator, video_score
from pyro_factory.util import extract_hashtags, extract_mentions, iso, iso_in, norm_kw, norm_tag, normalize_url

log = logging.getLogger("pyro_factory")
ORDER = ["proven_keywords", "hashtags", "proven_creators", "new_creators", "experimental_keywords"]


class Counts:
    def __init__(self) -> None:
        self.returned = self.new = self.dup = self.relevant = self.creators_new = 0


class RunStats:
    def __init__(self) -> None:
        self.searches = self.failures = self.returned = self.new_videos = self.duplicates = self.new_creators = 0
        self.tiers: Counter = Counter()
        self.classes: Counter = Counter()
        self.note = ""

    def add(self, c: Counts) -> None:
        self.returned += c.returned
        self.new_videos += c.new
        self.duplicates += c.dup
        self.new_creators += c.creators_new


def allocate(budget: int, mix: dict[str, float]) -> dict[str, int]:
    total = sum(mix.values()) or 1.0
    raw = {k: budget * v / total for k, v in mix.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[: budget - sum(out.values())]:
        out[k] += 1
    return out


class Engine:
    def __init__(self, conn: sqlite3.Connection, cfg: dict, connector: BaseConnector,
                 sleep: Callable[[float], None] = time.sleep, rng: random.Random | None = None,
                 should_stop: Callable[[], bool] = lambda: False, on_unit: Callable[[int, int, tuple], None] = lambda *_: None) -> None:
        self.conn, self.cfg, self.connector = conn, cfg, connector
        self.on_unit = on_unit               # (index, total, unit) before every search, for progress displays
        self.sleep, self.rng, self.should_stop = sleep, rng or random.Random(), should_stop
        self._kw_search_ok = True
        self._fails = self._empties = 0
        self._aborted = False
        self._stats_new: list[tuple[str, str]] = []
        seed_database(conn, cfg)
        load_calibration(conn, cfg)          # weights/thresholds learned from manual labels, if the user applied them
        self.taste = taste.load(conn, cfg)   # what the labels taught the ranking: new videos are ranked by it from the start
        self.recovered = self._recover()

    # ------------------------------------------------------------------ recovery / runs
    def _recover(self) -> int:
        now = iso()
        with self.conn:
            n = self.conn.execute("UPDATE runs SET status='interrupted', finished_at=? WHERE status='running'",
                                  (now,)).rowcount
            self.conn.execute("UPDATE search_log SET ok=0, error='interrupted', finished_at=? "
                              "WHERE finished_at IS NULL", (now,))
        if n:
            log.info("Recovered from %d interrupted run(s); unfinished sources will be retried by cooldown.", n)
        return n

    def _start_run(self) -> int:
        with self.conn:
            return self.conn.execute("INSERT INTO runs(started_at) VALUES(?)", (iso(),)).lastrowid

    def _finish_run(self, run_id: int, stats: RunStats, status: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE runs SET finished_at=?, status=?, searches=?, failures=?, new_videos=?, note=? "
                              "WHERE run_id=?", (iso(), status, stats.searches, stats.failures, stats.new_videos,
                                                 stats.note, run_id))

    # ------------------------------------------------------------------ planning
    def _plan(self, budget: int) -> list[tuple]:
        cd, r, now = self.cfg["cooldowns"], self.rng, iso()
        kw_cut, tag_cut = iso_in(-cd["keyword_hours"]), iso_in(-cd["hashtag_hours"])
        q = self.conn.execute

        def kw_pool(statuses: str):
            rows = q(f"SELECT keyword_id, keyword, relevance_score, times_searched FROM keywords WHERE active=1 "
                     f"AND status IN ({statuses}) AND (last_searched IS NULL OR last_searched<=?)", (kw_cut,)).fetchall()
            rows.sort(key=lambda x: -(x["relevance_score"] + 25 / math.sqrt(1 + x["times_searched"]) + r.uniform(0, 5)))
            return [("keyword", x["keyword_id"], x["keyword"]) for x in rows]

        tags = q("SELECT hashtag_id, hashtag, relevance_score, times_searched FROM hashtags WHERE active=1 "
                 "AND (last_searched IS NULL OR last_searched<=?)", (tag_cut,)).fetchall()
        tags.sort(key=lambda x: -(x["relevance_score"] + 25 / math.sqrt(1 + x["times_searched"]) + r.uniform(0, 5)))
        proven = q("SELECT creator_id, username, relevance_score FROM creators WHERE active=1 AND status='monitored' "
                   "AND (next_check_at IS NULL OR next_check_at<=?)", (now,)).fetchall()
        proven.sort(key=lambda x: -(x["relevance_score"] * (0.8 + 0.4 * r.random())))
        new = q("SELECT creator_id, username FROM creators WHERE active=1 AND ((status='candidate' AND "
                "(last_checked IS NULL OR next_check_at<=?)) OR (status='low' AND next_check_at<=?)) "
                "ORDER BY relevant_videos DESC, first_seen ASC LIMIT 200", (now, now)).fetchall()
        pools = {
            "proven_creators": [("creator", x["creator_id"], x["username"]) for x in proven],
            "proven_keywords": kw_pool("'seed','validated'"),
            "hashtags": [("hashtag", x["hashtag_id"], x["hashtag"]) for x in tags],
            "new_creators": [("creator", x["creator_id"], x["username"]) for x in new],
            "experimental_keywords": kw_pool("'candidate'"),
        }
        quotas = allocate(budget, self.cfg["mix"])
        chosen: list[tuple] = []
        leftover = 0
        for k, n in quotas.items():
            take, pools[k] = pools[k][:n], pools[k][n:]
            chosen += take
            leftover += n - len(take)
        for k in ORDER:                      # unused quota flows to sources that still have work
            while leftover and pools[k]:
                chosen.append(pools[k].pop(0))
                leftover -= 1
        seen, units = set(), []
        for u in chosen:
            if (u[0], u[1]) not in seen:
                seen.add((u[0], u[1]))
                units.append(u)
        r.shuffle(units)
        return units

    # ------------------------------------------------------------------ cycles
    def blocked_until(self) -> str:
        v = get_state(self.conn, "connector_blocked_until", "")
        return v if v > iso() else ""

    def run_cycle(self, budget: int | None = None, force: bool = False) -> RunStats:
        stats, run_id = RunStats(), self._start_run()
        started = iso()
        if not force and self.blocked_until():
            stats.note = f"connector paused until {self.blocked_until()}"
            log.warning(stats.note)
            self._finish_run(run_id, stats, "skipped")
            return stats
        units = self._plan(budget or self.cfg["limits"]["searches_per_cycle"])
        self._execute(units, run_id, stats)
        self._learn(stats, started)
        self._finish_run(run_id, stats, "aborted" if self._aborted else "done")
        return stats

    def run_single(self, kind: str, value: str) -> RunStats:
        stats, run_id = RunStats(), self._start_run()
        started = iso()
        if kind == "creator":
            u = value.lower().lstrip("@").strip()
            self._ensure_creator(u, "manual", status="monitored")
            with self.conn:  # explicit request: always monitor, even if it was discovered earlier
                self.conn.execute("UPDATE creators SET status='monitored', source='manual', active=1 WHERE username=?", (u,))
            unit = ("creator", self.conn.execute("SELECT creator_id FROM creators WHERE username=?", (u,)).fetchone()[0], u)
        elif kind == "keyword":
            k = norm_kw(value)
            with self.conn:
                self.conn.execute("INSERT OR IGNORE INTO keywords(keyword,category,status,source,created_at) "
                                  "VALUES(?,'manual','candidate','manual',?)", (k, iso()))
            unit = ("keyword", self.conn.execute("SELECT keyword_id FROM keywords WHERE keyword=?", (k,)).fetchone()[0], k)
        else:
            t = norm_tag(value)
            with self.conn:
                self.conn.execute("INSERT OR IGNORE INTO hashtags(hashtag,status,source,created_at) "
                                  "VALUES(?,'candidate','manual',?)", (t, iso()))
            unit = ("hashtag", self.conn.execute("SELECT hashtag_id FROM hashtags WHERE hashtag=?", (t,)).fetchone()[0], t)
        self._execute([unit], run_id, stats)
        self._learn(stats, started)
        self._finish_run(run_id, stats, "aborted" if self._aborted else "done")
        return stats

    def _execute(self, units: list[tuple], run_id: int, stats: RunStats) -> None:
        self._fails = self._empties = 0
        self._aborted = False
        if not units:
            return
        try:
            self.connector.open()
        except ConnectorError as e:
            stats.failures += 1
            stats.note = f"connector unavailable: {e}"
            log.error(stats.note)
            self._block(stats.note)
            return
        try:
            for i, unit in enumerate(units):
                if self.should_stop() or self._aborted:
                    break
                if i:
                    self._throttle()
                self.on_unit(i, len(units), unit)
                self._run_unit(unit, run_id, stats)
        finally:
            self.connector.close()

    def _throttle(self) -> None:
        lim = self.cfg["limits"]
        d = self.rng.uniform(lim["min_delay_sec"], lim["max_delay_sec"])
        if d > 0:
            self.sleep(d)

    def _block(self, reason: str) -> None:
        self._aborted = True
        until = iso_in(self.cfg["limits"]["connector_cooldown_minutes"] / 60)
        set_state(self.conn, "connector_blocked_until", until)
        log.warning("Pausing TikTok access until %s (%s)", until, reason)

    def _run_unit(self, unit: tuple, run_id: int, stats: RunStats) -> None:
        kind, uid, value = unit
        with self.conn:
            log_id = self.conn.execute("INSERT INTO search_log(run_id,source_type,source_ref,label,started_at) "
                                       "VALUES(?,?,?,?,?)", (run_id, kind, f"{kind}:{uid}", value, iso())).lastrowid
        try:
            c = {"keyword": self._search_keyword, "hashtag": self._search_hashtag, "creator": self._check_creator}[kind](uid, value)
        except ConnectorError as e:
            stats.failures += 1
            self._fails += 1
            self._backoff(kind, uid)
            with self.conn:
                self.conn.execute("UPDATE search_log SET finished_at=?, ok=0, error=? WHERE log_id=?",
                                  (iso(), str(e)[:300], log_id))
            log.warning("%s %r failed: %s", kind, value, e)
            if self._fails >= self.cfg["limits"]["max_consecutive_failures"]:
                self._block(f"{self._fails} consecutive failures")
            return
        self._fails = 0
        self._empties = self._empties + 1 if c.returned == 0 else 0
        stats.searches += 1
        stats.add(c)
        with self.conn:
            self.conn.execute("UPDATE search_log SET finished_at=?, ok=1, returned=?, new_videos=?, relevant=? "
                              "WHERE log_id=?", (iso(), c.returned, c.new, c.relevant, log_id))
        log.info("%-8s %-28s returned=%-3d new=%-3d relevant=%d", kind, value[:28], c.returned, c.new, c.relevant)
        if self._empties >= self.cfg["limits"]["max_consecutive_empty"]:
            self._block(f"{self._empties} consecutive empty results (possible silent blocking)")

    def _backoff(self, kind: str, uid: int) -> None:
        now, retry = iso(), iso_in(self.cfg["cooldowns"]["failure_retry_hours"])
        with self.conn:
            if kind == "keyword":
                self.conn.execute("UPDATE keywords SET last_searched=? WHERE keyword_id=?", (now, uid))
            elif kind == "hashtag":
                self.conn.execute("UPDATE hashtags SET last_searched=? WHERE hashtag_id=?", (now, uid))
            else:
                self.conn.execute("UPDATE creators SET last_checked=?, next_check_at=? WHERE creator_id=?",
                                  (now, retry, uid))

    # ------------------------------------------------------------------ search units
    def _n(self) -> int:
        return int(self.cfg["tiktok"]["videos_per_request"])

    def _search_keyword(self, kid: int, kw: str) -> Counts:
        method, raws = "keyword", None
        if self._kw_search_ok:
            try:
                raws = self.connector.search_keyword(kw, self._n())
            except NotSupported:
                self._kw_search_ok = False
                log.info("Free-text keyword search unavailable; using hashtag form of keywords.")
        if raws is None:
            raws, method = self.connector.hashtag_videos(norm_tag(kw), self._n()), "keyword_via_hashtag"
        c = self.ingest(raws, method, f"kw:{kid}", keyword_id=kid)
        record_source_result(self.conn, "keywords", c, self.cfg, kid)
        return c

    def _search_hashtag(self, hid: int, tag: str) -> Counts:
        c = self.ingest(self.connector.hashtag_videos(tag, self._n()), "hashtag", f"tag:{hid}", hashtag_id=hid)
        record_source_result(self.conn, "hashtags", c, self.cfg, hid)
        return c

    def _check_creator(self, cid: int, username: str) -> Counts:
        cr, cc = self.conn.execute("SELECT * FROM creators WHERE creator_id=?", (cid,)).fetchone(), self.cfg["creators"]
        if not cr["profile_fetched_at"] or cr["profile_fetched_at"] < iso_in(-24 * cc["profile_refresh_days"]):
            p = self.connector.creator_profile(username)
            if p:
                with self.conn:
                    self.conn.execute("UPDATE creators SET nickname=?, bio=?, sec_uid=?, tiktok_user_id=?, "
                                      "follower_count=?, profile_fetched_at=? WHERE creator_id=?",
                                      (p.get("nickname", ""), p.get("bio", ""), p.get("sec_uid", ""),
                                       p.get("user_id", ""), p.get("followers", 0), iso(), cid))
        c = self.ingest(self.connector.creator_videos(username, cc["videos_per_check"]), "creator",
                        f"creator:{cid}", src_creator=cid)
        self._recompute_creator(cid)
        self._after_check(cid)
        return c

    # ------------------------------------------------------------------ creators
    def _ensure_creator(self, username: str, source: str, status: str = "candidate") -> tuple[int, bool]:
        u = username.lower().lstrip("@")
        row = self.conn.execute("SELECT creator_id FROM creators WHERE username=?", (u,)).fetchone()
        if row:
            return row[0], False
        with self.conn:
            cur = self.conn.execute("INSERT INTO creators(username,profile_url,status,source,first_seen) "
                                    "VALUES(?,?,?,?,?)", (u, f"https://www.tiktok.com/@{u}", status, source, iso()))
        return cur.lastrowid, True

    def _recompute_creator(self, cid: int) -> None:
        recompute_creator(self.conn, self.cfg, cid)

    def _after_check(self, cid: int) -> None:
        cr, cc, cd = (self.conn.execute("SELECT * FROM creators WHERE creator_id=?", (cid,)).fetchone(),
                      self.cfg["creators"], self.cfg["cooldowns"])
        score = cr["relevance_score"]
        status, active = "low", 1
        if cr["source"] in ("manual", "config") or score >= cc["monitor_min_score"]:
            status = "monitored"
        elif cr["total_videos"] >= cc["reject_after_videos"] and cr["relevant_videos"] == 0:
            status, active = "rejected", 0
        hours = cd["creator_high_hours"] if score >= 60 else cd["creator_mid_hours"] if score >= 35 else cd["creator_low_hours"]
        with self.conn:
            self.conn.execute("UPDATE creators SET status=?, active=?, last_checked=?, next_check_at=? WHERE creator_id=?",
                              (status, active, iso(), iso_in(hours), cid))

    # ------------------------------------------------------------------ ingestion
    def _history(self, vid: str, cid: int, kid, hid, method: str, ref: str) -> None:
        with self.conn:
            cur = self.conn.execute("INSERT OR IGNORE INTO discovery_history(video_id,creator_id,keyword_id,hashtag_id,"
                                    "discovery_method,source_ref,discovered_at) VALUES(?,?,?,?,?,?,?)",
                                    (vid, cid, kid, hid, method, ref, iso()))
            if cur.rowcount:
                self.conn.execute("UPDATE memes SET path_count=path_count+1 WHERE id=?", (vid,))

    def ingest(self, raws: list[dict], method: str, ref: str, keyword_id=None, hashtag_id=None,
               src_creator=None) -> Counts:
        c, touched = Counts(), set()
        for raw in raws:
            vid_src = str(raw.get("video_id") or "")
            if not vid_src or not raw.get("username"):
                continue
            c.returned += 1
            cid, created = self._ensure_creator(raw["username"], "discovered")
            c.creators_new += created
            key, vid, norm_url = f"tiktok:{vid_src}", f"tt_{vid_src}", normalize_url(raw["url"])
            # duplicate prevention: TikTok video id (source_key) first, normalised URL second
            row = self.conn.execute("SELECT id, relevance_score, curation, corpus FROM memes WHERE source_key=? OR "
                                    "(normalized_url=? AND corpus<>'legacy')", (key, norm_url)).fetchone()
            if row:
                c.dup += 1
                self._history(row["id"], cid, keyword_id, hashtag_id, method, ref)
                with self.conn:
                    self.conn.execute("UPDATE memes SET view_count=?, like_count=?, comment_count=?, share_count=?, "
                                      "updated_at=? WHERE id=?", (raw.get("views", 0), raw.get("likes", 0),
                                                                  raw.get("comments", 0), raw.get("shares", 0), iso(), row["id"]))
                if row["corpus"] == "pyro_de" and row["curation"] in ("high", "potential"):
                    c.relevant += 1
                continue
            cr = self.conn.execute("SELECT relevance_score, total_videos FROM creators WHERE creator_id=?", (cid,)).fetchone()
            prior = cr["relevance_score"] / 100 if cr["total_videos"] >= 5 else None
            tags = list(dict.fromkeys([*raw.get("hashtags", []), *extract_hashtags(raw.get("caption", ""))]))
            cl = classify(raw.get("caption", ""), tags, prior)
            score, comps, curation = video_score(
                cl, views=raw.get("views", 0), likes=raw.get("likes", 0), comments=raw.get("comments", 0),
                shares=raw.get("shares", 0), upload_ts=raw.get("create_ts", 0.0),
                creator_score=cr["relevance_score"] if cr["total_videos"] >= 3 else None, cfg=self.cfg,
                taste=taste.value(self.taste, self.conn, self.cfg, vid, "", taste.features(raw.get("caption", ""), tags, "", raw["username"], "")))
            now = iso()
            status = self._analysis_status(cl, score, self.conn.execute("SELECT status FROM creators WHERE creator_id=?", (cid,)).fetchone()[0])
            try:
                with self.conn:
                    self.conn.execute(
                        "INSERT INTO memes(id,source_key,source_video_id,platform,url,normalized_url,creator,creator_id,"
                        "title,caption,hashtags_json,meme_format,overlay_text,relevance_score,stage,corpus,language,"
                        "meme_class,class_confidence,score_components_json,curation,view_count,like_count,comment_count,"
                        "share_count,upload_ts,cover_url,path_count,discovered_at,metadata_json,created_at,updated_at,"
                        "prescore,analysis_status,score_confidence) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'CANDIDATE','pyro_de',?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?)",
                        (vid, key, vid_src, "tiktok", raw["url"], norm_url, raw["username"], cid,
                         raw.get("caption", "")[:120], raw.get("caption", "")[:1000], json.dumps(tags, ensure_ascii=False),
                         cl.meme_format, "", score, "de" if cl.german >= 0.4 else ("other" if cl.german_evidence else ""), cl.meme_class,
                         cl.confidence, json.dumps(comps), curation, raw.get("views", 0), raw.get("likes", 0),
                         raw.get("comments", 0), raw.get("shares", 0), raw.get("create_ts", 0.0), raw.get("cover_url", ""),
                         now, json.dumps({"duration": raw.get("duration", 0), "signals": cl.signals}), now, now,
                         score, status, comps["_meta"]["confidence"]))
            except sqlite3.IntegrityError:
                c.dup += 1
                continue
            c.new += 1
            relevant = curation in ("high", "potential")
            c.relevant += relevant
            self._history(vid, cid, keyword_id, hashtag_id, method, ref)
            self._learn_from_video(raw, tags, cl, cid, relevant, score)
            self._stats_new.append((curation, cl.meme_class))
            touched.add(cid)
        if src_creator:
            touched.add(src_creator)
        for cid in touched:
            self._recompute_creator(cid)
        return c

    def _analysis_status(self, cl, score: float, creator_status: str = "") -> str:
        """Queue a video for full analysis. Excluded topics (TF2/gaming) never; videos from monitored creators always (the AI
        triage then discards the irrelevant ones for a fraction of a cent); otherwise only if the metadata leaves a chance of a meme."""
        a = self.cfg["analysis"]
        if not a["enabled"] or cl.excluded:
            return "none"
        if creator_status == "monitored":
            return "pending"
        if cl.meme_class in ("promo", "unrelated") and not cl.needs_analysis:
            return "none"
        return "pending" if cl.needs_analysis or score >= a["min_prescore"] else "none"

    def _learn_from_video(self, raw: dict, tags: list[str], cl, cid: int, relevant: bool, score: float) -> None:
        now = iso()
        if cl.pyro_rel >= 0.2:
            record_terms(self.conn, self.cfg, raw.get("caption", ""), cid,
                         relevant and score >= self.cfg["expansion"]["min_video_score"])
        with self.conn:
            if relevant:
                for h in tags:
                    h = norm_tag(h)
                    if 3 <= len(h) <= 30 and h not in HASHTAG_STOP and not h.isdigit():
                        self.conn.execute("INSERT OR IGNORE INTO hashtags(hashtag,status,source,created_at) "
                                          "VALUES(?,'candidate','extracted',?)", (h, now))
                for m in extract_mentions(raw.get("caption", ""))[: self.cfg["creators"]["mentions_per_video"]]:
                    if m != raw["username"]:
                        self._ensure_creator(m, "mention")

    def _learn(self, stats: RunStats, started: str) -> None:
        for curation, cls in self._stats_new:
            stats.tiers[curation] += 1
            stats.classes[cls] += 1
        self._stats_new = []
        added = promote_terms(self.conn, self.cfg)
        if added:
            log.info("Learned %d new keyword candidate(s): %s", len(added), ", ".join(added))
        prune_terms(self.conn, iso_in(-24 * 14))
