"""Short-format text layout, greenscreen keying, the compositor and the renderer (real ffmpeg, SYNTHETIC videos).
They prove the mechanics (sizes, wrapping, keying, progress, cancel, audio kept); how nice a real meme looks is for your eyes."""

import subprocess
import threading
import unittest
from pathlib import Path

import cv2
import numpy as np

from pyro_factory.render import compose, export, snap, text
from pyro_factory.render.compose import Compositor, Layer, Plan
from pyro_factory.video.fetch import ffmpeg_exe
from tests.helpers import Base


def green_video(path: Path, seconds: float = 2.0, fps: int = 10, size=(320, 180)) -> Path:
    """Red square on chroma green, 16:9."""
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    for i in range(int(seconds * fps)):
        f = np.full((size[1], size[0], 3), (40, 220, 40), np.uint8)
        cv2.rectangle(f, (120 + i, 60), (200 + i, 140), (30, 30, 200), -1)
        vw.write(f)
    vw.release()
    return path


class TestText(unittest.TestCase):
    def test_longer_text_wraps_then_shrinks_and_always_fits_the_frame(self):
        short = text.fit_text("Hi", 1080, 1920)
        mid = text.fit_text("Sobald meine Eltern meine Einkaufsliste sehen", 1080, 1920)
        long = text.fit_text("Wie ich am 29.12 allen auf dem Parkplatz mein Kofferraum zeige und alle denken ich bin verrückt " * 2, 1080, 1920)
        self.assertEqual(len(short.lines), 1)
        self.assertGreater(len(mid.lines), 1)
        self.assertEqual(mid.size, short.size)                                   # normal text keeps the big default size
        self.assertLess(long.size, mid.size)                                     # very long text shrinks
        for f in (short, mid, long):
            self.assertLessEqual(f.width, 1080 * text.WIDTH_FRACTION + 2 * f.stroke + 1)
            self.assertLessEqual(f.height, 1920 * text.MAX_BLOCK_HEIGHT + 1 if f is not long else 1920 * 0.5)

    def test_a_word_wider_than_the_frame_is_broken_not_cut(self):
        f = text.fit_text("Superkalifragilistischexpialigetischeinkaufslistenzeigeprozedur", 400, 711)
        self.assertGreater(len(f.lines), 1)
        self.assertEqual("".join(f.lines), "Superkalifragilistischexpialigetischeinkaufslistenzeigeprozedur")

    def test_position_and_scale(self):
        _x, top, _p = text.draw_text("Hallo Welt", 405, 720, 0.5, "top")
        _x, mid, p = text.draw_text("Hallo Welt", 405, 720, 0.5, "center")
        _x, bot, _p = text.draw_text("Hallo Welt", 405, 720, 0.5, "bottom")
        self.assertLess(top, mid)
        self.assertLess(mid, bot)
        self.assertEqual(p.shape[2], 4)
        self.assertGreater(text.fit_text("Hallo", 405, 720, 1.5).size, text.fit_text("Hallo", 405, 720, 0.5).size)


class TestSnap(unittest.TestCase):
    def test_a_box_snaps_by_its_centre_and_edges_within_the_threshold_only(self):
        cx, cy, guides = snap.snap_box((0.012, 0.30, 0.512, 0.40), snap.FRAME_X, snap.FRAME_Y)   # x0 near 0, centre near .26, x1 near .5
        self.assertAlmostEqual(cx, -0.012)                                                       # left edge onto the frame edge
        self.assertIn(("v", 0.0), guides)
        self.assertAlmostEqual(cy, 1 / 3 - 0.35, places=3)                                       # vertical centre onto the first third
        self.assertIn(("h", 1 / 3), guides)
        cx, cy, guides = snap.snap_box((0.10, 0.10, 0.30, 0.20), snap.FRAME_X, snap.FRAME_Y)     # nothing close
        self.assertEqual((cx, cy, guides), (0.0, 0.0, []))

    def test_the_nearest_feature_wins_and_text_keeps_a_margin(self):
        cx, _cy, _g = snap.snap_box((0.38, 0.5, 0.64, 0.6), snap.FRAME_X, snap.FRAME_Y)          # centre .51: .01 from .5, edges farther
        self.assertAlmostEqual(cx, -0.01)
        cx, _cy, g = snap.snap_box((0.05, 0.5, 0.40, 0.6), snap.TEXT_X, snap.TEXT_Y)             # left edge to the 6 % margin, not to 0
        self.assertAlmostEqual(cx, 0.01)
        self.assertIn(("v", 0.06), g)


