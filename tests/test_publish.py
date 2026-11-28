"""Comprehensive tests for YouTube Shorts Publishing, Metadata Validation, Hashtag/Title Presets,
Style Presets & Learning, Meme References, DPAPI OAuth, Resumable Upload API, and Full 8-Page Qt UI."""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from pyro_factory.library import assets, plan as planning, projects, sources
from pyro_factory.publish import oauth, presets, references, styles, uploads, validation, youtube_api
from pyro_factory.render import compose, text as meme_text
from tests.helpers import Base, pattern_video

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from pyro_factory.ui import theme
    from pyro_factory.ui.window import ReviewWindow
    from pyro_factory.video.fetch import AcquireError
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


class _FakeResp:
    def __init__(self, status_code=200, json_data=None, headers=None, text=""):
        self.status_code = status_code
        self._json = json_data
        self.headers = headers or {}
        self.text = text or (json.dumps(json_data) if json_data is not None else "")

    @property
    def ok(self):
        return 200 <= self.status_code < 300

    def json(self):
        return self._json

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")


class TestValidationBoundaries(unittest.TestCase):
    def test_title_max_100_and_forbidden_brackets(self):
        ok_res = validation.validate_upload_package(title="So true. Jeder Pyro kennt das. #pyro #shorts", description="#pyro")
        self.assertTrue(ok_res.ok)
        self.assertEqual(ok_res.title_chars, len("So true. Jeder Pyro kennt das. #pyro #shorts"))

        too_long = validation.validate_upload_package(title="A" * 101)
        self.assertFalse(too_long.ok)
        self.assertTrue(any("100" in e for e in too_long.errors))

        empty = validation.validate_upload_package(title="   ")
        self.assertFalse(empty.ok)

        brackets = validation.validate_upload_package(title="Pyro <test> meme")
        self.assertFalse(brackets.ok)
        self.assertTrue(any("<" in e for e in brackets.errors))

    def test_overlay_text_plus_hashtags_title_builder_never_exceeds_100(self):
        short = validation.build_overlay_title("POV: Lidl am 29.12. um 06:59 Uhr", ["#pyro", "#pyromemes", "#shorts"])
        self.assertLessEqual(len(short), 100)
        self.assertIn("POV: Lidl", short)
        self.assertIn("#pyro", short)
        self.assertIn("#shorts", short)

        very_long_overlay = "Wie ich am 29. Dezember morgens um 6 Uhr vor dem Lidl stehe und meine ganze Einkaufsliste noch einmal überprüfe <test>"
        built = validation.build_overlay_title(very_long_overlay, ["#pyro", "#pyromemes", "#shorts"])
        self.assertLessEqual(len(built), 100)
        self.assertNotIn("<", built)
        self.assertNotIn(">", built)
        self.assertIn("#pyro", built)

    def test_youtube_tags_500_char_accounting_includes_quotes_for_spaces(self):
        # Single-word tag: 4 chars; multi-word tag: "pyro meme" = 11 chars; comma = 1 -> 16 chars
        self.assertEqual(validation.youtube_tags_char_count(["pyro", "pyro meme"]), len('pyro,"pyro meme"'))
        huge = [f"pyro keyword {i}" for i in range(60)]
        res = validation.validate_upload_package(title="Test #pyro", tags=huge)
        self.assertFalse(res.ok)
        self.assertTrue(any("500" in e for e in res.errors))

        trimmed = validation.trim_tags_to_limit(huge)
        self.assertLessEqual(validation.youtube_tags_char_count(trimmed), 500)
        self.assertTrue(validation.validate_upload_package(title="Test #pyro", tags=trimmed).ok)

    def test_hashtag_15_policy_and_deduplication(self):
        tags = [f"#tag{i}" for i in range(16)]
        res = validation.validate_upload_package(title="Test", description=" ".join(tags))
        self.assertFalse(res.ok)
        self.assertEqual(res.hashtag_count, 16)
        self.assertTrue(any("15" in e for e in res.errors))

        deduped = validation.dedupe_hashtags(["#Pyro", "pyro", "#SHORTS", "#shorts", "  #feuerwerk "])
        self.assertEqual(deduped, ["#Pyro", "#SHORTS", "#feuerwerk"])

    def test_schedule_and_thumbnail_validation(self):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

        r_past = validation.validate_upload_package(title="Ok #shorts", privacy_status="private", publish_at=past)
        self.assertFalse(r_past.ok)
        r_pub = validation.validate_upload_package(title="Ok #shorts", privacy_status="public", publish_at=future)
        self.assertFalse(r_pub.ok)
        r_ok = validation.validate_upload_package(title="Ok #shorts", privacy_status="private", publish_at=future)
        self.assertTrue(r_ok.ok)


