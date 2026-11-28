"""Offline tests. All videos/creators below are SYNTHETIC fixtures served by FakeConnector
(clearly fake names like fake_meme_a). They test the logic, NOT real TikTok behaviour."""

import json
import random
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from pyro_factory import db
from pyro_factory.cli import main as cli
from pyro_factory.config import load_config
from pyro_factory.discovery.connector import BaseConnector, ConnectorError, NotSupported, parse_item
from pyro_factory.discovery.engine import Engine, allocate
from pyro_factory.review import report
from pyro_factory.scoring.classifier import classify
from pyro_factory.scoring.scoring import video_score

NOW = time.time()


def mk(vid, user, caption, views=5000, likes=500, comments=20, shares=30, age_days=10):
    return {"video_id": str(vid), "username": user, "caption": caption, "hashtags": [],
            "views": views, "likes": likes, "comments": comments, "shares": shares,
            "create_ts": NOW - age_days * 86400, "cover_url": "", "url": f"https://www.tiktok.com/@{user}/video/{vid}"}


class FakeConnector(BaseConnector):
    name = "fake"

    def __init__(self, tags=None, creators=None, fail=False, empty=False, kw_supported=False):
        self.tags, self.creators, self.fail, self.empty, self.kw_supported = tags or {}, creators or {}, fail, empty, kw_supported
        self.calls = []

    def open(self):
        if self.fail == "open":
            raise ConnectorError("no session")

    def search_keyword(self, kw, n):
        self.calls.append(("kw", kw))
        raise NotSupported()

    def hashtag_videos(self, tag, n):
        self.calls.append(("tag", tag))
        if self.fail is True:
            raise ConnectorError("blocked")
        return [] if self.empty else list(self.tags.get(tag, []))

    def creator_videos(self, u, n):
        self.calls.append(("creator", u))
        if self.fail is True:
            raise ConnectorError("blocked")
        return list(self.creators.get(u, []))

    def creator_profile(self, u):
        return {"nickname": u, "bio": "", "sec_uid": "x", "user_id": "1", "followers": 10}


def fast_cfg(**over):
    cfg = load_config(None)
    cfg["limits"].update(min_delay_sec=0, max_delay_sec=0)
    for k, v in over.items():
        cfg[k].update(v)
    return cfg


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.conn = db.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def engine(self, conn=None, cfg=None, **kw):
        return Engine(conn or self.conn, cfg or fast_cfg(), FakeConnector(**kw), sleep=lambda s: None,
                      rng=random.Random(1))


class TestClassifier(unittest.TestCase):
    def c(self, text, tags=()):
        return classify(text, list(tags))

    def test_meme_classes(self):
        self.assertEqual(self.c("Wenn der Feuerwerker die Batterie zündet 😂", ["feuerwerkmemes"]).meme_class, "feuerwerker_humor")
        self.assertEqual(self.c("POV: Silvester mit den Nachbarn", ["silvestermemes"]).meme_class, "silvester_meme")
        self.assertEqual(self.c("Nur Pyros verstehen das, typischer Pyro Suchti", ["pyromeme"]).meme_class, "pyro_insider")
        self.assertEqual(self.c("Feuerwerk Erwartung vs Realität", ["feuerwerk", "meme"]).meme_class, "feuerwerk_meme")

    def test_footage_promo_unrelated(self):
        self.assertEqual(self.c("Feuerwerk Show Finale 2026", ["feuerwerk", "silvester"]).meme_class, "normal_footage")
        self.assertEqual(self.c("Jetzt bestellen! Rabattcode im Shop", ["werbung", "feuerwerk"]).meme_class, "promo")
        self.assertEqual(self.c("Best sunset ever", ["fyp"]).meme_class, "unrelated")

    def test_tf2_is_rejected(self):
        self.assertEqual(self.c("TF2 Pyro Meme deutsch lustig", ["tf2", "pyromemes"]).meme_class, "unrelated")
        self.assertEqual(self.c("Pyro gameplay mmph", ["pyro"]).meme_class, "unrelated")


