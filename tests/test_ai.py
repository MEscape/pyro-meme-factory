"""AI client + tasks with fake HTTP (no network, no key spent), .env loading, term suggestions."""

import os
import unittest
from pathlib import Path

import cv2
import numpy as np

from pyro_factory.ai import client, tasks
from pyro_factory.ai.client import AiError, AiResult
from pyro_factory.config import load_env, load_taxonomy
from pyro_factory.discovery.suggest import suggest_terms
from pyro_factory.review.labels import set_label
from tests.helpers import Base


class Resp:
    def __init__(self, content, status=200, finish="stop", text=""):
        self.status_code, self.text, self._c, self._f = status, text, content, finish

    def json(self):
        return {"choices": [{"message": {"content": self._c}, "finish_reason": self._f}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0001}}


class TestClient(Base):
    def setUp(self):
        super().setUp()
        os.environ["OPENROUTER_API_KEY"] = "sk-test-SECRET123"
        self.img = self.tmp / "f.jpg"
        cv2.imwrite(str(self.img), np.zeros((64, 64, 3), np.uint8))

    def tearDown(self):
        os.environ.pop("OPENROUTER_API_KEY", None)
        super().tearDown()

    def test_default_model_is_jev_and_fences_are_parsed(self):
        seen = {}

        def post(url, headers, payload, timeout):
            seen.update(model=payload["model"], auth=headers["Authorization"], reasoning=payload.get("reasoning"))
            return Resp("```json\n{\"verdict\": \"no\", \"confidence\": 0.9, \"kind\": \"footage\", \"reason\": \"show\"}\n```")
        r = tasks.triage([self.img], "cap", ["pyro"], self.cfg, post=post)
        self.assertEqual(seen["model"], self.cfg["ai"]["model"])
        self.assertEqual(seen["reasoning"], {"enabled": False})
        self.assertTrue(tasks.should_reject(r.data, self.cfg))
        self.assertFalse(tasks.should_reject({**r.data, "confidence": 0.5}, self.cfg))
        self.assertFalse(tasks.should_reject({**r.data, "verdict": "maybe"}, self.cfg))

    def test_falls_back_then_fails_cleanly_and_never_leaks_key(self):
        models = []

        def post(url, headers, payload, timeout):
            models.append(payload["model"])
            return Resp(None, status=401, text="bad key sk-test-SECRET123")
        with self.assertLogs("pyro_factory", level="WARNING") as lg:
            with self.assertRaises(AiError) as cm:
                client.chat_json(self.cfg, [{"type": "text", "text": "x"}], post=post)
        self.assertEqual(models, [self.cfg["ai"]["model"], self.cfg["ai"]["fallback_model"]])
        self.assertNotIn("SECRET123", str(cm.exception) + "".join(lg.output))

    def test_truncated_empty_and_garbage_answers_are_errors(self):
        for resp in (Resp('{"a": 1', finish="length"), Resp(None), Resp("sorry, no json")):
            with self.assertRaises(AiError):
                client.chat_json({**self.cfg, "ai": {**self.cfg["ai"], "fallback_model": ""}}, [{"type": "text", "text": "x"}], post=lambda *a: resp)

    def test_unreadable_frames_are_skipped_or_reported(self):
        bad = self.tmp / "missing.jpg"
        self.assertEqual(len(client.image_parts([self.img, bad], 64)), 1)
        with self.assertRaises(AiError):
            client.image_parts([bad], 64)

    def test_no_key_means_unavailable(self):
        os.environ.pop("OPENROUTER_API_KEY")
        self.assertFalse(client.available(self.cfg))
        with self.assertRaises(AiError):
            client.chat_json(self.cfg, [{"type": "text", "text": "x"}])

    def test_analysis_validation_keeps_taxonomy_ids_and_proposes_rest(self):
        data, prop = tasks.validate_analysis(
            {"formats": ["cutout_over_footage", "made_up_format"], "humor_mechanisms": ["irony"], "categories": ["parents_family"],
             "is_meme": 3, "confidence": "x", "overlay_text": ["Sobald meine Eltern", "  "],
             "proposed_labels": [{"group": "formats", "label": "tiktok_duet", "why": "w"}], "description": "d"}, load_taxonomy())
        self.assertEqual(data["formats"], ["cutout_over_footage"])
        self.assertEqual((data["is_meme"], data["confidence"]), (1.0, 0.0))
        self.assertEqual(data["overlay_text"], ["Sobald meine Eltern"])
        self.assertIn("made_up_format", prop["formats"])
        self.assertTrue(any("tiktok_duet" in x for x in prop["formats"]))

    def test_string_overlay_text_and_contradictory_is_meme_are_handled(self):
        # real model output seen in the research run: overlay_text as ONE string, and is_meme=0 next to a correct joke explanation
        data, prop = tasks.validate_analysis({"overlay_text": "Wie ich am 29.12 allen auf dem Parkplatz mein Kofferraum zeige", "is_meme": 0,
                                              "joke_explained": "Pride in a huge haul"}, load_taxonomy())
        self.assertEqual(data["overlay_text"], ["Wie ich am 29.12 allen auf dem Parkplatz mein Kofferraum zeige"])
        self.assertIsNone(data["is_meme"])
        data, _ = tasks.validate_analysis({"is_meme": 0, "joke_explained": "n/a"}, load_taxonomy())
        self.assertEqual(data["is_meme"], 0.0)                     # a real "not a meme" stays

    def test_suggest_parsing(self):
        r = tasks.suggest([{"overlay_text": "x"}], {"known"}, self.cfg, post=lambda *a: Resp('{"keywords": ["Pyro Eltern Meme", "x"], "hashtags": ["#Pyro Memes", ""]}'))
        self.assertEqual(r.data, {"keywords": ["pyro eltern meme"], "hashtags": ["pyromemes"]})


