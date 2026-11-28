"""Following objects (candidates + optical-flow tracking), a text that follows them, the meme's length and own memes at data level.
SYNTHETIC videos: they prove the mechanics, not how well real footage tracks."""

import threading
import unittest
from pathlib import Path

import cv2
import numpy as np

from pyro_factory.library import projects, tracking
from pyro_factory.render.compose import Compositor, Layer, Plan, TrackData
from tests.helpers import Base


def moving_square(path: Path, seconds: float = 3.0, fps: int = 30) -> Path:
    """A textured square travelling right over a noisy background (320x180): its centre is at x = (40 + 75*t) px."""
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (320, 180))
    rng = np.random.RandomState(1)
    bg = rng.randint(60, 120, (180, 320, 3), np.uint8)
    sq = rng.randint(0, 255, (40, 40, 3), np.uint8)
    for i in range(int(seconds * fps)):
        f = bg.copy()
        x = 20 + int(i * 2.5)
        f[70:110, x:x + 40] = sq
        vw.write(f)
    vw.release()
    return path


class TestTracking(Base):
    def test_candidates_suggest_what_moves_and_always_offer_the_centre(self):
        v = moving_square(self.tmp / "m.mp4")
        found = tracking.candidates(v, 1.5)
        labels = [c.label for c in found]
        self.assertTrue(any("Moving" in l for l in labels))
        self.assertIn("Centre of the picture", labels)
        moving = next(c for c in found if "Moving" in c.label)
        cx = (moving.bbox[0] + moving.bbox[2]) / 2
        self.assertAlmostEqual(cx, (20 + 1.5 * 75 + 20) / 320, delta=0.12)                 # near the square
        self.assertEqual([round(c.score, 3) for c in found], sorted((round(c.score, 3) for c in found), reverse=True))

    def test_the_cut_out_subject_is_the_first_guess_when_there_is_a_mask(self):
        v = moving_square(self.tmp / "m.mp4")
        mask = self.tmp / "mask.mp4"
        vw = cv2.VideoWriter(str(mask), cv2.VideoWriter_fourcc(*"mp4v"), 30, (160, 90), isColor=False)
        for i in range(90):
            m = np.zeros((90, 160), np.uint8)
            x = 10 + int(i * 1.5)
            m[35:55, x:x + 20] = 255
            vw.write(m)
        vw.release()
        found = tracking.candidates(v, 1.0, mask=mask)
        self.assertIn("Main subject", found[0].label)
        self.assertGreater(found[0].score, 0.8)

    def test_a_region_is_followed_forwards_and_backwards_from_the_moment_it_was_chosen(self):
        v = moving_square(self.tmp / "m.mp4")
        t_ref = 1.0
        x_ref = (20 + t_ref * 75 + 20) / 320                                           # the square's centre at t_ref
        box = (x_ref - 20 / 320, 70 / 180, x_ref + 20 / 320, 110 / 180)
        track = tracking.track_object(v, box, t_ref, 0.0, 2.5)
        by_t = {round(t, 2): x for t, x, _y in track}
        self.assertGreater(len(track), 30)
        for t in (0.2, 1.0, 2.2):
            near = min(by_t, key=lambda k: abs(k - t))
            self.assertAlmostEqual(by_t[near], (20 + near * 75 + 20) / 320, delta=0.03, msg=f"t={t}")   # before AND after the chosen moment
        self.assertAlmostEqual(next(y for t, x, y in track), 90 / 180, delta=0.04)

    def test_tracking_can_be_cancelled(self):
        v = moving_square(self.tmp / "m.mp4")
        stop = threading.Event()
        stop.set()
        with self.assertRaises(tracking.TrackError):
            tracking.track_object(v, (0.1, 0.3, 0.3, 0.6), 0.0, 0.0, 2.0, cancel=stop)