class TestKeyAndCompose(Base):
    def test_green_becomes_transparent_and_other_colours_stay(self):
        img = np.zeros((20, 40, 3), np.uint8)
        img[:, :20] = (40, 220, 40)
        img[:, 20:] = (30, 30, 200)
        alpha, clean = compose.chroma_key(img)
        self.assertLess(alpha[10, 5], 10)
        self.assertGreater(alpha[10, 35], 245)
        self.assertEqual(tuple(clean[10, 35]), (30, 30, 200))

    def test_frame_is_9_16_at_any_scale_and_text_appears(self):
        src = green_video(self.tmp / "g.mp4")
        for scale in (0.3, 1.0, 2.5):
            c = Compositor(Plan(src, [Layer("Hallo Welt", 0, 1, 0.2)], False, None, False, scale), (180, 320))
            with_text, later = c.frame_at(0.5), c.frame_at(1.5)
            self.assertEqual(with_text.shape, (320, 180, 3))
            self.assertGreater(int(np.abs(with_text.astype(int) - later.astype(int)).sum()), 1000)      # layer visible 0-1 s only
            c.close()

    def test_scale_and_offset_move_the_picture_and_blur_fills_the_rest(self):
        src = green_video(self.tmp / "g.mp4")
        full = Compositor(Plan(src), (180, 320))
        small = Compositor(Plan(src, scale=0.3), (180, 320))
        moved = Compositor(Plan(src, scale=1.0, dx=0.25), (180, 320))
        a, b, c = full.frame_at(0.0), small.frame_at(0.0), moved.frame_at(0.0)
        self.assertGreater(int(np.abs(a.astype(int) - b.astype(int)).mean()), 3)
        self.assertGreater(int(np.abs(a.astype(int) - c.astype(int)).mean()), 3)
        self.assertGreater(int(b[5, 5].sum()), 30)                                                  # blurred copy, not black
        for x in (full, small, moved):
            x.close()

    def test_background_has_its_own_scale_and_offset_and_text_can_be_placed_by_hand(self):
        src = green_video(self.tmp / "g.mp4")
        bg = self.tmp / "bg.png"
        cv2.imwrite(str(bg), np.random.RandomState(5).randint(0, 255, (120, 120, 3), np.uint8))
        plain = Compositor(Plan(src, [], True, bg, False), (180, 320))
        moved = Compositor(Plan(src, [], True, bg, False, bg_scale=2.0, bg_dx=0.3), (180, 320))
        a, b = plain.frame_at(0.0), moved.frame_at(0.0)
        self.assertGreater(int(np.abs(a.astype(int) - b.astype(int)).mean()), 10)                   # the background moved, the meme did not
        pw, mw = plain.bg_box()[2] - plain.bg_box()[0], moved.bg_box()[2] - moved.bg_box()[0]
        self.assertAlmostEqual(mw, 2 * pw, places=3)                                                # scale 2 doubles the box
        self.assertAlmostEqual((moved.bg_box()[0] + moved.bg_box()[2]) / 2, 0.8, places=3)         # centre moved by dx 0.3
        plain.close(), moved.close()
        lay = Layer("Hallo Welt", 0, 2, 0.14)
        c = Compositor(Plan(src, [lay]), (180, 320))
        (_l, auto_box), = c.text_boxes(0.5)
        lay.pos = (0.3, 0.8)
        (_l, put), = c.text_boxes(0.5)
        self.assertAlmostEqual((put[0] + put[2]) / 2, 0.3, delta=0.02)
        self.assertAlmostEqual((put[1] + put[3]) / 2, 0.8, delta=0.02)
        self.assertNotAlmostEqual(auto_box[1], put[1], delta=0.1)
        c.close()

    def test_meme_box_follows_scale_and_offset_and_a_greenscreen_subject(self):
        subject = self.tmp / "s.mp4"
        vw = cv2.VideoWriter(str(subject), cv2.VideoWriter_fourcc(*"mp4v"), 10, (180, 320))
        for _ in range(10):
            f = np.full((320, 180, 3), (40, 220, 40), np.uint8)
            cv2.rectangle(f, (20, 170), (80, 318), (30, 30, 200), -1)
            vw.write(f)
        vw.release()
        c = Compositor(Plan(subject, [], True, None, False, 1.0, 0.0, 0.0), (180, 320))
        x0, y0, x1, y1 = c.meme_box()
        self.assertAlmostEqual((x0 + x1) / 2, 50 / 180, delta=0.03)                                  # the subject, not the whole picture
        self.assertAlmostEqual(y1, 1.0, delta=0.03)
        c.plan.dx = 0.1
        self.assertAlmostEqual(c.meme_box()[0], x0 + 0.1, places=3)
        c.close()

    def test_auto_transform_fills_a_9_16_clip_shows_other_shapes_whole_and_frames_a_greenscreen_subject(self):
        landscape = green_video(self.tmp / "g.mp4")
        self.assertAlmostEqual(compose.auto_transform(landscape, False)[0], 0.316, delta=0.01)       # whole picture on blurred edges
        portrait = self.tmp / "p.mp4"
        vw = cv2.VideoWriter(str(portrait), cv2.VideoWriter_fourcc(*"mp4v"), 10, (180, 320))
        for _ in range(10):
            vw.write(np.full((320, 180, 3), (90, 90, 90), np.uint8))
        vw.release()
        self.assertEqual(compose.auto_transform(portrait, False), (1.0, 0.0, 0.0))                   # already 9:16: fills the frame
        subject = self.tmp / "s.mp4"                                                                 # small person-like block, left, standing low
        vw = cv2.VideoWriter(str(subject), cv2.VideoWriter_fourcc(*"mp4v"), 10, (180, 320))
        for _ in range(10):
            f = np.full((320, 180, 3), (40, 220, 40), np.uint8)
            cv2.rectangle(f, (20, 170), (80, 318), (30, 30, 200), -1)
            vw.write(f)
        vw.release()
        s, dx, dy = compose.auto_transform(subject, True)
        self.assertGreater(s, 1.5)                                                                   # scaled up to fill the frame
        c = Compositor(Plan(subject, [], True, None, False, s, dx, dy), (180, 320))
        key = c.frame_at(0.0)
        c.close()
        red = np.where((key[:, :, 2] > 150) & (key[:, :, 0] < 80))
        self.assertAlmostEqual((red[1].min() + red[1].max()) / 2 / 180, 0.5, delta=0.06)             # centred horizontally
        self.assertGreater(red[0].max() / 320, 0.95)                                                 # standing on the bottom edge
        self.assertGreater(red[0].max() - red[0].min(), 0.7 * 320 * 0.9)

    def test_greenscreen_replaces_green_with_the_background_or_a_checkerboard(self):
        src = green_video(self.tmp / "g.mp4")
        bg = self.tmp / "bg.png"
        cv2.imwrite(str(bg), np.full((64, 64, 3), (200, 50, 20), np.uint8))
        keyed = Compositor(Plan(src, [], True, bg, False), (180, 320))
        f = keyed.frame_at(0.0)
        self.assertLess(int(np.abs(f[5, 5].astype(int) - (200, 50, 20)).max()), 6)               # green corner -> background
        keyed.close()
        board = Compositor(Plan(src, [], True, None, False), (180, 320))
        g = board.frame_at(0.0)
        self.assertLess(int(g[5, 5].max()), 100)                                                 # grey checkerboard
        board.close()
        plain = Compositor(Plan(src, [], False, None, False), (180, 320))
        self.assertLess(int(np.abs(plain.frame_at(0.0)[5, 5].astype(int) - (40, 220, 40)).max()), 6)       # greenscreen off: untouched
        plain.close()

    def test_a_looping_background_video_moves_with_time(self):
        src = green_video(self.tmp / "g.mp4")
        bgv = self.tmp / "bg.mp4"
        vw = cv2.VideoWriter(str(bgv), cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 64))
        for i in range(10):
            vw.write(np.full((64, 64, 3), (i * 25, 0, 0), np.uint8))
        vw.release()
        c = Compositor(Plan(src, [], True, bgv, True), (90, 160))
        a, b = c.frame_at(0.0)[5, 5].astype(int), c.frame_at(0.5)[5, 5].astype(int)
        self.assertGreater(abs(int(a[0]) - int(b[0])), 40)
        c.frame_at(7.3)                                                                            # beyond its length: loops, no crash
        c.close()

    def test_a_stored_mask_cuts_the_meme_out_like_the_greenscreen_key(self):
        """No greenscreen at all: the mask alone decides what is kept; the rest shows the background."""
        src = self.tmp / "plain.mp4"
        vw = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"mp4v"), 10, (180, 320))
        for _ in range(10):
            vw.write(np.full((320, 180, 3), (30, 30, 200), np.uint8))                       # all red, no green anywhere
        vw.release()
        mask = self.tmp / "mask.mp4"
        vw = cv2.VideoWriter(str(mask), cv2.VideoWriter_fourcc(*"mp4v"), 10, (90, 160), isColor=False)
        for _ in range(10):
            m = np.zeros((160, 90), np.uint8)
            m[40:120, 20:70] = 255                                                          # keep the middle
            vw.write(m)
        vw.release()
        bg = self.tmp / "bg.png"
        cv2.imwrite(str(bg), np.full((64, 64, 3), (200, 50, 20), np.uint8))
        c = Compositor(Plan(src, [], False, bg, False, mask=mask), (180, 320))
        self.assertTrue(c.plan.keyed)
        f = c.frame_at(0.3)
        self.assertLess(int(np.abs(f[5, 5].astype(int) - (200, 50, 20)).max()), 8)           # removed corner: the background
        self.assertLess(int(np.abs(f[160, 90].astype(int) - (30, 30, 200)).max()), 12)       # kept middle: the meme
        box = c.meme_box()
        self.assertAlmostEqual((box[0] + box[2]) / 2, 0.5, delta=0.05)                       # the box follows the mask, not the whole picture
        self.assertLess(box[2] - box[0], 0.7)
        s, dx, dy = compose.auto_transform(src, True, mask=mask)
        self.assertGreater(s, 1.2)                                                           # a small cut-out is scaled up to fill the frame
        c.close()


