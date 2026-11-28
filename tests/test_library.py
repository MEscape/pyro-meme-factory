"""Research studio logic: assets, search, duplicate detection, source acquisition, projects, text corrections, greenscreen,
backgrounds, migration and recovery. SYNTHETIC videos, fake search connector, fake downloader: no network.
They test mechanics only; nothing here says how good real YouTube matches are."""

import json
import shutil
import sqlite3
import unittest
from unittest import mock
from pathlib import Path

import cv2
import numpy as np

from pyro_factory import db
from pyro_factory.library import assets, greenscreen, projects, search, sources
from pyro_factory.library.search import Candidate
from pyro_factory.video.fetch import AcquireError
from tests.helpers import Base, pattern_video, reencode


class FakeSearch:
    platform = "youtube"

    def __init__(self, results=None, error=None):
        self.results, self.error, self.calls = results or {}, error, []

    def search(self, query, limit):
        self.calls.append((query, limit))
        if self.error:
            raise self.error
        return self.results.get(query, [])[:limit]


def cand(vid="AAAAAAAAAAA", title="Walter White Tries to Help a Fellow Shopper", channel="Breaking Bad & Beyond", dur=103, thumb=""):
    return Candidate("youtube", vid, f"https://www.youtube.com/watch?v={vid}", title, channel, dur, thumb)


class LibBase(Base):
    def setUp(self):
        super().setUp()
        self.media = self.tmp / "media"
        self.media.mkdir()
        self.meme = self.add(1)
        self.project = projects.ensure(self.conn, self.meme)["project_id"]

    def video(self, name, seed, **kw) -> Path:
        return pattern_video(self.media / f"{name}.mp4", seed, **kw)

    def downloader(self, path: Path, info=None):
        def fn(url, dest, cfg):
            out = Path(dest) / "dl.mp4"
            shutil.copy(path, out)
            return out, info or {}
        return fn


class TestAssets(LibBase):
    def test_video_import_stores_metadata_and_thumbnail(self):
        a, created = assets.import_file(self.conn, self.cfg, self.video("a", 1), "template_video")
        self.assertTrue(created)
        self.assertEqual((a["width"], a["height"], a["kind"]), (160, 90, "template_video"))
        self.assertAlmostEqual(a["duration_sec"], 4.0, delta=0.3)
        self.assertEqual(len(a["content_hash"]), 64)
        self.assertTrue(assets.abs_path(self.cfg, a).exists())
        t = assets.get(self.conn, a["thumb_asset_id"])
        self.assertEqual((t["kind"], t["parent_asset_id"]), ("thumbnail", a["asset_id"]))
        self.assertTrue(assets.thumb_path(self.conn, self.cfg, a).exists())

    def test_identical_upload_is_not_stored_twice(self):
        src = self.video("a", 1)
        a1, c1 = assets.import_file(self.conn, self.cfg, src, "background_video")
        copy = shutil.copy(src, self.media / "renamed.mp4")
        a2, c2 = assets.import_file(self.conn, self.cfg, copy, "background_video")
        self.assertEqual((c1, c2, a1["asset_id"]), (True, False, a2["asset_id"]))
        stored = [p for p in (self.tmp / "library" / "backgrounds").rglob("*") if p.is_file()]
        self.assertEqual(len(stored), 1)

    def test_same_content_may_exist_as_template_and_background(self):
        src = self.video("a", 1)
        a1, _ = assets.import_file(self.conn, self.cfg, src, "template_video")
        a2, c2 = assets.import_file(self.conn, self.cfg, src, "background_video")
        self.assertTrue(c2)
        self.assertNotEqual(a1["asset_id"], a2["asset_id"])

    def test_image_import_and_kind_detection(self):
        img = self.media / "bg.png"
        cv2.imwrite(str(img), np.full((50, 80, 3), 120, np.uint8))
        self.assertEqual(assets.kind_for(img), "background_image")
        self.assertEqual(assets.kind_for(self.video("v", 2)), "background_video")
        a, _ = assets.import_file(self.conn, self.cfg, img, "background_image")
        self.assertEqual((a["width"], a["height"], a["duration_sec"]), (80, 50, None))
        with self.assertRaises(assets.AssetError):
            assets.kind_for(self.media / "x.txt")
        with self.assertRaises(assets.AssetError):
            assets.kind_for(img, "template")

    def test_unreadable_file_is_rejected_without_leaving_rows_or_files(self):
        bad = self.media / "bad.mp4"
        bad.write_bytes(b"not a video")
        with self.assertRaises(assets.AssetError):
            assets.import_file(self.conn, self.cfg, bad, "background_video")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)
        self.assertEqual([p for p in (self.tmp / "library").rglob("*") if p.is_file()], [])

    def test_search_and_filter(self):
        assets.import_file(self.conn, self.cfg, self.video("feuer_loop", 1), "background_video")
        img = self.media / "wald.png"
        cv2.imwrite(str(img), np.full((20, 20, 3), 90, np.uint8))
        assets.import_file(self.conn, self.cfg, img, "background_image")
        self.assertEqual(len(assets.list_assets(self.conn, ("background_image", "background_video"))), 2)
        self.assertEqual([r["filename"] for r in assets.list_assets(self.conn, ("background_video",), "feuer")], ["feuer_loop.mp4"])
        self.assertEqual(assets.list_assets(self.conn, ("background_image",), "feuer"), [])

    def test_recover_removes_partial_files_and_marks_downloads_interrupted(self):
        inc = assets.root(self.cfg) / ".incoming"
        (inc / "half.part").write_bytes(b"x")
        (inc / "workdir").mkdir()
        (inc / "workdir" / "v.mp4").write_bytes(b"x")
        self.conn.execute("INSERT INTO sources(platform,platform_video_id,url,normalized_url,download_status) VALUES('youtube','x','u','n','downloading')")
        self.conn.commit()
        assets.recover(self.conn, self.cfg)
        self.assertEqual(list(inc.iterdir()), [])
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "interrupted")