class TestTextFollowsAndLength(Base):
    def test_a_text_keeps_its_offset_to_the_object_it_follows(self):
        v = moving_square(self.tmp / "m.mp4")
        samples = [[round(t, 2), (20 + t * 75 + 20) / 320, 0.5] for t in np.arange(0, 3.0, 0.1)]
        lay = Layer("Hallo", None, None, 0.2, None, 1, 1.0, track=TrackData(samples, 1.0))
        c = Compositor(Plan(v, [lay]), (180, 320))
        a, b = c.text_box(lay, 1.0), c.text_box(lay, 2.0)
        self.assertAlmostEqual(a[0], c.text_box(lay)[0], places=3)                        # at the chosen moment: where it was placed
        self.assertGreater(b[0], a[0] + 0.05)                                              # a second later it moved with the object
        plain = Layer("Hallo", None, None, 0.2)
        self.assertEqual(c.text_box(plain, 1.0), c.text_box(plain, 2.0))                   # a text without a track stays put
        f1, f2 = c.frame_at(1.0), c.frame_at(2.0)
        self.assertGreater(int(np.abs(f1.astype(int) - f2.astype(int)).sum()), 1000)
        hit = c.text_at(2.0, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, reach=40)               # and it can be grabbed where it is NOW
        self.assertIsNotNone(hit)
        c.close()

    def test_the_meme_length_cuts_only_the_meme(self):
        v = moving_square(self.tmp / "m.mp4", seconds=3.0)
        c = Compositor(Plan(v, [], trim_start=1.0, trim_end=2.5), (180, 320))
        self.assertAlmostEqual(c.duration, 1.5, places=2)
        self.assertEqual(c.frames, int(1.5 * c.fps))
        whole = Compositor(Plan(v), (180, 320))
        a, b = c.frame_at(0.0), whole.frame_at(1.0)
        self.assertEqual(a.tobytes(), b.tobytes())                                         # t = 0 of the meme is second 1 of the template
        late = c.frame_at(99.0)                                                            # beyond the end: the last picture, no error
        self.assertEqual(late.shape, a.shape)
        self.assertEqual(Compositor(Plan(v, trim_start=2.9, trim_end=3.0), (90, 160)).duration >= 0.1, True)
        c.close()
        whole.close()

    def test_texts_are_shown_only_in_their_own_time_span(self):
        v = moving_square(self.tmp / "m.mp4")
        c = Compositor(Plan(v, [Layer("Eins", 0.0, 1.0), Layer("Zwei", 1.5, 2.5)]), (180, 320))
        self.assertEqual([l.text for l in c.active_layers(0.5)], ["Eins"])
        self.assertEqual([l.text for l in c.active_layers(1.2)], [])
        self.assertEqual([l.text for l in c.active_layers(2.0)], ["Zwei"])
        c.close()

    def test_what_is_under_the_cursor_is_found_by_pixels(self):
        src = self.tmp / "g.mp4"
        vw = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"mp4v"), 10, (180, 320))
        for _ in range(10):
            f = np.full((320, 180, 3), (40, 220, 40), np.uint8)
            cv2.rectangle(f, (40, 150), (140, 310), (30, 30, 200), -1)                     # the subject
            vw.write(f)
        vw.release()
        bg = self.tmp / "bg.png"
        cv2.imwrite(str(bg), np.full((64, 64, 3), (200, 50, 20), np.uint8))
        c = Compositor(Plan(src, [Layer("Hallo", 0.0, 1.0, 0.1)], True, bg, False), (180, 320))
        c.frame_at(0.5)
        self.assertEqual(c.object_at(0.5, 0.5, 0.75)[0], "meme")                           # on the subject
        self.assertEqual(c.object_at(0.5, 0.95, 0.4)[0], "bg")                             # on the transparent green area: the background
        lay = c.plan.layers[0]
        x, y, patch = c._patch(lay)
        ys, xs = np.nonzero(patch[:, :, 3] == 255)
        kind, layer = c.object_at(0.5, (x + xs[0]) / 180, (y + ys[0]) / 320)
        self.assertEqual((kind, layer), ("text", lay))                                    # a letter beats what is behind it
        plain = Compositor(Plan(src), (180, 320))
        plain.frame_at(0.5)
        self.assertEqual(plain.object_at(0.5, 0.95, 0.4)[0], "meme")                       # without a cut-out the picture is the meme everywhere
        c.close()
        plain.close()


