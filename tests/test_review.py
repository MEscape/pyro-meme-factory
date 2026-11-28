"""Labels, results JSON, label import, CLI round trip, calibration. SYNTHETIC rows and labels (mechanics only)."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from pyro_factory import db
from pyro_factory.cli import main as cli
from pyro_factory.discovery.connector import NullConnector
from pyro_factory.discovery.engine import Engine
from pyro_factory.review.labels import calibrate, set_label
from pyro_factory.review.results import build_results, export_csv, import_labels, overlay_timeline, write_results
from pyro_factory.scoring.scoring import load_calibration
from tests.helpers import Base, cfg_for, fake_triage, raw


class TestLabels(Base):
    def test_label_keeps_history_and_updates_source_precision(self):
        v = self.add(700, caption="Wenn der Pyro seine Einkaufsliste zeigt \U0001f602 #pyromeme")
        self.eng.ingest([raw(700, caption="x")], "hashtag", "tag:1")                 # second discovery path
        hid = self.conn.execute("INSERT INTO hashtags(hashtag,created_at) VALUES('probe','t')").lastrowid
        self.conn.execute("UPDATE discovery_history SET hashtag_id=? WHERE video_id=? AND source_ref='tag:1'", (hid, v))
        self.conn.commit()
        set_label(self.conn, self.cfg, v, "meme")
        set_label(self.conn, self.cfg, v, "not_meme", note="changed my mind")
        hist = self.conn.execute("SELECT label FROM label_history WHERE video_id=? ORDER BY label_id", (v,)).fetchall()
        self.assertEqual([h[0] for h in hist], ["meme", "not_meme"])
        self.assertEqual(self.conn.execute("SELECT user_label FROM memes WHERE id=?", (v,)).fetchone()[0], "not_meme")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE id=?", (v,)).fetchone()[0], 1)    # never deleted
        h = self.conn.execute("SELECT analyzed_videos, meme_videos FROM hashtags WHERE hashtag_id=?", (hid,)).fetchone()
        self.assertEqual((h[0], h[1]), (1, 0))


class TestResultsJson(Base):
    def setUp(self):
        super().setUp()
        self.ok, self.pending = self.add(1), self.add(3)
        self.rej = self.add(2, caption="Feuerwerk Show Finale #feuerwerk #pyro")      # no meme signal -> triage rejection stands
        self.analyzer().analyze(self.ok)
        self.analyzer(triage_fn=fake_triage("no", 0.95, "footage", "plain recording")).analyze(self.rej)

    def test_structure_verdicts_and_ordering(self):
        data = build_results(self.conn, self.cfg, {"command": "t"}, "2000-01-01T00:00:00Z")
        by = {v["id"]: v for v in data["videos"]}
        self.assertEqual(by[self.ok]["auto_verdict"] in ("meme", "maybe"), True)
        self.assertEqual(by[self.rej]["auto_verdict"], "rejected_by_ai")
        self.assertEqual(by[self.pending]["auto_verdict"], "not_analysed")
        self.assertEqual(by[self.rej]["ai"]["triage"]["reason"], "plain recording")
        self.assertEqual(data["videos"][0]["id"], self.ok)                           # analysed ranked first, rejected/unanalysed after
        v = by[self.ok]
        for key in ("score", "why", "url", "on_screen_text", "on_screen_text_ai", "description", "joke", "categories", "formats",
                    "humor_mechanisms", "ai", "discovery_paths", "review", "new_this_run"):
            self.assertIn(key, v)
        self.assertTrue(all({"from", "to", "kind", "text", "ocr_confidence"} <= set(o) for o in v["on_screen_text"]))
        self.assertEqual(v["review"], {"label": "", "note": ""})
        self.assertEqual(data["summary"]["videos"], 3)
        self.assertTrue(v["new_this_run"])

    def test_written_file_is_valid_utf8_json_and_import_roundtrip(self):
        path = write_results(self.conn, self.cfg)
        data = json.loads(path.read_text(encoding="utf-8"))
        for v in data["videos"]:
            if v["id"] == self.ok:
                v["review"] = {"label": "meme", "note": "great"}
            elif v["id"] == self.rej:
                v["review"] = {"label": "bogus", "note": ""}
            elif v["id"] == self.pending:
                v["review"] = {"label": "FOOTAGE", "note": ""}                        # case-insensitive
        path.write_text(json.dumps(data), encoding="utf-8")
        applied, problems = import_labels(self.conn, self.cfg)
        self.assertEqual(applied, 2)
        self.assertEqual(len(problems), 1)
        self.assertIn("bogus", problems[0])
        self.assertEqual(self.conn.execute("SELECT user_label FROM memes WHERE id=?", (self.ok,)).fetchone()[0], "meme")
        self.assertEqual(import_labels(self.conn, self.cfg)[0], 0)                   # unchanged labels are not re-applied
        self.assertEqual(self.conn.execute("SELECT note FROM label_history WHERE video_id=?", (self.ok,)).fetchone()[0], "great")
        rec = {v["id"]: v for v in build_results(self.conn, self.cfg)["videos"]}
        self.assertEqual(rec[self.ok]["review"]["label"], "meme")

    def test_csv_export_has_timestamps(self):
        text = export_csv(self.conn, self.cfg)
        self.assertIn("on_screen_text", text.splitlines()[0])
        self.assertIn("[0.0-", text)


class TestCli(unittest.TestCase):
    def test_review_inspect_label_results_export_import_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            cfg = cfg_for(tmp)
            conn = db.connect(tmp / "t.db")
            eng = Engine(conn, cfg, NullConnector())
            eng.ingest([raw(701)], "manual", "x")
            from tests.helpers import Base
            from pyro_factory.analyzer import Analyzer
            from tests.helpers import fake_analyze
            Analyzer(conn, cfg, fetcher=Base.copy_fetcher(), triage_fn=fake_triage(), analyze_fn=fake_analyze).analyze("tt_701")
            conn.close()
            cfgp = tmp / "c.json"
            cfgp.write_text(json.dumps({"paths": cfg["paths"]}))
            base = ["--config", str(cfgp)]
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli(base + ["review", "--no-prompt", "--status", "all"]), 0)
                self.assertEqual(cli(base + ["inspect", "701"]), 0)
                self.assertEqual(cli(base + ["results"]), 0)
                latest = tmp / "results" / "latest.json"
                data = json.loads(latest.read_text(encoding="utf-8"))
                data["videos"][0]["review"]["label"] = "meme"
                latest.write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual(cli(base + ["import-labels"]), 0)
                self.assertEqual(cli(base + ["label", "701", "not_meme", "--note", "x"]), 0)
                self.assertEqual(cli(base + ["export", "--out", str(tmp / "e.csv")]), 0)
                self.assertEqual(cli(base + ["label", "nonexistent", "meme"]), 1)
                self.assertEqual(cli(base + ["analyze", "--limit", "1"]), 0)          # nothing pending -> still writes results
            text = out.getvalue()
            self.assertIn("on-screen text", text)
            self.assertIn("why this score", text)
            self.assertIn("Applied 1 label", text)
            final = json.loads(latest.read_text(encoding="utf-8"))
            self.assertEqual(final["videos"][0]["review"]["label"], "not_meme")      # CLI label wins, file was refreshed
            self.assertEqual(len(final["videos"][0]["why"]) > 0, True)


class TestCalibration(unittest.TestCase):
    def test_manual_labels_calibrate_SYNTHETIC_LABEL_SET(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = cfg_for(Path(d))
            conn = db.connect(Path(d) / "c.db")
            eng = Engine(conn, cfg, NullConnector())
            for i in range(6):
                eng.ingest([raw(500 + i, caption="Wenn der Pyro seine Einkaufsliste zeigt \U0001f602 #pyromeme")], "m", "x")
                set_label(conn, cfg, f"tt_{500 + i}", "meme")
                eng.ingest([raw(600 + i, user=f"fake_f{i}", caption="Feuerwerk Show Finale 4k #feuerwerk")], "m", "x")
                set_label(conn, cfg, f"tt_{600 + i}", "footage")
            r = calibrate(conn, cfg, apply=True)
            self.assertTrue(r["ready"])
            self.assertAlmostEqual(sum(r["weights"].values()), 1.0, delta=0.02)
            self.assertGreaterEqual(r["best_prf"][2], r["current_prf"][2])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM calibration WHERE applied=1").fetchone()[0], 1)
            self.assertTrue(load_calibration(conn, cfg_for(Path(d))))
            conn.close()


if __name__ == "__main__":
    unittest.main()


class TestOverlayTimeline(unittest.TestCase):
    """Overlay = what the creator wrote; packaging/background text must not appear. SYNTHETIC observations."""
    OBS = [{"from": 0.0, "to": 5.5, "kind": "caption", "text": "Wie ich nach der"},
           {"from": 0.0, "to": 5.5, "kind": "scene_text", "text": "SHELLR 40EFFEKTE"},
           {"from": 0.0, "to": 5.5, "kind": "caption", "text": "RIAKEO Tornado Twisters"},        # background text that the heuristic called caption
           {"from": 1.0, "to": 5.5, "kind": "scene_text", "text": "Einkaufstour mein"},          # real overlay words the heuristic missed
           {"from": 6.0, "to": 8.0, "kind": "caption", "text": "Pyro Fans"},
           {"from": 0.0, "to": 9.0, "kind": "watermark", "text": "@pyros_fourlife"}]

    def test_ai_text_is_what_and_matching_ocr_is_when(self):
        rows = overlay_timeline(self.OBS, ["Wie ich nach der\nEinkaufstour mein feuerwerk filme:", "Pyro Fans"])
        self.assertEqual([(r["text"], r["from"], r["to"]) for r in rows],
                         [("Wie ich nach der Einkaufstour mein feuerwerk filme:", 0.0, 5.5), ("Pyro Fans", 6.0, 8.0)])
        self.assertEqual(rows[0]["ocr_matches"], 2)                                               # packaging text is not counted

    def test_ai_line_without_matching_ocr_has_unknown_time_and_sorts_last(self):
        rows = overlay_timeline(self.OBS, ["Nur im Bild erkannt", "Pyro Fans"])
        self.assertEqual([r["from"] for r in rows], [6.0, None])

    def test_without_ai_the_caption_kind_is_used(self):
        rows = overlay_timeline(self.OBS, [])
        self.assertEqual([r["text"] for r in rows], ["Wie ich nach der", "RIAKEO Tornado Twisters", "Pyro Fans"])
        self.assertTrue(all(r["source"] == "ocr" for r in rows))
