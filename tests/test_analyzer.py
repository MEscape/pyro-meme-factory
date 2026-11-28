"""Analyzer: pipeline, AI triage rejection, cache, cleanup, interruption, duplicates. SYNTHETIC videos + fake AI."""

import json
import sqlite3
import unittest
from pathlib import Path

from pyro_factory.analyzer import Analyzer
from pyro_factory.review.labels import find_video
from pyro_factory.video.fetch import AcquireError, Workspace, work_root
from tests.helpers import Base, fake_triage
from pyro_factory.util import normalize_url


class TestPipeline(Base):
    def test_full_pipeline_stores_derived_data_only_and_cleans_up(self):
        vid = self.add(1)
        res = self.analyzer().analyze(vid)
        self.assertEqual(res.status, "ok", res.error)
        self.assertEqual(self.leftovers(), [])
        va = self.conn.execute("SELECT * FROM video_analysis WHERE video_id=?", (vid,)).fetchone()
        self.assertEqual((va["status"], va["ai_status"], va["triage_verdict"]), ("ok", "ok", "yes"))
        obs = self.conn.execute("SELECT * FROM ocr_observations WHERE video_id=? ORDER BY start_ts", (vid,)).fetchall()
        self.assertGreaterEqual(len(obs), 2)
        self.assertTrue(all(o["end_ts"] >= o["start_ts"] and o["confidence"] > 0.5 for o in obs))
        m = self.conn.execute("SELECT * FROM memes WHERE id=?", (vid,)).fetchone()
        self.assertEqual(m["analysis_status"], "done")
        comps = json.loads(m["score_components_json"])
        self.assertIsNotNone(comps["visual"]["value"])
        self.assertIn("topic_gate", comps["_meta"])
        for p in self.tmp.rglob("*"):                                       # no media file anywhere we control
            self.assertNotIn(p.suffix.lower(), (".mp4", ".webm", ".mkv", ".jpg", ".jpeg"), p)
        for row in self.conn.execute("SELECT * FROM video_analysis"):       # no blobs in the DB
            self.assertTrue(all(not isinstance(v, bytes) for v in tuple(row)))

    def test_ai_corrected_text_replaces_raw_ocr_for_classification_and_storage(self):
        vid = self.add(2)
        self.analyzer().analyze(vid)
        m = self.conn.execute("SELECT overlay_text FROM memes WHERE id=?", (vid,)).fetchone()
        self.assertIn("Wenn der Pyro Post bekommt", m[0])

    def test_works_without_ai(self):
        vid = self.add(3)
        a = Analyzer(self.conn, {**self.cfg, "ai": {**self.cfg["ai"], "enabled": False}}, fetcher=self.copy_fetcher())
        self.assertFalse(a.ai_on)
        self.assertEqual(a.analyze(vid).status, "ok")
        self.assertEqual(self.conn.execute("SELECT ai_status FROM video_analysis WHERE video_id=?", (vid,)).fetchone()[0], "disabled")

    def test_cache_skips_second_run_force_reruns_failed_ai_is_retried(self):
        vid = self.add(4)
        calls = []

        def fetch(url, d):
            calls.append(url)
            return self.copy_fetcher()(url, d)
        a = self.analyzer(fetcher=fetch)
        a.analyze(vid)
        self.assertTrue(a.analyze(vid).cached)
        self.assertEqual(len(calls), 1)
        a.analyze(vid, force=True)
        self.assertEqual(len(calls), 2)
        with self.conn:
            self.conn.execute("UPDATE video_analysis SET ai_status='failed' WHERE video_id=?", (vid,))
        a.analyze(vid)
        self.assertEqual(len(calls), 3)


class TestStale(Base):
    def test_stale_reanalysis_only_when_settings_changed(self):
        vid = self.add(5)
        self.analyzer().analyze(vid)
        self.assertEqual(self.analyzer().analyze_pending(10, stale=True), [])           # same settings: nothing stale
        self.cfg["ai"]["triage"]["frames"] = 5                                          # settings change -> different cache key
        self.assertEqual([r.status for r in self.analyzer().analyze_pending(10, stale=True)], ["ok"])