class TestProjectsData(Base):
    def setUp(self):
        super().setUp()
        self.pid = projects.create_own(self.conn, "Mein Meme")

    def test_own_memes_are_projects_without_a_discovered_meme(self):
        row = projects.get(self.conn, self.pid)
        self.assertEqual((row["own"], row["title"], row["review_status"]), (1, "Mein Meme", "new"))
        self.assertTrue(row["meme_id"].startswith("own:"))
        rec = projects.own_record(row)
        self.assertTrue(rec["own"] and rec["id"] == row["meme_id"] and rec["auto_verdict"] == "meme")
        self.assertEqual([r["project_id"] for r in projects.own_projects(self.conn)], [self.pid])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE id=?", (row["meme_id"],)).fetchone()[0], 0)

    def test_done_and_discarded_leave_the_lists_but_nothing_is_deleted_and_can_come_back(self):
        m = self.add(7)
        pid = projects.ensure(self.conn, m)["project_id"]
        projects.discard(self.conn, pid, "not funny")
        p = projects.get(self.conn, pid)
        self.assertEqual((p["review_status"], p["notes"]), ("discarded", "not funny"))
        self.assertIn(p["review_status"], projects.HIDDEN)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memes WHERE id=?", (m,)).fetchone()[0], 1)   # still in the database: never found again
        projects.restore(self.conn, pid)
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "researching")
        projects.mark_done(self.conn, pid)
        self.assertEqual(projects.get(self.conn, pid)["review_status"], "done")

    def test_texts_can_be_added_timed_and_deleted_and_undo_brings_everything_back(self):
        a = projects.add_layer(self.conn, self.pid, "Eins")
        b = projects.add_layer(self.conn, self.pid, "Zwei", 1.0, 2.0)
        projects.set_track(self.conn, b, "Hand", 1.0, (0.1, 0.1, 0.3, 0.3), [[0.0, 0.2, 0.2], [1.0, 0.3, 0.2]])
        projects.set_layer_span(self.conn, a, 0.5, 1.5)
        before = projects.snapshot(self.conn, self.pid)
        projects.delete_layer(self.conn, b)                                                 # text and its track go
        projects.set_trim(self.conn, self.pid, 1.0, 3.0)
        projects.set_track(self.conn, a, "x", 0.0, (0, 0, 1, 1), [[0.0, 0.5, 0.5]])
        self.assertIsNone(projects.track_of(self.conn, b))
        self.assertEqual([l["text"] for l in projects.layers(self.conn, self.pid)], ["Eins"])
        projects.restore_snapshot(self.conn, self.pid, before)
        self.assertEqual(projects.snapshot(self.conn, self.pid), before)                    # deleted text, its track, the trim, the other track: all as before
        self.assertEqual(projects.track_of(self.conn, b)["label"], "Hand")
        self.assertIsNone(projects.track_of(self.conn, a))
        self.assertEqual([(l["text"], l["start_ts"], l["end_ts"]) for l in projects.layers(self.conn, self.pid)], [("Eins", 0.5, 1.5), ("Zwei", 1.0, 2.0)])
        with self.assertRaises(ValueError):
            projects.set_trim(self.conn, self.pid, 2.0, 2.1)


if __name__ == "__main__":
    unittest.main()


def solid_video(path: Path, color, seconds: float, with_motion: bool = False) -> Path:
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (160, 90))
    for i in range(int(seconds * 10)):
        f = np.full((90, 160, 3), color, np.uint8)
        vw.write(f)
    vw.release()
    return path