class TestSearch(LibBase):
    def test_search_stores_query_candidates_and_explains_scores(self):
        fake = FakeSearch({"walter white shopper": [cand("A" * 11), cand("B" * 11, "Unrelated cooking show", "Chef", 3000)]})
        qid, rows = search.run_search(self.conn, self.cfg, self.project, "walter white shopper", fake, origin="auto")
        self.assertEqual([r["platform_video_id"] for r in rows], ["A" * 11, "B" * 11])
        self.assertGreater(rows[0]["score"], rows[1]["score"])
        self.assertIn("title/channel contains 3 of 3 query words", rows[0]["reason"])
        self.assertIn("search rank #1", rows[0]["reason"])
        self.assertEqual(self.conn.execute("SELECT origin, result_count FROM search_queries WHERE query_id=?", (qid,)).fetchone()[:], ("auto", 2))
        self.assertEqual(fake.calls[0][1], self.cfg["library"]["search_results"])

    def test_with_meme_appends_once(self):
        self.assertEqual(search.with_meme("hasbulla  recording phone"), "hasbulla recording phone meme")
        self.assertEqual(search.with_meme("Hasbulla Meme clip"), "Hasbulla Meme clip")
        self.assertEqual(search.with_meme("memes about phones"), "memes about phones")
        self.assertEqual(search.with_meme("  "), "")

    def test_extra_queries_are_merged_by_rank_without_repeats_and_explained(self):
        fake = FakeSearch({"main": [cand("A" * 11), cand("B" * 11)], "extra": [cand("B" * 11, "dup"), cand("C" * 11, "From extra")]})
        qid, rows = search.run_search(self.conn, self.cfg, self.project, "main", fake, also=("extra", "MAIN"))
        self.assertEqual([r["platform_video_id"] for r in rows], ["A" * 11, "B" * 11, "C" * 11])
        self.assertIn("found by the extra query “extra”", rows[2]["reason"])
        self.assertEqual(self.conn.execute("SELECT also_queries FROM search_queries WHERE query_id=?", (qid,)).fetchone()[0], "extra")

    def test_one_failing_extra_query_does_not_lose_the_main_results(self):
        class Flaky(FakeSearch):
            def search(self, q, limit):
                if q == "extra":
                    raise RuntimeError("blocked")
                return super().search(q, limit)
        _, rows = search.run_search(self.conn, self.cfg, self.project, "main", Flaky({"main": [cand("A" * 11)]}), also=("extra",))
        self.assertEqual(len(rows), 1)

    def test_visual_rank_orders_by_ai_match_and_a_failure_keeps_the_text_estimate(self):
        fake = FakeSearch({"q": [cand("A" * 11, "first"), cand("B" * 11, "second")]})
        img = cv2.imencode(".jpg", np.full((40, 40, 3), 90, np.uint8))[1].tobytes()
        rank = lambda frames, thumbs, cfg: [(0.1, "different scene"), (0.9, "same boy")]
        qid, rows = search.run_search(self.conn, self.cfg, self.project, "q", fake, frames=[img], fetch_thumb=lambda url: img, rank_fn=rank)
        self.assertEqual([(r["platform_video_id"], r["ai_match"], r["ai_reason"]) for r in rows], [("B" * 11, 0.9, "same boy"), ("A" * 11, 0.1, "different scene")])
        self.assertIn("compared 2 thumbnails", self.conn.execute("SELECT note FROM search_queries WHERE query_id=?", (qid,)).fetchone()[0])
        from pyro_factory.ai.client import AiError

        def broken(frames, thumbs, cfg):
            raise AiError("down")
        qid2, rows2 = search.run_search(self.conn, self.cfg, self.project, "q ", fake, frames=[img], fetch_thumb=lambda url: img, rank_fn=broken)
        self.assertEqual([r["platform_video_id"] for r in rows2], ["A" * 11, "B" * 11])           # text order, nothing lost
        self.assertIn("AI ranking failed", self.conn.execute("SELECT note FROM search_queries WHERE query_id=?", (qid2,)).fetchone()[0])

    def test_history_keeps_every_query_newest_first_and_candidates_stay_reachable(self):
        fake = FakeSearch({"q one": [cand("A" * 11)], "q two": [cand("B" * 11)]})
        q1, _ = search.run_search(self.conn, self.cfg, self.project, "q one", fake)
        q2, _ = search.run_search(self.conn, self.cfg, self.project, "  q   two ", fake)           # whitespace normalised
        hist = search.history(self.conn, self.project)
        self.assertEqual([h["query"] for h in hist], ["q two", "q one"])
        self.assertEqual(search.candidates(self.conn, q1)[0]["platform_video_id"], "A" * 11)      # old results come back
        self.assertEqual(search.candidates(self.conn, q2)[0]["platform_video_id"], "B" * 11)

    def test_failed_search_is_recorded_and_raised(self):
        with self.assertRaises(RuntimeError):
            search.run_search(self.conn, self.cfg, self.project, "x y", FakeSearch(error=RuntimeError("offline")))
        h = search.history(self.conn, self.project)[0]
        self.assertIn("offline", h["error"])
        with self.assertRaises(ValueError):
            search.run_search(self.conn, self.cfg, self.project, "   ", FakeSearch())

    def test_candidates_show_decision_and_library_state_across_searches(self):
        fake = FakeSearch({"a": [cand("A" * 11)], "b": [cand("A" * 11, "same video again")]})
        search.run_search(self.conn, self.cfg, self.project, "a", fake)
        projects.decide(self.conn, self.project, "youtube", "A" * 11, "incorrect")
        _, rows = search.run_search(self.conn, self.cfg, self.project, "b", fake)
        self.assertEqual(rows[0]["verdict"], "incorrect")                                          # the decision follows the video
        self.assertIsNone(rows[0]["source_id"])

    def test_rule_queries_use_only_what_the_analysis_knows(self):
        meme = {"references_unverified": ["possibly Hank Schrader from Breaking Bad (bald actor, stern face)"],
                "on_screen_text_ai": ["Sobald meine Eltern meine Einkaufsliste sehen"], "formats": ["reaction_clip"], "description": "A bald man reads a list"}
        qs = [q for q, _ in search.rule_queries(meme)]
        self.assertIn("Hank Schrader from Breaking Bad original scene", qs)
        self.assertTrue(any(q.startswith("Sobald meine Eltern") for q in qs))
        self.assertEqual(search.rule_queries({"references_unverified": [], "on_screen_text_ai": [], "formats": [], "description": ""}), [])

    def test_ai_queries_are_stored_as_an_estimate_and_failures_fall_back_to_rules(self):
        meme = {"references_unverified": ["possibly Hank Schrader from Breaking Bad"], "on_screen_text_ai": [], "formats": [], "description": ""}
        fake_ai = lambda m, frames, cfg: {"template_guess": "Hank stares", "confidence": 0.4, "reasoning": "r", "queries": ["hank stare breaking bad"]}
        qs = search.suggest_queries(self.conn, self.cfg, self.project, meme, [b"frame"], ai=fake_ai)
        self.assertEqual(qs[0][0], "hank stare breaking bad meme")                                  # "meme" is appended
        self.assertIn("estimate 40%", qs[0][1])
        p = projects.get(self.conn, self.project)
        self.assertEqual((p["template_guess"], p["template_confidence"]), ("Hank stares", 0.4))
        from pyro_factory.ai.client import AiError

        def broken(m, frames, cfg):
            raise AiError("down")
        qs2 = search.suggest_queries(self.conn, self.cfg, self.project, meme, [], ai=broken)
        self.assertTrue(qs2 and all("AI query" not in why for _q, why in qs2))


