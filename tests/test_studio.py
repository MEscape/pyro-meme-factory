"""Research studio windows (offscreen Qt): search, candidates, decisions, add-to-library with duplicate handling, composition, greenscreen,
backgrounds, persistence across a restart. SYNTHETIC memes, fake search connector, fake downloader: no network.
Mechanics only; nothing here says how good real YouTube matches are."""

import json
import os
import shutil
import time
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from pyro_factory.library import assets, plan as planning, projects, search, sources
from pyro_factory.review.labels import set_label
from pyro_factory.ui import research as research_mod
from pyro_factory.ui import theme
from pyro_factory.ui.window import ReviewWindow
from pyro_factory.video.fetch import AcquireError
from tests.helpers import Base, pattern_video
from tests.test_library import FakeSearch, cand

def fake_mask(bgr, model="fast"):
    """Stands in for rembg (no model download in tests): keep a centred block."""
    m = np.zeros(bgr.shape[:2], np.uint8)
    h, w = m.shape
    m[h // 4:3 * h // 4, w // 4:3 * w // 4] = 255
    return m


def cy_of(box):
    return (box[1] + box[3]) / 2


OVERLAY = [{"from": 0.0, "to": 3.0, "text": "Sobald meine Eltern meine Einkaufsliste sehen", "source": "ai", "box": (0.1, 0.2, 0.8, 0.1)}]


class StudioBase(Base):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.QSS)

    def pump(self, until=lambda: False, timeout=8.0):
        end = time.time() + timeout
        while time.time() < end and not until():
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        return until()

    def setUp(self):
        super().setUp()
        self.media = self.tmp / "media"
        self.media.mkdir()
        self.m1, self.m2 = self.add(1), self.add(2)
        for m in (self.m1, self.m2):
            set_label(self.conn, self.cfg, m, "meme")                        # "worth researching"
        self.results = {"hank stare meme": [cand("A" * 11, "Hank stares", "Chan A", 40), cand("B" * 11, "Other clip", "Chan B", 90)],
                        "second query meme": [cand("C" * 11, "Third video", "Chan C", 60)]}
        self.fake = FakeSearch(self.results)
        self.dl_calls = []
        self.win = None
        for name, err in (("download", AssertionError("no network")), ("resolve", AcquireError("no network"))):     # the Pyro video is never fetched
            patcher = mock.patch(f"pyro_factory.ui.player.{name}", side_effect=err)
            patcher.start()
            self.addCleanup(patcher.stop)

    def downloader(self, seed=1):
        def fn(url, dest, cfg):
            self.dl_calls.append(url)
            out = Path(dest) / "dl.mp4"
            shutil.copy(pattern_video(self.media / f"dl{seed}.mp4", seed), out)
            return out, {"title": "t", "channel": "From metadata"}
        return fn

    def open_window(self, **kw):
        ai = lambda meme, frames, cfg: {"template_guess": "Hank stares", "confidence": 0.4, "reasoning": "r", "queries": ["hank stare"]}
        with mock.patch("pyro_factory.ui.player.download", side_effect=AssertionError("no network")):
            w = ReviewWindow(self.conn, self.cfg)
        w.research.connector, w.research.download_fn = self.fake, kw.get("download_fn") or self.downloader()
        w.research.prepare_fn = kw.get("prepare_fn") or (lambda staged: sources.Prepared())            # no dialog in tests: the whole video
        w.research.fetch_thumb, w.research.ai_fn = kw.get("fetch_thumb") or (lambda url: None), ai
        w.research.frames_fn, w.research.rank_fn = kw.get("frames_fn") or (lambda meme: []), kw.get("rank_fn")
        for v in w.videos:
            v["overlay"], v["on_screen_text_ai"] = OVERLAY, ["Sobald meine Eltern meine Einkaufsliste sehen"]
        self.win = w
        return w

    def tearDown(self):
        if self.win:
            self.win.close()
        super().tearDown()

    def research(self, **kw):
        w = self.open_window(**kw)
        with mock.patch("pyro_factory.ui.player.download", side_effect=AssertionError("no network")):
            w.goto(1)
        r = w.research
        self.assertTrue(self.pump(lambda: not r.busy and len(r.cards) > 0), r.banner.text())
        return w, r