class TestScoring(unittest.TestCase):
    def test_small_insider_beats_viral_footage_and_caps(self):
        cfg = fast_cfg()
        meme = classify("Nur Pyros verstehen das 😂 Wenn der Nachbar fragt", ["pyromeme"])
        foot = classify("Feuerwerk Show Finale 4k", ["feuerwerk"])
        s_meme, _, cur_m = video_score(meme, views=2000, likes=300, comments=15, shares=30, upload_ts=NOW, cfg=cfg)
        s_foot, _, cur_f = video_score(foot, views=9_000_000, likes=500_000, comments=9000, shares=90000, upload_ts=NOW, cfg=cfg)
        self.assertGreater(s_meme, s_foot)
        self.assertLess(s_foot, 50)
        self.assertEqual(cur_f, "low")
        self.assertIn(cur_m, ("potential", "high"))

    def test_parse_item(self):
        v = parse_item({"id": "9", "desc": "Wenn der Pyro #meme", "author": {"uniqueId": "Fake_A"},
                        "stats": {"playCount": "12"}, "video": {"duration": 9}, "challenges": [{"title": "pyro"}]})
        self.assertEqual((v["username"], v["views"], v["url"]), ("fake_a", 12, "https://www.tiktok.com/@fake_a/video/9"))
        self.assertIn("meme", v["hashtags"])
        self.assertIsNone(parse_item({"id": "9"}))