class TestDuplicatesAndAcquisition(LibBase):
    def add_source(self, c=None, seed=1, **kw):
        c = c or cand()
        return sources.add_to_library(self.conn, self.cfg, self.project, c, download_fn=self.downloader(self.video(f"s{seed}", seed)), **kw)

    def test_url_variants_normalise_to_one_video(self):
        n = sources.normalize_source_url
        want = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        for u in ("https://youtu.be/dQw4w9WgXcQ?t=5", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1", "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
                  "https://www.youtube.com/shorts/dQw4w9WgXcQ", "https://www.youtube.com/embed/dQw4w9WgXcQ"):
            self.assertEqual(n("youtube", u), want, u)

    def test_new_source_is_downloaded_stored_fingerprinted_and_linked(self):
        r = self.add_source()
        self.assertEqual(r.status, "added")
        s = self.conn.execute("SELECT * FROM sources WHERE source_id=?", (r.source_id,)).fetchone()
        self.assertEqual((s["download_status"], s["platform_video_id"], s["title"]), ("done", "AAAAAAAAAAA", cand().title))
        self.assertTrue(s["downloaded_at"] and len(json.loads(s["fingerprint_json"])) == self.cfg["library"]["frames"])
        self.assertTrue(sources.source_file(self.conn, self.cfg, r.source_id).exists())
        p = projects.get(self.conn, self.project)
        self.assertEqual((p["source_id"], p["review_status"]), (r.source_id, "source_selected"))
        self.assertEqual(projects.decisions(self.conn, self.project)[("youtube", "AAAAAAAAAAA")], "selected")
        self.assertEqual(list((self.tmp / "library" / ".incoming").iterdir()), [])                 # private work folder is gone

    def test_duplicate_by_platform_id(self):
        self.add_source()
        r = self.add_source(cand(title="different title now", channel="other"))                    # same ID
        self.assertEqual(r.status, "duplicate")
        self.assertIn("same platform video ID", r.check.reasons)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 1)

    def test_duplicate_by_normalised_url_with_another_id_field(self):
        self.add_source()
        other = Candidate("youtube", "", "https://youtu.be/AAAAAAAAAAA?t=3", "x", "y")             # no ID given, only a short link
        r = sources.add_to_library(self.conn, self.cfg, self.project, other, download_fn=self.downloader(self.video("z", 9)))
        self.assertEqual(r.status, "duplicate")
        self.assertIn("same normalised URL", r.check.reasons)

    def test_duplicate_explains_existing_associations(self):
        self.add_source()
        other_project = projects.ensure(self.conn, self.add(2))["project_id"]
        r = sources.add_to_library(self.conn, self.cfg, other_project, cand(), download_fn=self.downloader(self.video("q", 5)))
        self.assertEqual(r.status, "duplicate")
        self.assertTrue(any("template of 1 Pyro meme project" in x for x in r.check.reasons))
        sources.link_source(self.conn, other_project, r.source_id)                                 # "use the existing entry"
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM projects WHERE source_id=?", (r.source_id,)).fetchone()[0], 2)

    def test_similar_thumbnail_warns_before_any_download_and_can_be_accepted(self):
        img = np.random.RandomState(3).randint(0, 255, (90, 160, 3), np.uint8)
        jpg = lambda im: cv2.imencode(".jpg", im)[1].tobytes()
        self.add_source(cand(thumb="http://t/1"), seed=1, fetch_thumb=lambda u: jpg(img))
        calls = []
        dl = lambda url, dest, cfg: calls.append(url) or (_ for _ in ()).throw(AssertionError("must not download before the user decides"))
        c2 = cand("BBBBBBBBBBB", "A re-upload with another title", "Someone else", thumb="http://t/2")
        r = sources.add_to_library(self.conn, self.cfg, self.project, c2, download_fn=dl, fetch_thumb=lambda u: jpg(cv2.GaussianBlur(img, (3, 3), 0)))
        self.assertEqual(r.status, "similar")
        self.assertEqual(calls, [])
        self.assertTrue(any("similar thumbnail" in x for x in r.check.reasons))
        r2 = sources.add_to_library(self.conn, self.cfg, self.project, c2, download_fn=self.downloader(self.video("s2", 2)),
                                    fetch_thumb=lambda u: jpg(img), accept_similar=True)
        self.assertEqual(r2.status, "added")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 2)         # two different entries, not merged

    def test_same_title_and_channel_is_a_similar_warning(self):
        self.add_source()
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand("CCCCCCCCCCC"), download_fn=self.downloader(self.video("x", 7)))
        self.assertEqual(r.status, "similar")
        self.assertTrue(any("same title and channel" in x for x in r.check.reasons))

    def test_similar_video_content_is_caught_after_download_and_nothing_is_stored(self):
        base = self.video("orig", 1)
        self.add_source(seed=1)
        reup = reencode(base, self.media / "reup.mp4")
        c2 = cand("DDDDDDDDDDD", "Totally different title", "Other channel")
        r = sources.add_to_library(self.conn, self.cfg, self.project, c2, download_fn=self.downloader(reup))
        self.assertEqual(r.status, "similar")
        self.assertTrue(any("sampled frames are visually near-identical" in x for x in r.check.reasons))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 1)         # no half-created second entry
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets WHERE kind='template_video'").fetchone()[0], 1)
        r2 = sources.add_to_library(self.conn, self.cfg, self.project, c2, download_fn=self.downloader(reup), accept_similar=True)
        self.assertEqual(r2.status, "added")

    def test_different_video_is_not_flagged(self):
        self.add_source(seed=1)
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand("EEEEEEEEEEE", "Other", "Other"),
                                   download_fn=self.downloader(self.video("different", 99)))
        self.assertEqual(r.status, "added")

    def test_download_refused_keeps_the_link_and_can_be_retried(self):
        def refuse(url, dest, cfg):
            raise AcquireError("HTTP Error 403: Forbidden")
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand(), download_fn=refuse)
        self.assertEqual((r.status, r.error), ("link_only", "HTTP Error 403: Forbidden"))
        s = self.conn.execute("SELECT * FROM sources").fetchone()
        self.assertEqual((s["download_status"], s["file_asset_id"], s["download_error"]), ("link_only", None, "HTTP Error 403: Forbidden"))
        self.assertEqual(projects.get(self.conn, self.project)["source_id"], s["source_id"])         # research kept
        self.assertIsNone(sources.source_file(self.conn, self.cfg, s["source_id"]))
        r2 = sources.retry_download(self.conn, self.cfg, s["source_id"], self.downloader(self.video("ok", 4)))
        self.assertEqual(r2.status, "added")
        self.assertTrue(sources.source_file(self.conn, self.cfg, s["source_id"]).exists())
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "done")

    def test_unexpected_error_marks_failed_and_cleans_up(self):
        def boom(url, dest, cfg):
            (Path(dest) / "partial.mp4").write_bytes(b"x")
            raise OSError("disk full")
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand(), download_fn=boom)
        self.assertEqual(r.status, "failed")
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "failed")
        self.assertEqual(list((self.tmp / "library" / ".incoming").iterdir()), [])

    def test_interruption_marks_source_interrupted_and_leaves_no_files(self):
        def interrupted(url, dest, cfg):
            (Path(dest) / "partial.mp4").write_bytes(b"x")
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            sources.add_to_library(self.conn, self.cfg, self.project, cand(), download_fn=interrupted)
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "interrupted")
        self.assertEqual(list((self.tmp / "library" / ".incoming").iterdir()), [])
        # and after a hard kill (status still 'downloading') recovery fixes the state
        self.conn.execute("UPDATE sources SET download_status='downloading'")
        self.conn.commit()
        assets.recover(self.conn, self.cfg)
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "interrupted")

    def test_unreadable_download_is_not_added_to_the_library(self):
        def junk(url, dest, cfg):
            p = Path(dest) / "x.mp4"
            p.write_bytes(b"not a video")
            return p, {}
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand(), download_fn=junk)
        self.assertEqual(r.status, "failed")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)


