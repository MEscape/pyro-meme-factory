"""What labels teach the ranking and the discovery, the streaming proxy, the AI identification/ranking prompts (fake AI, no network).
SYNTHETIC captions and labels: these tests prove the mechanics (counts, weights, rescoring), not how good the learning is on real data."""

import json
import unittest

import cv2
import numpy as np
import requests

from pyro_factory.ai.client import AiResult
from pyro_factory.library import identify
from pyro_factory.review import learning
from pyro_factory.review.labels import set_label
from pyro_factory.scoring import taste
from pyro_factory.video.fetch import NoVideo, check_has_video
from pyro_factory.video.stream import Stream, StreamProxy
from tests.helpers import Base, RangeFileServer
from tests.test_ai import Resp

MEME = "Wenn der Pyro seine Einkaufsliste zeigt #einkaufsliste #pyromeme"
FOOTAGE = "Feuerwerk Show Finale Batterie #feuerwerkshow #finale"


class TestTaste(Base):
    def seed(self, n=6):
        for i in range(n):
            set_label(self.conn, self.cfg, self.add(100 + i, user=f"fake_a{i}", caption=MEME), "meme")
            set_label(self.conn, self.cfg, self.add(200 + i, user=f"fake_b{i}", caption=FOOTAGE), "footage")

    def test_unknown_until_enough_labels_of_both_kinds(self):
        self.assertIsNone(taste.load(self.conn, self.cfg))
        for i in range(5):
            set_label(self.conn, self.cfg, self.add(100 + i, caption=MEME), "meme")
        self.assertIsNone(taste.load(self.conn, self.cfg))                       # no negatives yet
        for i in range(5):
            set_label(self.conn, self.cfg, self.add(200 + i, caption=FOOTAGE), "footage")
        self.assertIsNotNone(taste.load(self.conn, self.cfg))

    def test_new_videos_are_ranked_by_what_the_labels_taught(self):
        self.seed()
        model = taste.load(self.conn, self.cfg)
        like_memes = model.score(taste.features("Einkaufsliste Pyro zeigt", ["einkaufsliste"], "", "fake_new", ""))
        like_footage = model.score(taste.features("Feuerwerk Show Batterie", ["feuerwerkshow"], "", "fake_new", ""))
        self.assertGreater(like_memes[0], 0.5)
        self.assertLess(like_footage[0], 0.5)
        self.assertTrue(like_memes[1])                                           # says which features decided
        self.assertIsNone(model.score(taste.features("völlig anderes", ["unbekannt"], "", "fake_new", "")))

    def test_a_label_never_moves_the_score_of_its_own_video(self):
        model = taste.Taste()
        model.add({"w:nurdieses", "#gemeinsam"}, True, 1)
        model.add({"#gemeinsam"}, False, 1)
        self.assertIsNotNone(model.score({"w:nurdieses"}))                      # known because of the video's own label...
        self.assertIsNone(model.score({"w:nurdieses"}, own=(True, 1)))          # ...but leave-one-out removes that vote again

    def test_corrections_count_more_than_confirmations(self):
        v = self.add(300, caption=MEME)
        row = self.conn.execute("SELECT relevance_score, meme_class FROM memes WHERE id=?", (v,)).fetchone()
        algo_says_meme = row["meme_class"] in ("feuerwerk_meme", "pyro_insider", "feuerwerker_humor", "silvester_meme") \
            and row["relevance_score"] >= self.cfg["scoring"]["potential"]
        set_label(self.conn, self.cfg, v, "not_meme" if algo_says_meme else "meme")      # the opposite of the algorithm
        _positive, weight = taste.own_weight(self.conn, self.cfg, v, self.conn.execute("SELECT user_label FROM memes WHERE id=?", (v,)).fetchone()[0])
        self.assertEqual(weight, self.cfg["learning"]["correction_weight"])

    def test_rescoring_updates_the_ranking_and_a_second_run_changes_nothing(self):
        self.seed()
        n = learning.rescore(self.conn, self.cfg)
        self.assertEqual(learning.rescore(self.conn, self.cfg), 0)
        comps = json.loads(self.conn.execute("SELECT score_components_json FROM memes WHERE id='tt_100'").fetchone()[0])
        self.assertIsNotNone(comps["taste"]["value"])
        self.assertGreaterEqual(n, 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0], 12)      # nothing deleted