class TestSequence(Base):
    """The finished video = the meme and other videos / images, in any order, with black fades between them."""

    def setUp(self):
        super().setUp()
        self.meme = solid_video(self.tmp / "meme.mp4", (30, 30, 200), 3.0)           # red, 3 s
        self.img = self.tmp / "pic.png"
        cv2.imwrite(str(self.img), np.full((64, 64, 3), (200, 60, 20), np.uint8))     # blue
        self.vid = solid_video(self.tmp / "clip.mp4", (30, 200, 30), 4.0)            # green, 4 s

    def seq(self, *specs, **kw):
        from pyro_factory.render.compose import ClipSpec
        return Plan(self.meme, [], clips=[ClipSpec(*s) if isinstance(s, tuple) else s for s in specs], **kw)

    def test_the_global_length_is_the_sum_of_the_clips_and_the_meme_can_be_anywhere(self):
        from pyro_factory.render.compose import ClipSpec
        plan = self.seq(("meme",), ClipSpec("image", path=self.img, duration=2.0), ClipSpec("video", path=self.vid, trim_start=1.0, trim_end=3.5))
        c = Compositor(plan, (90, 160))
        self.assertAlmostEqual(c.duration, 3.0 + 2.0 + 2.5, delta=0.15)
        self.assertEqual([round(sg.start, 1) for sg in c.segments], [0.0, 3.0, 5.0])
        self.assertEqual(c.meme_start, 0.0)
        c.close()
        plan2 = self.seq(ClipSpec("image", path=self.img, duration=2.0), ("meme",))
        c2 = Compositor(plan2, (90, 160))
        self.assertEqual((round(c2.meme_start, 1), round(c2.duration, 1)), (2.0, 5.0))                   # the meme starts after the image
        self.assertEqual(c2.segment_at(1.0)[1].spec.kind, "image")
        self.assertEqual(c2.segment_at(2.5)[1].spec.kind, "meme")
        self.assertAlmostEqual(c2.meme_time(2.5), 0.5, places=2)                                          # template time of the meme part
        c2.close()

    def test_each_clip_shows_its_own_picture_and_fades_through_black_at_the_joins(self):
        from pyro_factory.render.compose import ClipSpec
        plan = self.seq(("meme",), ClipSpec("image", path=self.img, duration=2.0), ClipSpec("video", path=self.vid, trim_end=2.0), fade_sec=0.5)
        c = Compositor(plan, (90, 160))
        red, blue, green = c.frame_at(1.5), c.frame_at(4.0), c.frame_at(6.0)
        self.assertGreater(int(red[80, 45, 2]), 150)                                                      # meme: red
        self.assertGreater(int(blue[80, 45, 0]), 150)                                                     # image: blue
        self.assertGreater(int(green[80, 45, 1]), 150)                                                    # video: green
        join_out, join_in = c.frame_at(2.95), c.frame_at(3.05)                                            # either side of the join
        self.assertLess(int(join_out[80, 45].max()), 40)                                                  # nearly black: the meme fades out ...
        self.assertLess(int(join_in[80, 45].max()), 60)                                                   # ... and the image fades in
        self.assertGreater(int(c.frame_at(0.0)[80, 45, 2]), 150)                                          # no fade-in at the very start by default
        self.assertGreater(int(c.frame_at(c.duration)[80, 45, 1]), 150)                                   # nor a fade-out at the very end
        c.close()
        faded = Compositor(self.seq(("meme",), ClipSpec("image", path=self.img, duration=2.0), fade_in=True, fade_out=True), (90, 160))
        self.assertLess(int(faded.frame_at(0.0)[80, 45].max()), 5)                                        # the options fade in from / out to black
        self.assertLess(int(faded.frame_at(faded.duration)[80, 45].max()), 5)
        faded.close()
        cut = Compositor(self.seq(("meme",), ClipSpec("image", path=self.img, duration=2.0), fade_sec=0.0), (90, 160))
        self.assertGreater(int(cut.frame_at(2.99)[80, 45, 2]), 150)                                       # fade 0 = hard cut
        self.assertGreater(int(cut.frame_at(3.01)[80, 45, 0]), 150)
        cut.close()

    def test_texts_run_over_the_global_time_and_the_meme_needs_no_background_without_greenscreen(self):
        from pyro_factory.render.compose import ClipSpec
        plan = self.seq(("meme",), ClipSpec("image", path=self.img, duration=2.0))
        plan.layers = [Layer("Ganz", None, None, 0.2), Layer("Spaeter", 3.5, 4.5, 0.6)]
        c = Compositor(plan, (180, 320))
        self.assertFalse(plan.keyed)                                                                      # no greenscreen, no cut-out: no background involved
        self.assertEqual([l.text for l in c.active_layers(1.0)], ["Ganz"])
        self.assertEqual([l.text for l in c.active_layers(4.0)], ["Ganz", "Spaeter"])                     # a text can span clips; times are global
        self.assertNotEqual(c.frame_at(4.0).tobytes(), c.frame_at(4.9).tobytes())
        self.assertEqual(c.object_at(4.0, 0.5, 0.9)[0], "clip")                                           # inside the image clip the clip is what is grabbed
        c.close()

    def test_sound_is_placed_where_its_clip_is_and_the_render_has_the_global_length(self):
        import subprocess
        from pyro_factory.render import export
        from pyro_factory.render.compose import ClipSpec
        from pyro_factory.video.fetch import ffmpeg_exe
        tone = self.tmp / "tone.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(self.meme), "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(tone)], check=True)
        plan = Plan(tone, [], clips=[ClipSpec("image", path=self.img, duration=1.5), ClipSpec("meme")], fade_sec=0.3)
        tracks = export.audio_mix(plan)
        self.assertEqual([(t.role, round(t.start, 2), round(t.length, 1)) for t in tracks], [("meme", 1.5, 3.0)])      # the meme's sound begins with the meme
        self.assertIn("adelay=1500:all=1", export.audio_filter(tracks, 4.5))
        out = export.render(plan, self.tmp / "o" / "seq.mp4", (90, 160))
        cap = cv2.VideoCapture(str(out))
        self.assertAlmostEqual(cap.get(7) / cap.get(5), 4.5, delta=0.3)                                    # 1.5 s image + 3 s meme
        self.assertIn("Audio", subprocess.run([ffmpeg_exe(), "-i", str(out)], capture_output=True, text=True).stderr)
        clipsound = self.tmp / "clipsound.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(self.vid), "-f", "lavfi", "-i", "sine=frequency=880:duration=4", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(clipsound)], check=True)
        both = Plan(tone, [], clips=[ClipSpec("meme"), ClipSpec("video", path=clipsound, trim_start=1.0, trim_end=3.0, volume=0.5)])
        t2 = export.audio_mix(both)
        self.assertEqual([(t.role, round(t.start, 1), round(t.ss, 1), round(t.length, 1), t.volume) for t in t2],
                         [("meme", 0.0, 0.0, 3.0, 1.0), ("clip", 3.0, 1.0, 2.0, 0.5)])                         # the clip's sound: its part, at its place
        muted = Plan(tone, [], clips=[ClipSpec("meme"), ClipSpec("video", path=clipsound, mute=True)])
        self.assertEqual([t.role for t in export.audio_mix(muted)], ["meme"])