def fake_mask(bgr, model="fast"):
    """Stands in for rembg (no model download in tests): keep a centred block."""
    m = np.zeros(bgr.shape[:2], np.uint8)
    h, w = m.shape
    m[h // 4:3 * h // 4, w // 4:3 * w // 4] = 255
    return m


class TestPreparedTemplates(LibBase):
    def setUp(self):
        super().setUp()
        self.src = self.video("orig", 11, seconds=6.0)                # 6 s, 10 fps

    def stage(self, **kw):
        return sources.stage(self.conn, self.cfg, self.project, cand(), download_fn=self.downloader(self.src), **kw)

    def test_nothing_is_in_the_library_until_the_template_is_saved_and_cancelling_removes_the_download(self):
        staged = self.stage()
        self.assertIsInstance(staged, sources.Staged)
        self.assertTrue(staged.path.exists())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)
        sources.discard(staged)
        self.assertEqual(list((self.tmp / "library" / ".incoming").iterdir()), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 0)

    def test_only_the_chosen_section_is_persisted(self):
        staged = self.stage()
        seen = []
        r = sources.commit(self.conn, self.cfg, staged, sources.Prepared(1.0, 3.0), lambda what, f: seen.append(what))
        self.assertEqual(r.status, "added")
        row = self.conn.execute("SELECT * FROM sources").fetchone()
        self.assertEqual((row["section_start"], row["section_end"]), (1.0, 3.0))
        self.assertIn("#t=1.0-3.0", row["normalized_url"])
        asset = assets.get(self.conn, row["file_asset_id"])
        self.assertAlmostEqual(asset["duration_sec"], 2.0, delta=0.25)                         # the stored file is the cut, not the 6 s original
        self.assertIn("[1.0-3.0s]", asset["filename"])
        self.assertIn("Cutting the section", seen)
        self.assertEqual(list((self.tmp / "library" / ".incoming").iterdir()), [])
        self.assertEqual(projects.get(self.conn, self.project)["source_id"], row["source_id"])

    def test_the_whole_video_is_kept_as_is_when_no_real_section_is_chosen(self):
        staged = self.stage()
        sources.commit(self.conn, self.cfg, staged, sources.Prepared(0.0, 6.0))
        row = self.conn.execute("SELECT * FROM sources").fetchone()
        self.assertEqual((row["section_start"], row["section_end"]), (None, None))
        self.assertNotIn("#t=", row["normalized_url"])

    def test_another_section_of_the_same_video_is_allowed_but_not_the_same_section_twice(self):
        sources.commit(self.conn, self.cfg, self.stage(), sources.Prepared(0.0, 2.0))
        again = self.stage()                                                                    # the same video again: a duplicate ...
        self.assertIsInstance(again, sources.AddResult)
        self.assertEqual(again.status, "duplicate")
        part = self.stage(new_section=True)                                                     # ... unless another section is wanted
        self.assertIsInstance(part, sources.Staged)
        r = sources.commit(self.conn, self.cfg, part, sources.Prepared(3.0, 5.0))
        self.assertEqual(r.status, "added")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 2)
        dup = sources.commit(self.conn, self.cfg, self.stage(new_section=True), sources.Prepared(0.0, 2.0))
        self.assertEqual(dup.status, "failed")
        self.assertIn("already in the library", dup.error)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 2)

    def test_background_removal_runs_before_saving_and_is_stored_with_the_template(self):
        staged = self.stage()
        calls = []
        with mock.patch("pyro_factory.library.cutout.mask_frame", side_effect=fake_mask), mock.patch("pyro_factory.library.cutout.unavailable", return_value=""):
            r = sources.commit(self.conn, self.cfg, staged, sources.Prepared(1.0, 4.0, True), lambda what, f: calls.append(what))
        self.assertEqual(r.status, "added")
        row = self.conn.execute("SELECT * FROM sources").fetchone()
        mask = sources.cutout_file(self.conn, self.cfg, row["source_id"])
        self.assertIsNotNone(mask)
        cap = cv2.VideoCapture(str(mask))
        n, fps = cap.get(cv2.CAP_PROP_FRAME_COUNT), cap.get(cv2.CAP_PROP_FPS)
        self.assertAlmostEqual(n / fps, 3.0, delta=0.5)                                         # the mask is as long as the stored (cut) template
        ok, frame = cap.read()
        self.assertTrue(ok)
        self.assertGreater(int(frame[frame.shape[0] // 2, frame.shape[1] // 2, 0]), 200)         # the kept block is white,
        self.assertLess(int(frame[2, 2, 0]), 50)                                                 # the removed corner black
        self.assertTrue(any("Removing the background" in c for c in calls))
        self.assertEqual(assets.get(self.conn, row["cutout_asset_id"])["kind"], "cutout_mask")

    def test_background_removal_can_be_cancelled_and_leaves_nothing_behind(self):
        import threading
        from pyro_factory.library import cutout
        stop = threading.Event()
        stop.set()
        with mock.patch("pyro_factory.library.cutout.mask_frame", side_effect=fake_mask), mock.patch("pyro_factory.library.cutout.unavailable", return_value=""):
            with self.assertRaises(cutout.CutoutError):
                cutout.make_mask(self.src, self.tmp / "m" / "mask.mp4", cancel=stop)
        self.assertEqual(list((self.tmp / "m").iterdir()), [])

    def test_a_cut_out_can_be_added_later_to_a_template_that_is_already_in_the_library(self):
        sources.commit(self.conn, self.cfg, self.stage(), sources.Prepared())
        sid = self.conn.execute("SELECT source_id FROM sources").fetchone()[0]
        self.assertIsNone(sources.cutout_file(self.conn, self.cfg, sid))
        with mock.patch("pyro_factory.library.cutout.mask_frame", side_effect=fake_mask), mock.patch("pyro_factory.library.cutout.unavailable", return_value=""):
            aid = sources.add_cutout(self.conn, self.cfg, sid, "better")
        self.assertEqual(sources.cutout_file(self.conn, self.cfg, sid), assets.abs_path(self.cfg, assets.get(self.conn, aid)))
        self.assertEqual(self.conn.execute("SELECT cutout_model FROM sources").fetchone()[0], "better")

    def test_add_to_library_in_one_go_still_works_without_preparing(self):
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand(), download_fn=self.downloader(self.src))
        self.assertEqual(r.status, "added")
        self.assertEqual(self.conn.execute("SELECT section_start FROM sources").fetchone()[0], None)


class TestAudioAssets(LibBase):
    def test_audio_is_a_library_asset_with_its_length_and_is_stored_once(self):
        import subprocess
        from pyro_factory.video.fetch import ffmpeg_exe
        song = self.media / "song.wav"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=500:duration=2", str(song)], check=True)
        a, created = assets.import_file(self.conn, self.cfg, song, assets.kind_for(song, "audio"))
        self.assertEqual((a["kind"], created), ("audio", True))
        self.assertAlmostEqual(a["duration_sec"], 2.0, delta=0.2)
        self.assertEqual(assets.import_file(self.conn, self.cfg, shutil.copy(song, self.media / "copy.wav"), "audio")[1], False)
        with self.assertRaises(assets.AssetError):
            assets.kind_for(self.media / "picture.png", "audio")
        junk = self.media / "junk.mp3"
        junk.write_bytes(b"not audio at all")
        with self.assertRaises(assets.AssetError):
            assets.import_file(self.conn, self.cfg, junk, "audio")
        self.assertEqual([r["asset_id"] for r in assets.list_assets(self.conn, ("audio",))], [a["asset_id"]])
        self.assertTrue(projects.set_music(self.conn, self.project, a["asset_id"]) is None)
        with self.assertRaises(ValueError):
            projects.set_music(self.conn, self.project, 999)


class TestProjects(LibBase):
    def test_ensure_is_idempotent_and_one_per_meme(self):
        a = projects.ensure(self.conn, self.meme)
        b = projects.ensure(self.conn, self.meme)
        self.assertEqual(a["project_id"], b["project_id"])
        self.assertEqual(a["review_status"], "new")

    def test_decisions_replace_each_other_and_only_one_is_selected(self):
        projects.decide(self.conn, self.project, "youtube", "A" * 11, "uncertain")
        projects.decide(self.conn, self.project, "youtube", "A" * 11, "incorrect")
        projects.decide(self.conn, self.project, "youtube", "B" * 11, "selected")
        projects.decide(self.conn, self.project, "youtube", "C" * 11, "selected")
        d = projects.decisions(self.conn, self.project)
        self.assertEqual((d[("youtube", "A" * 11)], d[("youtube", "B" * 11)], d[("youtube", "C" * 11)]), ("incorrect", "uncertain", "selected"))
        self.assertEqual(projects.get(self.conn, self.project)["review_status"], "researching")
        with self.assertRaises(ValueError):
            projects.decide(self.conn, self.project, "youtube", "A" * 11, "maybe")

    def test_clicking_a_decision_again_takes_it_back_and_unlinks_the_source(self):
        projects.decide(self.conn, self.project, "youtube", "A" * 11, "uncertain")
        projects.clear_decision(self.conn, self.project, "youtube", "A" * 11)
        self.assertEqual(projects.decisions(self.conn, self.project), {})
        res = sources.add_to_library(self.conn, self.cfg, self.project, cand("B" * 11), download_fn=self.downloader(self.video("s1", 1)))
        self.assertEqual(res.status, "added")
        self.assertIsNotNone(projects.get(self.conn, self.project)["source_id"])
        projects.clear_decision(self.conn, self.project, "youtube", "B" * 11)
        p = projects.get(self.conn, self.project)
        self.assertEqual((p["source_id"], p["review_status"]), (None, "researching"))
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "done")      # the library entry stays

    def test_uncertain_never_becomes_the_project_source(self):
        projects.decide(self.conn, self.project, "youtube", "A" * 11, "uncertain")
        p = projects.get(self.conn, self.project)
        self.assertIsNone(p["source_id"])
        self.assertNotEqual(p["review_status"], "source_selected")

    def test_no_source_found_is_explicit_and_keeps_history(self):
        search.run_search(self.conn, self.cfg, self.project, "abc", FakeSearch({"abc": [cand()]}))
        projects.no_source_found(self.conn, self.project, "searched 3 queries")
        p = projects.get(self.conn, self.project)
        self.assertEqual((p["review_status"], p["notes"]), ("no_source", "searched 3 queries"))
        self.assertEqual(len(search.history(self.conn, self.project)), 1)

    def test_layers_keep_original_text_apart_from_corrections(self):
        overlay = [{"from": 0.0, "to": 3.0, "text": "Wie ich nach der Einkaufstour", "source": "ai", "box": (0.1, 0.2, 0.8, 0.1)},
                   {"from": None, "to": None, "text": "ne", "source": "ai", "box": None}]
        self.assertEqual(projects.seed_layers(self.conn, self.project, overlay), 2)
        self.assertEqual(projects.seed_layers(self.conn, self.project, overlay), 0)                  # never re-seeded
        l0 = projects.layers(self.conn, self.project)[0]
        self.assertEqual((l0["x"], l0["w"]), (0.1, 0.8))
        projects.correct_layer(self.conn, l0["layer_id"], "  Wie ich nach der   Einkaufstour  mein Feuerwerk filme ")
        projects.seed_layers(self.conn, self.project, [{"text": "overwritten?", "from": 0, "to": 1}])
        l0 = projects.layers(self.conn, self.project)[0]
        self.assertEqual((l0["original_text"], l0["text"]), ("Wie ich nach der Einkaufstour", "Wie ich nach der Einkaufstour mein Feuerwerk filme"))
        self.assertTrue(l0["edited_at"])
        with self.assertRaises(ValueError):
            projects.correct_layer(self.conn, l0["layer_id"], "   ")
        projects.reset_layer(self.conn, l0["layer_id"])
        self.assertEqual(projects.layers(self.conn, self.project)[0]["text"], "Wie ich nach der Einkaufstour")

    def test_raw_ocr_data_is_never_modified_by_corrections(self):
        self.conn.execute("INSERT INTO ocr_observations(video_id,start_ts,end_ts,text,kind) VALUES(?,?,?,?,?)", (self.meme, 0, 2, "Wie ich", "caption"))
        self.conn.commit()
        projects.seed_layers(self.conn, self.project, [{"text": "Wie ich", "from": 0, "to": 2}])
        projects.correct_layer(self.conn, projects.layers(self.conn, self.project)[0]["layer_id"], "Wie ich es mache")
        self.assertEqual(self.conn.execute("SELECT text FROM ocr_observations").fetchone()[0], "Wie ich")

    def test_greenscreen_and_background_persist_across_reconnect(self):
        a, _ = assets.import_file(self.conn, self.cfg, self.video("bg", 3), "background_video")
        projects.set_greenscreen(self.conn, self.project, True, suggested=0.41)
        projects.assign_background(self.conn, self.project, a["asset_id"])
        self.conn.close()
        self.conn = db.connect(self.tmp / "t.db")
        p = projects.get(self.conn, self.project)
        self.assertEqual((p["greenscreen"], p["greenscreen_suggested"], p["background_asset_id"]), (1, 0.41, a["asset_id"]))
        self.assertTrue(p["background_assigned_at"])
        self.assertEqual(projects.overview(self.conn)[self.meme]["background"], a["asset_id"])

    def test_greenscreen_undecided_is_distinct_from_no_and_turning_off_removes_background(self):
        self.assertIsNone(projects.get(self.conn, self.project)["greenscreen"])
        a, _ = assets.import_file(self.conn, self.cfg, self.video("bg", 3), "background_video")
        projects.set_greenscreen(self.conn, self.project, True)
        projects.assign_background(self.conn, self.project, a["asset_id"])
        projects.set_greenscreen(self.conn, self.project, False)
        p = projects.get(self.conn, self.project)
        self.assertEqual((p["greenscreen"], p["background_asset_id"], p["background_assigned_at"]), (0, None, None))

    def test_background_can_be_changed_removed_and_must_be_a_background(self):
        a, _ = assets.import_file(self.conn, self.cfg, self.video("b1", 3), "background_video")
        b, _ = assets.import_file(self.conn, self.cfg, self.video("b2", 4), "background_video")
        t, _ = assets.import_file(self.conn, self.cfg, self.video("t1", 5), "template_video")
        projects.assign_background(self.conn, self.project, a["asset_id"])
        projects.assign_background(self.conn, self.project, b["asset_id"])
        self.assertEqual(projects.get(self.conn, self.project)["background_asset_id"], b["asset_id"])
        with self.assertRaises(ValueError):
            projects.assign_background(self.conn, self.project, t["asset_id"])
        projects.assign_background(self.conn, self.project, None)
        self.assertIsNone(projects.get(self.conn, self.project)["background_asset_id"])

    def test_one_background_and_one_template_serve_many_projects(self):
        a, _ = assets.import_file(self.conn, self.cfg, self.video("bg", 3), "background_video")
        p2 = projects.ensure(self.conn, self.add(2))["project_id"]
        for p in (self.project, p2):
            projects.assign_background(self.conn, p, a["asset_id"])
        self.assertEqual(assets.usage(self.conn, a["asset_id"]), 2)
        r = sources.add_to_library(self.conn, self.cfg, self.project, cand(), download_fn=self.downloader(self.video("t", 8)))
        sources.link_source(self.conn, p2, r.source_id)
        self.assertEqual(self.conn.execute("SELECT COUNT(DISTINCT source_id) FROM projects WHERE source_id IS NOT NULL").fetchone()[0], 1)

    def test_status_values_are_validated(self):
        projects.set_status(self.conn, self.project, "ready")
        self.assertEqual(projects.get(self.conn, self.project)["review_status"], "ready")
        with self.assertRaises(ValueError):
            projects.set_status(self.conn, self.project, "finished-ish")


class TestGreenscreenSuggestion(LibBase):
    def test_green_video_is_suggested_and_plain_video_is_not(self):
        yes, frac = greenscreen.suggest(self.video("g", 1, green=0.6))
        no, frac2 = greenscreen.suggest(self.video("n", 2))
        self.assertTrue(yes)
        self.assertGreater(frac, 0.4)
        self.assertFalse(no)
        self.assertLess(frac2, self.cfg["library"]["greenscreen_min_fraction"])   # random colour blocks contain some green by chance


class TestMigrationToV4(unittest.TestCase):
    def test_v3_database_keeps_its_data_and_gains_the_studio_tables(self):
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="pyro_mig_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        conn = db.connect(tmp / "t.db")
        conn.execute("INSERT INTO memes(id,source_key,source_video_id,platform,url,normalized_url,corpus,created_at,updated_at) "
                     "VALUES('tt_1','tiktok:1','1','tiktok','u','n1','pyro_de','t','t')")
        for t in ("assets", "sources", "projects", "search_queries", "search_candidates", "source_decisions", "overlay_layers", "duplicate_checks"):
            conn.execute(f"DROP TABLE {t}")
        conn.execute("PRAGMA user_version=3")
        conn.commit()
        conn.close()
        conn = db.connect(tmp / "t.db")
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0], 1)
        projects.ensure(conn, "tt_1")
        self.assertTrue(any(p.name == f"t.db.pre-v{db.SCHEMA_VERSION}.bak" for p in tmp.iterdir()))
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue({"ux_assets_hash", "ux_sources_section", "ux_decisions", "ux_layers"} <= names)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO projects(meme_id) VALUES('tt_1')")
        conn.close()


if __name__ == "__main__":
    unittest.main()
