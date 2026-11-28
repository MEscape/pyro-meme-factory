"""Rule classifier + scoring against research examples.

Data origin: pyro_factory/data/examples.json are REAL captions/overlay texts, but the rules were written while looking at them
(development data): passing shows consistency with the research, NOT real-world accuracy. The held-out titles below are real
YouTube titles that were not used to write rules (labelled by title only).
"""

import unittest

from pyro_factory.config import load_config, load_examples
from pyro_factory.scoring.classifier import classify
from pyro_factory.scoring.scoring import MEME_CLASSES, video_score
from pyro_factory.util import extract_hashtags

HELD_OUT_FOOTAGE_TITLES = [
    "XXL 1800€ Feuerwerk Unboxing || FDN", "Silvester Feuerwerk Einkaufstour 2024/25 - Eskalation pur (300€)",
    "LIDL FIREWORKS BROCHURE 2018/2019", "Das Feuerwerk bekommt du für 80€ im Supermarkt!", "FIREWORKS found in the flyer! | F1 at Lidl, Aldi & Co.",
    "Silvester ohne Feuerwerk? Mehrheit für ein Böllerverbot in Deutschland", "Weco - Flashbang | TOP Batch 2025 at Lidl [FULL HD]",
    "Nico - Jokers Inferno | Lidl - 9,99€ | Hofnarr | 25 Schuss", "Billig-Batterien An Silvester Zünden | Test & Vergleich",
    "3 Stage Nuclear Rocket Firework", "Which fireworks manufacturer is the BEST?!", "Silvester in Berlin | Wie die Feuerwehr vor legalem und illegalem Feuerwerk warnt",
    "XXL 1.Januar Pyro-Action | Feuerwerk vom allerfeinsten", "Kwitis Barrage 2025-2026 | Philippines New Year's Eve", "Best sunset ever",
]


class TestClassification(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(None)

    def stage2(self, ex):
        cap = ex["caption"]
        overlay = "\n".join(v["text"] for v in ex["visible_text"] if v["kind"] == "caption")
        scene = "\n".join(v["text"] for v in ex["visible_text"] if v["kind"] in ("scene_text", "ui_text"))
        cl = classify(cap, extract_hashtags(cap), overlay_text=overlay, scene_text=scene)
        cl.visual = 0.6
        return cl, video_score(cl, views=3000, likes=300, comments=10, shares=20, upload_ts=1.7e9, cfg=self.cfg, analyzed=True)

    def test_researched_memes_are_classified_as_memes_DEVELOPMENT_DATA(self):
        # tt_7682061441519717665 ('Wer erinnert sich'): no fireworks word in ANY text, only the pictures show firework batteries.
        picture_only = {"tt_7682061441519717665"}
        ex = [e for e in load_examples() if e["label"] == "meme" and e["platform"] == "tiktok" and "ocr" not in e["labeler"]
              and e["id"] not in picture_only]
        self.assertGreaterEqual(len(ex), 7)
        missed = []
        for e in ex:
            cl, (score, _, _) = self.stage2(e)
            if cl.meme_class not in MEME_CLASSES or score < 50:
                missed.append((e["id"], cl.meme_class, score))
        self.assertEqual(missed, [])

    def test_picture_only_meme_needs_the_AI_known_limitation(self):
        e = next(x for x in load_examples() if x["id"] == "tt_7682061441519717665")
        self.assertEqual(self.stage2(e)[1][2], "low")

    def test_footage_examples_and_german_humor_without_fireworks_are_not_ranked_high(self):
        for e in load_examples():
            if e["label"] == "footage" and e["platform"] == "tiktok":
                self.assertLess(self.stage2(e)[1][0], 80, e["id"])
        e = next(x for x in load_examples() if x["id"] == "tt_7678813988393651488")
        _, (score, comps, _) = self.stage2(e)
        self.assertLess(score, 50)
        self.assertLess(comps["fireworks"]["value"], 0.2)

    def test_held_out_ordinary_footage_is_rejected(self):
        wrong = []
        for title in HELD_OUT_FOOTAGE_TITLES:
            cl = classify(title, extract_hashtags(title))
            score, _, cur = video_score(cl, views=900000, likes=40000, comments=900, shares=9000, upload_ts=1.7e9, cfg=self.cfg)
            if cl.meme_class in MEME_CLASSES or cur != "low":
                wrong.append((title, cl.meme_class, score))
        self.assertEqual(wrong, [])

    def test_english_meme_is_capped_german_only_rule(self):
        cl = classify("POV: when the fireworks guy gets his shopping list", ["pyro", "meme"],
                      overlay_text="When your parents see your fireworks shopping list")
        s, _, _ = video_score(cl, views=2000, likes=300, comments=10, shares=20, upload_ts=1.7e9, cfg=self.cfg, analyzed=True)
        self.assertTrue(cl.german_evidence and cl.german < 0.25)
        self.assertLessEqual(s, 45)

    def test_unknown_language_is_never_a_penalty(self):
        cl = classify("", ["pyro"], overlay_text="POV: Lidl am 29.12")
        self.assertFalse(cl.german_evidence and cl.german < 0.25)

    def test_reference_creator_style_empty_caption_needs_analysis_not_rejection(self):
        cl = classify("\U0001f525 #pyro #silvester #feuerwerk #Meme #MemeCut", ["pyro", "silvester", "feuerwerk", "meme", "memecut"])
        self.assertTrue(cl.needs_analysis)
        self.assertNotEqual(cl.meme_class, "unrelated")
        s, comps, _ = video_score(cl, views=800, likes=20, comments=1, shares=1, upload_ts=1.7e9, cfg=self.cfg)
        self.assertLessEqual(s, self.cfg["scoring"]["unanalysed_cap"])
        self.assertIsNone(comps["visual"]["value"])                  # unknown, not zero

    def test_generic_hashtags_and_scene_text_are_not_meme_evidence(self):
        self.assertLess(classify("", ["pyro", "feuerwerk", "silvester"]).meme_like, 0.3)
        self.assertLess(classify("", ["pyro"], overlay_text="", scene_text="SHELLER 40 EFFEKTE BARBARAN GOLDENSPIDER").meme_like, 0.3)


if __name__ == "__main__":
    unittest.main()