@unittest.skipIf(ffmpeg_exe() is None, "no ffmpeg")
class TestMixing(Base):
    def tone(self, name, hz, seconds=2, with_video=True):
        out = self.tmp / name
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error"]
        if with_video:
            silent = green_video(self.tmp / f"v_{name}", seconds=seconds)
            cmd += ["-i", str(silent)]
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seconds}"] + (["-c:v", "copy"] if with_video else []) + ["-c:a", "aac", "-shortest", str(out)]
        subprocess.run(cmd, check=True)
        return out

    def loudness(self, path: Path) -> float:
        err = subprocess.run([ffmpeg_exe(), "-i", str(path), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
        return float(next(l for l in err.splitlines() if "mean_volume" in l).split(":")[1].split()[0])

    def test_every_track_has_its_own_volume_and_the_music_is_included_looped_and_faded(self):
        meme = self.tone("meme.mp4", 440)
        bgv = self.tone("bgv.mp4", 880)
        song = self.tone("song.m4a", 220, seconds=1, with_video=False)
        plan = Plan(meme, [], True, bgv, True, mute_background=False, music=song, vol_template=0.5, vol_background=1.5, vol_music=0.8)
        tracks = export.audio_mix(plan)
        self.assertEqual([(t.role, t.volume) for t in tracks], [("meme", 0.5), ("background", 1.5), ("music", 0.8)])
        graph = export.audio_filter(tracks, 2.0)
        self.assertIn("[1:a]volume=0.500[a1]", graph)
        self.assertIn("[2:a]volume=1.500[a2]", graph)
        self.assertIn("[3:a]volume=0.800,afade=t=out:st=1.000:d=1.0[a3]", graph)                # only the music fades
        self.assertIn("amix=inputs=3", graph)
        off = Plan(meme, [], True, bgv, True, mute_background=True, music=song, mute_music=True)
        self.assertEqual([t.role for t in export.audio_mix(off)], ["meme"])                     # muted tracks are left out
        self.assertEqual(export.audio_mix(Plan(meme, [], True, bgv, True, mute_background=False, vol_background=0.0)), export.audio_mix(Plan(meme)))
        self.assertIsNone(export.audio_filter([], 2.0))
        out = export.render(plan, self.tmp / "mix.mp4", (90, 160))
        self.assertIn("Audio", subprocess.run([ffmpeg_exe(), "-i", str(out)], capture_output=True, text=True).stderr)
        self.assertAlmostEqual(cv2.VideoCapture(str(out)).get(7) / cv2.VideoCapture(str(out)).get(5), 2.0, delta=0.3)   # the 1 s song does not shorten it

    def test_the_volume_really_changes_how_loud_the_render_is(self):
        meme = self.tone("meme.mp4", 440)
        loud = export.render(Plan(meme, [], vol_template=1.0), self.tmp / "loud.mp4", (90, 160))
        quiet = export.render(Plan(meme, [], vol_template=0.25), self.tmp / "quiet.mp4", (90, 160))
        boosted = export.render(Plan(meme, [], vol_template=2.0), self.tmp / "boost.mp4", (90, 160))
        self.assertAlmostEqual(self.loudness(loud) - self.loudness(quiet), 12.0, delta=1.5)      # 0.25 = -12 dB
        self.assertAlmostEqual(self.loudness(boosted) - self.loudness(loud), 6.0, delta=1.5)     # 2.0 = +6 dB

    def test_music_alone_gives_the_meme_a_soundtrack(self):
        silent = green_video(self.tmp / "silent.mp4")
        song = self.tone("song.m4a", 330, seconds=1, with_video=False)
        out = export.render(Plan(silent, [], music=song), self.tmp / "m.mp4", (90, 160))
        self.assertIn("Audio", subprocess.run([ffmpeg_exe(), "-i", str(out)], capture_output=True, text=True).stderr)


@unittest.skipIf(ffmpeg_exe() is None, "no ffmpeg")
class TestExport(Base):
    def probe(self, path: Path) -> str:
        return subprocess.run([ffmpeg_exe(), "-i", str(path)], capture_output=True, text=True).stderr

    def test_render_writes_a_9_16_mp4_with_the_templates_audio_and_reports_progress(self):
        silent = green_video(self.tmp / "g.mp4")
        src = self.tmp / "with_audio.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(silent), "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(src)], check=True)
        seen = []
        out = export.render(Plan(src, [Layer("Hallo Welt", 0, 1)], True, None, False), self.tmp / "r" / "out.mp4", (180, 320),
                            lambda i, n, e: seen.append((i, n, e)))
        cap = cv2.VideoCapture(str(out))
        self.assertEqual((int(cap.get(3)), int(cap.get(4))), (180, 320))
        self.assertGreaterEqual(int(cap.get(7)), 19)
        self.assertIn("Audio", self.probe(out))
        self.assertIn("text “Hallo Welt”", seen[0][2])                                             # says what is being drawn
        self.assertIn("greenscreen", seen[0][2])
        self.assertEqual(seen[-1][0], seen[-1][1])
        self.assertEqual([p.name for p in (self.tmp / "r").iterdir()], ["out.mp4"])                # no .part left

    def test_sound_follows_the_mute_switches_and_a_background_video_is_mixed_in(self):
        silent = green_video(self.tmp / "g.mp4")
        tone = self.tmp / "tone.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(silent), "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(tone)], check=True)
        bgv = self.tmp / "bg.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(silent), "-f", "lavfi", "-i", "sine=frequency=880:duration=1", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(bgv)], check=True)
        both = Plan(tone, [], True, bgv, True, mute_template=False, mute_background=False)
        self.assertEqual(export.audio_sources(both), [tone, bgv])
        self.assertEqual(export.audio_sources(Plan(tone, [], True, bgv, True, mute_template=True, mute_background=False)), [bgv])
        self.assertEqual(export.audio_sources(Plan(tone, [], True, bgv, True, mute_template=False, mute_background=True)), [tone])
        self.assertEqual(export.audio_sources(Plan(tone, [], False, bgv, True)), [tone])               # greenscreen off: the background is not used
        self.assertEqual(export.audio_sources(Plan(silent)), [])                                       # no audio track at all
        out = export.render(both, self.tmp / "r" / "mixed.mp4", (90, 160))
        self.assertIn("Audio", self.probe(out))
        quiet = export.render(Plan(tone, [], False, None, False, mute_template=True), self.tmp / "r" / "quiet.mp4", (90, 160))
        self.assertNotIn("Audio", self.probe(quiet))

    def test_a_trimmed_meme_renders_only_its_part_with_the_matching_sound(self):
        silent = green_video(self.tmp / "g.mp4", seconds=2.0)
        src = self.tmp / "with_audio.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(silent), "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "copy",
                        "-c:a", "aac", "-shortest", str(src)], check=True)
        out = export.render(Plan(src, [Layer("Hallo", 0.0, 0.5)], trim_start=0.5, trim_end=1.5), self.tmp / "r" / "cut.mp4", (90, 160))
        cap = cv2.VideoCapture(str(out))
        self.assertAlmostEqual(cap.get(7) / cap.get(5), 1.0, delta=0.15)                      # 1 s of the 2 s template
        self.assertIn("Audio", self.probe(out))

    def test_cancel_stops_and_removes_the_half_written_file(self):
        src = green_video(self.tmp / "g.mp4", seconds=4)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(export.Cancelled):
            export.render(Plan(src), self.tmp / "r" / "out.mp4", (180, 320), cancel=stop)
        self.assertEqual(list((self.tmp / "r").iterdir()), [])

    def test_a_missing_template_is_an_error_not_a_crash(self):
        with self.assertRaises(ValueError):
            export.render(Plan(self.tmp / "nope.mp4"), self.tmp / "o.mp4", (90, 160))
        self.assertFalse(list(self.tmp.glob("*.part.mp4")))


if __name__ == "__main__":
    unittest.main()


class TestReader(Base):
    def test_a_source_with_more_frames_per_second_than_the_output_is_read_by_decoding_on_not_by_seeking(self):
        path = self.tmp / "fast.mp4"
        vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 60, (64, 36))
        for i in range(120):
            vw.write(np.full((36, 64, 3), i * 2, np.uint8))                                 # every frame has its own grey level
        vw.release()
        r = compose.Reader(path)
        calls, cap = [], r.cap

        class Spy:                                                                          # counts the seeks, forwards everything else
            def set(self, *args):
                calls.append(args)
                return cap.set(*args)

            def __getattr__(self, name):
                return getattr(cap, name)
        r.cap = Spy()
        levels = [int(r.frame(i / 30)[0, 0, 0]) for i in range(30)]                       # 30 fps output from a 60 fps source
        self.assertEqual(len(calls), 1)                                                     # only the first jump to frame 0 is a seek, never again
        for i, lv in enumerate(levels):
            self.assertAlmostEqual(lv, i * 2 * 2, delta=6)                                  # frame 2i of the source: no frame was lost or repeated
        r.close()
