"""Review window: filtering/sorting helpers (pure) and an offscreen smoke test of the window. SYNTHETIC rows (mechanics only)."""

import os
import unittest
from unittest import mock

from pyro_factory.review.labels import find_video
from pyro_factory.review.results import build_results
from pyro_factory.ui.data import headline, human, is_likely, select
from pyro_factory.video.fetch import AcquireError, NoVideo
from pyro_factory.video.stream import Stream
from tests.helpers import Base, RangeFileServer, fake_triage, source_videos

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from pyro_factory.ui import theme
    from pyro_factory.ui import player as player_mod
    from pyro_factory.ui.window import ReviewWindow
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def rec(**kw) -> dict:
    base = {"id": "x", "creator": "c", "caption": "", "description": "", "joke": "", "score": 50.0, "auto_verdict": "meme", "likes": 0,
            "views": 0, "upload_date": "", "on_screen_text_ai": [], "overlay": [], "on_screen_text": [], "review": {"label": "", "note": ""}}
    return {**base, **kw}


class TestData(unittest.TestCase):
    def test_headline_prefers_ai_text_then_caption_ocr_then_caption(self):
        self.assertEqual(headline(rec(on_screen_text_ai=["Wenn der\nPyro kommt"], caption="c")), "Wenn der Pyro kommt")
        self.assertEqual(headline(rec(overlay=[{"text": "Sobald meine Eltern"}], caption="c")), "Sobald meine Eltern")
        self.assertEqual(headline(rec(caption="  nur Caption ")), "nur Caption")
        self.assertEqual(headline(rec()), "(no text)")

    def test_filters_and_sort(self):
        vs = [rec(id="a", score=90, likes=5), rec(id="b", score=70, auto_verdict="rejected_by_ai", likes=50),
              rec(id="c", score=60, auto_verdict="failed", review={"label": "meme", "note": ""}, caption="Silvester Einkaufsliste")]
        ids = lambda **kw: [v["id"] for v in select(vs, **kw)]
        self.assertEqual(ids(), ["a", "b", "c"])
        self.assertEqual(ids(order="likes"), ["b", "a", "c"])
        self.assertEqual(ids(verdict="rejected_by_ai"), ["b"])
        self.assertEqual(ids(verdict="other"), ["c"])                       # failed / not analysed are grouped as "other"
        self.assertEqual(ids(status="open"), ["a", "b"])
        self.assertEqual(ids(status="done"), ["c"])
        self.assertEqual(ids(min_score=65), ["a", "b"])
        self.assertEqual(ids(query="einkaufsliste SILVESTER"), ["c"])      # all words, any case

    def test_human_numbers(self):
        self.assertEqual([human(x) for x in (None, 918, 1000, 6593, 25000, 1_250_000)], ["0", "918", "1K", "6.6K", "25K", "1.2M"])


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class TestWindow(Base):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.QSS)

    def setUp(self):
        super().setUp()
        self.ids = [self.add(i) for i in (1, 2, 3)]
        self.analyzer().analyze(self.ids[0])                                     # one real analysis; one pending; one AI-rejected
        self.analyzer(triage_fn=fake_triage("no", 0.95, "footage", "plain recording")).analyze(self.ids[2], force=True)
        for name, err in (("download", AssertionError("no network in tests")), ("resolve", AcquireError("no network in tests"))):
            patcher = mock.patch(f"pyro_factory.ui.player.{name}", side_effect=err)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.win = ReviewWindow(self.conn, self.cfg)

    def tearDown(self):
        self.win.close()                                                       # needs the open connection
        super().tearDown()

    def tab(self, key):
        return next(b for b in self.win.seg.buttons() if b.property("key") == key)

    def test_default_tab_hides_rejected_and_low_score_videos_but_they_are_one_click_away(self):
        with self.conn:
            self.conn.execute("UPDATE memes SET analysis_status='rejected' WHERE id=?", (self.ids[2],))     # as after a confident AI "no"
        self.win.reload()
        self.assertTrue(self.tab("likely").isChecked())
        shown = {v["auto_verdict"] for v in self.win.model.rows}
        self.assertTrue(shown <= {"meme", "maybe"})                                # nothing the AI rejected, nothing unanalysed
        self.assertNotIn("rejected_by_ai", shown)
        self.tab("all").click()
        self.assertEqual(self.win.model.rowCount(), 3)                             # still all in the database, never deleted
        self.tab("rejected_by_ai").click()
        self.assertEqual([v["auto_verdict"] for v in self.win.model.rows], ["rejected_by_ai"])

    def test_tab_numbers_follow_the_other_filters(self):
        def numbers():
            return {b.property("key"): int(b.text().rsplit(" ", 1)[1]) for b in self.win.seg.buttons()}
        before = numbers()
        self.assertEqual(before["all"], 3)
        self.win.label("meme")                                                     # one video is now labelled
        open_now = numbers()
        self.assertEqual(open_now["all"], 2)                                       # "To review" counts shrink with the label
        self.win.status.setCurrentIndex(1)                                         # Labelled
        done = numbers()
        self.assertEqual(done["all"], 1)
        self.assertEqual(sum(done[k] for k in ("meme", "maybe", "not_meme", "rejected_by_ai", "other")), 1)
        self.win.status.setCurrentIndex(2)                                         # Everything
        self.assertEqual(numbers()["all"], 3)
        self.win.search.setText("zzz-no-such-text")
        self.assertEqual(set(numbers().values()), {0})                             # the search narrows every tab too
        self.win.search.clear()
        self.win.minscore.setValue(100)
        self.assertEqual(numbers()["all"], 0)

    def test_lists_everything_and_shows_the_selected_video(self):
        self.tab("all").click()
        self.assertEqual(self.win.model.rowCount(), 3)
        self.win.show()
        self.app.processEvents()
        v = self.win.current
        self.assertEqual(self.win.detail.score.text(), f"{v['score']:.0f}")
        self.assertTrue(self.win.detail.timeline.table.rowCount() > 0)         # overlay rows are shown
        self.win.detail.timeline.raw.setChecked(True)
        self.assertGreaterEqual(self.win.detail.timeline.table.rowCount(), len(v["overlay"]))   # raw OCR is a superset
        self.assertIn("Meme", self.tab("meme").text())

    def test_empty_state_replaces_the_workspace_and_offers_a_way_out(self):
        self.assertEqual(self.win.body.currentIndex(), 0)                          # videos: the workspace
        self.win.search.setText("zzz-no-such-text")
        self.assertEqual(self.win.body.currentIndex(), 1)                          # nothing matches: one message, not a blank player
        self.assertEqual(self.win.empty.title.text(), "Nothing matches these filters")
        self.win.empty.primary_btn.click()                                         # "Clear filters"
        self.assertEqual(self.win.search.text(), "")
        self.assertEqual(self.win.body.currentIndex(), 0)

    def test_nothing_to_review_says_so_and_can_show_everything(self):
        self.tab("meme").click()
        self.win.status.setCurrentIndex(self.win.status.findData("done"))          # nothing is labelled yet
        self.assertEqual(self.win.body.currentIndex(), 1)
        self.assertEqual(self.win.empty.title.text(), "Nothing matches these filters")

    def test_sidebar_is_icons_only_in_a_narrow_window_and_remembers_the_users_choice(self):
        self.win.sidebar_pref = "auto"
        self.win.resize(1300, 800)
        self.win._apply_sidebar()
        self.assertEqual(self.win.side.width(), 64)
        self.assertEqual(self.win.nav.button(1).text(), "")                        # icons only, names are in the tooltips
        self.assertIn("Research", self.win.nav.button(1).toolTip())
        self.win.resize(1700, 900)
        self.win._apply_sidebar()
        self.assertEqual(self.win.side.width(), 200)
        self.assertIn("Research", self.win.nav.button(1).text())
        self.win._toggle_sidebar()                                                 # an explicit choice beats the window width
        self.assertEqual(self.win.sidebar_pref, "collapsed")
        self.assertEqual(self.win.side.width(), 64)
        self.win.sidebar_pref = "auto"
        self.win.settings.remove("sidebar")

    def test_each_page_has_its_own_title_and_keyboard_hint(self):
        titles = []
        for i in range(4):
            self.win.goto(i)
            titles.append(self.win.header.title.text())
            self.assertEqual(self.win.hint.text(), self.win.HINTS[i])
            self.assertEqual(self.win.review_actions.isVisibleTo(self.win), i == 0)   # progress + Find new memes belong to Review only
        self.assertEqual(titles, ["Review", "Research", "Compose", "Library"])
        self.win.goto(0)

    def test_feedback_is_a_toast_and_also_reaches_the_status_line(self):
        self.win.show()
        self.win.notify("Found 3 new video(s)", "ok", 3000)
        self.assertTrue(self.win.toast.isVisible())
        self.assertEqual(self.win.toast.label.text(), "Found 3 new video(s)")
        self.assertIn("Found 3", self.win.statusBar().currentMessage())

    def test_navigation_badge_counts_what_is_left_to_review(self):
        todo = sum(1 for v in self.win.videos if is_likely(v) and not v["review"]["label"])
        self.assertEqual(self.win.nav_badges[0].text(), str(todo))
        self.assertEqual(self.win.nav_badges[0].isVisibleTo(self.win), todo > 0 and not self.win._compact)

    def test_every_page_fits_the_smallest_supported_window(self):
        """No page demands more room than the minimum window gives it (that is what clipped text and overlapping widgets came from)."""
        w, h = self.win.minimumWidth(), self.win.minimumHeight()
        rail, margins, header, status = 64, 40, 70, 24
        self.win.resize(w, h)
        self.win.show()                                                           # pages react to their real size (a low window drops secondary strips)
        for i in range(4):
            self.win.goto(i)
            self.app.processEvents()
            page = self.win.stack.widget(i)
            hint = page.minimumSizeHint()
            self.assertLessEqual(hint.width(), w - rail - margins, f"page {i} is wider than the smallest window")
            self.assertLessEqual(hint.height(), h - header - status - 20, f"page {i} is taller than the smallest window")
        self.win.goto(0)

    def test_nothing_without_text_is_unnamed_for_a_screen_reader(self):
        from PySide6.QtWidgets import QLineEdit, QPushButton
        for b in self.win.findChildren(QPushButton):
            if not b.text().strip():
                self.assertTrue(b.accessibleName(), f"unnamed icon button {b.toolTip()!r}")
        for e in self.win.findChildren(QLineEdit):
            if e.placeholderText():
                self.assertTrue(e.accessibleName(), f"unnamed field {e.placeholderText()!r}")

    def test_research_action_appears_only_for_a_video_called_a_meme(self):
        self.win.status.setCurrentIndex(self.win.status.findData("all"))
        self.tab("all").click()
        ids = lambda: [v["id"] for v in self.win.model.rows]
        first, second = ids()[0], ids()[1]
        self.win.list.setCurrentIndex(self.win.model.index(0))
        self.assertTrue(self.win.research_btn.isHidden())                         # unlabelled: no next step yet
        self.win.label("not_meme")
        self.win.list.setCurrentIndex(self.win.model.index(0))
        self.assertTrue(self.win.research_btn.isHidden())                         # not a meme: nothing to research
        self.win.list.setCurrentIndex(self.win.model.index(ids().index(second)))
        self.win.label("meme")
        self.win.list.setCurrentIndex(self.win.model.index(ids().index(second)))
        self.assertFalse(self.win.research_btn.isHidden())                        # a meme: the next step exists
        self.win.research_btn.click()
        self.assertEqual(self.win._page, 1)                                       # and leads to Research with this meme

    def test_label_key_writes_db_with_history_and_moves_on(self):
        first = self.win.current["id"]
        self.win.note.setText("sieht gut aus")
        self.win.label("meme")
        row = find_video(self.conn, first)
        self.assertEqual(row["user_label"], "meme")
        self.assertEqual(self.conn.execute("SELECT note FROM label_history WHERE video_id=?", (first,)).fetchone()[0], "sieht gut aus")
        self.assertNotEqual(self.win.current["id"], first)                    # advanced to the next unlabelled video
        self.assertIn("1 / 3", self.win.progress_text.text())
        self.win.refilter()                                                    # default status filter is "To review"
        self.assertEqual(self.win.status.currentData(), "open")
        self.assertNotIn(first, [v["id"] for v in self.win.model.rows])
        self.win.status.setCurrentIndex(1)                                     # "Labelled"
        self.assertEqual([v["id"] for v in self.win.model.rows], [first])

    def test_close_rewrites_results_json_and_removes_temp_videos(self):
        work = self.win.cache.ws.path
        self.assertTrue(work.exists())
        self.win.label("not_meme")
        self.win.close()
        self.assertFalse(work.exists())
        from pyro_factory.review.results import results_path
        import json
        data = json.loads(results_path(self.cfg).read_text(encoding="utf-8"))
        self.assertEqual(sum(1 for v in data["videos"] if v["review"]["label"] == "not_meme"), 1)
        self.assertEqual(len(build_results(self.conn, self.cfg)["videos"]), 3)

    @unittest.skipIf(player_mod.MULTIMEDIA_ERROR, "QtMultimedia not loadable here")
    def test_player_plays_a_cached_file_and_reports_position(self):
        import time
        v = self.win.current
        end = time.time() + 1.0                                                # let the mocked first download attempt fail and settle
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.02)
        self.win.cache.errors.clear()
        self.win.cache.files[v["id"]] = source_videos()["changing"]
        seen = []
        self.win.player.position.connect(seen.append)
        self.win.player.show_record(v)
        end = time.time() + 6
        while time.time() < end and not seen:
            self.app.processEvents()
            time.sleep(0.05)
        self.assertTrue(seen and seen[-1] >= 0)
        self.win.player.seek(1.0)
        self.win.player.shutdown()

    @unittest.skipIf(player_mod.MULTIMEDIA_ERROR, "QtMultimedia not loadable here")
    def test_a_video_is_streamed_through_the_proxy_without_a_download(self):
        import time
        data = source_videos()["changing"].read_bytes()
        v = self.win.current
        end = time.time() + 1.0
        while time.time() < end:                                                # let the first (mocked, failing) lookup settle
            self.app.processEvents()
            time.sleep(0.02)
        self.win.cache.errors.clear()
        with RangeFileServer(data) as up, mock.patch("pyro_factory.ui.player.resolve", return_value=Stream(up.url, up.need)):
            seen = []
            self.win.player.position.connect(seen.append)
            self.win.player.show_record(v)
            end = time.time() + 10
            while time.time() < end and not seen:
                self.app.processEvents()
                time.sleep(0.05)
            self.assertTrue(self.win.cache.stream_url(v["id"]).startswith("http://127.0.0.1:"))
            self.assertIsNone(self.win.cache.path(v["id"]))                     # nothing was downloaded
            self.assertTrue(seen, "the stream did not start playing")
            self.win.player.shutdown()

    def test_photo_posts_say_so_and_are_not_downloaded(self):
        import time
        v = self.win.current
        end = time.time() + 1.0
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.02)
        self.win.cache.errors.clear()
        self.win.cache.streams.clear()
        with mock.patch("pyro_factory.ui.player.resolve", side_effect=NoVideo("this post has no video (a TikTok photo slideshow)")), \
                mock.patch.object(self.win.cache, "request_cover"):
            self.win.player.show_record(v)
            end = time.time() + 5
            while time.time() < end and "photo slideshow" not in self.win.player.msg.text():
                self.app.processEvents()
                time.sleep(0.02)
        self.assertIn("photo slideshow", self.win.player.msg.text())

    def test_find_new_memes_runs_in_the_background_and_reports(self):
        import time
        from pyro_factory.discovery.connector import NullConnector
        self.cfg["analysis"]["enabled"] = False                                    # no analysis (it would download)
        with mock.patch("pyro_factory.ui.discover.make_connector", return_value=NullConnector()):
            self.win.find_btn.click()
            self.assertEqual(self.win.find_btn.text(), "Stop searching")
            end = time.time() + 20
            while time.time() < end and self.win.job is not None:
                self.app.processEvents()
                time.sleep(0.05)
        self.assertIsNone(self.win.job)
        self.assertEqual(self.win.find_btn.text(), "Find new memes")
        self.assertIn("Found 0 new video(s)", self.win.statusBar().currentMessage())
        from pyro_factory.db import get_state
        self.assertTrue(get_state(self.conn, "last_discover_at", ""))               # remembered, so the automatic search does not repeat at once

    def test_a_second_discovery_process_is_refused_politely(self):
        import os
        import time
        from pyro_factory.config import resolve
        lock = resolve(self.cfg, "database").parent / "pyro_factory.lock"
        lock.write_text(str(os.getppid()))                                         # another live process holds it
        self.win.find_btn.click()
        end = time.time() + 10
        while time.time() < end and self.win.job is not None:
            self.app.processEvents()
            time.sleep(0.05)
        self.assertIn("already running", self.win.statusBar().currentMessage())
        lock.unlink()

    def test_it_looks_for_new_memes_by_itself_when_everything_worth_reviewing_is_labelled(self):
        self.win.auto_discover = True
        with mock.patch.object(self.win, "start_discovery") as start:
            for v in list(self.win.videos):
                if v["auto_verdict"] in ("meme", "maybe") and not v["review"]["label"]:
                    self.win.list.setCurrentIndex(self.win.model.index(0))
                    self.win.label("meme")
            self.win.label("meme") if self.win.current else None
            self.assertTrue(start.called)
        self.win.auto_discover = False
        with mock.patch.object(self.win, "start_discovery") as start:
            self.win._maybe_auto_discover()
            self.assertFalse(start.called)                                         # off by default (tests, scripts)

    def test_failed_download_shows_reason_and_keeps_the_window_usable(self):
        v = self.win.current
        with mock.patch.object(self.win.cache, "request_cover"):
            self.win.cache._on_done(v["id"], "", "Unexpected response from webpage request")
            self.win.player.show_record(v)
        self.assertIn("Unexpected response", self.win.player.msg.text())
        self.assertIn("curl-cffi", self.win.player.msg.text())
        self.win.label("meme")                                                 # labelling still works without a video
        self.assertEqual(find_video(self.conn, v["id"])["user_label"], "meme")


if __name__ == "__main__":
    unittest.main()


class TestDesignSystem(unittest.TestCase):
    """The shared look: tokens resolve into the stylesheet, icons render, buttons carry their variant."""

    def test_stylesheet_is_fully_resolved(self):
        import re
        self.assertIsNone(re.search(r"\{[A-Za-z_]+[\['}]", theme.QSS))                  # no f-string placeholder left unresolved
        for token in (theme.ACCENT, theme.BORDER, theme.PANEL, theme.TEXT):
            self.assertIn(token, theme.QSS)
        for name in ("chevron-down", "chevron-up", "check"):
            self.assertTrue((theme.Path(theme.ASSETS) / f"{name}.svg").exists(), name)

    @unittest.skipUnless(HAVE_QT, "PySide6 not installed")
    def test_icons_render_and_buttons_get_variants(self):
        from pyro_factory.ui import icons
        from pyro_factory.ui.components import button
        QApplication.instance() or QApplication([])
        for name in icons.PATHS:
            self.assertFalse(icons.pixmap(name, "#ffffff", 16).isNull(), name)
        self.assertEqual(button("Go", "primary").property("variant"), "primary")
        self.assertIsNone(button("Go").property("variant"))