class TestSequenceData(Base):
    def setUp(self):
        super().setUp()
        self.pid = projects.create_own(self.conn, "Folge")
        self.a = [self.conn.execute("INSERT INTO assets(kind,path,filename,size_bytes,content_hash,created_at) VALUES(?,?,?,?,?,?)",
                                    (k, f"x/{i}", f"{k}{i}", 1, f"h{i}", "t")).lastrowid
                  for i, k in enumerate(("background_image", "background_video", "audio", "template_video"))]
        self.conn.commit()

    def test_clips_are_appended_ordered_moved_and_removed_but_the_meme_stays(self):
        self.assertEqual(projects.clips(self.conn, self.pid), [])                          # nothing added: the video is just the meme
        c1 = projects.add_clip(self.conn, self.pid, self.a[0])
        c2 = projects.add_clip(self.conn, self.pid, self.a[1])
        rows = projects.clips(self.conn, self.pid)
        self.assertEqual([r["kind"] for r in rows], ["meme", "image", "video"])             # the meme became an explicit first clip
        self.assertEqual(rows[1]["duration"], 3.0)                                          # images default to 3 s, videos to their length
        self.assertIsNone(rows[2]["duration"])
        projects.move_clip(self.conn, c2, -2)                                               # a video BEFORE the meme
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, self.pid)], ["video", "meme", "image"])
        projects.move_clip(self.conn, c2, -5)                                               # already first: stays
        self.assertEqual(projects.clips(self.conn, self.pid)[0]["clip_id"], c2)
        projects.set_clip(self.conn, c1, duration=0.01, scale=1.4)
        self.assertEqual(self.conn.execute("SELECT duration, scale FROM clips WHERE clip_id=?", (c1,)).fetchone()[:], (0.2, 1.4))
        with self.assertRaises(ValueError):
            projects.add_clip(self.conn, self.pid, self.a[2])                               # audio is not a clip
        with self.assertRaises(ValueError):
            projects.set_clip(self.conn, c1, colour="red")
        meme = next(r for r in projects.clips(self.conn, self.pid) if r["kind"] == "meme")
        with self.assertRaises(ValueError):
            projects.delete_clip(self.conn, meme["clip_id"])
        projects.delete_clip(self.conn, c2)
        self.assertEqual([(r["kind"], r["idx"]) for r in projects.clips(self.conn, self.pid)], [("meme", 0), ("image", 1)])
        projects.add_clip(self.conn, self.pid, self.a[3], at=1)                              # a template can be a clip too, placed at a position
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, self.pid)], ["meme", "video", "image"])

    def test_undo_snapshots_hold_the_sequence_and_the_fades(self):
        c1 = projects.add_clip(self.conn, self.pid, self.a[0], 2.0)
        before = projects.snapshot(self.conn, self.pid)
        projects.add_clip(self.conn, self.pid, self.a[1])
        projects.delete_clip(self.conn, c1)
        projects.set_fade(self.conn, self.pid, 1.2, True, True)
        self.assertEqual(projects.get(self.conn, self.pid)["fade_sec"], 1.2)
        projects.restore_snapshot(self.conn, self.pid, before)
        self.assertEqual(projects.snapshot(self.conn, self.pid), before)
        self.assertEqual([r["kind"] for r in projects.clips(self.conn, self.pid)], ["meme", "image"])
        self.assertEqual(projects.get(self.conn, self.pid)["fade_sec"], 0.5)