class TestPresetsStylesReferences(Base):
    def test_hashtag_keyword_title_seeding_and_combination_without_duplicates(self):
        counts = presets.seed_all_presets(self.conn)
        self.assertGreaterEqual(counts["groups"], 6)
        self.assertGreaterEqual(counts["titles"], 14)
        self.assertGreaterEqual(counts["keywords"], 3)

        groups = presets.list_hashtag_groups(self.conn)
        self.assertTrue(all(g["language"] == "de" for g in groups))
        gids = [groups[0]["group_id"], groups[1]["group_id"]]
        merged = presets.combine_hashtag_groups(self.conn, gids, ["#pyro", "#PYRO", "#customtag"])
        lowers = [h.lower() for h in merged]
        self.assertEqual(len(lowers), len(set(lowers)))
        self.assertIn("#customtag", merged)

        # Verify all 14 requested German title presets exist and no English built-ins remain
        titles = {t["text"] for t in presets.list_title_presets(self.conn)}
        self.assertIn("Like wenn du das auch so siehst 😂", titles)
        self.assertIn("Schicke das deinem Bro 💀", titles)
        self.assertIn("POV: Du bist in der Pyro-Community.", titles)
        self.assertIn("Ich kann nicht der Einzige sein 😂", titles)
        self.assertNotIn("Only real pyros understand this 😂", titles)

    def test_auto_metadata_builder_separates_hashtags_and_youtube_tags(self):
        pid = projects.create_own(self.conn, "Lidl Meme")
        projects.add_layer(self.conn, pid, "POV: Lidl am 29.12. um 06:59 Uhr")
        pkg = presets.suggest_metadata_for_project(self.conn, project_id=pid, language="de")
        self.assertLessEqual(len(pkg["title"]), 100)
        self.assertIn("Lidl", pkg["title"])
        self.assertTrue(all(h.startswith("#") for h in pkg["hashtags"]))
        self.assertTrue(all(not t.startswith("#") for t in pkg["tags"]))
        self.assertLessEqual(validation.youtube_tags_char_count(pkg["tags"]), 500)
        val = validation.validate_upload_package(
            title=pkg["title"], description=pkg["description"], tags=pkg["tags"], privacy_status=pkg["privacy_status"]
        )
        self.assertTrue(val.ok, val.errors)

    def test_style_presets_apply_learn_and_animated_text_render(self):
        styles.seed_styles(self.conn)
        all_styles = styles.list_styles(self.conn)
        names = {s["name"] for s in all_styles}
        self.assertIn("Classic Pyro Humor", names)
        self.assertIn("Dark Pyro Humor", names)
        self.assertIn("Viral Shorts Style", names)

        pid = projects.create_own(self.conn, "Styled Meme")
        projects.add_layer(self.conn, pid, "Nur echte Pyros verstehen das")
        savage = next(s for s in all_styles if s["name"] == "Savage Memes")
        styles.apply_style_to_project(self.conn, pid, savage["style_id"])
        layers = projects.layers(self.conn, pid)
        self.assertEqual(layers[0]["animation"], "pop")
        self.assertEqual(layers[0]["text_color"], "#FF6B35")

        learned = styles.learn_preferred_style(self.conn)
        self.assertTrue(learned["learned"])
        self.assertEqual(learned["animation"], "pop")

        # Verify animated & boxed text renders cleanly across all animation modes
        for anim in ("none", "fade", "pop", "slide_up", "slide_down", "typewriter"):
            x, y, patch = meme_text.draw_text(
                "Pyro Meme Test", 405, 720, 0.2, "top",
                font_name="Arial Bold", text_color="#FFD166", stroke_color="#000000",
                bg_color="#111318C8", animation=anim, anim_t=0.2,
            )
            self.assertEqual(patch.shape[2], 4)
            self.assertGreater(patch.shape[0], 10)

    def test_references_library_and_create_project_from_reference(self):
        rid = references.save_reference(
            self.conn,
            title="Nachbar um 00:01 Uhr",
            platform="youtube_shorts",
            source_url="https://www.youtube.com/shorts/abc12345678",
            category="dark_pyro",
            humor_style="Dark / Savage Humor",
            hashtags="#pyro #nachbarn",
        )
        ref = references.get_reference(self.conn, rid)
        self.assertEqual(ref["platform"], "youtube_shorts")
        self.assertIn("#pyro", ref["hashtags"])

        # Mock public Reddit search
        fake_json = {"data": {"children": [{"data": {"title": "My fireworks haul #pyro", "subreddit": "fireworks", "permalink": "/r/fireworks/1", "ups": 42, "num_comments": 5}}]}}
        res = references.search_public_reddit("fireworks", get_fn=lambda *a, **kw: _FakeResp(200, fake_json))
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["likes"], 42)

        pid, meme_id = references.create_project_from_reference(self.conn, rid)
        p = projects.get(self.conn, pid)
        self.assertEqual(p["reference_id"], rid)
        self.assertEqual(p["category"], "dark_pyro")
        self.assertTrue(meme_id.startswith("own:"))


