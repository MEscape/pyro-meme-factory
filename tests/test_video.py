"""Frame probing, temporal OCR, fingerprints. SYNTHETIC videos (see helpers.py): they prove the logic, not real-world accuracy."""

import unittest
from pathlib import Path

from pyro_factory.video.fetch import Workspace
from pyro_factory.video.frames import fingerprints, hamming_hex, probe_video
from pyro_factory.video.ocr import OcrEngine, run_ocr_plan, track_observations
from tests.helpers import Base, make_video, source_videos


class TestTemporalOcr(Base):
    def observe(self, video: Path):
        with Workspace(self.cfg) as ws:
            info, probes = probe_video(video, ws.path, self.cfg["frames"])
            res, stats, _ = run_ocr_plan(probes, OcrEngine(), self.cfg["frames"], self.cfg["ocr"])
            return info, probes, stats, track_observations(res, probes, info.duration, self.cfg["ocr"])

    def test_changing_text_timestamps_and_brief_text(self):
        _, probes, st, obs = self.observe(source_videos()["changing"])
        by = {o.text_norm: o for o in obs}
        a = next(o for k, o in by.items() if "wennderpyro" in k and "postbekommt" in k)
        b = next(o for k, o in by.items() if "nachsilvester" in k and "kommtsilvester" in k)
        boom = next(o for k, o in by.items() if "boom" in k)
        self.assertAlmostEqual(a.start_ts, 0.0, delta=0.6)
        self.assertAlmostEqual(a.end_ts, 3.5, delta=0.6)          # last probe BEFORE the change at 4.0
        self.assertAlmostEqual(b.start_ts, 4.0, delta=0.6)
        self.assertAlmostEqual(b.end_ts, 7.5, delta=0.6)
        self.assertTrue(8.5 <= boom.start_ts <= 9.5)               # the 0.7 s flash was found
        self.assertLess(a.end_ts, b.start_ts)                      # change detected, texts not merged
        self.assertIn("\n", a.text)                                # line break preserved
        self.assertEqual(a.kind, "caption")
        self.assertLessEqual(a.ts_precision, 1.0)                  # change localised by bisection
        self.assertEqual(len([o for o in obs if "wennderpyro" in o.text_norm]), 1)   # unchanged text = ONE observation
        self.assertLess(st.ocr_calls, len(probes))                 # adaptive, not every probe

    def test_static_slideshow_reuses_ocr(self):
        _, _, st, _ = self.observe(make_video(self.tmp / "static.mp4", [("Wer erinnert sich", 0, 8, 300)], dur=8, moving=False))
        self.assertLessEqual(st.ocr_calls, 2)
        self.assertGreaterEqual(st.reused, 4)

    def test_scene_cut_detected(self):
        v = make_video(self.tmp / "cut.mp4", [("Schnitt", 0, 6, 300)], dur=6, cut_at=3.0, moving=False)
        with Workspace(self.cfg) as ws:
            info, _ = probe_video(v, ws.path, self.cfg["frames"])
        self.assertTrue(any(2.6 <= c <= 3.4 for c in info.cuts), info.cuts)

    def test_fingerprints_same_vs_different(self):
        def fp(name):
            with Workspace(self.cfg) as ws:
                _, p = probe_video(source_videos()[name], ws.path, self.cfg["frames"])
                return fingerprints(p, 5)
        f1, f2, f3 = fp("changing"), fp("changing"), fp("other")
        self.assertTrue(all(hamming_hex(a[2], b[2]) <= 5 for a, b in zip(f1, f2)))
        self.assertFalse(all(hamming_hex(a[2], b[2]) <= 5 for a, b in zip(f1, f3)))


if __name__ == "__main__":
    unittest.main()