class TestSnapshotsWithNothingLeft(Base):
    def test_restoring_a_state_with_no_texts_and_no_clips_removes_them(self):
        pid = projects.create_own(self.conn, "Leer")
        empty = projects.snapshot(self.conn, pid)
        projects.add_layer(self.conn, pid, "Text")
        self.conn.execute("INSERT INTO assets(kind,path,filename,size_bytes,content_hash,created_at) VALUES('background_image','x','x',1,'h','t')")
        self.conn.commit()
        projects.add_clip(self.conn, pid, 1)
        projects.restore_snapshot(self.conn, pid, empty)
        self.assertEqual(projects.layers(self.conn, pid), [])
        self.assertEqual(projects.clips(self.conn, pid), [])


def sliding_text(path: Path, text: str = "PYRO MEME", seconds: float = 3.0, fps: int = 10, still: bool = False) -> Path:
    """A 360x640 video with big white text with a black outline that slides from the left to the right (or stays in the middle). SYNTHETIC."""
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (360, 640))
    for i in range(int(seconds * fps)):
        f = np.full((640, 360, 3), (90, 60, 40), np.uint8)
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 1.4, 4)
        x = 180 - tw // 2 if still else int(10 + (360 - tw - 20) * i / (seconds * fps - 1))
        for color, thick in (((0, 0, 0), 8), ((255, 255, 255), 3)):
            cv2.putText(f, text, (x, 320), cv2.FONT_HERSHEY_DUPLEX, 1.4, color, thick, cv2.LINE_AA)
        vw.write(f)
    vw.release()
    return path


class FakeEngine:
    """Reads the text where the test says it is (OCR itself is tested with the real engine below)."""

    def __init__(self, positions):
        self.positions, self.i = positions, 0

    def read_frame(self, img):
        from pyro_factory.video.ocr import Box
        cx, cy = self.positions[min(self.i, len(self.positions) - 1)]
        self.i += 1
        H, W = img.shape[:2]
        return [Box("Hallo Welt", 0.9, (cx - 0.1) * W, (cy - 0.02) * H, (cx + 0.1) * W, (cy + 0.02) * H)], W, H, img