class TestLearning(Base):
    def test_meme_labels_teach_hashtags_and_revive_dropped_ones(self):
        v = self.add(400, caption="Test #zufallstag #fyp #pyro")
        self.conn.execute("INSERT INTO hashtags(hashtag,status,source,created_at,active) VALUES('zufallstag','dropped','extracted','t',0)")
        self.conn.commit()
        set_label(self.conn, self.cfg, v, "meme")
        r = self.conn.execute("SELECT status, active FROM hashtags WHERE hashtag='zufallstag'").fetchone()
        self.assertEqual((r["status"], r["active"]), ("candidate", 1))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM hashtags WHERE hashtag='fyp'").fetchone())      # generic tags are never learned

    def test_not_meme_labels_count_the_words_as_bad_and_only_the_first_label_counts(self):
        v = self.add(401, caption="Quarkbrot Spezialangebot heute")
        set_label(self.conn, self.cfg, v, "not_meme")
        w = self.conn.execute("SELECT seen_total, seen_relevant FROM term_stats WHERE term='quarkbrot'").fetchone()
        self.assertEqual(w["seen_relevant"], 0)
        total = w["seen_total"]
        set_label(self.conn, self.cfg, v, "footage")                                          # changed mind: no double counting
        self.assertEqual(self.conn.execute("SELECT seen_total FROM term_stats WHERE term='quarkbrot'").fetchone()[0], total)

    def test_unsure_teaches_nothing(self):
        v = self.add(402, caption="Unsicher Beispiel #unsichertag")
        set_label(self.conn, self.cfg, v, "unsure")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM hashtags WHERE hashtag='unsichertag'").fetchone())


class TestStreaming(unittest.TestCase):
    def test_proxy_forwards_ranges_with_the_upstream_headers(self):
        data = bytes(range(256)) * 40
        proxy = StreamProxy()
        try:
            with RangeFileServer(data) as up:
                url = proxy.add(Stream(up.url, up.need))
                full = requests.get(url, timeout=5)
                part = requests.get(url, headers={"Range": "bytes=10-19"}, timeout=5)
                self.assertEqual((full.status_code, full.content), (200, data))
                self.assertEqual((part.status_code, part.content, part.headers["Content-Range"]), (206, data[10:20], f"bytes 10-19/{len(data)}"))
                self.assertEqual(requests.get(url.rsplit("/", 1)[0] + "/unknown", timeout=5).status_code, 404)
        finally:
            proxy.close()

    def test_photo_posts_are_recognised_as_having_no_video(self):
        with self.assertRaises(NoVideo):
            check_has_video({"formats": [{"format_id": "audio", "vcodec": "none"}]})
        check_has_video({"formats": [{"vcodec": "none"}, {"vcodec": "h264"}]})


class TestIdentify(Base):
    def jpeg(self, shade=120):
        return cv2.imencode(".jpg", np.full((90, 160, 3), shade, np.uint8))[1].tobytes()

    def test_identify_cleans_the_answer_and_accepts_unknown(self):
        sent = {}

        def post(url, headers, payload, timeout):
            sent.update(payload)
            return Resp(json.dumps({"template_name": "unknown", "confidence": "0.2", "kind": "viral_video", "shown": "A boy films with a phone.",
                                    "queries": ["boy filming phone", "x", "  kid   with phone  "], "reasoning": "no name visible"}))
        import os
        os.environ["OPENROUTER_API_KEY"] = "sk-test-SECRET123"
        r = identify.identify({"description": "d", "on_screen_text_ai": ["t"]}, [self.jpeg()], self.cfg, post=post)
        self.assertEqual((r["template_guess"], r["confidence"]), ("unknown", 0.2))
        self.assertEqual(r["queries"], ["boy filming phone", "kid with phone"])
        self.assertEqual(sent["model"], self.cfg["ai"]["research"]["model"])                   # the research model, not the bulk one
        self.assertEqual(sum(1 for p in sent["messages"][0]["content"] if p["type"] == "image_url"), 1)

    def test_visual_rank_returns_one_estimate_per_thumbnail_even_if_the_model_skips_one(self):
        import os
        os.environ["OPENROUTER_API_KEY"] = "sk-test-SECRET123"
        post = lambda url, headers, payload, timeout: Resp(json.dumps({"results": [{"n": 2, "match": 0.9, "why": "same boy"}, {"n": 9, "match": 1}]}))
        out = identify.visual_rank([self.jpeg()], [("a", self.jpeg(10)), ("b", self.jpeg(200)), ("c", self.jpeg(50))], self.cfg, post=post)
        self.assertEqual(out, [(0.0, ""), (0.9, "same boy"), (0.0, "")])


if __name__ == "__main__":
    unittest.main()