class TestEnv(unittest.TestCase):
    def test_env_file_fills_missing_variables_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("# c\nPYRO_TEST_A=from_file\nPYRO_TEST_B='quoted'\nbroken line\n")
            os.environ["PYRO_TEST_A"] = "from_env"
            try:
                os.environ.pop("PYRO_TEST_B", None)
                load_env(p)
                self.assertEqual(os.environ["PYRO_TEST_A"], "from_env")          # real environment wins
                self.assertEqual(os.environ["PYRO_TEST_B"], "quoted")
            finally:
                os.environ.pop("PYRO_TEST_A", None)
                os.environ.pop("PYRO_TEST_B", None)


class TestSuggestTerms(Base):
    def verify(self, n):
        for i in range(n):
            vid = self.add(900 + i, user=f"fake_s{i}", caption="Wenn der Pyro seine Einkaufsliste zeigt \U0001f602 #pyromeme")
            self.analyzer().analyze(vid)
            set_label(self.conn, self.cfg, vid, "meme")

    def fn(self, ex, known, cfg):
        return AiResult({"keywords": ["pyro einkaufsliste meme", "pyro meme"], "hashtags": ["einkaufslistememe", "fyp"]}, "fake/jev")

    def test_needs_verified_memes_then_adds_experimental_terms_with_cooldown(self):
        self.assertEqual(suggest_terms(self.conn, self.cfg, self.fn), [])             # nothing verified yet
        self.verify(5)
        added = suggest_terms(self.conn, self.cfg, self.fn)
        self.assertEqual(sorted(added), ["#einkaufslistememe", "pyro einkaufsliste meme"])   # known term and #fyp are not re-added
        row = self.conn.execute("SELECT status, source, confidence FROM keywords WHERE keyword='pyro einkaufsliste meme'").fetchone()
        self.assertEqual(tuple(row), ("candidate", "ai_suggested", "hypothesis"))
        self.assertEqual(suggest_terms(self.conn, self.cfg, self.fn), [])             # cooldown
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM hashtags WHERE hashtag='fyp' AND source='ai_suggested'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