class TestTextMotion(Base):
    def test_a_path_is_only_kept_for_text_that_moved(self):
        from pyro_factory.video.ocr import movement_path
        self.assertEqual(movement_path([(0, 0.5, 0.3), (1, 0.51, 0.3), (2, 0.5, 0.31)]), [])
        self.assertEqual(movement_path([(0, 0.5, 0.3)]), [])
        path = movement_path([(i / 10, 0.2 + i * 0.02, 0.3) for i in range(30)])
        self.assertLessEqual(len(path), 45)
        self.assertEqual(path[0][:1], [0.0])
        self.assertEqual(path[-1][0], 2.9)                                                 # the last position is always kept

    def test_measure_follows_text_through_the_video_with_a_fake_reader(self):
        from pyro_factory.library import textmotion
        v = moving_square(self.tmp / "any.mp4", 3.0)
        eng = FakeEngine([(0.2 + 0.02 * i, 0.4) for i in range(40)])
        path = textmotion.measure(v, "Hallo Welt", 0.5, 2.5, eng, fps=5)
        self.assertGreaterEqual(len(path), 8)
        self.assertEqual(path[0][0], 0.0)                                                  # relative to the start of the text
        self.assertGreater(path[-1][1], path[0][1] + 0.15)                                 # it went right
        self.assertAlmostEqual(path[0][2], 0.4, places=2)
        still = textmotion.measure(v, "Hallo Welt", 0.5, 2.5, FakeEngine([(0.5, 0.4)]), fps=5)
        self.assertEqual(still, [])                                                        # it did not move: no path, just the position
        self.assertEqual(textmotion.measure(v, "Hallo Welt", 0.5, 2.5, FakeEngine([(0.5, 0.4)] * 1), fps=5, cancel=None), [])

    def test_measure_can_be_cancelled_and_a_bad_file_is_reported(self):
        from pyro_factory.library import textmotion
        v = moving_square(self.tmp / "any.mp4", 3.0)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(textmotion.MotionError):
            textmotion.measure(v, "x y", 0, 2, FakeEngine([(0.5, 0.5)]), cancel=stop)
        with self.assertRaises(textmotion.MotionError):
            textmotion.measure(self.tmp / "missing.mp4", "x y", 0, 2, FakeEngine([(0.5, 0.5)]))

    def test_the_real_ocr_finds_synthetic_sliding_text_and_sees_it_move(self):
        from pyro_factory.library import textmotion
        from pyro_factory.video.ocr import OcrEngine
        v = sliding_text(self.tmp / "slide.mp4")
        path = textmotion.measure(v, "PYRO MEME", 0.0, 2.8, OcrEngine(0.5, 2), fps=4)
        self.assertTrue(path, "the real OCR did not find the sliding text often enough")
        self.assertGreater(path[-1][1] - path[0][1], 0.15)
        self.assertAlmostEqual(path[0][2], 320 / 640, delta=0.05)
        self.assertEqual(textmotion.measure(sliding_text(self.tmp / "still.mp4", still=True), "PYRO MEME", 0.0, 2.8, OcrEngine(0.5, 2), fps=4), [])

    def test_the_compositor_moves_the_text_like_the_original_and_without_it_the_text_stays(self):
        from pyro_factory.render.compose import Compositor, Layer, Plan
        v = moving_square(self.tmp / "m.mp4", 3.0)
        motion = [[0.0, 0.2, 0.5], [1.0, 0.5, 0.5], [2.0, 0.8, 0.5]]
        def centre_x(layer, t):
            comp = Compositor(Plan(template=v, layers=[layer]), (180, 320))
            try:
                box = comp.text_box(layer, t)
                return (box[0] + box[2]) / 2
            finally:
                comp.close()
        moving = Layer("Hallo", 0.0, 3.0, 0.5, None, 1, 1.0, motion=motion)
        self.assertAlmostEqual(centre_x(moving, 0.0), 0.2, delta=0.05)                    # starts where the original started
        self.assertAlmostEqual(centre_x(moving, 1.0), 0.5, delta=0.05)
        self.assertAlmostEqual(centre_x(moving, 2.0), 0.8, delta=0.05)
        still = Layer("Hallo", 0.0, 3.0, 0.5, None, 1, 1.0)
        self.assertAlmostEqual(centre_x(still, 0.0), centre_x(still, 2.0), places=3)
        placed = Layer("Hallo", 0.0, 3.0, 0.5, (0.5, 0.2), 1, 1.0, motion=motion)         # the user's own place: the movement is added to it
        self.assertAlmostEqual(centre_x(placed, 0.0), 0.5, delta=0.05)
        self.assertAlmostEqual(centre_x(placed, 1.0), 0.8, delta=0.05)

    def test_the_movement_of_a_text_is_stored_and_undo_brings_it_back(self):
        pid = projects.create_own(self.conn, "Bewegt")
        lid = projects.add_layer(self.conn, pid, "Text")
        projects.set_layer_motion(self.conn, lid, [[0.0, 0.2, 0.5], [1.0, 0.6, 0.5]])
        self.assertEqual(projects.layers(self.conn, pid)[0]["use_motion"], 1)
        snap = projects.snapshot(self.conn, pid)
        projects.set_layer_motion(self.conn, lid, None)
        self.assertEqual(projects.layers(self.conn, pid)[0]["motion_json"], "")
        projects.restore_snapshot(self.conn, pid, snap)                                     # undo brings the movement back
        self.assertTrue(projects.layers(self.conn, pid)[0]["motion_json"])