class TestTriage(Base):
    def test_confident_no_discards_early_keeps_row_and_skips_ocr_and_analysis(self):
        vid = self.add(10, caption="Feuerwerk Show Finale #feuerwerk #pyro")

        class NoOcr:
            def read(self, p):
                raise AssertionError("OCR must not run for a triage-rejected video")

        def no_analysis(*a, **k):
            raise AssertionError("full AI analysis must not run for a triage-rejected video")
        r = self.analyzer(triage_fn=fake_triage("no", 0.93, "footage", "ordinary show recording"), ocr_engine=NoOcr(), analyze_fn=no_analysis).analyze(vid)
        self.assertEqual(r.status, "rejected")
        m = self.conn.execute("SELECT analysis_status, meme_class, curation, relevance_score FROM memes WHERE id=?", (vid,)).fetchone()
        self.assertEqual((m["analysis_status"], m["meme_class"], m["curation"]), ("rejected", "normal_footage", "low"))
        self.assertLessEqual(m["relevance_score"], 20)
        va = self.conn.execute("SELECT status, triage_json, description FROM video_analysis WHERE video_id=?", (vid,)).fetchone()
        self.assertEqual(va["status"], "rejected")
        self.assertIn("ordinary show recording", va["triage_json"])
        self.assertEqual(self.leftovers(), [])

    def test_triage_no_is_overruled_when_metadata_signals_a_meme(self):
        # real case: the AI misread a wall of firework packaging; #MemeCut + #Meme from the creator must not be discarded on that alone
        vid = self.add(11)                                       # default caption has #Meme #MemeCut
        r = self.analyzer(triage_fn=fake_triage("no", 0.95, "unrelated", "looks like DVD shelves")).analyze(vid)
        self.assertEqual(r.status, "ok")
        self.assertTrue(any("analysing anyway" in n for n in r.notes))
        tri = self.conn.execute("SELECT triage_json FROM video_analysis WHERE video_id=?", (vid,)).fetchone()[0]
        self.assertTrue(json.loads(tri)["overruled"])

    def test_low_confidence_no_and_maybe_continue(self):
        for i, tri in enumerate((fake_triage("no", 0.5), fake_triage("maybe", 0.9), fake_triage("yes", 0.99)), start=20):
            vid = self.add(i)
            self.assertEqual(self.analyzer(triage_fn=tri).analyze(vid).status, "ok")

    def test_skip_triage_flag_overrides_rejection(self):
        vid = self.add(30, caption="Feuerwerk Show Finale #feuerwerk #pyro")
        a = self.analyzer(triage_fn=fake_triage("no", 0.99, "footage"))
        self.assertEqual(a.analyze(vid).status, "rejected")
        a.skip_triage = True
        self.assertEqual(a.analyze(vid, force=True).status, "ok")

    def test_triage_failure_does_not_block_analysis(self):
        from pyro_factory.ai.client import AiError

        def boom(*a, **k):
            raise AiError("HTTP 500")
        r = self.analyzer(triage_fn=boom).analyze(self.add(31))
        self.assertEqual(r.status, "ok")
        self.assertTrue(any("triage failed" in n for n in r.notes))

    def test_analysis_budget_and_failed_ai_are_recorded_not_fatal(self):
        from pyro_factory.ai.client import AiError

        def boom(*a, **k):
            raise AiError("truncated")
        vid = self.add(32)
        self.assertEqual(self.analyzer(analyze_fn=boom).analyze(vid).status, "ok")
        self.assertEqual(self.conn.execute("SELECT ai_status FROM video_analysis WHERE video_id=?", (vid,)).fetchone()[0], "failed")