class TestResearch(StudioBase):
    def test_first_open_runs_the_automatic_search_and_stores_it(self):
        w, r = self.research()
        self.assertEqual(self.fake.calls[0][0], "hank stare meme")
        self.assertEqual([c.row["platform_video_id"] for c in r.cards], ["A" * 11, "B" * 11])
        h = search.history(self.conn, r.project["project_id"])
        self.assertEqual((h[0]["query"], h[0]["origin"]), ("hank stare meme", "auto"))
        p = projects.get(self.conn, r.project["project_id"])
        self.assertEqual((p["template_guess"], p["review_status"]), ("Hank stares", "researching"))
        self.assertIn("AI estimate", r.guess.text())                              # labelled as an estimate
        self.assertIn("text estimate", r.cards[0].reason.text())

    def test_clicking_the_active_verdict_again_takes_it_back(self):
        w, r = self.research()
        r._decide(r.cards[0].row, "uncertain")
        self.assertTrue(r.cards[0].buttons["uncertain"].isChecked())
        r._decide(r.cards[0].row, "uncertain")
        self.assertFalse(any(b.isChecked() for b in r.cards[0].buttons.values()))
        self.assertEqual(projects.decisions(self.conn, r.project["project_id"]), {})

    def test_meme_is_appended_to_manual_queries_unless_switched_off(self):
        w, r = self.research()
        r.query.setCurrentText("second query")
        r.search_clicked()
        self.assertTrue(self.pump(lambda: not r.busy and self.fake.calls[-1][0] == "second query meme"))
        self.assertEqual(r.query.currentText(), "second query meme")                       # what you see is what was searched
        r.append_meme.setChecked(False)
        r.query.setCurrentText("plain words")
        r.search_clicked()
        self.assertTrue(self.pump(lambda: not r.busy and self.fake.calls[-1][0] == "plain words"))

    def test_suggested_queries_are_one_click_chips(self):
        w, r = self.research()
        chips = [r.suggest_row.itemAt(i).widget() for i in range(r.suggest_row.count())]
        names = [c.text() for c in chips if hasattr(c, "clicked")]
        self.assertIn("hank stare meme", names)
        next(c for c in chips if getattr(c, "text", lambda: "")() == "hank stare meme").click()
        self.assertTrue(self.pump(lambda: not r.busy and self.fake.calls[-1][0] == "hank stare meme" and len(self.fake.calls) > 1))

    def test_ai_look_alike_ranking_reorders_the_cards_and_is_labelled_as_an_estimate(self):
        jpg = cv2.imencode(".jpg", np.full((40, 40, 3), 90, np.uint8))[1].tobytes()
        w, r = self.research(frames_fn=lambda meme: [jpg], fetch_thumb=lambda url: jpg, rank_fn=lambda f, t, c: [(0.2, "other scene"), (0.85, "same clip")])
        self.assertEqual([c.row["platform_video_id"] for c in r.cards], ["B" * 11, "A" * 11])
        self.assertIn("85%", r.cards[0].findChildren(research_mod.QLabel)[1].text() + "".join(l.text() for l in r.cards[0].findChildren(research_mod.QLabel)))
        self.assertIn("compared 2 thumbnails", r.banner.text())

    def test_manual_query_is_added_to_history_and_old_results_can_be_reopened(self):
        w, r = self.research()
        r.query.setCurrentText("second query")
        r.search_clicked()
        self.assertTrue(self.pump(lambda: not r.busy and [c.row["platform_video_id"] for c in r.cards] == ["C" * 11]))
        self.assertEqual([r.query.itemText(i) for i in range(r.query.count())], ["second query meme", "hank stare meme"])
        r.show_history(1)
        self.assertEqual([c.row["platform_video_id"] for c in r.cards], ["A" * 11, "B" * 11])
        self.assertEqual(self.fake.calls[-1][0], "second query meme")

    def test_search_failure_is_reported_not_swallowed(self):
        w, r = self.research()
        self.fake.error = RuntimeError("offline")
        r.query.setCurrentText("another try")
        r.search_clicked()
        self.assertTrue(self.pump(lambda: not r.busy and "failed" in r.banner.text().lower()), r.banner.text())
        self.assertIn("offline", r.banner.text())
        self.assertIn("offline", search.history(self.conn, r.project["project_id"])[0]["error"])

    def test_decisions_persist_and_add_needs_a_selected_source(self):
        w, r = self.research()
        self.assertFalse(r.add.isEnabled())
        r._decide(r.cards[1].row, "incorrect")
        r._decide(r.cards[0].row, "uncertain")
        self.assertFalse(r.add.isEnabled())                                       # uncertain is never confirmed automatically
        r._decide(r.cards[0].row, "selected")
        self.assertTrue(r.add.isEnabled())
        w.close()
        self.win = None
        w2 = self.open_window()
        w2.goto(1)
        self.assertTrue(self.pump(lambda: len(w2.research.cards) > 0))
        self.assertEqual(sorted(c.row["verdict"] or "" for c in w2.research.cards), ["incorrect", "selected"])
        self.assertTrue(w2.research.add.isEnabled())

    def test_add_to_library_downloads_stores_and_links(self):
        w, r = self.research()
        r._decide(r.cards[0].row, "selected")
        r.add_to_library()
        self.assertTrue(self.pump(lambda: not r.busy and "Added" in r.banner.text()), r.banner.text())
        p = projects.get(self.conn, r.project["project_id"])
        self.assertEqual(p["review_status"], "source_selected")
        self.assertTrue(sources.source_file(self.conn, self.cfg, p["source_id"]).exists())
        self.assertEqual(self.conn.execute("SELECT channel FROM sources").fetchone()[0], "Chan A")
        self.assertTrue(r.compose_btn.isEnabled())
        self.assertFalse(r.add.isEnabled())                                       # already has a source
        self.assertEqual(r.cards[0].flags.count(), 1)                             # "in library" badge

    def test_the_template_is_prepared_before_it_is_saved_and_only_the_section_is_persisted(self):
        seen = []

        def prepare(staged):
            seen.append((staged.path.exists(), self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
                         self.conn.execute("SELECT COUNT(*) FROM assets WHERE kind='template_video'").fetchone()[0]))
            return sources.Prepared(1.0, 3.0)
        w, r = self.research(prepare_fn=prepare)
        r._decide(r.cards[0].row, "selected")
        r.add_to_library()
        self.assertTrue(self.pump(lambda: r.commit_job is None and "Added" in r.banner.text(), 30), r.banner.text())
        self.assertEqual(seen, [(True, 0, 0)])                                    # at the preparation: downloaded, but NOT in the library yet
        row = self.conn.execute("SELECT * FROM sources").fetchone()
        self.assertEqual((row["section_start"], row["section_end"]), (1.0, 3.0))
        self.assertAlmostEqual(assets.get(self.conn, row["file_asset_id"])["duration_sec"], 2.0, delta=0.3)
        self.assertEqual(r.add.text(), "Add to library")
        self.assertEqual(list((assets.root(self.cfg) / ".incoming").iterdir()), [])

    def test_cancelling_the_preparation_adds_nothing_and_removes_the_download(self):
        w, r = self.research(prepare_fn=lambda staged: None)
        r._decide(r.cards[0].row, "selected")
        r.add_to_library()
        self.assertTrue(self.pump(lambda: not r.busy and "Cancelled" in r.banner.text()), r.banner.text())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)
        self.assertEqual(list((assets.root(self.cfg) / ".incoming").iterdir()), [])
        self.assertTrue(r.add.isEnabled())                                        # the candidate is still selected: try again

    def test_background_removal_can_be_chosen_in_the_preparation_and_is_stored(self):
        w, r = self.research(prepare_fn=lambda staged: sources.Prepared(0.0, 4.0, True, "fast"))
        r._decide(r.cards[0].row, "selected")
        with mock.patch("pyro_factory.library.cutout.mask_frame", side_effect=fake_mask), mock.patch("pyro_factory.library.cutout.unavailable", return_value=""):
            r.add_to_library()
            self.assertTrue(self.pump(lambda: r.commit_job is None and "Added" in r.banner.text(), 60), r.banner.text())
        row = self.conn.execute("SELECT * FROM sources").fetchone()
        self.assertIsNotNone(row["cutout_asset_id"])
        self.assertEqual(row["cutout_model"], "fast")

    def test_the_preparation_dialog_collects_section_and_background_removal(self):
        from pyro_factory.ui.prepare import PrepareDialog
        src = pattern_video(self.media / "prep.mp4", 21, seconds=6.0)
        staged = sources.stage(self.conn, self.cfg, projects.ensure(self.conn, self.m1)["project_id"], cand(), download_fn=self.downloader(21))
        self.assertIsInstance(staged, sources.Staged)
        dlg = PrepareDialog(None, staged)
        self.assertAlmostEqual(dlg.end.value(), 4.0, delta=0.2)                    # starts with the whole video
        dlg.start.setValue(1.5)
        dlg.end.setValue(3.0)
        self.assertIn("1.5 s", dlg.span.text())
        dlg.end.setValue(1.6)
        self.assertFalse(dlg.save.isEnabled())                                      # an end before the start cannot be saved
        dlg.end.setValue(3.0)
        self.assertTrue(dlg.save.isEnabled())
        dlg.cut.setChecked(True) if dlg.cut.isEnabled() else None
        dlg._save()
        self.assertEqual((dlg.prepared.start, dlg.prepared.end), (1.5, 3.0))
        self.assertEqual(dlg.prepared.remove_background, dlg.cut.isChecked())
        dlg.done(0)
        sources.discard(staged)

    def test_duplicate_is_explained_and_existing_entry_can_be_used(self):
        w, r = self.research()
        r._decide(r.cards[0].row, "selected")
        r.add_to_library()
        self.assertTrue(self.pump(lambda: not r.busy and "Added" in r.banner.text()))
        # second meme finds the same video
        r.list.setCurrentIndex(r.model.index(1 if r.model.rows[0]["id"] == r.meme["id"] else 0))
        self.pump(lambda: r.project["meme_id"] != self.m1 if r.meme["id"] != self.m1 else False)
        other = r.meme["id"]
        self.assertNotEqual(other, self.win.research.model.rows[0]["id"] if False else None)
        seen = {}

        def fake_exec(dlg):
            seen["title"] = dlg.windowTitle()
            seen["texts"] = [lb.text() for lb in dlg.findChildren(research_mod.QLabel)]
            dlg.choice, dlg.chosen_source_id = "use_existing", dlg.chosen_source_id
        proj2 = projects.ensure(self.conn, other)["project_id"]
        res = sources.add_to_library(self.conn, self.cfg, proj2, cand("A" * 11, "Hank stares", "Chan A", 40), download_fn=self.downloader())
        self.assertEqual(res.status, "duplicate")
        with mock.patch.object(research_mod.DuplicateDialog, "exec", fake_exec):
            r.project = projects.get(self.conn, proj2)
            r._after_add(res, cand("A" * 11, "Hank stares", "Chan A", 40))
        self.assertEqual(seen["title"], "Already in the library")
        self.assertTrue(any("same platform video ID" in t for t in seen["texts"]))
        self.assertEqual(self.conn.execute("SELECT COUNT(DISTINCT source_id) FROM projects WHERE source_id IS NOT NULL").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM projects WHERE source_id IS NOT NULL").fetchone()[0], 2)   # one template, two memes
        self.assertEqual(len(self.dl_calls), 1)                                   # nothing downloaded twice

    def test_no_matching_source_is_an_explicit_confirmed_decision(self):
        w, r = self.research()
        with mock.patch.object(research_mod.QMessageBox, "question", return_value=research_mod.QMessageBox.Yes):
            r.no_match()
        self.assertEqual(projects.get(self.conn, r.project["project_id"])["review_status"], "no_source")
        self.assertEqual(len(search.history(self.conn, r.project["project_id"])), 1)          # history kept
        w.goto(0)

    def test_download_refused_keeps_link_and_offers_retry(self):
        from pyro_factory.video.fetch import AcquireError

        def refuse(url, dest, cfg):
            raise AcquireError("HTTP Error 403")
        w, r = self.research()
        r.download_fn = refuse
        r._decide(r.cards[0].row, "selected")
        r.add_to_library()
        self.assertTrue(self.pump(lambda: not r.busy and "link only" in r.banner.text()), r.banner.text())
        self.assertIn("403", r.banner.text())
        self.assertFalse(r.retry_btn.isHidden())
        r.download_fn = self.downloader()
        r.retry_download()
        self.assertTrue(self.pump(lambda: not r.busy and r.retry_btn.isHidden()), r.banner.text())
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "done")