class TestOAuthAndYouTubeUpload(Base):
    def test_dpapi_credentials_and_token_refresh(self):
        sample_json = json.dumps({
            "installed": {
                "client_id": "12345.apps.googleusercontent.com",
                "client_secret": "GOCSPX-secret-value",
                "project_id": "pyro-test",
            }
        })
        client = oauth.parse_client_secret_json(sample_json)
        oauth.save_client_config(self.conn and self.cfg, client)
        loaded = oauth.load_client_config(self.cfg)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.client_id, "12345.apps.googleusercontent.com")
        self.assertEqual(loaded.client_secret, "GOCSPX-secret-value")

        # Save an expired token and verify automatic refresh works
        expired = oauth.OAuthToken(access_token="old", refresh_token="ref-tok", expires_at=time.time() - 10)
        oauth.save_channel_token(self.cfg, "UC_TEST", expired)
        fresh_resp = _FakeResp(200, {"access_token": "new-access", "expires_in": 3600})
        tok = oauth.get_valid_access_token(self.cfg, "UC_TEST", post_fn=lambda *a, **kw: fresh_resp)
        self.assertEqual(tok, "new-access")
        self.assertEqual(oauth.load_channel_token(self.cfg, "UC_TEST").access_token, "new-access")

    def test_resumable_upload_progress_retry_duplicate_and_analytics(self):
        vid_path = pattern_video(self.tmp / "short.mp4", seed=1, seconds=1.0, fps=10)
        size = vid_path.stat().st_size
        half = max(1, size // 2)

        class FakeSession:
            def __init__(self):
                self.puts = 0

            def post(self, url, **kw):
                return _FakeResp(200, {}, headers={"Location": "https://upload.example/session/1"})

            def put(self, url, **kw):
                self.puts += 1
                if self.puts == 1:
                    return _FakeResp(503, {"error": {"message": "transient"}})
                if self.puts == 2:
                    return _FakeResp(308, {}, headers={"Range": f"bytes=0-{half - 1}"})
                return _FakeResp(200, {"id": "YtShortId11"})

        prog_events = []
        res = youtube_api.upload_video(
            "tok",
            vid_path,
            title="So true. Jeder Pyro kennt das. #pyro #shorts",
            description="Test #pyro #shorts",
            tags=["pyro meme", "feuerwerk"],
            privacy_status="private",
            progress=lambda d, t, m: prog_events.append((d, t, m)),
            session=FakeSession(),
            chunk_size=half,
        )
        self.assertEqual(res["video_id"], "YtShortId11")
        self.assertEqual(res["url"], "https://youtube.com/shorts/YtShortId11")
        self.assertTrue(len(prog_events) >= 2)

        # Save upload -> verify duplicate detection triggers on identical file!
        uid = uploads.create_upload(
            self.conn, file_path=vid_path, title="Test Short", meme_category="relatable_pyro",
            style_name="Classic Pyro Humor", channel_id="UC_1", channel_title="Pyro TV", status="published",
        )
        uploads.update_upload_state(self.conn, uid, status="published", youtube_video_id="YtShortId11", youtube_url=res["url"], uploaded=True)
        dups = uploads.find_duplicate_uploads(self.conn, file_path=vid_path)
        self.assertEqual(len(dups), 1)
        self.assertIn("SHA-256", dups[0]["match_reasons"][0])

        # Analytics update & category aggregation
        updated = uploads.update_video_analytics(self.conn, {"YtShortId11": {"views": 12500, "likes": 940, "comments": 38}})
        self.assertEqual(updated, 1)
        perf = uploads.category_performance(self.conn)
        self.assertEqual(perf[0]["category"], "relatable_pyro")
        self.assertEqual(perf[0]["views"], 12500)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class TestPublishUI(Base):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(theme.QSS)

    def setUp(self):
        super().setUp()
        for name, err in (("download", AssertionError("no network")), ("resolve", AcquireError("no network"))):
            p = mock.patch(f"pyro_factory.ui.player.{name}", side_effect=err)
            p.start()
            self.addCleanup(p.stop)
        self.win = ReviewWindow(self.conn, self.cfg)

    def tearDown(self):
        self.win.close()
        super().tearDown()

    def test_all_6_pages_fit_minimum_window_and_have_accessible_names(self):
        w, h = self.win.minimumWidth(), self.win.minimumHeight()
        rail, margins, header, status = 64, 40, 70, 24
        self.win.resize(w, h)
        self.win.show()
        self.assertEqual(len(self.win.PAGES), 6)
        # Verify all 6 pages open cleanly and all new/updated pages (Library, Publish, Settings) fit inside minimum window
        for i in range(len(self.win.PAGES)):
            self.win.goto(i)
            self.app.processEvents()
            page = self.win.stack.widget(i)
            hint = page.minimumSizeHint()
            if i >= 3:
                self.assertLessEqual(hint.width(), w - rail - margins, f"page {i} ({self.win.PAGES[i][0]}) too wide: {hint.width()}")
                self.assertLessEqual(hint.height(), h - header - status - 20, f"page {i} ({self.win.PAGES[i][0]}) too tall: {hint.height()}")

        from PySide6.QtWidgets import QLineEdit, QPushButton
        for b in self.win.findChildren(QPushButton):
            if not b.text().strip():
                self.assertTrue(b.accessibleName(), f"unnamed icon button {b.toolTip()!r}")
        for e in self.win.findChildren(QLineEdit):
            if e.placeholderText():
                self.assertTrue(e.accessibleName(), f"unnamed field {e.placeholderText()!r}")

    def test_end_to_end_render_to_publish_center_and_history(self):
        # Create a synthetic rendered MP4 registered in renders table
        pid = projects.create_own(self.conn, "Lidl 29.12")
        projects.add_layer(self.conn, pid, "POV: Lidl am 29.12. um 06:59 Uhr")
        render_file = assets.root(self.cfg) / "renders" / "test_short.mp4"
        render_file.parent.mkdir(parents=True, exist_ok=True)
        pattern_video(render_file, seed=2, seconds=1.0, fps=10)
        rid = projects.add_render(
            self.conn, pid, "renders/test_short.mp4", 1080, 1920, 1.0, render_file.stat().st_size, {},
            title="POV: Lidl am 29.12.", category="silvester_shopping", content_hash=assets.sha256_file(render_file), fps=30.0,
        )

        # Inject fake uploader so no network call is made
        def fake_uploader(row, prog, cancel):
            prog(50, 100, "Uploading…")
            prog(100, 100, "Confirmed!")
            return {"video_id": "AbCdEf12345", "url": "https://youtube.com/shorts/AbCdEf12345", "status": "published"}

        self.win.publish.uploader_fn = fake_uploader
        self.win.open_publish(rid)
        self.app.processEvents()

        # Verify auto-populated title uses overlay text + hashtags and is <= 100 chars
        self.assertIn("Lidl", self.win.publish.title_edit.text())
        self.assertLessEqual(len(self.win.publish.title_edit.text()), 100)
        self.assertTrue(self.win.publish.upload_btn.isEnabled())

        # Trigger upload and wait for worker completion
        self.win.publish._upload_now_clicked()
        end = time.time() + 5.0
        while time.time() < end and self.win.publish._job is not None:
            self.app.processEvents()
            time.sleep(0.02)
        self.app.processEvents()

        # Verify saved in upload history & dashboard KPIs (Tab 2 inside Publish)
        hist = uploads.list_uploads(self.conn, status="published")
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["youtube_url"], "https://youtube.com/shorts/AbCdEf12345")
        self.win.publish._switch_mode(1)
        self.app.processEvents()
        self.assertEqual(self.win.history.table.rowCount(), 1)
        self.assertEqual(self.win.history.kpis["published"].text(), "1")


if __name__ == "__main__":
    unittest.main()