class TestCleanupAndInterruption(Base):
    def test_download_failure_recorded_and_clean(self):
        vid = self.add(40)

        def bad(url, d):
            (Path(d) / "partial.mp4").write_bytes(b"xx")
            raise AcquireError("private video")
        self.assertEqual(self.analyzer(fetcher=bad).analyze(vid).status, "failed")
        self.assertEqual(self.leftovers(), [])
        row = self.conn.execute("SELECT status, error FROM video_analysis WHERE video_id=?", (vid,)).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertIn("private video", row["error"])

    def test_failed_downloads_are_retried_three_times_then_left_alone(self):
        vid = self.add(45)
        calls = []

        def flaky(url, d):
            calls.append(1)
            raise AcquireError("HTTP Error 403")
        a = self.analyzer(fetcher=flaky)
        for _ in range(5):
            a.analyze_pending(5)
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.analyzer().analyze(vid).status, "ok")                # a direct request still works

    def test_corrupt_video_fails_soft_and_clean(self):
        def junk(url, d):
            p = Path(d) / "x.mp4"
            p.write_bytes(b"not a video at all")
            return p, {}
        self.assertEqual(self.analyzer(fetcher=junk).analyze(self.add(41)).status, "failed")
        self.assertEqual(self.leftovers(), [])

    def test_exception_mid_processing_cleans_up(self):
        class Boom:
            def read(self, p):
                raise RuntimeError("ocr exploded")
        r = self.analyzer(ocr_engine=Boom()).analyze(self.add(42))
        self.assertEqual(r.status, "failed")
        self.assertIn("ocr exploded", r.error)
        self.assertEqual(self.leftovers(), [])

    def test_keyboard_interrupt_cleans_up_and_is_retried(self):
        vid = self.add(43)

        class Ctrl:
            def read(self, p):
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.analyzer(ocr_engine=Ctrl()).analyze(vid)
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.conn.execute("SELECT analysis_status FROM memes WHERE id=?", (vid,)).fetchone()[0], "interrupted")
        self.assertEqual([x.status for x in self.analyzer().analyze_pending(5)], ["ok"])

    def test_crash_recovery_marks_running_as_interrupted_and_sweeps_stale_dirs(self):
        vid = self.add(44)
        with self.conn:
            self.conn.execute("INSERT INTO video_analysis(video_id,status) VALUES(?, 'running')", (vid,))
            self.conn.execute("UPDATE memes SET analysis_status='running' WHERE id=?", (vid,))
        stale = work_root(self.cfg) / "pyro_deadbeef"                        # as left by a SIGKILL
        stale.mkdir()
        (stale / "frame.jpg").write_bytes(b"x")
        a = self.analyzer()
        self.assertEqual(a.recovered, 1)
        self.assertFalse(stale.exists())
        self.assertEqual(self.conn.execute("SELECT analysis_status FROM memes WHERE id=?", (vid,)).fetchone()[0], "interrupted")

    def test_workspace_cleans_on_exception(self):
        try:
            with Workspace(self.cfg) as ws:
                p = ws.path
                (p / "a.mp4").write_bytes(b"1")
                raise ValueError
        except ValueError:
            pass
        self.assertFalse(p.exists())


class TestReuploadAndDuplicates(Base):
    def test_reupload_link_across_video_ids(self):
        a, b, c = self.add(50), self.add(51, user="fake_other"), self.add(52, user="fake_third")
        an = self.analyzer()
        an.analyze(a)
        an.analyze(b)
        an.fetcher = self.copy_fetcher("other")
        an.analyze(c)
        links = {(r["video_id"], r["other_id"]) for r in self.conn.execute("SELECT video_id, other_id FROM reupload_links")}
        self.assertIn((b, a), links)
        self.assertNotIn((c, a), links)

    def test_same_id_and_same_normalized_url_not_added_twice(self):
        from tests.helpers import raw
        self.add(60)
        e = self.eng.ingest([raw(60)], "hashtag", "tag:1")
        self.assertEqual((e.new, e.dup), (0, 1))
        r = raw(61)
        r["url"] = "https://www.tiktok.com/@fake_meme_a/video/60?is_from_webapp=1&sender_device=pc"      # other id, same URL
        e2 = self.eng.ingest([r], "hashtag", "tag:2")
        self.assertEqual((e2.new, e2.dup), (0, 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE corpus='pyro_de'").fetchone()[0], 1)

    def test_unique_index_blocks_direct_duplicate_insert(self):
        self.add(62)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT INTO memes(id,source_key,source_video_id,platform,url,normalized_url,corpus,created_at,updated_at) "
                              "VALUES('x','tiktok:zzz','zzz','tiktok','u','https://www.tiktok.com/@fake_meme_a/video/62','pyro_de','t','t')")

    def test_normalize_url_and_find_video(self):
        self.assertEqual(normalize_url("https://tiktok.com/@Foo/video/55?lang=de#x"), "https://www.tiktok.com/@foo/video/55")
        v = self.add(63)
        for k in ("tt_63", "63", "https://www.tiktok.com/@fake_meme_a/video/63?x=1"):
            self.assertEqual(find_video(self.conn, k)["id"], v)


if __name__ == "__main__":
    unittest.main()