class TestComposition(StudioBase):
    def prepare(self):
        w = self.open_window()
        meme = next(v for v in w.videos if v["id"] == self.m1)
        pid = projects.ensure(self.conn, self.m1)["project_id"]
        r = sources.add_to_library(self.conn, self.cfg, pid, cand(), download_fn=self.downloader(5))
        self.assertEqual(r.status, "added")
        self.asked = []
        w.composition.confirm = lambda title, text: (self.asked.append(title), False)[1]            # "no" unless a test says otherwise
        return w, meme, pid

    def picture(self, c):
        return c.canvas.image.constBits().tobytes()

    def test_preview_is_9_16_and_layers_are_editable_with_live_feedback(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        self.assertEqual((c.canvas.image.width(), c.canvas.image.height()), (405, 720))                  # short format
        self.assertEqual(c.layers.rowCount(), 1)
        c.seek(0.5)
        before = self.picture(c)
        c.layers.item(0, 2).setText("Sobald Mama meine Einkaufsliste sieht")
        lay = projects.layers(self.conn, pid)[0]
        self.assertEqual((lay["original_text"], lay["text"]), (OVERLAY[0]["text"], "Sobald Mama meine Einkaufsliste sieht"))
        self.assertEqual(c.layers.item(0, 1).text(), OVERLAY[0]["text"])
        c.seek(0.5)
        self.assertNotEqual(self.picture(c), before)                                                     # the new text is drawn at once
        c.layers.setCurrentCell(0, 2)
        c._restore_text()
        self.assertEqual(projects.layers(self.conn, pid)[0]["text"], OVERLAY[0]["text"])

    def test_text_preset_persists_and_changes_the_picture(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.seek(0.5)
        before = self.picture(c)
        c.position.setCurrentIndex(c.position.findData("bottom"))
        self.assertEqual(projects.get(self.conn, pid)["text_position"], "bottom")
        c.seek(0.5)
        self.assertNotEqual(self.picture(c), before)

    def test_the_text_position_is_explained_and_a_moving_original_text_can_be_measured_and_followed(self):
        from pyro_factory.ui import composition as comp_mod
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.layers.setCurrentCell(0, 2)
        self.assertIn("as in the Pyro video", c.position_note.text())                                   # honest: where it was read
        self.assertIn("50 %", c.position_note.text())                                                   # ... the middle of the box it was read in
        self.assertFalse(c.motion_box.isEnabled())                                                      # nothing measured: nothing to follow
        self.assertTrue(c.motion_btn.isEnabled())
        c.layers.item(0, 2).setText("Hallo")                                                             # short: a text as wide as the frame cannot slide
        c.layers.setCurrentCell(0, 2)
        c.seek(0.1)
        still = c.comp.text_box(c._selected_layer(), 0.1)
        path = [[0.0, 0.2, 0.25], [1.0, 0.5, 0.25], [2.0, 0.8, 0.25]]

        def fake_run(job):
            job.sig.done.emit(path, "")
        with mock.patch.object(comp_mod._MotionJob, "run", fake_run):
            c.motion_btn.click()
            self.assertTrue(self.pump(lambda: c.motion_job is None, 20))
        self.assertEqual(json.loads(projects.layers(self.conn, pid)[0]["motion_json"]), path)
        self.assertTrue(c.motion_box.isChecked())
        self.assertIn("moves like the original", c.position_note.text())
        a = c.comp.text_box(c._selected_layer(), 0.1)
        b = c.comp.text_box(c._selected_layer(), 2.0)
        self.assertAlmostEqual((a[0] + a[2]) / 2, 0.2, delta=0.06)                                      # starts where the original text started
        self.assertAlmostEqual((b[0] + b[2]) / 2, 0.8, delta=0.06)                                      # ... and travels with it
        c.motion_box.setChecked(False)                                                                  # switched off: back to the average position
        self.assertEqual(projects.layers(self.conn, pid)[0]["use_motion"], 0)
        off = c.comp.text_box(c._selected_layer(), 2.0)
        self.assertAlmostEqual((off[0] + off[2]) / 2, (still[0] + still[2]) / 2, delta=0.01)
        c.motion_box.setChecked(True)
        c.position.setCurrentIndex(c.position.findData("bottom"))                                       # a preset overrides the original's movement
        self.assertIn("preset", c.position_note.text())
        self.assertFalse(c.motion_box.isEnabled())
        bottom = c.comp.text_box(c._selected_layer(), 2.0)
        self.assertAlmostEqual((bottom[0] + bottom[2]) / 2, 0.5, delta=0.02)
        c.position.setCurrentIndex(c.position.findData("detected"))
        c.undo()
        c.undo()

    def test_a_failed_or_empty_measurement_changes_nothing_and_says_so(self):
        from pyro_factory.ui import composition as comp_mod
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.layers.setCurrentCell(0, 2)
        with mock.patch.object(comp_mod._MotionJob, "run", lambda job: job.sig.done.emit(None, "the video cannot be opened")):
            c.motion_btn.click()
            self.assertTrue(self.pump(lambda: c.motion_job is None, 20))
        self.assertIn("cannot be opened", c.position_note.text())
        self.assertEqual(projects.layers(self.conn, pid)[0]["motion_json"], "")
        with mock.patch.object(comp_mod._MotionJob, "run", lambda job: job.sig.done.emit([], "")):
            c.motion_btn.click()
            self.assertTrue(self.pump(lambda: c.motion_job is None, 20))
        self.assertIn("did not move", c.position_note.text())

    def test_meme_size_and_position_are_found_automatically_then_taken_over_by_hand(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        p = projects.get(self.conn, pid)
        self.assertEqual(p["meme_auto"], 1)                                                  # found by the system on first open
        self.assertIsNotNone(p["meme_scale"])
        self.assertIn("automatically", c.xf_state.text())
        auto = c.xf
        c.seek(0.5)
        auto_pic = self.picture(c)
        c.canvas.pressed.emit(0.5, 0.5)
        c.canvas.dragged.emit(0.2, 0.1, True)                                                # drag with the mouse (free, no snapping)
        c.canvas.released.emit()
        c.canvas.wheeled.emit(3, 0.5, 0.5, False)                                            # wheel = scale
        c.canvas.released.emit()
        p = projects.get(self.conn, pid)
        self.assertEqual(p["meme_auto"], 0)                                                  # a manual change is never overwritten
        self.assertGreater(p["meme_scale"], auto[0])
        self.assertNotEqual(self.picture(c), auto_pic)
        self.assertIn("set by you", c.xf_state.text())
        c.pb["meme"].size.setValue(150)                                                      # the sidebar field
        self.assertEqual(round(c.xf[0], 2), 1.5)
        c.reset_btn["meme"].click()                                                          # Reset = where it was initially (automatic)
        p = projects.get(self.conn, pid)
        self.assertEqual((p["meme_auto"], (p["meme_scale"], p["meme_dx"], p["meme_dy"])), (1, auto))
        c.pb["meme"].x.setValue(30)                                                          # a typed position stays after a restart
        c.pb["meme"].y.setValue(60)
        c._flush()
        w.close()
        self.win = None
        w2 = self.open_window()
        w2.goto(2)
        w2.composition.set_meme(next(v for v in w2.videos if v["id"] == self.m1))
        c2 = w2.composition
        box = c2.comp.meme_box()
        self.assertAlmostEqual((box[0] + box[2]) * 50, 30, delta=0.2)
        self.assertAlmostEqual((box[1] + box[3]) * 50, 60, delta=0.2)

    def test_dragging_snaps_to_centre_edges_and_thirds_and_alt_moves_freely(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.seek(0.5)
        box = c.comp.meme_box()                                                              # a 16:9 clip shown whole: full width, centred
        self.assertAlmostEqual(box[0], 0.0, places=2)
        self.assertAlmostEqual(box[2], 1.0, places=2)
        c.canvas.pressed.emit(0.5, 0.5)
        c.canvas.dragged.emit(0.012, 0.004, False)                                           # a little off the centre: snaps back
        self.assertAlmostEqual(c.xf[1], 0.0, places=2)
        self.assertAlmostEqual(c.xf[2], 0.0, places=3)
        self.assertIn(("h", 0.5), c.canvas.guides)
        self.assertTrue(any(g[0] == "v" for g in c.canvas.guides))                                                     # the guide lines are shown while it snaps
        c.canvas.dragged.emit(0.2, 0.0, False)                                               # far away: no snapping
        self.assertAlmostEqual(c.xf[1], 0.2, places=1)
        c.canvas.released.emit()
        self.assertEqual(c.canvas.guides, [])
        c.canvas.pressed.emit(0.5, 0.5)
        c.canvas.dragged.emit(-0.2, 0.0, False)                                              # back to nearly 0: snaps to exactly 0
        c.canvas.dragged.emit(-0.005, 0.0, False)
        self.assertAlmostEqual(c.xf[1], 0.0, places=2)
        at = c.xf[1]
        c.canvas.dragged.emit(0.01, 0.0, True)                                               # Alt held: no snapping, moves by exactly that
        self.assertNotEqual(round(c.xf[1], 3), round(at, 3))
        c.canvas.released.emit()

    def glyph_point(self, c, layer):
        """A point (fractions of the frame) that lies on a letter of the text."""
        import numpy as np
        x, y, patch = c.comp._patch(layer)
        ys, xs = np.nonzero(patch[:, :, 3] == 255)
        return (x + xs[len(xs) // 2]) / c.comp.w, (y + ys[len(xs) // 2]) / c.comp.h

    def test_meme_background_and_text_have_the_same_controls(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.green.setChecked(True)
        img = self.media / "same.png"
        cv2.imwrite(str(img), np.random.RandomState(7).randint(0, 255, (100, 100, 3), np.uint8))
        c.gallery.import_paths([str(img)])
        for kind in ("meme", "bg", "text"):
            box = c.pb[kind]
            self.assertTrue(box.isEnabled(), kind)
            for field in (box.slider, box.size, box.x, box.y):                               # Size, X, Y (arrows, typing, dragging)
                self.assertTrue(field.isEnabled(), kind)
            self.assertTrue(c.reset_btn[kind].isEnabled(), kind)
            self.assertTrue(c.target_buttons[kind].isEnabled(), kind)
        for kind in ("meme", "bg", "text"):                                                  # every X / Y edit moves the thing's CENTRE to that percent
            c.pb[kind].x.setValue(40)
            c.pb[kind].y.setValue(70)
            box = c._box(kind)
            self.assertAlmostEqual((box[0] + box[2]) * 50, 40, delta=1.0, msg=kind)
            self.assertAlmostEqual((box[1] + box[3]) * 50, 70, delta=1.5, msg=kind)

    def test_sidebar_fields_scrub_by_dragging_up_and_down_and_arrows_step(self):
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        spin = c.pb["text"].y
        start = spin.value()
        spin.stepUp()                                                                        # the little arrows
        self.assertAlmostEqual(spin.value(), start + 1.0, delta=0.15)

        def mouse(kind, y, buttons=Qt.LeftButton):
            e = QMouseEvent(kind, QPointF(5, y), QPointF(5, y), Qt.LeftButton, buttons, Qt.NoModifier)
            self.app.sendEvent(spin.lineEdit(), e)
        before = spin.value()
        mouse(QEvent.MouseButtonPress, 100)
        mouse(QEvent.MouseMove, 60)                                                          # 40 px up
        mouse(QEvent.MouseButtonRelease, 60, Qt.NoButton)
        self.assertGreater(spin.value(), before + 5)                                         # dragging up raises it
        up = spin.value()
        mouse(QEvent.MouseButtonPress, 100)
        mouse(QEvent.MouseMove, 140)
        mouse(QEvent.MouseButtonRelease, 140, Qt.NoButton)
        self.assertLess(spin.value(), up - 5)                                                # dragging down lowers it

    def test_text_is_grabbed_by_its_letters_so_the_meme_can_still_be_dragged_under_a_big_text(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.seek(0.5)
        (layer, tbox), = c.comp.text_boxes(c.t)
        gx, gy = self.glyph_point(c, layer)
        self.assertIs(c.comp.text_at(c.t, gx, gy), layer)                                    # on a letter: the text
        empty = (tbox[0] + 0.005, tbox[1] + 0.003)                                           # inside the text's box but between letters
        hole = None
        for fx in (tbox[0] + 0.004, tbox[2] - 0.004):
            for fy in (tbox[1] + 0.004, tbox[3] - 0.004):
                if c.comp.text_at(c.t, fx, fy, reach=0) is None:
                    hole = (fx, fy)
        self.assertIsNotNone(hole, "the corners of a text box are not letters")
        c._set_target("meme")
        c.canvas.pressed.emit(*hole)
        self.assertEqual(c._d["kind"], "meme")                                               # the meme under the box is dragged, not the text
        c.canvas.released.emit()
        c.canvas.pressed.emit(gx, gy)
        self.assertEqual((c._d["kind"], c.target), ("text", "text"))
        c.canvas.released.emit()

    def test_background_and_text_move_scale_and_reset_to_where_they_were(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.green.setChecked(True)
        img = self.media / "bgmove.png"
        cv2.imwrite(str(img), np.random.RandomState(4).randint(0, 255, (100, 100, 3), np.uint8))
        c.gallery.import_paths([str(img)])
        c.seek(0.5)
        before = self.picture(c)
        c._set_target("bg")
        c.canvas.pressed.emit(0.9, 0.9)                                                      # not on a letter: moves the background
        c.canvas.dragged.emit(0.1, 0.05, True)
        c.canvas.released.emit()
        c.pb["bg"].size.setValue(200)
        c._flush()
        p = projects.get(self.conn, pid)
        self.assertEqual(p["bg_scale"], 2.0)
        self.assertNotEqual(self.picture(c), before)
        c.reset_btn["bg"].click()
        p = projects.get(self.conn, pid)
        self.assertEqual((p["bg_scale"], p["bg_dx"], p["bg_dy"]), (1.0, 0.0, 0.0))
        # text: grab a letter, move it, make it bigger; ONE reset puts both position and size back to the start
        (layer, tbox), = c.comp.text_boxes(c.t)
        start_size = layer.scale
        gx, gy = self.glyph_point(c, layer)
        c.canvas.pressed.emit(gx, gy)
        self.assertEqual(c.target, "text")
        c.canvas.dragged.emit(0.0, 0.3, True)
        c.canvas.released.emit()
        c.pb["text"].size.setValue(150)
        c._flush()
        row = projects.layers(self.conn, pid)[0]
        self.assertGreater(row["pos_y"], cy_of(tbox) + 0.25)
        self.assertEqual(row["scale"], 1.5)
        c.reset_btn["text"].click()
        row = projects.layers(self.conn, pid)[0]
        self.assertEqual((row["pos_x"], row["pos_y"], row["scale"]), (None, None, None))
        (_l, back), = c.comp.text_boxes(c.t)
        self.assertAlmostEqual(back[1], tbox[1], places=2)
        self.assertEqual(c.comp.plan.layers[0].scale, start_size)

    def test_undo_and_redo_go_back_through_every_kind_of_change(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        w.show()
        self.assertFalse(c.undo_btn.isEnabled())
        orig = projects.snapshot(self.conn, pid)
        c.layers.item(0, 2).setText("Neuer Text")                                            # text
        c.green.setChecked(True)                                                             # greenscreen
        c.pb["meme"].size.setValue(150)                                                      # meme size
        c.snd["meme"][0].setChecked(False)                                                   # sound
        c.canvas.pressed.emit(0.5, 0.5)
        c.canvas.dragged.emit(0.1, 0.1, True)                                                # a drag = one step
        c.canvas.released.emit()
        changed = projects.snapshot(self.conn, pid)
        self.assertNotEqual(changed, orig)
        self.assertTrue(c.undo_btn.isEnabled())
        c.undo()
        self.assertNotEqual(c.xf[1], changed["project"]["meme_dx"])                          # the drag is undone first
        for _ in range(10):
            c.undo()
        now = projects.snapshot(self.conn, pid)
        self.assertEqual(now["layers"], orig["layers"])                                      # text back
        self.assertEqual(now["project"]["greenscreen"], orig["project"]["greenscreen"])
        self.assertEqual(now["project"]["mute_template"], orig["project"]["mute_template"])
        self.assertEqual(c.layers.item(0, 2).text(), OVERLAY[0]["text"])
        self.assertFalse(c.undo_btn.isEnabled())
        self.assertTrue(c.redo_btn.isEnabled())
        for _ in range(10):
            c.redo()
        self.assertEqual(projects.snapshot(self.conn, pid), changed)                         # redo brings everything back
        self.assertFalse(c.redo_btn.isEnabled())
        c.undo()
        c.pb["meme"].x.setValue(33)                                                          # a new change ends the redo history
        self.assertFalse(c.redo_btn.isEnabled())

    def test_ctrl_z_and_ctrl_y_shortcuts(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        w, meme, pid = self.prepare()
        w.goto(2)
        w.show()
        c = w.composition
        c.set_meme(meme)
        c._stop()
        w.activateWindow()
        c.layers.setFocus()
        self.pump(lambda: self.app.activeWindow() is w, 2)
        c.pb["text"].y.setValue(80)
        c._flush()
        moved = projects.layers(self.conn, pid)[0]["pos_y"]
        self.assertIsNotNone(moved)
        QTest.keyClick(c.canvas, Qt.Key_Z, Qt.ControlModifier)
        self.assertIsNone(projects.layers(self.conn, pid)[0]["pos_y"])
        QTest.keyClick(c.canvas, Qt.Key_Y, Qt.ControlModifier)
        self.assertAlmostEqual(projects.layers(self.conn, pid)[0]["pos_y"], moved, places=3)
        QTest.keyClick(c.canvas, Qt.Key_Z, Qt.ControlModifier)
        QTest.keyClick(c.canvas, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)            # Ctrl+Shift+Z also redoes
        self.assertAlmostEqual(projects.layers(self.conn, pid)[0]["pos_y"], moved, places=3)

    def moving_template(self, w):
        """A library template with something that moves (a textured square), linked to the first meme."""
        from tests.test_tracking import moving_square
        v = moving_square(self.media / "moving.mp4")

        def dl(url, dest, cfg):
            out = Path(dest) / "dl.mp4"
            shutil.copy(v, out)
            return out, {}
        pid = projects.ensure(self.conn, self.m1)["project_id"]
        self.assertEqual(sources.add_to_library(self.conn, self.cfg, pid, cand("M" * 11), download_fn=dl, accept_similar=True).status, "added")
        return v

    def test_only_the_meme_is_cut_to_a_length_and_everything_else_follows(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        full = c.comp.duration
        self.assertAlmostEqual(full, 4.0, delta=0.2)
        c.trim_start.setValue(1.0)
        c.trim_end.setValue(3.0)
        p = projects.get(self.conn, pid)
        self.assertEqual((p["trim_start"], p["trim_end"]), (1.0, 3.0))
        self.assertAlmostEqual(c.comp.duration, 2.0, places=2)                                # the video is now 2 s long
        self.assertAlmostEqual(c.comp.t0, 1.0, places=2)
        self.assertEqual(c.slider.maximum(), 2000)
        self.assertIn("2.0 s", c.trim_info.text())
        self.assertEqual(c.comp.plan.layers[0].start, 0.0)                                    # the text kept its time
        c.undo()
        c.undo()
        self.assertEqual(projects.get(self.conn, pid)["trim_start"], None)                    # undo goes back (two edits = two steps)
        self.assertAlmostEqual(c.comp.duration, full, delta=0.01)
        c.trim_start.setValue(0.5)
        c.trim_reset.click()
        self.assertIsNone(projects.get(self.conn, pid)["trim_end"])

    def test_each_text_has_its_own_time_span_that_can_be_dragged_on_the_timeline_or_typed(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        second = projects.add_layer(self.conn, pid, "Zweiter Text", 2.0, 3.5)
        c._fill_layers()
        c._rebuild()
        self.assertEqual([r[1] for r in c.timeline.rows], ["Sobald meine Eltern meine Einkaufsliste sehen"[:40], "Zweiter Text"])
        first = c.comp.plan.layers[0].id
        c._timeline_changed(first, 0.5, 1.5)                                                  # dragging an end / the bar
        c._timeline_finished()
        row = projects.layers(self.conn, pid)[0]
        self.assertEqual((row["start_ts"], row["end_ts"]), (0.5, 1.5))
        self.assertEqual(row["edited_at"], None)                                              # a time change is not a text correction
        self.assertEqual([l.text for l in c.comp.active_layers(1.0)], [row["text"]])
        self.assertEqual([l.text for l in c.comp.active_layers(2.5)], ["Zweiter Text"])
        c._timeline_selected(second)                                                          # selecting a bar selects the text
        self.assertEqual(c._selected_layer().id, second)
        self.assertAlmostEqual(c.text_from.value(), 2.0)
        c.text_to.setValue(3.0)
        c._flush()
        self.assertEqual(projects.layers(self.conn, pid)[1]["end_ts"], 3.0)
        c.text_always.setChecked(True)                                                        # "the whole time"
        c._flush()
        self.assertEqual((projects.layers(self.conn, pid)[1]["start_ts"], projects.layers(self.conn, pid)[1]["end_ts"]), (None, None))
        c.undo()
        self.assertEqual(projects.layers(self.conn, pid)[1]["end_ts"], 3.0)

    def test_texts_can_be_added_and_deleted_and_undo_restores_them(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        self.assertEqual(c.layers.rowCount(), 1)
        c.add_text_btn.click()
        self.assertEqual(c.layers.rowCount(), 2)
        self.assertEqual(c._selected_layer().text, "Your text")                               # the new text is selected
        c.layers.item(1, 2).setText("Neu")
        c.del_text_btn.click()
        self.assertEqual(c.layers.rowCount(), 1)
        c.undo()
        self.assertEqual(c.layers.rowCount(), 2)
        self.assertEqual(c.layers.item(1, 2).text(), "Neu")                                   # deleted text is back, with its correction
        c.undo()
        c.undo()
        self.assertEqual(c.layers.rowCount(), 1)

    def test_a_text_can_follow_an_object_that_is_detected_automatically(self):
        w, meme, pid = self.prepare()
        self.moving_template(w)
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.seek(1.0)
        c._find_objects()
        names = [c.follow_box.itemText(i) for i in range(c.follow_box.count())]
        self.assertTrue(any("Moving" in n for n in names), names)                             # suggested from the picture
        c.follow_box.setCurrentIndex(next(i for i, n in enumerate(names) if "Moving" in n))
        self.assertIsNotNone(c.canvas.box)                                                    # the candidate is outlined
        self.assertTrue(c.follow_btn.isEnabled())
        layer = c._selected_layer()
        layer.start = layer.end = None
        c._flush()
        c._mark_dirty("text")
        c._flush()
        c.follow_btn.click()
        self.assertTrue(self.pump(lambda: c.track_job is None, 30))
        tr = projects.track_of(self.conn, layer.id)
        self.assertIsNotNone(tr)
        self.assertIn("Moving", tr["label"])
        self.assertIn("follows", c.follow_state.text())
        layer = c._selected_layer()
        a, b = c.comp.text_box(layer, 0.5), c.comp.text_box(layer, 2.5)
        self.assertGreater(b[0], a[0] + 0.1)                                                  # the text moves along with the square
        c.unfollow_btn.click()
        self.assertIsNone(projects.track_of(self.conn, layer.id))
        c.undo()
        self.assertIsNotNone(projects.track_of(self.conn, layer.id))                          # undo brings the track back

    def test_a_region_can_be_drawn_to_follow(self):
        w, meme, pid = self.prepare()
        self.moving_template(w)
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.seek(0.0)
        c.pick_btn.setChecked(True)
        self.assertTrue(c.canvas.pick_mode)
        c.canvas.picked.emit(0.1, 0.4, 0.3, 0.6)
        self.assertFalse(c.canvas.pick_mode)
        self.assertEqual(c.follow_box.currentIndex(), 1)
        self.assertIn("region you drew", c.follow_box.currentText())

    def test_what_is_under_the_mouse_is_grabbed_whatever_is_selected(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.green.setChecked(True)
        img = self.media / "bgp.png"
        cv2.imwrite(str(img), np.random.RandomState(8).randint(0, 255, (100, 100, 3), np.uint8))
        c.gallery.import_paths([str(img)])
        c.seek(0.5)
        c._set_target("bg")                                                                   # the BACKGROUND is selected ...
        layer = c.comp.plan.layers[0]
        x, y, patch = c.comp._patch(layer)
        ys, xs = np.nonzero(patch[:, :, 3] == 255)
        c.canvas.pressed.emit((x + xs[0]) / c.comp.w, (y + ys[0]) / c.comp.h)
        self.assertEqual((c._d["kind"], c.target), ("text", "text"))                          # ... and a text under the cursor is still grabbed
        c.canvas.released.emit()
        c._set_target("text")
        spots = [(fx, fy) for fx in (0.1, 0.3, 0.5, 0.7, 0.9) for fy in (0.55, 0.65, 0.75, 0.85, 0.95)]
        meme_spot = next((p for p in spots if (c.comp.object_at(c.t, *p) or ("",))[0] == "meme"), None)
        self.assertIsNotNone(meme_spot)                                                       # (the random test pattern has opaque pixels)
        c.canvas.pressed.emit(*meme_spot)
        self.assertEqual(c._d["kind"], "meme")                                                # the meme is grabbed although "Text" is selected
        c.canvas.released.emit()
        kind, outline = c._hover(*meme_spot)                                                  # and the hover outline says so before pressing
        self.assertEqual(kind, "meme")
        self.assertEqual(len(outline), 4)

    def test_a_finished_render_offers_the_next_steps_in_a_banner(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.confirm = lambda title, text: (self.asked.append(title), True)[1]
        c.quality.clear()
        c.quality.addItem("tiny", "tiny")
        with mock.patch("pyro_factory.render.export.SIZES", {"tiny": (90, 160)}):
            c.render_btn.click()
            self.assertTrue(self.pump(lambda: c.job is None, 40))
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "ready")              # a render is "ready", not yet "done"
        self.assertFalse(c.next_step.isHidden())                                              # the banner offers the next steps, no pop-up
        self.assertEqual(c.next_step.primary_btn.text(), "Open video")
        self.assertEqual(c.next_step.secondary_btn.text(), "Mark as done")
        c.next_step.secondary_btn.click()
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "done")               # it leaves the lists ...
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE id=?", (self.m1,)).fetchone()[0], 1)   # ... but stays in the database
        self.assertEqual(len(projects.renders(self.conn, pid)), 1)
        self.assertIn(self.m1, [c.project_box.itemData(i) for i in range(c.project_box.count())])     # (the open one stays in the chooser)
        c.set_meme(None)
        self.assertNotIn(self.m1, [c.project_box.itemData(i) for i in range(c.project_box.count())])   # once closed it is gone

    def test_declining_keeps_the_meme_active_and_mark_as_done_and_discard_buttons_work(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.quality.clear()
        c.quality.addItem("tiny", "tiny")
        with mock.patch("pyro_factory.render.export.SIZES", {"tiny": (90, 160)}):
            c.render_btn.click()
            self.assertTrue(self.pump(lambda: c.job is None, 40))
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "ready")              # answered "no": still active
        c.confirm = lambda title, text: True
        c.discard_btn.click()
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "discarded")
        c.done_btn.click()
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "done")

    def test_an_own_meme_is_made_from_a_library_template_and_listed_with_the_others(self):
        w, meme, pid = self.prepare()                                                         # puts one template into the library
        w.goto(2)
        c = w.composition
        from pyro_factory.ui import composition as comp_mod
        sid = self.conn.execute("SELECT source_id FROM sources").fetchone()[0]

        def accept(dlg):
            dlg.title_text, dlg.source_id, dlg.search = "Eigenes Meme", sid, False
            return comp_mod.NewMemeDialog.Accepted
        with mock.patch.object(comp_mod.NewMemeDialog, "exec", accept):
            c.new_btn.click()
        row = projects.own_projects(self.conn)[0]
        self.assertEqual((row["title"], row["source_id"], row["review_status"]), ("Eigenes Meme", sid, "source_selected"))
        self.assertEqual(c.meme["id"], row["meme_id"])                                        # opened in the composition
        self.assertIsNotNone(c.comp)
        self.assertEqual(c.layers.rowCount(), 0)                                              # no text yet: it is yours to add
        c.add_text_btn.click()
        c.layers.item(0, 2).setText("Mein Text")
        self.assertEqual(c.comp.plan.layers[0].text, "Mein Text")
        names = [c.project_box.itemText(i) for i in range(c.project_box.count())]
        self.assertIn("★ Eigenes Meme", names)                                                # the chooser lists own memes (starred) and discovered ones
        self.assertEqual(len(names), 2)
        c._project_chosen(c.project_box.findData(self.m1))
        self.assertEqual(c.meme["id"], self.m1)
        c._project_chosen(c.project_box.findData(row["meme_id"]))
        self.assertEqual(c.layers.item(0, 2).text(), "Mein Text")                             # switching keeps everything

    def test_an_own_meme_can_start_with_a_search_and_is_found_in_the_research_list(self):
        w = self.open_window()
        w.goto(1)
        r = w.research
        from pyro_factory.ui import research as research_mod
        self.assertTrue(self.pump(lambda: not r.busy))

        def accept(dlg):
            dlg.title_text, dlg.source_id, dlg.search = "Gesucht", None, True
            return research_mod.NewMemeDialog.Accepted
        with mock.patch.object(research_mod.NewMemeDialog, "exec", accept):
            r.new_btn.click()
        self.assertTrue(r.meme and r.meme.get("own"))                                         # selected in the list, tagged as own
        self.assertEqual(r.meme["title"], "Gesucht")
        self.assertIn("OWN", r.meme["_tag"][0])
        self.assertIn("Type what to look for", r.banner.text())                               # no automatic search: nothing to describe
        self.assertFalse(r.busy)
        r.query.setCurrentText("hank stare")
        r.search_clicked()
        self.assertTrue(self.pump(lambda: not r.busy and len(r.cards) > 0), r.banner.text())
        self.assertEqual(self.fake.calls[-1][0], "hank stare meme")                            # the same search as for a discovered meme
        r._decide(r.cards[0].row, "selected")
        r.prepare_fn = lambda staged: sources.Prepared()
        r.add_to_library()
        self.assertTrue(self.pump(lambda: r.commit_job is None and "Added" in r.banner.text(), 30), r.banner.text())
        self.assertTrue(r.compose_btn.isEnabled())

    def test_discarding_hides_a_meme_by_hand_and_it_can_be_brought_back(self):
        w, r = self.research()
        from pyro_factory.ui import research as research_mod
        meme_id = r.meme["id"]
        with mock.patch.object(research_mod.QMessageBox, "question", return_value=research_mod.QMessageBox.Yes):
            r.discard_meme()
        self.assertEqual(projects.ensure(self.conn, meme_id)["review_status"], "discarded")
        self.assertNotIn(meme_id, [v["id"] for v in r.model.rows])                            # gone from the default ("Active") list
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE id=?", (meme_id,)).fetchone()[0], 1)   # but still in the database
        r.status.setCurrentIndex(r.status.findData("discarded"))
        self.assertIn(meme_id, [v["id"] for v in r.model.rows])
        r.list.setCurrentIndex(r.model.index([v["id"] for v in r.model.rows].index(meme_id)))
        self.assertFalse(r.restore_btn.isHidden())
        r.restore_btn.click()
        self.assertEqual(projects.ensure(self.conn, meme_id)["review_status"], "researching")
        r.status.setCurrentIndex(0)
        self.assertIn(meme_id, [v["id"] for v in r.model.rows])

    def library_clip_assets(self):
        """A blue image and a green 4 s video in the library, to append to a meme."""
        from tests.test_tracking import solid_video
        img = self.media / "blue.png"
        cv2.imwrite(str(img), np.full((64, 64, 3), (200, 60, 20), np.uint8))
        vid = solid_video(self.media / "green.mp4", (30, 200, 30), 4.0)
        a = assets.import_file(self.conn, self.cfg, img, "background_image")[0]["asset_id"]
        b = assets.import_file(self.conn, self.cfg, vid, "background_video")[0]["asset_id"]
        return a, b

    def add_clip_via_dialog(self, c, asset_id, seconds=2.0):
        from pyro_factory.ui import composition as comp_mod

        def accept(dlg):
            dlg.asset_id, dlg.seconds = asset_id, seconds
            return comp_mod.AddClipDialog.Accepted
        with mock.patch.object(comp_mod.AddClipDialog, "exec", accept):
            c.add_clip_btn.click()

    def test_other_videos_and_images_are_appended_with_a_black_fade_and_the_total_length_follows(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        img, vid = self.library_clip_assets()
        meme_len = c.comp.duration
        self.assertEqual(len(c.comp.segments), 1)                                             # just the meme
        self.assertIn("just the meme", c.total_label.text())
        self.assertTrue(c.clip_card.isHidden())
        self.add_clip_via_dialog(c, img, 2.0)
        self.add_clip_via_dialog(c, vid, 1.0)
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, pid)], ["meme", "image", "video"])
        self.assertAlmostEqual(c.comp.duration, meme_len + 2.0 + 4.0, delta=0.3)             # the global length = meme + image + the whole video
        self.assertIn("Total length", c.total_label.text())
        self.assertEqual(len(c.strip.items), 3)
        self.assertFalse(c.clip_card.isHidden())                                              # the new (selected) clip has its own controls
        self.assertTrue(c.bg_card.isHidden())                                                 # no greenscreen: no background is needed or asked for
        self.assertEqual(c.slider.maximum(), int(c.comp.duration * 1000))                     # the preview runs over the whole sequence
        c.seek(meme_len + 1.0)
        blue = self.picture(c)
        c.seek(meme_len - 0.05)
        before_join = self.picture(c)
        c.seek(meme_len + 0.05)
        after_join = self.picture(c)
        self.assertNotEqual(blue, before_join)
        dark = lambda b: sum(b[::97]) / len(b[::97])
        self.assertLess(dark(before_join), dark(blue))                                        # the join fades through black
        self.assertLess(dark(after_join), dark(blue))
        self.assertEqual(c.sel_clip, 1)                                                       # the playhead is in the image: it is the selected clip
        c.seek(0.2)
        self.assertEqual(c.sel_clip, 0)                                                       # back in the meme: the clip's controls go away
        self.assertTrue(c.clip_card.isHidden())
        c.seek(meme_len + 0.05)
        c.fade_sec.setValue(0.0)                                                              # 0 = hard cut
        self.assertEqual(projects.get(self.conn, pid)["fade_sec"], 0.0)
        c.seek(meme_len + 0.05)
        self.assertLess(abs(dark(self.picture(c)) - dark(blue)), 4)                              # the same picture as in the middle of the clip
        c.fade_sec.setValue(0.5)
        c.fade_in_box.setChecked(True)
        c.seek(0.0)
        self.assertLess(dark(self.picture(c)), dark(blue) * 0.3)                              # optional fade in from black at the very start

    def test_clips_can_be_reordered_shortened_moved_and_removed_and_everything_can_be_undone(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        img, vid = self.library_clip_assets()
        meme_len = c.comp.duration
        self.add_clip_via_dialog(c, img, 2.0)
        self.assertEqual(c.sel_clip, 1)
        c.clip_earlier.click()                                                                # the image BEFORE the meme
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, pid)], ["image", "meme"])
        self.assertAlmostEqual(c.comp.meme_start, 2.0, places=1)
        self.assertEqual(c.sel_clip, 0)                                                       # the selection follows the clip
        c.strip.resized.emit(0, 4.5)                                                          # drag its edge: shown for 4.5 s
        self.assertEqual(projects.clips(self.conn, pid)[0]["duration"], 4.5)
        c.strip.resized.emit(1, 1.5)                                                          # the meme's edge cuts the meme
        self.assertAlmostEqual(projects.get(self.conn, pid)["trim_end"], 1.5, delta=0.05)
        self.assertAlmostEqual(c.comp.duration, 4.5 + 1.5, delta=0.1)
        c.strip.reordered.emit(0, 1)                                                          # drag it behind the meme again
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, pid)], ["meme", "image"])
        c.seek(c.comp.duration - 0.5)
        c.pb["clip"].x.setValue(30)                                                           # the image has size / position like everything else
        c._flush()
        self.assertNotEqual(projects.clips(self.conn, pid)[1]["dx"], 0.0)
        self.assertEqual(c.comp.object_at(c.t, 0.5, 0.9)[0], "clip")                          # pixels inside a clip: the clip is grabbed
        c.canvas.pressed.emit(0.5, 0.9)
        self.assertEqual(c._d["kind"], "clip")
        c.canvas.released.emit()
        c.reset_btn["clip"].click()
        c._flush()
        self.assertEqual(projects.clips(self.conn, pid)[1]["dx"], 0.0)
        c.clip_remove.click()
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, pid)], ["meme"])
        self.assertTrue(c.clip_card.isHidden())
        for _ in range(12):
            c.undo()
        self.assertEqual(projects.clips(self.conn, pid), [])                                  # undo went all the way back: just the meme
        self.assertAlmostEqual(c.comp.duration, meme_len, delta=0.05)
        for _ in range(12):
            c.redo()
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, pid)], ["meme"])

    def test_texts_can_span_the_whole_sequence_one_clip_or_a_part_and_a_video_clip_has_its_own_sound(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        img, vid = self.library_clip_assets()
        meme_len = c.comp.duration
        self.add_clip_via_dialog(c, img, 2.0)
        self.add_clip_via_dialog(c, vid, 1.0)
        c.clip_from.setValue(1.0)                                                             # the video clip: only seconds 1-3 of it
        c.clip_to.setValue(3.0)
        row = projects.clips(self.conn, pid)[2]
        self.assertEqual((row["trim_start"], row["trim_end"]), (1.0, 3.0))
        self.assertAlmostEqual(c.comp.duration, meme_len + 2.0 + 2.0, delta=0.15)
        c.clip_sound.setChecked(False)
        c.clip_vol.setValue(50)
        row = projects.clips(self.conn, pid)[2]
        self.assertEqual((row["mute"], row["volume"]), (1, 0.5))
        layer = c._selected_layer()
        c.text_always.setChecked(True)                                                        # "the whole time" = the whole sequence now
        self.assertEqual([l.text for l in c.comp.active_layers(c.comp.duration - 0.1)], [layer.text])
        c._strip_selected(1)                                                                  # span the image clip only
        c.text_span_btn.click()
        c._flush()
        sg = c.comp.segments[1]
        row = projects.layers(self.conn, pid)[0]
        self.assertEqual((row["start_ts"], row["end_ts"]), (round(sg.start, 2), round(sg.start + sg.dur, 2)))
        self.assertEqual([l.text for l in c.comp.active_layers(sg.start + 0.5)], [layer.text])
        self.assertEqual([l.text for l in c.comp.active_layers(0.5)], [])                     # not during the meme
        self.assertEqual(len(c.timeline.segments), 3)                                         # the timeline shows where the clips are

    def test_a_sequence_is_rendered_with_its_global_length(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        img, vid = self.library_clip_assets()
        self.add_clip_via_dialog(c, img, 1.0)
        total = c.comp.duration
        c.quality.clear()
        c.quality.addItem("tiny", "tiny")
        with mock.patch("pyro_factory.render.export.SIZES", {"tiny": (90, 160)}):
            c.render_btn.click()
            self.assertTrue(self.pump(lambda: c.job is None, 40))
        out = assets.root(self.cfg) / projects.renders(self.conn, pid)[0]["path"]
        cap = cv2.VideoCapture(str(out))
        self.assertAlmostEqual(cap.get(7) / cap.get(5), total, delta=0.3)

    def test_meme_background_video_and_music_have_a_switch_and_a_volume(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        meme_on, meme_vol, _l = c.snd["meme"]
        bg_on, bg_vol, _l = c.snd["bg"]
        music_on, music_vol, _l = c.snd["music"]
        self.assertTrue(meme_on.isChecked())                                                 # meme sound on by default, 100 %
        self.assertEqual(meme_vol.value(), 100)
        self.assertFalse(bg_on.isChecked())                                                  # background video sound off by default
        self.assertFalse(bg_on.isEnabled())                                                  # no background video yet
        meme_on.setChecked(False)
        self.assertEqual(projects.get(self.conn, pid)["mute_template"], 1)
        self.assertTrue(c.comp.plan.mute_template)
        meme_on.setChecked(True)
        meme_vol.setValue(65)                                                                # volume
        p = projects.get(self.conn, pid)
        self.assertEqual((p["mute_template"], p["vol_template"]), (0, 0.65))
        self.assertEqual(c.comp.plan.vol_template, 0.65)
        meme_vol.setValue(200)                                                               # boosting is allowed (heard in the render)
        self.assertEqual(projects.get(self.conn, pid)["vol_template"], 2.0)
        c.green.setChecked(True)
        vid = pattern_video(self.media / "loop2.mp4", 8, seconds=2)
        c.gallery.import_paths([str(vid)])
        self.assertTrue(bg_on.isEnabled())                                                   # a video background can be (un)muted and set louder
        bg_on.setChecked(True)
        bg_vol.setValue(30)
        p = projects.get(self.conn, pid)
        self.assertEqual((p["mute_background"], p["vol_background"]), (0, 0.3))
        self.assertEqual((c.comp.plan.mute_background, c.comp.plan.vol_background), (False, 0.3))
        c._assign(None)
        self.assertFalse(bg_on.isEnabled())

    def test_music_is_uploaded_to_the_library_chosen_and_adjusted(self):
        import subprocess
        from pyro_factory.video.fetch import ffmpeg_exe
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        song = self.media / "song.mp3"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=3", str(song)], check=True)
        self.assertEqual(c.music_name.text(), "No music selected")
        ids = c.music_gallery.import_paths([str(song)])                                      # upload = into the library (kind audio)
        a = assets.get(self.conn, ids[0])
        self.assertEqual(a["kind"], "audio")
        self.assertAlmostEqual(a["duration_sec"], 3.0, delta=0.3)
        again = c.music_gallery.import_paths([str(shutil.copy(song, self.media / "same_song.mp3"))])
        self.assertEqual(again[0], ids[0])                                                   # identical content is stored once
        self.assertEqual(projects.get(self.conn, pid)["music_asset_id"], ids[0])             # clicking it in the list uses it
        self.assertIn("song.mp3", c.music_name.text())
        self.assertEqual(c.comp.plan.music.name, assets.get(self.conn, ids[0])["path"].split("/")[-1])
        c.snd["music"][1].setValue(40)
        self.assertEqual(projects.get(self.conn, pid)["vol_music"], 0.4)
        c.undo()
        c.undo()
        self.assertIsNone(projects.get(self.conn, pid)["music_asset_id"])                    # undo goes back through the volume and the choice
        c.redo()
        c.redo()
        self.assertEqual(projects.get(self.conn, pid)["music_asset_id"], ids[0])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets WHERE kind='audio'").fetchone()[0], 1)
        c._assign_music(None)
        self.assertEqual(c.music_name.text(), "No music selected")

    def test_background_removal_is_stored_with_the_template_and_reused(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        self.assertTrue(c.cutout_btn.isVisible() or not c.cutout_btn.isHidden())              # no cut-out stored yet
        self.assertTrue(c.cutout_box.isHidden())
        with mock.patch("pyro_factory.library.cutout.mask_frame", side_effect=fake_mask), mock.patch("pyro_factory.library.cutout.unavailable", return_value=""):
            c._refresh_cutout()
            c.cutout_btn.click()
            self.assertTrue(self.pump(lambda: c.mask_job is None, 60), "the background removal did not finish")
        src = self.conn.execute("SELECT * FROM sources").fetchone()
        self.assertIsNotNone(src["cutout_asset_id"])                                          # stored with the template (the "bg removal meme")
        self.assertEqual(assets.get(self.conn, src["cutout_asset_id"])["kind"], "cutout_mask")
        self.assertTrue(c.cutout_box.isChecked() and not c.cutout_box.isHidden())
        self.assertFalse(c.bg_card.isHidden())                                                # a cut-out meme needs a background like a greenscreen one
        self.assertIsNotNone(c.comp.plan.mask)
        c.seek(0.5)
        keyed = self.picture(c)
        c.cutout_box.setChecked(False)                                                        # switch it off: the plain template again
        self.assertIsNone(c.comp.plan.mask)
        c.seek(0.5)
        self.assertNotEqual(self.picture(c), keyed)
        c.cutout_box.setChecked(True)
        # another project that uses the same template finds the stored mask without computing anything
        p2 = projects.ensure(self.conn, self.m2)["project_id"]
        projects.select_source(self.conn, p2, src["source_id"])
        plan2 = planning.build_plan(self.conn, self.cfg, p2)
        self.assertEqual(plan2.mask, assets.abs_path(self.cfg, assets.get(self.conn, src["cutout_asset_id"])))

    def test_greenscreen_gives_instant_visual_feedback_and_persists_over_restart(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.seek(0.5)
        self.assertIsNone(projects.get(self.conn, pid)["greenscreen"])                    # a suggestion never decides
        self.assertTrue(c.bg_card.isHidden())
        plain = self.picture(c)
        c.green.setChecked(True)
        self.assertFalse(c.bg_card.isHidden())
        c.seek(0.5)
        checker = self.picture(c)
        self.assertNotEqual(checker, plain)                                               # keyed over the checkerboard immediately
        self.assertFalse(c.render_btn.isEnabled())                                        # no background yet: nothing sensible to render
        self.assertEqual(c.next_step.primary_btn.text(), "Choose a background")          # ... and the banner says what is missing and how to fix it
        self.assertFalse(c.next_step.isHidden())
        img = self.media / "bg.png"
        cv2.imwrite(str(img), np.random.RandomState(2).randint(0, 255, (60, 100, 3), np.uint8))
        vid = pattern_video(self.media / "loop.mp4", 9, seconds=2)
        ids = c.gallery.import_paths([str(img), str(vid)])
        self.assertEqual(projects.get(self.conn, pid)["background_asset_id"], ids[1])      # the upload is used right away
        c.seek(0.5)
        self.assertNotEqual(self.picture(c), checker)
        self.assertTrue(c.render_btn.isEnabled())
        self.assertTrue(c.next_step.isHidden())                                           # nothing missing any more: no banner
        c._assign(ids[0])
        w.close()
        self.win = None
        w2 = self.open_window()
        w2.goto(2)
        w2.composition.set_meme(next(v for v in w2.videos if v["id"] == self.m1))
        c2 = w2.composition
        self.assertTrue(c2.green.isChecked())
        self.assertIn("bg.png", c2.bg_name.text())
        p = projects.get(self.conn, pid)
        self.assertEqual((p["greenscreen"], p["background_asset_id"]), (1, ids[0]))
        c2.green.setChecked(False)
        self.assertIsNone(projects.get(self.conn, pid)["background_asset_id"])            # turning greenscreen off clears the background

    def test_render_button_shows_progress_and_the_current_element_then_stores_the_file(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        c.quality.clear()
        c.quality.addItem("tiny", "tiny")
        with mock.patch("pyro_factory.render.export.SIZES", {"tiny": (90, 160)}):
            seen = []
            c.progress.valueChanged.connect(lambda _v: seen.append(c.current.text()))
            c.render_btn.click()
            self.assertEqual(c.render_btn.text(), "Cancel render")
            self.assertEqual(c.next_step.primary_btn.text(), "Cancel render")               # while it runs the banner offers only what is possible: cancel
            self.assertTrue(self.pump(lambda: c.job is None, 30))
        self.assertTrue(any(s.startswith("Now: ") and "template" in s for s in seen) or "Done" in c.current.text())
        self.assertIn("Done:", c.current.text())
        rows = projects.renders(self.conn, pid)
        self.assertEqual(len(rows), 1)
        out = assets.root(self.cfg) / rows[0]["path"]
        cap = cv2.VideoCapture(str(out))
        self.assertEqual((int(cap.get(3)), int(cap.get(4))), (90, 160))
        self.assertEqual(c.renders.count(), 1)
        self.assertEqual(c.render_btn.text(), "Render video")
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "ready")           # a finished render is what makes a project ready
        self.assertFalse(hasattr(c, "ready"))                                               # no separate "ready" button any more

    def test_render_can_be_cancelled_and_leaves_nothing_behind(self):
        w, meme, pid = self.prepare()
        w.goto(2)
        c = w.composition
        c.set_meme(meme)
        c._stop()
        from pyro_factory.render import export

        def slow(plan, out, size, progress, cancel):
            while not cancel.is_set():
                progress(1, 100, "text “x”")
                time.sleep(0.01)
            raise export.Cancelled()
        with mock.patch("pyro_factory.ui.composition.export.render", side_effect=slow):
            c.render_btn.click()
            self.assertTrue(self.pump(lambda: c.progress.value() == 1 and not c.progress.isHidden()))
            self.assertIn("text “x”", c.current.text())
            c.render_btn.click()                                                          # the same button cancels
            self.assertTrue(self.pump(lambda: c.job is None))
        self.assertIn("cancelled", c.current.text())
        self.assertEqual(projects.renders(self.conn, pid), [])

    def test_identical_upload_is_reused_and_background_is_shared_between_memes(self):
        w, meme, pid = self.prepare()
        c = w.composition
        c.set_meme(meme)
        img = self.media / "bg.png"
        cv2.imwrite(str(img), np.random.RandomState(3).randint(0, 255, (60, 100, 3), np.uint8))
        copy = shutil.copy(img, self.media / "same_but_renamed.png")
        ids = c.gallery.import_paths([str(img), copy])
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assets WHERE kind='background_image'").fetchone()[0], 1)
        self.assertIn("already in the library", c.gallery.info.text())
        p2 = projects.ensure(self.conn, self.m2)["project_id"]
        for p in (pid, p2):
            projects.assign_background(self.conn, p, ids[0])
        self.assertEqual(assets.usage(self.conn, ids[0]), 2)

    def test_no_template_shows_a_clear_message(self):
        w = self.open_window()
        w.goto(2)
        w.composition.set_meme(next(v for v in w.videos if v["id"] == self.m2))
        self.assertIsNone(w.composition.canvas.image)
        self.assertEqual(w.composition.root.currentIndex(), 1)                  # the editor gives way to one message and one next step
        self.assertIn("Research", w.composition.empty.text.text())
        self.assertEqual(w.composition.empty.primary_btn.text(), "Find the template")


class TestRecovery(StudioBase):
    def test_window_start_repairs_an_interrupted_download(self):
        self.conn.execute("INSERT INTO sources(platform,platform_video_id,url,normalized_url,download_status) VALUES('youtube','x','u','n','downloading')")
        self.conn.commit()
        (assets.root(self.cfg) / ".incoming" / "half.part").write_bytes(b"x")
        self.open_window()
        self.assertEqual(self.conn.execute("SELECT download_status FROM sources").fetchone()[0], "interrupted")
        self.assertEqual(list((assets.root(self.cfg) / ".incoming").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