class TestEngine(Base):
    def test_allocate_mix(self):
        q = allocate(40, load_config(None)["mix"])
        self.assertEqual(sum(q.values()), 40)
        self.assertEqual(q["proven_creators"], 14)

    def test_duplicate_detection_keeps_all_paths(self):
        v = mk(1, "fake_meme_a", "Wenn der Feuerwerker die Batterie zündet", views=3000)
        e = self.engine(tags={"pyromeme": [v], "feuerwerkmemes": [v], "pyro": [v]}, creators={"fake_meme_a": [v]})
        for t in ("pyromeme", "feuerwerkmemes", "pyro"):
            hid = self.conn.execute("SELECT hashtag_id FROM hashtags WHERE hashtag=?", (t,)).fetchone()[0]
            c = e._search_hashtag(hid, t)
        cid = self.conn.execute("SELECT creator_id FROM creators WHERE username='fake_meme_a'").fetchone()[0]
        e._check_creator(cid, "fake_meme_a")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE corpus='pyro_de'").fetchone()[0], 1)
        row = self.conn.execute("SELECT path_count FROM memes WHERE id='tt_1'").fetchone()
        self.assertEqual(row[0], 4)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM discovery_history").fetchone()[0], 4)
        self.assertEqual(c.dup, 1)

    def test_keyword_falls_back_to_hashtag_and_updates_stats(self):
        vids = [mk(i, f"fake_c{i}", "Silvester Meme: wenn der Nachbar böllert 😂", views=4000) for i in range(3)]
        e = self.engine(tags={"pyromeme": vids})
        kid = self.conn.execute("SELECT keyword_id FROM keywords WHERE keyword='pyro meme'").fetchone()[0]
        c = e._search_keyword(kid, "pyro meme")
        self.assertEqual((c.returned, c.new), (3, 3))
        r = self.conn.execute("SELECT videos_found, relevant_videos, times_searched, last_searched FROM keywords WHERE keyword_id=?", (kid,)).fetchone()
        self.assertEqual((r[0], r[2]), (3, 1))
        self.assertGreaterEqual(r[1], 1)
        self.assertIsNotNone(r[3])
        self.assertFalse(e._kw_search_ok)

    def test_creator_ranking_meme_over_footage_only(self):
        memes = [mk(100 + i, "fake_meme_a", ["Wenn der Feuerwerker eskaliert 😂", "POV: Silvester Nachbarn", "Nur Pyros verstehen das",
                                             "Pyro Starterpack lustig", "Feuerwerk Erwartung Realität", "Wenn der Pyro die Batterie zündet"][i % 6],
                    views=3000, age_days=3 + 7 * i) for i in range(10)]
        foot = [mk(200 + i, "fake_footage_b", "Feuerwerk Show Finale 4k", views=900000, likes=40000, age_days=3 + 7 * i) for i in range(10)]
        e = self.engine(creators={"fake_meme_a": memes, "fake_footage_b": foot})
        for u in ("fake_meme_a", "fake_footage_b"):
            e._ensure_creator(u, "discovered")
            cid = self.conn.execute("SELECT creator_id FROM creators WHERE username=?", (u,)).fetchone()[0]
            e._check_creator(cid, u)
        a, b = [self.conn.execute("SELECT relevance_score, status, category FROM creators WHERE username=?", (u,)).fetchone()
                for u in ("fake_meme_a", "fake_footage_b")]
        self.assertGreater(a["relevance_score"], b["relevance_score"] + 20)
        self.assertEqual(a["status"], "monitored")
        self.assertNotEqual(b["status"], "monitored")
        self.assertTrue(a["category"].startswith(("A", "B", "D", "E")))
        self.assertEqual(b["category"], "F_general_footage")
        self.assertIn("@fake_meme_a", report.creators_table(self.conn))

    def test_keyword_expansion_needs_support_from_several_creators(self):
        vids = [mk(300 + i, f"fake_u{i % 3}", "Wenn der Pyro Kellerlager sortiert 😂 Pyro Suchti", views=4000) for i in range(6)]
        e = self.engine(tags={"pyromeme": vids})
        hid = self.conn.execute("SELECT hashtag_id FROM hashtags WHERE hashtag='pyromeme'").fetchone()[0]
        e._search_hashtag(hid, "pyromeme")
        from pyro_factory.discovery.keywords import promote_terms
        added = promote_terms(self.conn, e.cfg)
        self.assertTrue(any("kellerlager" in t for t in added), added)
        row = self.conn.execute("SELECT status, source FROM keywords WHERE keyword=?", (added[0],)).fetchone()
        self.assertEqual((row[0], row[1]), ("candidate", "extracted"))
        # single-creator phrase must not be promoted
        one = [mk(400 + i, "fake_solo", "Wenn der Pyro Einzelgänger Moment hat 😂 #pyromeme") for i in range(5)]
        e2 = self.engine(tags={"x": one})
        hid2 = self.conn.execute("INSERT INTO hashtags(hashtag,created_at) VALUES('x','t')").lastrowid
        e2._search_hashtag(hid2, "x")
        added2 = promote_terms(self.conn, e2.cfg)
        self.assertFalse(any("einzelgänger" in t for t in added2))

    def test_extracted_hashtags_and_mentions(self):
        v = mk(500, "fake_meme_a", "Wenn der Feuerwerker eskaliert 😂 mit @fake_friend #pyromeme #meinneuertag #fyp")
        v["hashtags"] = ["pyromeme", "meinneuertag", "fyp"]
        e = self.engine(tags={"pyro": [v]})
        hid = self.conn.execute("SELECT hashtag_id FROM hashtags WHERE hashtag='pyro'").fetchone()[0]
        e._search_hashtag(hid, "pyro")
        tags = {r[0] for r in self.conn.execute("SELECT hashtag FROM hashtags WHERE source='extracted'")}
        self.assertIn("meinneuertag", tags)
        self.assertNotIn("fyp", tags)
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM creators WHERE username='fake_friend' AND source='mention'").fetchone())

    def test_cycle_balances_sources_and_does_not_repeat(self):
        creators = {"fake_meme_a": [mk(600, "fake_meme_a", "Wenn der Pyro eskaliert 😂")]}
        cfg = fast_cfg(limits={"searches_per_cycle": 20, "max_consecutive_empty": 99})
        e = self.engine(cfg=cfg, creators=creators)
        e._ensure_creator("fake_meme_a", "config", status="monitored")
        s1 = e.run_cycle()
        n1 = len(e.connector.calls)
        # one extra 'kw' call is the (failed) free-text probe before the hashtag fallback
        self.assertEqual(s1.searches + s1.failures, len([c for c in e.connector.calls if c[0] != 'kw']))
        self.assertGreater(n1, 0)
        kinds = {c[0] for c in e.connector.calls}
        self.assertIn("creator", kinds)
        e.run_cycle()
        # keywords/hashtags searched in cycle 1 are on cooldown -> not repeated
        searched = [c for c in e.connector.calls[n1:] if c[0] == "tag"]
        first = {c for c in e.connector.calls[:n1] if c[0] == "tag"}
        self.assertFalse(first & set(searched))
        self.assertIn("PYRO FACTORY", report.run_report(self.conn, s1, "2000-01-01T00:00:00Z"))

    def test_circuit_breaker_and_pause(self):
        e = self.engine(cfg=fast_cfg(limits={"searches_per_cycle": 30}), fail=True)
        s = e.run_cycle()
        self.assertEqual(s.failures, 4)             # stops after max_consecutive_failures
        self.assertTrue(e.blocked_until())
        s2 = e.run_cycle()
        self.assertEqual(s2.searches + s2.failures, 0)
        self.assertIn("paused", s2.note)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE corpus='pyro_de'").fetchone()[0], 0)

    def test_silent_blocking_detected(self):
        e = self.engine(cfg=fast_cfg(limits={"searches_per_cycle": 30}), empty=True)
        e.run_cycle()
        self.assertTrue(e.blocked_until())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM search_log WHERE ok=1").fetchone()[0], 6)

    def test_open_failure_is_soft(self):
        e = self.engine(fail="open")
        s = e.run_cycle()
        self.assertIn("unavailable", s.note)

    def test_recovery_after_interruption_and_persistence(self):
        e = self.engine(tags={"pyromeme": [mk(700, "fake_meme_a", "Wenn der Pyro eskaliert 😂")]})
        hid = self.conn.execute("SELECT hashtag_id FROM hashtags WHERE hashtag='pyromeme'").fetchone()[0]
        e._search_hashtag(hid, "pyromeme")
        # simulate a crash in the middle of a run
        with self.conn:
            self.conn.execute("INSERT INTO runs(started_at,status) VALUES('2000-01-01T00:00:00Z','running')")
            self.conn.execute("INSERT INTO search_log(run_id,source_type,source_ref,started_at) VALUES(99,'hashtag','tag:1','x')")
        self.conn.close()
        conn2 = db.connect(self.path)               # new process: data persisted
        self.assertEqual(conn2.execute("SELECT COUNT(*) FROM memes WHERE id='tt_700'").fetchone()[0], 1)
        e2 = Engine(conn2, fast_cfg(), FakeConnector(), sleep=lambda s: None)
        self.assertEqual(e2.recovered, 1)
        self.assertEqual(conn2.execute("SELECT status FROM runs WHERE started_at='2000-01-01T00:00:00Z'").fetchone()[0], "interrupted")
        self.assertEqual(conn2.execute("SELECT error FROM search_log WHERE run_id=99").fetchone()[0], "interrupted")
        self.assertGreater(conn2.execute("SELECT COUNT(*) FROM keywords").fetchone()[0], 10)  # researched seeds present
        Engine(conn2, fast_cfg(), FakeConnector(), sleep=lambda s: None)
        self.assertEqual(conn2.execute("SELECT COUNT(*) FROM keywords").fetchone()[0], conn2.execute("SELECT COUNT(DISTINCT keyword) FROM keywords").fetchone()[0])
        conn2.close()
        self.conn = db.connect(self.path)

    def test_analysis_queue_rules(self):
        status = lambda vid: self.conn.execute("SELECT analysis_status FROM memes WHERE id=?", (vid,)).fetchone()[0]
        mon = [mk(1000, "fake_mon", "Zeit vergeht \U0001f4a5\U0001f6d2")]           # no fireworks words, but a monitored creator
        e = self.engine(creators={"fake_mon": mon})
        e._ensure_creator("fake_mon", "config", status="monitored")
        e.run_single("creator", "fake_mon")
        self.assertEqual(status("tt_1000"), "pending")
        e2 = self.engine(tags={"x": [mk(1001, "fake_other", "Best sunset ever #fyp"), mk(1002, "fake_tf", "TF2 Pyro Meme deutsch lustig #tf2")]})
        hid = self.conn.execute("INSERT INTO hashtags(hashtag,created_at) VALUES('x','t')").lastrowid
        e2._search_hashtag(hid, "x")
        self.assertEqual((status("tt_1001"), status("tt_1002")), ("none", "none"))     # junk and excluded topics never cost anything

    def test_run_single_creator_and_keyword(self):
        e = self.engine(creators={"fake_meme_a": [mk(800, "fake_meme_a", "Pyro Starterpack lustig 😂")]})
        s = e.run_single("creator", "@Fake_Meme_A")
        self.assertEqual(s.new_videos, 1)
        self.assertEqual(self.conn.execute("SELECT status FROM creators WHERE username='fake_meme_a'").fetchone()[0], "monitored")
        s = e.run_single("keyword", "Pyro Test Begriff")
        self.assertEqual(s.searches, 1)


class TestCLI(unittest.TestCase):
    def test_cli_continuous_with_null_connector_and_reports(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"paths": {"database": str(Path(d) / "x.db"), "logs": str(Path(d) / "logs"), "results": str(Path(d) / "res")},
                                       "tiktok": {"connector": "null"},
                                       "limits": {"min_delay_sec": 0, "max_delay_sec": 0, "cycle_interval_minutes": 0}}))
            self.assertEqual(cli(["--config", str(cfg), "discover", "--continuous", "--max-cycles", "2"]), 0)
            for cmd in (["stats"], ["creators"], ["keywords"], ["hashtags"], ["top"], ["inspect-db"], ["calibrate"], ["results"]):
                self.assertEqual(cli(["--config", str(cfg), *cmd]), 0)
            conn = sqlite3.connect(Path(d) / "x.db")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 2)
            self.assertTrue((Path(d) / "res" / "latest.json").exists())          # every run leaves the review file behind


if __name__ == "__main__":
    unittest.main(verbosity=2)
