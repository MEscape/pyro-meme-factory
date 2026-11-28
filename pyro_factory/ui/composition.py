"""Composition studio: a live 9:16 (short-format) preview of the finished video, the three things in it (meme, background, text) with the same
controls each, and the render.

The preview is drawn by the same code that renders the final file (render/compose.py), so what you see is what you get. Meme, background and
text all have Size, X, Y and Reset, can be dragged and scaled with the mouse and snap to the frame's centre, edges and thirds. Ctrl+Z / Ctrl+Y
(or the buttons) undo and redo every change. Render writes an mp4 (H.264, the chosen sounds) in a background thread with a progress bar, the
element being drawn and a cancel button.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressBar, QPushButton, QScrollArea, QSlider, QStackedLayout, QStyle, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pyro_factory import db
from pyro_factory.config import resolve
from pyro_factory.library import assets, cutout, greenscreen, plan as planning, projects, sources, textmotion, tracking
from pyro_factory.publish import presets as pub_presets, styles as pub_styles
from pyro_factory.render import export, snap, text as meme_text
from pyro_factory.render.compose import MAX_SCALE, MIN_SCALE, Compositor, auto_transform
from pyro_factory.render.text import POSITIONS
from pyro_factory.ui import theme
from pyro_factory.ui.components import Disclosure, EmptyState, NextStep, card, heading
from pyro_factory.ui.add_clip import AddClipDialog
from pyro_factory.ui.composition_widgets import PlacementBox, PreviewCanvas, ScrubSpin, SequenceStrip, TextTimeline, _Sound
from pyro_factory.ui.data import headline, human_duration
from pyro_factory.ui.gallery import AssetGallery
from pyro_factory.ui.new_meme import NewMemeDialog
from pyro_factory.ui.player import UI_FORMAT
from pyro_factory.video.ocr import OcrEngine
from pyro_factory.video.stream import StreamProxy, resolve as resolve_stream

PREVIEW_SIZE = (405, 720)                      # 9:16, drawn small for speed; the renderer uses 1080x1920 or 720x1280
POSITION_NAMES = {"detected": "As in the Pyro video", "top": "Top", "center": "Middle", "bottom": "Bottom"}
TEXT_SCALE = (0.3, 2.0)
HISTORY = 100
COALESCE_SEC = 0.6                             # changes of the same kind within this time are ONE undo step (a slider, a spin scrub, the wheel)


def _heading(text: str) -> QLabel:
    return heading(text)


def _card() -> tuple[QFrame, QVBoxLayout]:
    return card((14, 12, 14, 12))


class _RenderSignals(QObject):
    progress = Signal(int, int, str)
    done = Signal(str, str)                    # path, error ("" = ok, "cancelled" = stopped by the user)


class _RenderJob(QRunnable):
    def __init__(self, plan, out: Path, size: tuple[int, int], cancel: threading.Event) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.plan, self.out, self.size, self.cancel = plan, out, size, cancel
        self.sig = _RenderSignals()

    def run(self) -> None:
        try:
            path = export.render(self.plan, self.out, self.size, self.sig.progress.emit, self.cancel)
            self.sig.done.emit(str(path), "")
        except export.Cancelled:
            self.sig.done.emit("", "cancelled")
        except Exception as e:                       # a worker thread must never die silently
            self.sig.done.emit("", f"{type(e).__name__}: {e}")


class _MaskSignals(QObject):
    progress = Signal(int, int)
    done = Signal(str)                         # error text, "" = ok, "cancelled"


class _MaskJob(QRunnable):
    """Background removal of a library template (own database connection, own thread; the result is stored with the template)."""

    def __init__(self, cfg: dict, source_id: int, model: str) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.cfg, self.source_id, self.model = cfg, source_id, model
        self.cancel = threading.Event()
        self.sig = _MaskSignals()

    def run(self) -> None:
        conn = None
        try:
            conn = db.connect(resolve(self.cfg, "database"))
            sources.add_cutout(conn, self.cfg, self.source_id, self.model, self.sig.progress.emit, self.cancel)
            self.sig.done.emit("")
        except cutout.CutoutError as e:
            self.sig.done.emit("cancelled" if str(e) == "cancelled" else str(e))
        except Exception as e:
            self.sig.done.emit(f"{type(e).__name__}: {e}")
        finally:
            if conn is not None:
                conn.close()


class _TrackSignals(QObject):
    progress = Signal(int, int)
    done = Signal(object, str)                 # samples, error


class _TrackJob(QRunnable):
    """Follow an object through the part of the video where a text is shown (own thread; the result is stored with the text)."""

    def __init__(self, template: Path, bbox: tuple, t_ref: float, t_from: float, t_to: float) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.args = (template, bbox, t_ref, t_from, t_to)
        self.cancel = threading.Event()
        self.sig = _TrackSignals()

    def run(self) -> None:
        try:
            self.sig.done.emit(tracking.track_object(*self.args, progress=self.sig.progress.emit, cancel=self.cancel), "")
        except Exception as e:
            self.sig.done.emit(None, str(e) if isinstance(e, tracking.TrackError) else f"{type(e).__name__}: {e}")


class _MotionSignals(QObject):
    progress = Signal(int, int)
    done = Signal(object, str)                 # path, error


class _MotionJob(QRunnable):
    """Measure how the original text moved (the Pyro video is streamed, nothing is stored)."""

    def __init__(self, cfg: dict, url: str, text: str, start: float, end: float) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.cfg, self.args = cfg, (url, text, start, end)
        self.cancel = threading.Event()
        self.sig = _MotionSignals()

    def run(self) -> None:
        proxy = None
        try:
            url, text, start, end = self.args
            proxy = StreamProxy()
            local = proxy.add(resolve_stream(url, UI_FORMAT))
            engine = OcrEngine(self.cfg["ocr"]["min_confidence"], self.cfg["ocr"]["min_chars"])
            self.sig.done.emit(textmotion.measure(local, text, start, end, engine, progress=self.sig.progress.emit, cancel=self.cancel), "")
        except Exception as e:
            self.sig.done.emit(None, str(e) if isinstance(e, textmotion.MotionError) else f"{type(e).__name__}: {e}")
        finally:
            if proxy is not None:
                proxy.close()


class CompositionPage(QWidget):
    changed = Signal()
    open_research = Signal()                   # the empty state sends the user to the Research page
    new_meme_search = Signal(str)              # meme id of a new own meme that still needs a template: the window opens the Research view for it
    publish_render = Signal(int)               # render_id -> open Publishing Center with this video preloaded

    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        self.last_render_id: dict[int, int] = {}       # project_id -> most recent render_id
        self.meme: dict | None = None
        self.project = None
        self.comp: Compositor | None = None
        self.t = 0.0
        self.playing = False
        self._clock = (0.0, 0.0)                       # (wall time, video time) at the last play/seek
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self.job: _RenderJob | None = None
        self.job_project: int | None = None
        self.job_info = None
        self.cancel_event = threading.Event()
        self.last_render: dict[int, str] = {}          # project id -> the file just rendered (cleared by the next edit): drives the 'done' banner
        self.xf = (1.0, 0.0, 0.0)                      # meme scale, dx, dy
        self.xf_auto = True
        self.bg_xf = (1.0, 0.0, 0.0)                   # background scale, dx, dy
        self.target = "meme"                           # what a drag / wheel on the empty picture moves: meme | bg | text
        self._d: dict | None = None                    # the drag in progress
        self._dirty: set = set()                       # what changed by mouse / field and still has to be saved: meme | bg | text
        self._closed = False
        self._auto_cache: dict[tuple, tuple] = {}
        self.flush_timer = QTimer(self)
        self.flush_timer.setSingleShot(True)
        self.flush_timer.setInterval(300)
        self.flush_timer.timeout.connect(self._flush)
        self.undo_stack: list[dict] = []
        self.redo_stack: list[dict] = []
        self._last_step: tuple[str, float] = ("", 0.0)
        self.snd_meme, self.snd_bg, self.snd_music = _Sound(self), _Sound(self), _Sound(self)
        self.mask_job: _MaskJob | None = None
        self.mask_project: int | None = None
        self.lookup = lambda meme_id: None             # meme id -> the meme's record (the window knows the discovered ones)
        self.confirm = self._ask                       # (title, text) -> bool; replaceable (tests)
        self.sel_clip = 0                              # index of the selected clip of the sequence
        self.snd_clips: dict = {}                      # clip id -> its preview sound
        self._entries: list = []                       # (sound, from, to, offset): which sound plays when
        self._prev_t = 0.0
        self.motion_job: _MotionJob | None = None
        self.cands: list[tracking.Candidate] = []
        self.track_job: _TrackJob | None = None
        self.track_layer: int | None = None
        self.work = QWidget()                          # the editor; replaced by one message while no meme is open
        outer = QHBoxLayout(self.work)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(16)
        outer.addLayout(self._stage(), 3)
        self.side = self._side()
        outer.addWidget(self.side, 2)
        self.empty = EmptyState("compose", "No meme to compose yet",
                                "Pick a Pyro meme in Research and add its original template to your library — or start your own meme "
                                "from a template you already have.", "Go to Research", "+ New meme")
        self.empty.primary.connect(lambda: self._empty_primary())
        self.empty.secondary.connect(self.new_meme)
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(12)
        page.addWidget(self.bar)                       # the meme chooser stays visible whatever the editor shows
        holder = QWidget()
        self.root = QStackedLayout(holder)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.addWidget(self.work)
        self.root.addWidget(self.empty)
        page.addWidget(holder, 1)
        for keys, fn in ((QKeySequence.Undo, self.undo), (QKeySequence("Ctrl+Y"), self.redo), (QKeySequence("Ctrl+Shift+Z"), self.redo)):
            QShortcut(keys, self, activated=fn).setContext(Qt.WindowShortcut)

    # ------------------------------------------------------------ layout
    def _stage(self) -> QVBoxLayout:
        lay = QVBoxLayout()
        lay.setSpacing(8)
        self.bar = QWidget()
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(QLabel("Meme:"))
        self.project_box = QComboBox()
        self.project_box.setMinimumWidth(260)
        self.project_box.activated.connect(self._project_chosen)
        bar.addWidget(self.project_box, 1)
        self.new_btn = QPushButton("+ New meme")
        self.new_btn.setToolTip("Make a meme of your own: from a template in the library, or search for one.")
        self.new_btn.clicked.connect(self.new_meme)
        self.done_btn = QPushButton("Mark as done")
        self.done_btn.setToolTip("Takes this meme out of the lists. Nothing is deleted.")
        self.done_btn.clicked.connect(lambda: self._finish_project("done"))
        self.discard_btn = QPushButton("Discard")
        self.discard_btn.setToolTip("Takes this meme out of the lists by hand. Nothing is deleted (a discovered meme is not found again).")
        self.discard_btn.clicked.connect(lambda: self._finish_project("discarded"))
        self.discard_btn.setProperty("variant", "danger")
        self.done_btn.setVisible(False)                 # appears once there is a rendered video to be "done" with
        for b in (self.new_btn, self.done_btn, self.discard_btn):
            bar.addWidget(b)
        lay.addWidget(_heading("Preview — 9:16 short format, exactly as it will be rendered"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Mouse moves:"))
        self.target_buttons: dict[str, QPushButton] = {}
        for key, text in (("meme", "Meme"), ("bg", "Background"), ("text", "Text")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setStyleSheet(f"QPushButton {{ padding: 4px 12px; }} QPushButton:checked {{ background: {theme.ACCENT}; color: {theme.ON_ACCENT}; border-color: {theme.ACCENT}; font-weight: 600; }}")
            b.clicked.connect(lambda _c=False, k=key: self._set_target(k))
            row.addWidget(b)
            self.target_buttons[key] = b
        self.target_buttons["meme"].setChecked(True)
        row.addStretch(1)
        self.undo_btn = QPushButton("↶ Undo")
        self.redo_btn = QPushButton("Redo ↷")
        self.undo_btn.setToolTip("Ctrl+Z")
        self.redo_btn.setToolTip("Ctrl+Y or Ctrl+Shift+Z")
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn.clicked.connect(self.redo)
        row.addWidget(self.undo_btn)
        row.addWidget(self.redo_btn)
        lay.addLayout(row)
        self.canvas = PreviewCanvas()
        self.canvas.pressed.connect(self._press)
        self.canvas.dragged.connect(self._drag)
        self.canvas.wheeled.connect(self._wheel)
        self.canvas.released.connect(self._finish_drag)
        self.canvas.text_at = lambda fx, fy: self.comp is not None and self.comp.text_at(self.t, fx, fy) is not None
        self.canvas.hover_at = self._hover
        self.canvas.picked.connect(self._picked)
        lay.addWidget(self.canvas, 1)
        hint = QLabel("Drag to move · wheel to scale · snaps to centre, edges and thirds (Alt = free) · grab a text by its letters · Ctrl+Z / Ctrl+Y")
        self.hint = hint
        hint.setObjectName("hint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bar = QHBoxLayout()
        self.play = QPushButton()
        self.play.setObjectName("icon")
        self.play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.play.clicked.connect(self.toggle_play)
        self.play.setToolTip("Play / pause")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Position in the preview")
        self.slider.sliderMoved.connect(lambda ms: self.seek(ms / 1000))
        self.time = QLabel("0:00 / 0:00")
        self.time.setObjectName("hint")
        for w, s in ((self.play, 0), (self.slider, 1), (self.time, 0)):
            bar.addWidget(w, s)
        lay.addLayout(bar)
        self.frames = QListWidget()
        self.frames.setViewMode(QListWidget.IconMode)
        self.frames.setFlow(QListWidget.LeftToRight)
        self.frames.setWrapping(False)
        self.frames.setIconSize(QSize(40, 72))
        self.frames.setMovement(QListWidget.Static)
        self.frames.setFixedHeight(104)
        self.frames.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.frames.itemClicked.connect(lambda it: self.seek(it.data(Qt.UserRole)))
        lay.addWidget(self.frames)
        self.info = QLabel()
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        return lay

    def _placement_card(self, kind: str, size_range: tuple[int, int]) -> tuple[QFrame, QVBoxLayout]:
        """A card holding the Size / X / Y editor of `kind` (the same for meme, background and text)."""
        card, lay = _card()
        self.pb[kind] = PlacementBox(size_range)
        self.pb[kind].changed.connect(lambda field, v, k=kind: self._field_edited(k, field, v))
        lay.addWidget(self.pb[kind])
        return card, lay

    def _side(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.side_scroll = scroll
        scroll.setMinimumWidth(470)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(10)
        self.pb: dict[str, PlacementBox] = {}
        self.reset_btn: dict[str, QPushButton] = {}
        scale_range = (round(MIN_SCALE * 100), round(MAX_SCALE * 100))

        # --- the sequence: the finished video = the meme + other videos / images, any order, black fade between them
        card, lay = _card()
        outer_lay = lay
        fold_body = QWidget()
        lay = QVBoxLayout(fold_body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.strip = SequenceStrip()
        self.strip.selected.connect(self._strip_selected)
        self.strip.resized.connect(self._strip_resized)
        self.strip.reordered.connect(self._strip_reordered)
        lay.addWidget(self.strip)
        self.total_label = QLabel()
        self.total_label.setObjectName("hint")
        self.total_label.setWordWrap(True)
        lay.addWidget(self.total_label)
        row = QHBoxLayout()
        self.add_clip_btn = QPushButton("+ Add video / image")
        self.add_clip_btn.setToolTip("Append a video or image from the library after the others. It fades in through black.")
        self.add_clip_btn.clicked.connect(self._add_clip)
        self.clip_earlier = QPushButton("◀ Earlier")
        self.clip_later = QPushButton("Later ▶")
        self.clip_earlier.clicked.connect(lambda: self._move_clip(-1))
        self.clip_later.clicked.connect(lambda: self._move_clip(1))
        self.clip_remove = QPushButton("Remove clip")
        self.clip_remove.setToolTip("Removes the selected video / image from the sequence (the meme itself stays; undo brings it back).")
        self.clip_remove.clicked.connect(self._remove_clip)
        for b in (self.add_clip_btn, self.clip_earlier, self.clip_later, self.clip_remove):
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.fade_sec = ScrubSpin(0.0, 3.0, 0.01, " s")
        self.fade_sec.setDecimals(2)
        self.fade_sec.setSingleStep(0.1)
        self.fade_sec.setToolTip("Every join fades out to black and back in. 0 = hard cut.")
        self.fade_sec.valueChanged.connect(lambda v: self._fade_changed("sec", v))
        self.fade_in_box = QCheckBox("fade in at the start")
        self.fade_out_box = QCheckBox("fade out at the end")
        self.fade_in_box.toggled.connect(lambda on: self._fade_changed("in", on))
        self.fade_out_box.toggled.connect(lambda on: self._fade_changed("out", on))
        row.addWidget(QLabel("Black fade"))
        row.addWidget(self.fade_sec)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self.fade_in_box)
        row.addWidget(self.fade_out_box)
        row.addStretch(1)
        lay.addLayout(row)
        outer_lay.addWidget(Disclosure("Clips — add videos or images after the meme", fold_body))
        self.clips_fold = outer_lay.itemAt(0).widget()
        col.addWidget(card)
        self.clips_card = card

        # --- the selected clip (a video or image that is not the meme)
        self.clip_card, lay = self._placement_card("clip", scale_range)
        self.clip_title = _heading("Selected clip")
        lay.insertWidget(0, self.clip_title)
        row = QHBoxLayout()
        self.clip_dur = ScrubSpin(0.2, 600.0, 0.05, " s")
        self.clip_dur.setDecimals(1)
        self.clip_dur.valueChanged.connect(lambda v: self._clip_time_edited("duration", v))
        self.clip_from = ScrubSpin(0.0, 3600.0, 0.05, " s")
        self.clip_to = ScrubSpin(0.0, 3600.0, 0.05, " s")
        for box in (self.clip_from, self.clip_to):
            box.setDecimals(1)
        self.clip_from.valueChanged.connect(lambda v: self._clip_time_edited("from", v))
        self.clip_to.valueChanged.connect(lambda v: self._clip_time_edited("to", v))
        self.clip_dur_label, self.clip_from_label, self.clip_to_label = QLabel("Shown for"), QLabel("From"), QLabel("to")
        for w in (self.clip_dur_label, self.clip_dur):
            row.addWidget(w)
        row.addStretch(1)
        for w in (self.clip_from_label, self.clip_from, self.clip_to_label, self.clip_to):
            row.addWidget(w)
        lay.insertLayout(1, row)
        row = QHBoxLayout()
        self.clip_sound = QCheckBox("Sound of this clip")
        self.clip_sound.toggled.connect(lambda _on: self._clip_sound_changed())
        self.clip_vol = QSlider(Qt.Horizontal)
        self.clip_vol.setRange(0, 200)
        self.clip_vol.setValue(100)
        self.clip_vol.valueChanged.connect(lambda _v: self._clip_sound_changed(True))
        self.clip_vol_label = QLabel("100 %")
        self.clip_vol_label.setFixedWidth(48)
        row.addWidget(self.clip_sound)
        row.addWidget(self.clip_vol, 1)
        row.addWidget(self.clip_vol_label)
        lay.addLayout(row)
        self.reset_btn["clip"] = QPushButton("Reset (fill the frame)")
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.reset_btn["clip"])
        lay.addLayout(row)
        col.addWidget(self.clip_card)

        # --- greenscreen decision (what the background is for)
        card, lay = _card()
        lay.addWidget(_heading("Greenscreen"))
        self.green = QCheckBox("This meme uses a greenscreen")
        self.green.setStyleSheet("QCheckBox { font-weight: 600; font-size: 14px; }")
        self.green.toggled.connect(self._green_toggled)
        self.green_hint = QLabel()
        self.green_hint.setObjectName("hint")
        self.green_hint.setWordWrap(True)
        lay.addWidget(self.green)
        lay.addWidget(self.green_hint)
        row = QHBoxLayout()
        self.cutout_box = QCheckBox("Use the stored background removal (cut-out)")
        self.cutout_box.toggled.connect(self._cutout_toggled)
        row.addWidget(self.cutout_box)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.cutout_model = QComboBox()
        for key, (_name, label) in cutout.MODELS.items():
            self.cutout_model.addItem(label, key)
        self.cutout_btn = QPushButton("Remove the background of this meme")
        self.cutout_btn.setToolTip("For a meme that is NOT on a greenscreen: cuts the person / thing out (rembg, runs on this PC; the first use downloads "
                                   "a model). The result is stored with the template and reused by every project that uses it.")
        self.cutout_btn.clicked.connect(self._cutout_clicked)
        row.addWidget(self.cutout_model, 1)
        lay.addLayout(row)
        lay.addWidget(self.cutout_btn)
        self.cutout_progress = QProgressBar()
        self.cutout_progress.setVisible(False)
        lay.addWidget(self.cutout_progress)
        self.cutout_note = QLabel()
        self.cutout_note.setObjectName("hint")
        self.cutout_note.setWordWrap(True)
        lay.addWidget(self.cutout_note)
        col.addWidget(card)
        self.green_card = card

        # --- meme
        self.meme_card, lay = self._placement_card("meme", scale_range)
        head = QHBoxLayout()
        head.addWidget(_heading("Meme"))
        head.addStretch(1)
        self.xf_state = QLabel()
        self.xf_state.setObjectName("hint")
        head.addWidget(self.xf_state)
        lay.insertLayout(0, head)
        row = QHBoxLayout()
        self.reset_btn["meme"] = QPushButton("Reset (auto-fit)")
        self.reset_btn["meme"].setToolTip("Back to the automatic size and position: a 9:16 clip fills the frame, other shapes are shown whole on blurred "
                                          "edges, a greenscreen subject is scaled up to fill the frame and stands on the bottom edge.")
        row.addStretch(1)
        row.addWidget(self.reset_btn["meme"])
        lay.addLayout(row)
        col.addWidget(self.meme_card)

        # --- the meme's length: only the meme is cut, the background loops and the music follows
        card, lay = _card()
        outer_lay = lay
        fold_body = QWidget()
        lay = QVBoxLayout(fold_body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        row = QHBoxLayout()
        self.trim_start = ScrubSpin(0.0, 3600.0, 0.05, " s")
        self.trim_end = ScrubSpin(0.0, 3600.0, 0.05, " s")
        for box in (self.trim_start, self.trim_end):
            box.setDecimals(2)
            box.setSingleStep(0.1)
        self.trim_start.valueChanged.connect(lambda v: self._trim_edited("start", v))
        self.trim_end.valueChanged.connect(lambda v: self._trim_edited("end", v))
        here_a, here_b = QPushButton("◀ playhead"), QPushButton("playhead ▶")
        here_a.setToolTip("Start the meme at the moment shown now (the position in the template).")
        here_b.setToolTip("End the meme at the moment shown now.")
        here_a.clicked.connect(lambda: self.trim_start.setValue(self._template_time()))
        here_b.clicked.connect(lambda: self.trim_end.setValue(self._template_time()))
        row.addWidget(QLabel("From"))
        row.addWidget(self.trim_start, 1)
        row.addWidget(here_a)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("To"))
        row.addWidget(self.trim_end, 1)
        row.addWidget(here_b)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.trim_info = QLabel()
        self.trim_info.setObjectName("hint")
        self.trim_info.setWordWrap(True)
        self.trim_reset = QPushButton("Use the whole template")
        self.trim_reset.clicked.connect(self._trim_reset)
        row.addWidget(self.trim_info, 1)
        row.addWidget(self.trim_reset)
        lay.addLayout(row)
        outer_lay.addWidget(Disclosure("Meme length", fold_body))
        self.trim_fold = outer_lay.itemAt(0).widget()
        col.addWidget(card)
        self.trim_card = card

        # --- background
        self.bg_card, lay = self._placement_card("bg", scale_range)
        lay.insertWidget(0, _heading("Background (replaces the green)"))
        cur = QHBoxLayout()
        self.bg_pic = QLabel()
        self.bg_pic.setFixedSize(96, 56)
        self.bg_pic.setStyleSheet("background: #08090c; border-radius: 6px;")
        self.bg_pic.setAlignment(Qt.AlignCenter)
        self.bg_name = QLabel("No background selected")
        self.bg_name.setWordWrap(True)
        self.bg_clear = QPushButton("Remove")
        self.bg_clear.clicked.connect(lambda: self._assign(None))
        cur.addWidget(self.bg_pic)
        cur.addWidget(self.bg_name, 1)
        cur.addWidget(self.bg_clear)
        lay.insertLayout(1, cur)
        self.gallery = AssetGallery(self.conn, self.cfg)
        self.gallery.selected.connect(self._assign)                  # one click uses it: the preview changes at once
        self.gallery.list.setMinimumHeight(110)
        lay.insertWidget(2, self.gallery)
        row = QHBoxLayout()
        self.reset_btn["bg"] = QPushButton("Reset (fill the frame)")
        row.addStretch(1)
        row.addWidget(self.reset_btn["bg"])
        lay.addLayout(row)
        col.addWidget(self.bg_card)

        # --- text
        self.text_card, lay = self._placement_card("text", (round(TEXT_SCALE[0] * 100), round(TEXT_SCALE[1] * 100)))
        lay.insertWidget(0, _heading("Text (the one selected below)"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Position preset"))
        self.position = QComboBox()
        for k in POSITIONS:
            self.position.addItem(POSITION_NAMES[k], k)
        self.position.setToolTip("Where texts you have not placed yourself go.")
        self.position.currentIndexChanged.connect(self._options_changed)
        row.addWidget(self.position, 1)
        lay.insertLayout(1, row)
        self.layers = QTableWidget(0, 3)
        self.layers.setHorizontalHeaderLabels(["Time", "Original (extracted)", "Your text"])
        self.layers.verticalHeader().hide()
        self.layers.horizontalHeader().setStretchLastSection(True)
        self.layers.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.layers.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.layers.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.layers.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.layers.setSelectionMode(QAbstractItemView.SingleSelection)
        self.layers.setWordWrap(True)
        self.layers.setShowGrid(False)
        self.layers.itemChanged.connect(self._edited)
        self.layers.cellClicked.connect(self._layer_clicked)
        self.layers.currentCellChanged.connect(lambda *_: self._sync_controls())
        lay.insertWidget(2, self.layers)
        row = QHBoxLayout()
        self.add_text_btn = QPushButton("+ Add text")
        self.add_text_btn.clicked.connect(self._add_text)
        self.del_text_btn = QPushButton("Delete text")
        self.del_text_btn.setToolTip("Removes the selected text from this meme (undo brings it back).")
        self.del_text_btn.clicked.connect(self._delete_text)
        row.addWidget(self.add_text_btn)
        row.addWidget(self.del_text_btn)
        row.addStretch(1)
        lay.addLayout(row)
        text_lay = lay
        timing = QWidget()
        lay = QVBoxLayout(timing)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.timeline = TextTimeline()
        self.timeline.selected.connect(self._timeline_selected)
        self.timeline.changed.connect(self._timeline_changed)
        self.timeline.finished.connect(self._timeline_finished)
        self.timeline.seek.connect(self.seek)
        lay.addWidget(self.timeline)
        row = QHBoxLayout()
        self.text_from = ScrubSpin(0.0, 3600.0, 0.05, " s")
        self.text_to = ScrubSpin(0.0, 3600.0, 0.05, " s")
        for box in (self.text_from, self.text_to):
            box.setDecimals(1)
            box.setSingleStep(0.1)
        self.text_from.valueChanged.connect(lambda v: self._text_time_edited("start", v))
        self.text_to.valueChanged.connect(lambda v: self._text_time_edited("end", v))
        ta, tb = QPushButton("◀ playhead"), QPushButton("playhead ▶")
        ta.clicked.connect(lambda: self.text_from.setValue(self.t))
        tb.clicked.connect(lambda: self.text_to.setValue(self.t))
        self.text_always = QCheckBox("the whole time")
        self.text_always.toggled.connect(self._text_always_toggled)
        row.addWidget(QLabel("From"))
        row.addWidget(self.text_from, 1)
        row.addWidget(ta)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("To"))
        row.addWidget(self.text_to, 1)
        row.addWidget(tb)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self.text_always)
        self.text_span_btn = QPushButton("Span the selected clip")
        self.text_span_btn.setToolTip("Show this text exactly while the selected clip of the sequence is on screen.")
        self.text_span_btn.clicked.connect(self._span_clip)
        row.addStretch(1)
        row.addWidget(self.text_span_btn)
        lay.addLayout(row)
        text_lay.addWidget(Disclosure("When the text is shown", timing))
        adv = QWidget()
        lay = QVBoxLayout(adv)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.position_note = QLabel()
        self.position_note.setObjectName("hint")
        self.position_note.setWordWrap(True)
        lay.addWidget(self.position_note)
        row = QHBoxLayout()
        self.motion_box = QCheckBox("Move like the original text")
        self.motion_box.toggled.connect(self._motion_toggled)
        self.motion_btn = QPushButton("Measure the original's movement")
        self.motion_btn.setToolTip("Looks at the Pyro video again (streamed, nothing is stored) and follows this text through it: where it was in every moment.")
        self.motion_btn.clicked.connect(self._measure_motion)
        row.addWidget(self.motion_box)
        row.addStretch(1)
        row.addWidget(self.motion_btn)
        lay.addLayout(row)
        self.motion_progress = QProgressBar()
        self.motion_progress.setVisible(False)
        lay.addWidget(self.motion_progress)
        lay.addWidget(_heading("Follow something in the meme"))
        row = QHBoxLayout()
        self.find_btn = QPushButton("Find objects")
        self.find_btn.setToolTip("Looks at the picture at the playhead and suggests what the text could follow: the person / thing that is cut out, its head, "
                                 "the part that moves most.")
        self.find_btn.clicked.connect(self._find_objects)
        self.pick_btn = QPushButton("Draw a region…")
        self.pick_btn.setToolTip("Draw a rectangle around the object in the preview.")
        self.pick_btn.setCheckable(True)
        self.pick_btn.toggled.connect(self._pick_toggled)
        row.addWidget(self.find_btn)
        row.addWidget(self.pick_btn)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.follow_box = QComboBox()
        self.follow_box.setToolTip("What the selected text should follow. The text keeps its offset to the object while the object moves.")
        self.follow_box.currentIndexChanged.connect(self._candidate_chosen)
        self.follow_btn = QPushButton("Follow it")
        self.follow_btn.clicked.connect(self._follow_clicked)
        self.unfollow_btn = QPushButton("Stop following")
        self.unfollow_btn.clicked.connect(self._unfollow)
        row.addWidget(self.follow_box, 1)
        row.addWidget(self.follow_btn)
        row.addWidget(self.unfollow_btn)
        lay.addLayout(row)
        self.follow_progress = QProgressBar()
        self.follow_progress.setVisible(False)
        lay.addWidget(self.follow_progress)
        self.follow_state = QLabel()
        self.follow_state.setObjectName("hint")
        self.follow_state.setWordWrap(True)
        lay.addWidget(self.follow_state)
        self.adv_fold = Disclosure("Position, movement and following", adv)
        text_lay.addWidget(self.adv_fold)

        # --- style presets, font, colors & text animations
        sty = QWidget()
        sl = QVBoxLayout(sty)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(6)
        srow1 = QHBoxLayout()
        self.style_combo = QComboBox()
        self.style_combo.setToolTip("Reusable visual & humor style presets (8 built-in + your saved/learned styles).")
        self.apply_style_btn = QPushButton("Apply style")
        self.apply_style_btn.clicked.connect(self._apply_selected_style)
        self.save_style_btn = QPushButton("Save preset")
        self.save_style_btn.setToolTip("Save current font, colors, animation & FPS as a reusable style preset.")
        self.save_style_btn.clicked.connect(self._save_current_style)
        self.learn_style_btn = QPushButton("Learn my style")
        self.learn_style_btn.setToolTip("Analyze your edited & rendered memes to learn your preferred visual style.")
        self.learn_style_btn.clicked.connect(self._learn_style)
        srow1.addWidget(self.style_combo, 1)
        srow1.addWidget(self.apply_style_btn)
        sl.addLayout(srow1)
        srow1b = QHBoxLayout()
        self.category_combo = QComboBox()
        for ck, clbl in pub_styles.MEME_CATEGORIES:
            self.category_combo.addItem(clbl, ck)
        self.category_combo.currentIndexChanged.connect(self._category_changed)
        srow1b.addWidget(QLabel("Category"))
        srow1b.addWidget(self.category_combo, 1)
        srow1b.addWidget(self.save_style_btn)
        srow1b.addWidget(self.learn_style_btn)
        sl.addLayout(srow1b)
        srow2 = QHBoxLayout()
        self.font_combo = QComboBox()
        for fn in meme_text.available_fonts():
            self.font_combo.addItem(fn, fn)
        self.font_combo.currentIndexChanged.connect(self._layer_style_changed)
        self.anim_combo = QComboBox()
        for ak, albl in pub_styles.TEXT_ANIMATIONS:
            self.anim_combo.addItem(albl, ak)
        self.anim_combo.currentIndexChanged.connect(self._layer_style_changed)
        srow2.addWidget(QLabel("Font"))
        srow2.addWidget(self.font_combo, 1)
        srow2.addWidget(QLabel("Animation"))
        srow2.addWidget(self.anim_combo, 1)
        sl.addLayout(srow2)
        srow3 = QHBoxLayout()
        self.text_color_btn = QPushButton("Text color")
        self.text_color_btn.clicked.connect(lambda: self._pick_color("text_color"))
        self.stroke_color_btn = QPushButton("Outline color")
        self.stroke_color_btn.clicked.connect(lambda: self._pick_color("stroke_color"))
        self.bg_box_combo = QComboBox()
        self.bg_box_combo.addItem("No text box", "")
        self.bg_box_combo.addItem("Dark translucent box", "#111318C8")
        self.bg_box_combo.addItem("White caption pill", "#FFFFFFEB")
        self.bg_box_combo.addItem("Pyro orange pill", "#EA580CD9")
        self.bg_box_combo.currentIndexChanged.connect(self._layer_style_changed)
        srow3.addWidget(self.text_color_btn)
        srow3.addWidget(self.stroke_color_btn)
        srow3.addWidget(self.bg_box_combo, 1)
        sl.addLayout(srow3)
        self.style_fold = Disclosure("Style presets, font, colors & animations", sty)
        text_lay.addWidget(self.style_fold)
        self.refresh_styles()

        lay = text_lay
        row = QHBoxLayout()
        self.restore_text_btn = QPushButton("Restore original text")
        self.restore_text_btn.clicked.connect(self._restore_text)
        self.reset_btn["text"] = QPushButton("Reset this text")
        self.reset_btn["text"].setToolTip("Size and position of the selected text back to automatic (size 100 %, the position from the Pyro video).")
        self.reset_all_text = QPushButton("Reset all texts")
        self.reset_all_text.setToolTip("The same for every text.")
        self.reset_all_text.clicked.connect(self._reset_all_texts)
        row.addWidget(self.restore_text_btn)
        row.addStretch(1)
        row.addWidget(self.reset_btn["text"])
        row.addWidget(self.reset_all_text)
        lay.addLayout(row)
        note = QLabel("Edit “Your text” — the picture updates when you press Enter. The extracted text is never changed.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        col.addWidget(self.text_card)
        for k, b in self.reset_btn.items():
            b.clicked.connect(lambda _c=False, kind=k: self._reset_object(kind))

        # --- sound: meme, background video, music — each with an on/off switch and a volume
        card, lay = _card()
        outer_lay = lay
        fold_body = QWidget()
        lay = QVBoxLayout(fold_body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.snd: dict[str, tuple[QCheckBox, QSlider, QLabel]] = {}
        for kind, text, tip in (("meme", "Meme", "The meme's own sound."), ("bg", "Background video", "Only for a background that is a video; it loops under the meme."),
                                ("music", "Music", "The chosen song; it loops and fades out at the end.")):
            row = QHBoxLayout()
            box = QCheckBox(text)
            box.setFixedWidth(150)
            box.setToolTip(tip)
            vol = QSlider(Qt.Horizontal)
            vol.setRange(0, 200)
            vol.setValue(100)
            vol.setToolTip("Volume. Above 100 % is only audible in the rendered video (the preview plays at most 100 %).")
            label = QLabel("100 %")
            label.setFixedWidth(48)
            box.toggled.connect(lambda _on, k=kind: self._sound_changed(k))
            vol.valueChanged.connect(lambda v, k=kind: self._sound_changed(k, v))
            row.addWidget(box)
            row.addWidget(vol, 1)
            row.addWidget(label)
            lay.addLayout(row)
            self.snd[kind] = (box, vol, label)
        self.music_name = QLabel("No music selected")
        self.music_name.setWordWrap(True)
        self.music_clear = QPushButton("Remove music")
        self.music_clear.clicked.connect(lambda: self._assign_music(None))
        cur = QHBoxLayout()
        cur.addWidget(self.music_name, 1)
        cur.addWidget(self.music_clear)
        lay.addLayout(cur)
        self.music_gallery = AssetGallery(self.conn, self.cfg, audio=True)
        self.music_gallery.selected.connect(self._assign_music)      # one click uses the song
        self.music_gallery.list.setMinimumHeight(90)
        lay.addWidget(self.music_gallery)
        outer_lay.addWidget(Disclosure("Sound", fold_body))
        self.sound_fold = outer_lay.itemAt(0).widget()
        col.addWidget(card)
        self.sound_card = card
        # what people edit most comes first: the text, then the meme's place, its greenscreen / background; the sequence and the sound last
        for w in (self.text_card, self.meme_card, self.green_card, self.bg_card, self.trim_card, self.clips_card, self.clip_card, self.sound_card):
            col.removeWidget(w)
        for i, w in enumerate((self.text_card, self.meme_card, self.green_card, self.bg_card, self.trim_card, self.clips_card, self.clip_card,
                               self.sound_card)):
            col.insertWidget(i, w)
        col.addStretch(1)

        # --- render (pinned below the scrolling settings)
        self.render_card, lay = _card()
        lay.addWidget(_heading("Render"))
        row = QHBoxLayout()
        self.quality = QComboBox()
        self.quality.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.quality.setMinimumContentsLength(9)
        for name, (w, h) in export.SIZES.items():
            self.quality.addItem(f"{name} ({w}×{h})", name)
        self.fps_box = QComboBox()
        self.fps_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.fps_box.setMinimumContentsLength(6)
        for fps_v in (24, 30, 60):
            self.fps_box.addItem(f"{fps_v} FPS", float(fps_v))
        self.fps_box.setCurrentIndex(1)
        self.fps_box.setToolTip("Output frame rate for the rendered Short.")
        self.fps_box.currentIndexChanged.connect(self._fps_changed)
        self.render_btn = QPushButton("Render video")
        self.render_btn.setProperty("variant", "primary")
        self.render_btn.clicked.connect(self._render_clicked)
        row.addWidget(self.quality)
        row.addWidget(self.fps_box)
        row.addWidget(self.render_btn, 1)
        lay.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setVisible(False)
        self.current = QLabel()
        self.current.setObjectName("hint")
        self.current.setWordWrap(True)
        self.current.setVisible(False)
        lay.addWidget(self.progress)
        lay.addWidget(self.current)
        self.renders = QListWidget()
        self.renders.setFixedHeight(58)
        self.renders.itemDoubleClicked.connect(lambda it: self._open(it.data(Qt.UserRole)))
        lay.addWidget(self.renders)
        row = QHBoxLayout()
        self.open_btn = QPushButton("Open")
        self.open_btn.setToolTip("Open the selected rendered video")
        self.open_btn.clicked.connect(lambda: self._open(self._selected_render()))
        self.folder_btn = QPushButton("Folder")
        self.folder_btn.setToolTip("Show the rendered video in your file manager")
        self.folder_btn.clicked.connect(lambda: self._open(str(Path(self._selected_render() or ".").parent)))
        self.publish_btn = QPushButton("Publish Short →")
        self.publish_btn.setProperty("variant", "primary")
        self.publish_btn.setToolTip("Send this rendered video straight to the YouTube Shorts Publishing Center.")
        self.publish_btn.clicked.connect(self._publish_selected_render)
        row.addWidget(self.open_btn)
        row.addWidget(self.folder_btn)
        row.addWidget(self.publish_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.summary = QLabel()
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        box = QWidget()
        outer = QVBoxLayout(box)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        self.next_step = NextStep()
        self.next_step.primary.connect(lambda: self._next_do(0))
        self.next_step.secondary.connect(lambda: self._next_do(1))
        self._next_actions: tuple = (None, None)
        outer.addWidget(self.next_step)
        outer.addWidget(scroll, 1)
        outer.addWidget(self.render_card)
        return box

    # ------------------------------------------------------------ loading
    def set_meme(self, meme: dict | None) -> None:
        self._flush()
        self.meme = meme
        self._stop()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._update_undo_buttons()
        self.side.setEnabled(meme is not None)
        self.root.setCurrentIndex(0 if meme is not None else 1)
        self.frames.clear()
        if meme is None:
            self.project = None
            self._release()
            self._show_empty(None)
            self.done_btn.setVisible(False)
            self.next_step.setVisible(False)
            self.refresh_projects()
            return
        self.project = projects.ensure(self.conn, meme["id"])
        projects.seed_layers(self.conn, self.project["project_id"], meme["overlay"])
        self.project = projects.get(self.conn, self.project["project_id"])
        file = sources.source_file(self.conn, self.cfg, self.project["source_id"])
        for w in (self.play, self.slider, self.green):
            w.setEnabled(bool(file))
        if file:
            self._fill_frames(file)
            src = self.conn.execute("SELECT * FROM sources WHERE source_id=?", (self.project["source_id"],)).fetchone()
            self.info.setText(f"Template: {src['title']} — {src['channel']} · {human_duration(src['duration_sec'])}. Text positions come from the Pyro video "
                              "(same 9:16 frame); the text wraps and scales to its length.")
            if self.project["greenscreen_suggested"] is None:
                _yes, frac = greenscreen.suggest(file, self.cfg["library"]["frames"], self.cfg["library"]["greenscreen_min_fraction"])
                projects.set_greenscreen(self.conn, self.project["project_id"], self._decision(), suggested=frac)
                self.project = projects.get(self.conn, self.project["project_id"])
        else:
            self.info.setText("")
        self.t = 0.0
        self._load_state(file)
        self.refresh_projects()
        if file:
            self.start()

    def _load_state(self, file=None) -> None:
        """Everything on screen from the project in the database (opening a meme, undo, redo)."""
        p = self.project
        self._load_options()
        self._apply_bg(p["bg_scale"] or 1.0, p["bg_dx"] or 0.0, p["bg_dy"] or 0.0)
        file = file or self._template_file()
        if file and (p["meme_scale"] is None or p["meme_auto"]):
            self._auto_placement(file, record=False)
        else:
            self.xf, self.xf_auto = (p["meme_scale"] or 1.0, p["meme_dx"] or 0.0, p["meme_dy"] or 0.0), bool(p["meme_auto"])
        self._fill_layers()
        self._refresh_green()
        self._refresh_background()
        self._refresh_music()
        self._refresh_renders()
        self._refresh_summary()
        self._rebuild()

    def _decision(self) -> bool | None:
        g = self.project["greenscreen"]
        return None if g is None else bool(g)

    def _load_options(self) -> None:
        p = self.project
        self.position.blockSignals(True)
        self.position.setCurrentIndex(max(0, self.position.findData(p["text_position"])))
        self.position.blockSignals(False)
        self.category_combo.blockSignals(True)
        ci = self.category_combo.findData(p["category"] or "relatable_pyro")
        self.category_combo.setCurrentIndex(max(0, ci))
        self.category_combo.blockSignals(False)
        self.fps_box.blockSignals(True)
        fi = self.fps_box.findData(float(p["render_fps"] or 30.0))
        self.fps_box.setCurrentIndex(fi if fi >= 0 else 1)
        self.fps_box.blockSignals(False)
        if p["style_preset_id"]:
            si = self.style_combo.findData(p["style_preset_id"])
            if si >= 0:
                self.style_combo.setCurrentIndex(si)
        for kind, muted, vol in (("meme", p["mute_template"], p["vol_template"]), ("bg", p["mute_background"], p["vol_background"]),
                                 ("music", p["mute_music"], p["vol_music"])):
            box, slider, label = self.snd[kind]
            for w in (box, slider):
                w.blockSignals(True)
            box.setChecked(not muted)
            slider.setValue(round((1.0 if vol is None else vol) * 100))
            label.setText(f"{slider.value()} %")
            for w in (box, slider):
                w.blockSignals(False)
        self._sync_style_controls()

    def refresh_styles(self) -> None:
        cur = self.style_combo.currentData() if hasattr(self, "style_combo") else None
        self.style_combo.clear()
        for s in pub_styles.list_styles(self.conn):
            star = "★ " if s["favorite"] else ""
            self.style_combo.addItem(f"{star}{s['name']}", s["style_id"])
        if cur is not None:
            idx = self.style_combo.findData(cur)
            if idx >= 0:
                self.style_combo.setCurrentIndex(idx)

    def _sync_style_controls(self) -> None:
        if self.project is None:
            return
        ls = projects.layers(self.conn, self.project["project_id"])
        row = self.layers.currentRow()
        l = ls[row] if 0 <= row < len(ls) else (ls[0] if ls else None)
        if l is None:
            return
        for w in (self.font_combo, self.anim_combo, self.bg_box_combo):
            w.blockSignals(True)
        fi = self.font_combo.findData(l["font_name"] or "Arial Bold")
        self.font_combo.setCurrentIndex(max(0, fi))
        ai = self.anim_combo.findData(l["animation"] or "none")
        self.anim_combo.setCurrentIndex(max(0, ai))
        bi = self.bg_box_combo.findData(l["bg_color"] or "")
        self.bg_box_combo.setCurrentIndex(max(0, bi))
        for w in (self.font_combo, self.anim_combo, self.bg_box_combo):
            w.blockSignals(False)

    def _apply_selected_style(self) -> None:
        if self.project is None:
            return
        sid = self.style_combo.currentData()
        if not sid:
            return
        self._checkpoint()
        pub_styles.apply_style_to_project(self.conn, self.project["project_id"], sid)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._load_state()
        self.changed.emit()

    def _save_current_style(self) -> None:
        if self.project is None:
            return
        name, ok = QInputDialog.getText(self, "Save Style Preset", "Name for this reusable style preset:")
        if not ok or not name.strip():
            return
        ls = projects.layers(self.conn, self.project["project_id"])
        row = self.layers.currentRow()
        l = ls[row] if 0 <= row < len(ls) else (ls[0] if ls else None)
        sid = pub_styles.save_style(
            self.conn,
            name=name.strip(),
            category=self.category_combo.currentData() or "relatable_pyro",
            description="Saved from Compose studio",
            font_name=(l["font_name"] if l else self.font_combo.currentData()) or "Arial Bold",
            text_color=(l["text_color"] if l else "#FFFFFF") or "#FFFFFF",
            stroke_color=(l["stroke_color"] if l else "#000000") or "#000000",
            bg_color=(l["bg_color"] if l else self.bg_box_combo.currentData()) or "",
            text_position=self.position.currentData() or "top",
            text_scale=(l["scale"] if l and l["scale"] else 1.0),
            animation=(l["animation"] if l else self.anim_combo.currentData()) or "none",
            fade_sec=self.project["fade_sec"] if self.project["fade_sec"] is not None else 0.4,
            default_fps=float(self.fps_box.currentData() or 30.0),
        )
        self.refresh_styles()
        idx = self.style_combo.findData(sid)
        if idx >= 0:
            self.style_combo.setCurrentIndex(idx)
        self.changed.emit()

    def _learn_style(self) -> None:
        res = pub_styles.learn_preferred_style(self.conn)
        if not res["learned"]:
            QMessageBox.information(self, "Learn My Style", res["reason"])
            return
        self.refresh_styles()
        idx = self.style_combo.findData(res["style_id"])
        if idx >= 0:
            self.style_combo.setCurrentIndex(idx)
        self.changed.emit()

    def _category_changed(self) -> None:
        if self.project is None:
            return
        projects.set_project_meta(self.conn, self.project["project_id"], category=self.category_combo.currentData() or "")
        self.project = projects.get(self.conn, self.project["project_id"])

    def _fps_changed(self) -> None:
        if self.project is None:
            return
        projects.set_project_meta(self.conn, self.project["project_id"], render_fps=float(self.fps_box.currentData() or 30.0))
        self.project = projects.get(self.conn, self.project["project_id"])
        self._rebuild()

    def _layer_style_changed(self) -> None:
        if self.project is None:
            return
        ls = projects.layers(self.conn, self.project["project_id"])
        row = self.layers.currentRow()
        l = ls[row] if 0 <= row < len(ls) else (ls[0] if ls else None)
        if l is None:
            return
        self._checkpoint()
        projects.set_layer_style(
            self.conn,
            l["layer_id"],
            font_name=self.font_combo.currentData() or "",
            bg_color=self.bg_box_combo.currentData() or "",
            animation=self.anim_combo.currentData() or "none",
        )
        self._rebuild()
        self.changed.emit()

    def _pick_color(self, field: str) -> None:
        if self.project is None:
            return
        ls = projects.layers(self.conn, self.project["project_id"])
        row = self.layers.currentRow()
        l = ls[row] if 0 <= row < len(ls) else (ls[0] if ls else None)
        if l is None:
            return
        cur = QColor(l[field] or ("#FFFFFF" if field == "text_color" else "#000000"))
        chosen = QColorDialog.getColor(cur, self, "Choose Text Color" if field == "text_color" else "Choose Outline Color")
        if not chosen.isValid():
            return
        self._checkpoint()
        projects.set_layer_style(self.conn, l["layer_id"], **{field: chosen.name().upper()})
        self._rebuild()
        self.changed.emit()

    def _template_file(self) -> Path | None:
        return sources.source_file(self.conn, self.cfg, self.project["source_id"]) if self.project else None

    def _mask_file(self) -> Path | None:
        """The template's stored background removal, if the project uses it."""
        if self.project is None or not self.project["use_cutout"]:
            return None
        return sources.cutout_file(self.conn, self.cfg, self.project["source_id"])

    def _keyed(self) -> bool:
        """The meme is shown cut out over a background (greenscreen, or the stored background removal)."""
        return bool(self.project and (self.project["greenscreen"] or self._mask_file()))

    def _fill_frames(self, file) -> None:
        for t, bgr in assets.frames_at(file, self.cfg["library"]["frames"]):
            h, w = bgr.shape[:2]
            img = QImage(bgr.data, w, h, 3 * w, QImage.Format_BGR888).copy()
            it = QListWidgetItem(QIcon(QPixmap.fromImage(img).scaled(54, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)), f"{t:.1f}s")
            it.setData(Qt.UserRole, t)
            self.frames.addItem(it)

    # ------------------------------------------------------------ saving, undo / redo
    def _flush(self) -> None:
        """Save what the mouse or a field changed (done after a short pause, on release, and before every undo step)."""
        self.flush_timer.stop()
        dirty, self._dirty = self._dirty, set()
        if not dirty or self.project is None or self._closed:
            return
        pid = self.project["project_id"]
        if "meme" in dirty:
            projects.set_placement(self.conn, pid, *self.xf, auto=self.xf_auto)
        if "bg" in dirty:
            projects.set_bg_placement(self.conn, pid, *self.bg_xf)
        if "clip" in dirty and self.comp:
            for sg in self.comp.segments:
                if sg.spec.kind != "meme" and sg.spec.id is not None:
                    projects.set_clip(self.conn, sg.spec.id, scale=sg.spec.scale, dx=sg.spec.dx, dy=sg.spec.dy)
        if "text" in dirty and self.comp:
            for l in self.comp.plan.layers:
                if l.id is not None:
                    projects.set_layer_pos(self.conn, l.id, *(l.pos or (None, None)))
                    projects.set_layer_span(self.conn, l.id, l.start, l.end)
                    projects.set_layer_scale(self.conn, l.id, None if abs(l.scale - 1.0) < 1e-6 else l.scale)
        self.project = projects.get(self.conn, pid)
        self.changed.emit()

    def _mark_dirty(self, kind: str) -> None:
        self._dirty.add(kind)
        self.flush_timer.start()

    def _checkpoint(self, kind: str = "") -> None:
        """Call BEFORE a change: remembers the state to go back to. Changes of the same `kind` in quick succession share one step."""
        if self.project is None:
            return
        now = time.monotonic()
        if kind and kind == self._last_step[0] and now - self._last_step[1] < COALESCE_SEC:
            self._last_step = (kind, now)
            return
        self._flush()
        if self.last_render.pop(self.project["project_id"], None):                    # an edit after the render: the 'ready' banner no longer applies
            self._refresh_next()
        self.undo_stack.append(projects.snapshot(self.conn, self.project["project_id"]))
        del self.undo_stack[:-HISTORY]
        self.redo_stack.clear()
        self._last_step = (kind, now)
        self._update_undo_buttons()

    def _update_undo_buttons(self) -> None:
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(bool(self.redo_stack))

    def _travel(self, source: list, target: list) -> None:
        if self.project is None or not source or self.isHidden():
            return
        self._flush()
        pid = self.project["project_id"]
        target.append(projects.snapshot(self.conn, pid))
        projects.restore_snapshot(self.conn, pid, source.pop())
        self.project = projects.get(self.conn, pid)
        self._last_step = ("", 0.0)
        self._load_state()
        self._update_undo_buttons()
        self.changed.emit()

    def undo(self) -> None:
        self._travel(self.undo_stack, self.redo_stack)

    def redo(self) -> None:
        self._travel(self.redo_stack, self.undo_stack)

    # ------------------------------------------------------------ the live preview
    def _release(self) -> None:
        if self.comp:
            self.comp.close()
        self.comp = None

    def _rebuild(self) -> None:
        """New picture from the current project state. Called after every change, so feedback is immediate."""
        self._release()
        if self.project is None:
            return
        plan = planning.build_plan(self.conn, self.cfg, self.project["project_id"])
        if plan is None:
            self._show_empty(self.meme)
            self._sync_controls()
            self._update_render_button()
            return
        self.root.setCurrentIndex(0)
        plan.scale, plan.dx, plan.dy = self.xf                       # what is on screen right now (may not be saved yet)
        plan.bg_scale, plan.bg_dx, plan.bg_dy = self.bg_xf
        try:
            self.comp = Compositor(plan, PREVIEW_SIZE)
        except ValueError as e:
            self.canvas.show_image(None, f"The template file cannot be read: {e}")
            self._sync_controls()
            self._update_render_button()
            return
        self.slider.setRange(0, int(self.comp.duration * 1000))
        self._show(self.t)
        self._sync_sound()
        self._sync_trim()
        self._sync_sequence()
        self._sync_controls()
        self._update_render_button()

    def _show(self, t: float) -> None:
        if self.comp is None:
            return
        self.t = t % max(self.comp.duration, 0.1)
        frame = self.comp.frame_at(self.t)
        h, w = frame.shape[:2]
        self.canvas.show_image(QImage(frame.data, w, h, 3 * w, QImage.Format_BGR888).copy())
        if not self.slider.isSliderDown():
            self.slider.setValue(int(self.t * 1000))
        self.time.setText(f"{human_duration(self.t)} / {human_duration(self.comp.duration)}")

    def _tick(self) -> None:
        wall, base = self._clock
        self._show(base + (time.monotonic() - wall))
        self._follow_playhead()
        self._update_sound(force=self.t < self._prev_t - 0.3)     # the preview looped: every sound starts again
        self._prev_t = self.t

    def start(self) -> None:
        if self.comp is None:
            return
        self.playing = True
        self._clock = (time.monotonic(), self.t)
        self.timer.start()
        self._update_sound(force=True)
        self.play.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))

    def _stop(self) -> None:
        self.playing = False
        self.timer.stop()
        for snd, *_rest in self._entries:
            snd.pause()
            snd.active = False
        self.play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))

    def toggle_play(self) -> None:
        self._stop() if self.playing else self.start()

    def seek(self, sec: float) -> None:
        self._clock = (time.monotonic(), sec)
        self._show(sec)
        self._follow_playhead()
        self._sync_controls()
        self._prev_t = self.t
        self._update_sound(force=True)

    def _follow_playhead(self) -> None:
        """Scrubbing or playing into another clip of the sequence selects it (its controls appear)."""
        if self.comp is None or len(self.comp.segments) < 2:
            return
        i = self.comp.segment_at(self.t)[0]
        if i != self.sel_clip:
            self.sel_clip = i
            self._sync_sequence()
            self._sync_controls()

    # ------------------------------------------------------------ the three things: one set of controls
    def _selected_layer(self):
        """The text layer chosen in the table (the first one by default), as the compositor's Layer."""
        if self.comp is None or not self.comp.plan.layers:
            return None
        row = self.layers.currentRow()
        item = self.layers.item(row, 2) if row >= 0 else None
        lid = item.data(Qt.UserRole) if item else None
        return next((l for l in self.comp.plan.layers if l.id == lid), self.comp.plan.layers[0])

    def _box(self, kind: str):
        if self.comp is None:
            return None
        if kind == "meme":
            return self.comp.meme_box()
        if kind == "bg":
            return self.comp.bg_box()
        if kind == "clip":
            return self.comp.clip_box(self.sel_clip) if self._clip_selected() else None
        layer = self._selected_layer()
        return self.comp.text_box(layer) if layer else None

    def _clip_selected(self) -> bool:
        """A video / image clip (not the meme) is the selected clip."""
        return bool(self.comp and 0 <= self.sel_clip < len(self.comp.segments) and self.comp.segments[self.sel_clip].spec.kind != "meme")

    def _xf_of(self, kind: str) -> tuple[float, float, float]:
        if kind == "meme":
            return self.xf
        if kind == "bg":
            return self.bg_xf
        sp = self.comp.segments[self.sel_clip].spec
        return sp.scale, sp.dx, sp.dy

    def _sync_controls(self) -> None:
        """Size / X / Y of all three from what is on screen."""
        for kind in ("meme", "bg", "text", "clip"):
            box = self._box(kind)
            if box is None:
                self.pb[kind].set_values(None, None, None)
                continue
            size = (self._selected_layer().scale if kind == "text" else self._xf_of(kind)[0]) * 100
            self.pb[kind].set_values(size, (box[0] + box[2]) * 50, (box[1] + box[3]) * 50)
        for kind in ("meme", "bg", "text", "clip"):
            self.reset_btn[kind].setEnabled(self.pb[kind].isEnabled())
        self.reset_all_text.setEnabled(self.pb["text"].isEnabled())
        self.xf_state.setText("found automatically" if self.xf_auto else "set by you")
        self._sync_timeline()

    def _field_edited(self, kind: str, field: str, percent: float) -> None:
        """A Size / X / Y field of meme, background or text was changed (typed, arrows, dragged on the number, slider)."""
        box = self._box(kind)
        if self.comp is None or box is None:
            return
        self._checkpoint(f"{kind}-{field}")
        self._set_target(kind)
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if kind == "text":
            layer = self._selected_layer()
            if field == "size":
                layer.scale = min(max(percent / 100, TEXT_SCALE[0]), TEXT_SCALE[1])
            else:
                layer.pos = (percent / 100, cy) if field == "x" else (cx, percent / 100)
        else:
            s, dx, dy = self._xf_of(kind)
            if field == "size":
                s = min(max(percent / 100, MIN_SCALE), MAX_SCALE)
                self._put(kind, s, dx, dy)
                nb = self._box(kind)                                 # keep the centre where it was
                dx, dy = dx + cx - (nb[0] + nb[2]) / 2, dy + cy - (nb[1] + nb[3]) / 2
            elif field == "x":
                dx += percent / 100 - cx
            else:
                dy += percent / 100 - cy
            self._put(kind, s, dx, dy)
            if kind == "meme":
                self.xf_auto = False
        self._mark_dirty(kind)
        self._show(self.t)
        self._sync_controls()

    def _put(self, kind: str, s: float, dx: float, dy: float) -> None:
        """Set scale and offset of the meme or the background on screen (not saved yet)."""
        if kind == "meme":
            self.xf = (s, dx, dy)
            self.comp.plan.scale, self.comp.plan.dx, self.comp.plan.dy = self.xf
        elif kind == "clip":
            sp = self.comp.segments[self.sel_clip].spec
            sp.scale, sp.dx, sp.dy = s, dx, dy
        else:
            self.bg_xf = (s, dx, dy)
            self.comp.plan.bg_scale, self.comp.plan.bg_dx, self.comp.plan.bg_dy = self.bg_xf

    def _apply_bg(self, scale: float, dx: float, dy: float) -> None:
        self.bg_xf = (min(max(scale, MIN_SCALE), MAX_SCALE), dx, dy)
        if self.comp:
            self.comp.plan.bg_scale, self.comp.plan.bg_dx, self.comp.plan.bg_dy = self.bg_xf

    def _auto_placement(self, file=None, record: bool = True) -> None:
        """The automatic size and position of the meme (cached per template and greenscreen state)."""
        if self._closed:                                         # a queued call that fires after the window was closed
            return
        file = file or self._template_file()
        if file is None:
            return
        mask = self._mask_file()
        key = (str(file), self._keyed(), str(mask))
        if key not in self._auto_cache:
            self._auto_cache[key] = auto_transform(file, key[1], mask=mask)
        if record:
            self._checkpoint("meme-auto")
        self.xf, self.xf_auto = self._auto_cache[key], True
        if self.comp:
            self.comp.plan.scale, self.comp.plan.dx, self.comp.plan.dy = self.xf
            self._show(self.t)
        projects.set_placement(self.conn, self.project["project_id"], *self.xf, auto=True)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._sync_controls()

    def _reset_object(self, kind: str) -> None:
        """Back to where it was initially: meme = automatic framing, background = fills the frame, text = automatic size and position."""
        if self.comp is None:
            return
        self._checkpoint()
        if kind == "meme":
            self._auto_placement(record=False)
        elif kind == "bg":
            self._put("bg", 1.0, 0.0, 0.0)
            self._mark_dirty("bg")
        elif kind == "clip":
            self._put("clip", 1.0, 0.0, 0.0)
            self._mark_dirty("clip")
        else:
            layer = self._selected_layer()
            if layer is None:
                return
            layer.pos, layer.scale = None, 1.0
            self._mark_dirty("text")
        self._flush()
        self._rebuild()

    def _reset_all_texts(self) -> None:
        if self.comp is None:
            return
        self._checkpoint()
        for l in self.comp.plan.layers:
            l.pos, l.scale = None, 1.0
        self._mark_dirty("text")
        self._flush()
        self._rebuild()

    # ------------------------------------------------------------ mouse: move, scale, snap
    def _set_target(self, key: str) -> None:
        if key not in self.target_buttons:                      # (a video / image clip has no "Mouse moves" button: it is grabbed by pixels)
            return
        self.target = key
        self.target_buttons[key].setChecked(True)

    def _hover(self, fx: float, fy: float):
        """(kind, outline) of what a press here would grab, judged by pixels: a text's letters, the meme where it is opaque, else the background."""
        if self.comp is None:
            return None
        hit = self.comp.object_at(self.t, fx, fy)
        if hit is None:
            return None
        kind, layer = hit
        if kind == "clip":
            return kind, self.comp.clip_box(self.comp.segment_at(self.t)[0])
        return kind, (self.comp.text_box(layer, self.t) if kind == "text" else self.comp.bg_box() if kind == "bg" else self.comp.meme_box())

    def _press(self, fx: float, fy: float) -> None:
        if self.comp is None:
            return
        hit = self.comp.object_at(self.t, fx, fy)             # what is UNDER the cursor wins, whatever "Mouse moves" says
        if hit is not None:
            kind, layer = hit
            if kind == "clip":                                   # a video / image of the sequence: select it and move it
                self.sel_clip = self.comp.segment_at(self.t)[0]
                self._sync_sequence()
                self._sync_controls()
            else:
                self._set_target(kind)
            if kind == "text":
                self._select_layer(layer)
            self._begin_drag(kind, layer)
        elif self.target == "bg" and self.comp.bg_box():
            self._begin_drag("bg")
        elif self.target == "text":                              # nothing under the cursor: move the selected text
            layer = self._selected_layer()
            if layer is not None and layer in self.comp.active_layers(self.t):
                self._begin_drag("text", layer)
            else:
                self._d = None
        else:
            self._set_target("meme")
            self._begin_drag("meme")

    def _begin_drag(self, kind: str, layer=None) -> None:
        box = (self.comp.text_box(layer, self.t) if kind == "text" else self.comp.bg_box() if kind == "bg"
               else self.comp.clip_box(self.sel_clip) if kind == "clip" else self.comp.meme_box())
        if kind == "text":                                       # the saved position is the one WITHOUT the object-following shift
            base = self.comp.text_box(layer)
            start = ((base[0] + base[2]) / 2, (base[1] + base[3]) / 2)
        else:
            start = self._xf_of(kind)[1:]
        self._d = {"kind": kind, "layer": layer, "start": tuple(start), "raw": list(start), "box": box, "recorded": False}

    def _select_layer(self, layer) -> None:
        for r in range(self.layers.rowCount()):
            if self.layers.item(r, 2).data(Qt.UserRole) == layer.id:
                self.layers.selectRow(r)

    def _drag(self, du: float, dv: float, free: bool) -> None:
        d = self._d
        if d is None or self.comp is None:
            return
        if not d["recorded"]:
            self._checkpoint()                                   # one undo step per drag
            d["recorded"] = True
        d["raw"][0] += du
        d["raw"][1] += dv
        sx, sy = d["raw"][0] - d["start"][0], d["raw"][1] - d["start"][1]
        x0, y0, x1, y1 = d["box"]
        moved = (x0 + sx, y0 + sy, x1 + sx, y1 + sy)
        xs, ys = (snap.TEXT_X, snap.TEXT_Y) if d["kind"] == "text" else (snap.FRAME_X, snap.FRAME_Y)
        cx, cy, guides = (0.0, 0.0, []) if free else snap.snap_box(moved, xs, ys)
        pos = (d["raw"][0] + cx, d["raw"][1] + cy)
        if d["kind"] in ("meme", "bg", "clip"):
            self._put(d["kind"], self._xf_of(d["kind"])[0], *pos)
            if d["kind"] == "meme":
                self.xf_auto = False
        else:
            d["layer"].pos = (float(pos[0]), float(pos[1]))
        self._dirty.add(d["kind"])
        self._show(self.t)
        self._sync_controls()
        self.canvas.set_overlay((moved[0] + cx, moved[1] + cy, moved[2] + cx, moved[3] + cy), guides)

    def _wheel(self, steps: float, fx: float, fy: float, on_text: bool) -> None:
        if self.comp is None:
            return
        layer = self.comp.text_at(self.t, fx, fy) if on_text else None
        if layer is not None:                                    # the wheel over a text's letters changes that text's size
            self._checkpoint("text-size")
            self._select_layer(layer)
            layer.scale = min(max(layer.scale * 1.06 ** steps, TEXT_SCALE[0]), TEXT_SCALE[1])
            self._mark_dirty("text")
            self._show(self.t)
            self._sync_controls()
            return
        hit = self.comp.object_at(self.t, fx, fy)
        if hit is not None and hit[0] == "clip":
            self.sel_clip = self.comp.segment_at(self.t)[0]
            kind = "clip"
        else:
            kind = "bg" if self.target == "bg" and self.comp.bg_box() else "meme"
        self._checkpoint(f"{kind}-size")
        s, dx, dy = self._xf_of(kind)
        s2 = min(max(s * 1.08 ** steps, MIN_SCALE), MAX_SCALE)
        k = s2 / s                                               # keep the point under the cursor where it is
        self._put(kind, s2, (fx - 0.5) - (fx - 0.5 - dx) * k, (fy - 0.5) - (fy - 0.5 - dy) * k)
        if kind == "meme":
            self.xf_auto = False
        self._mark_dirty(kind)
        self._show(self.t)
        self._sync_controls()

    def _finish_drag(self) -> None:
        """Mouse released (or wheel turned): save what was moved."""
        self._d = None
        self.canvas.set_overlay(None, [])
        self._flush()

    # ------------------------------------------------------------ memes: choose, make your own, done, discard
    def _ask(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    def record(self, meme_id: str) -> dict | None:
        """The meme record of a project: an own meme is built from its row, a discovered one comes from the window."""
        if meme_id.startswith("own:"):
            row = self.conn.execute("SELECT * FROM projects WHERE meme_id=?", (meme_id,)).fetchone()
            return projects.own_record(row) if row else None
        return self.lookup(meme_id)

    def _show_empty(self, meme: dict | None) -> None:
        """The editor has nothing to edit: say why and offer the one next step."""
        if meme is None:
            self.empty.set("compose", "No meme to compose yet", "Pick a Pyro meme in Research and add its original template to your library — "
                           "or start your own meme from a template you already have.", "Go to Research", "+ New meme")
        else:
            self.empty.set("film", "This meme has no template yet", "A meme needs its original video before you can put your text on it. "
                           "Find it in Research and add it to your library.", "Find the template", "+ New meme")
        self.root.setCurrentIndex(1)
        self.canvas.show_image(None, "")

    def _empty_primary(self) -> None:
        if self.meme is not None:
            self.new_meme_search.emit(self.meme["id"])
        else:
            self.open_research.emit()

    def resizeEvent(self, e) -> None:
        """A low window shows the picture and its controls; the frame strip, the note and the long hint give way before anything overlaps."""
        super().resizeEvent(e)
        h = self.height()
        self.frames.setVisible(h >= 600)
        self.info.setVisible(h >= 560)
        self.hint.setVisible(h >= 520)

    def latest(self) -> dict | None:
        """The meme worked on most recently that is still on the lists (the default when Compose is opened without a choice)."""
        for r in self.conn.execute("SELECT meme_id, review_status FROM projects WHERE source_id IS NOT NULL ORDER BY updated_at DESC, project_id DESC"):
            if r["review_status"] not in projects.HIDDEN:
                rec = self.record(r["meme_id"])
                if rec is not None:
                    return rec
        return None

    def reload_libraries(self) -> None:
        """Backgrounds and music may have been added in the Library page meanwhile."""
        self.gallery.reload()
        self.music_gallery.reload()

    def refresh_projects(self) -> None:
        """The meme chooser: every meme that has a template and is not done or discarded (and the open one)."""
        cur = self.meme["id"] if self.meme else None
        rows = self.conn.execute("SELECT meme_id, own, title FROM projects WHERE source_id IS NOT NULL ORDER BY own DESC, project_id DESC").fetchall()
        self.project_box.blockSignals(True)
        self.project_box.clear()
        for r in rows:
            p = self.conn.execute("SELECT review_status FROM projects WHERE meme_id=?", (r["meme_id"],)).fetchone()
            if p["review_status"] in projects.HIDDEN and r["meme_id"] != cur:
                continue
            rec = self.record(r["meme_id"])
            name = (r["title"] if r["own"] else headline(rec) if rec else r["meme_id"])[:60]
            self.project_box.addItem(("★ " if r["own"] else "") + name, r["meme_id"])
        i = self.project_box.findData(cur)
        self.project_box.setCurrentIndex(i)
        self.project_box.blockSignals(False)
        has = self.project is not None
        self.done_btn.setEnabled(has)
        self.discard_btn.setEnabled(has)

    def _project_chosen(self, index: int) -> None:
        meme_id = self.project_box.itemData(index)
        rec = self.record(meme_id) if meme_id else None
        if rec is not None:
            self.set_meme(rec)

    def new_meme(self) -> None:
        dlg = NewMemeDialog(self, self.conn)
        if dlg.exec() != NewMemeDialog.Accepted:
            return
        pid = projects.create_own(self.conn, dlg.title_text, dlg.source_id)
        row = projects.get(self.conn, pid)
        self.changed.emit()
        if dlg.search or dlg.source_id is None:
            self.new_meme_search.emit(row["meme_id"])                # the template has to be found first (Research)
        else:
            self.set_meme(projects.own_record(row))

    def _finish_project(self, status: str) -> None:
        """Mark as done / discard: the meme leaves the lists, nothing is deleted."""
        if self.project is None:
            return
        done = status == "done"
        if not self.confirm("Mark as done" if done else "Discard this meme",
                            ("Mark this meme as done? It disappears from the lists (nothing is deleted)."
                             if done else "Discard this meme? It disappears from the lists (nothing is deleted, and a discovered video is not found again).")):
            return
        (projects.mark_done if done else projects.discard)(self.conn, self.project["project_id"])
        self.project = projects.get(self.conn, self.project["project_id"])
        self._refresh_summary()
        self.refresh_projects()
        self.changed.emit()

    # ------------------------------------------------------------ the sequence of clips
    def _clip_label(self, sg) -> str:
        sp = sg.spec
        if sp.kind == "meme":
            return "Meme"
        return ("▶ " if sp.kind == "video" else "▣ ") + sp.path.stem[:22]

    def _sync_sequence(self) -> None:
        comp = self.comp
        segs = comp.segments if comp else []
        self.sel_clip = min(max(self.sel_clip, 0), max(0, len(segs) - 1))
        self.strip.set_data([(sg.spec.kind, self._clip_label(sg), sg.dur) for sg in segs], self.sel_clip, comp.plan.fade_sec if comp else 0.0)
        if comp:
            parts = " + ".join(f"{'meme' if sg.spec.kind == 'meme' else sg.spec.kind} {sg.dur:.1f}" for sg in segs)
            self.total_label.setText(f"Total length {comp.duration:.1f} s" + (f" = {parts}" if len(segs) > 1 else " (just the meme)")
                                     + ". Texts, the music and the preview use this length.")
        else:
            self.total_label.setText("")
        if len(segs) > 1:
            self.clips_fold.set_expanded(True)                  # a sequence of several clips is worth showing; a lone meme is not
        sel = segs[self.sel_clip] if segs else None
        is_clip = sel is not None and sel.spec.kind != "meme"
        self.clip_card.setVisible(is_clip)
        self.add_clip_btn.setEnabled(comp is not None)
        self.clip_remove.setEnabled(is_clip)
        self.clip_earlier.setEnabled(len(segs) > 1 and self.sel_clip > 0 and sel.spec.id is not None)
        self.clip_later.setEnabled(len(segs) > 1 and self.sel_clip < len(segs) - 1 and sel.spec.id is not None)
        self.fade_sec.blockSignals(True)
        self.fade_in_box.blockSignals(True)
        self.fade_out_box.blockSignals(True)
        self.fade_sec.setValue(comp.plan.fade_sec if comp else 0.5)
        self.fade_in_box.setChecked(bool(comp and comp.plan.fade_in))
        self.fade_out_box.setChecked(bool(comp and comp.plan.fade_out))
        for w in (self.fade_sec, self.fade_in_box, self.fade_out_box):
            w.blockSignals(False)
            w.setEnabled(comp is not None)
        if is_clip:
            sp = sel.spec
            img = sel.image is not None
            self.clip_title.setText(f"SELECTED CLIP — {'IMAGE' if img else 'VIDEO'}: {sp.path.name[:40].upper()}")
            for w in (self.clip_dur_label, self.clip_dur):
                w.setVisible(img)
            for w in (self.clip_from_label, self.clip_from, self.clip_to_label, self.clip_to):
                w.setVisible(not img)
            self.clip_sound.setVisible(not img)
            self.clip_vol.setVisible(not img)
            self.clip_vol_label.setVisible(not img)
            for w in (self.clip_dur, self.clip_from, self.clip_to, self.clip_sound, self.clip_vol):
                w.blockSignals(True)
            if img:
                self.clip_dur.setValue(sg_dur if (sg_dur := sel.dur) else 3.0)
            else:
                full = sel.reader.duration
                a = sp.trim_start or 0.0
                self.clip_from.setRange(0.0, full)
                self.clip_to.setRange(0.0, full)
                self.clip_from.setValue(a)
                self.clip_to.setValue(min(sp.trim_end or full, full))
                self.clip_sound.setChecked(not sp.mute)
                self.clip_vol.setValue(round(sp.volume * 100))
                self.clip_vol_label.setText(f"{self.clip_vol.value()} %")
            for w in (self.clip_dur, self.clip_from, self.clip_to, self.clip_sound, self.clip_vol):
                w.blockSignals(False)

    def _after_sequence_change(self, select_id=None) -> None:
        """The sequence changed in the database: rebuild, keep the selection (or select the given clip) and tell the others."""
        keep = select_id if select_id is not None else (self.comp.segments[self.sel_clip].spec.id if self.comp and self.comp.segments else None)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._rebuild()
        if keep is not None:
            self.sel_clip = next((i for i, sg in enumerate(self.comp.segments) if sg.spec.id == keep), 0) if self.comp else 0
        self._sync_sequence()
        self._sync_controls()
        self.changed.emit()

    def _strip_selected(self, i: int) -> None:
        if self.comp is None or not 0 <= i < len(self.comp.segments):
            return
        self.sel_clip = i
        sg = self.comp.segments[i]
        self._sync_sequence()
        self.seek(sg.start + min(0.1, sg.dur / 2))                 # the preview goes to that clip
        if sg.spec.kind == "meme":
            self._set_target("meme")

    def _strip_resized(self, i: int, dur: float) -> None:
        """A clip's right edge was dragged: change how long it is (an image: its time, a video / the meme: where it ends)."""
        sg = self.comp.segments[i] if self.comp else None
        if sg is None:
            return
        if sg.spec.kind == "meme":
            self._trim_edited("end", self.comp.t0 + dur)
            return
        self._checkpoint("clip-length")
        if sg.image is not None:
            projects.set_clip(self.conn, sg.spec.id, duration=dur)
        else:
            a = sg.spec.trim_start or 0.0
            projects.set_clip(self.conn, sg.spec.id, trim_end=min(a + dur, sg.reader.duration))
        self._after_sequence_change()

    def _strip_reordered(self, a: int, b: int) -> None:
        sg = self.comp.segments[a] if self.comp else None
        if sg is None or sg.spec.id is None:
            return
        self._checkpoint()
        projects.move_clip(self.conn, sg.spec.id, b - a)
        self._after_sequence_change(sg.spec.id)

    def _move_clip(self, delta: int) -> None:
        sg = self.comp.segments[self.sel_clip] if self.comp else None
        if sg is None or sg.spec.id is None:
            return
        self._checkpoint()
        projects.move_clip(self.conn, sg.spec.id, delta)
        self._after_sequence_change(sg.spec.id)

    def _add_clip(self) -> None:
        if self.project is None or self.comp is None:
            return
        dlg = AddClipDialog(self, self.conn, self.cfg)
        if dlg.exec() != AddClipDialog.Accepted or dlg.asset_id is None:
            return
        self._checkpoint()
        cid = projects.add_clip(self.conn, self.project["project_id"], dlg.asset_id, dlg.seconds)
        self._after_sequence_change(cid)
        self._strip_selected(self.sel_clip)

    def _remove_clip(self) -> None:
        sg = self.comp.segments[self.sel_clip] if self.comp else None
        if sg is None or sg.spec.kind == "meme" or sg.spec.id is None:
            return
        self._checkpoint()
        projects.delete_clip(self.conn, sg.spec.id)
        self.sel_clip = max(0, self.sel_clip - 1)
        self._after_sequence_change(self.comp.segments[self.sel_clip].spec.id if self.comp else None)

    def _fade_changed(self, which: str, value) -> None:
        if self.project is None or self.comp is None:
            return
        self._checkpoint("fade" if which == "sec" else "")
        if which == "sec":
            projects.set_fade(self.conn, self.project["project_id"], seconds=value)
            self.comp.plan.fade_sec = float(value)
        elif which == "in":
            projects.set_fade(self.conn, self.project["project_id"], fade_in=value)
            self.comp.plan.fade_in = bool(value)
        else:
            projects.set_fade(self.conn, self.project["project_id"], fade_out=value)
            self.comp.plan.fade_out = bool(value)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._show(self.t)
        self._sync_sequence()
        self.changed.emit()

    def _clip_time_edited(self, which: str, value: float) -> None:
        sg = self.comp.segments[self.sel_clip] if self.comp else None
        if sg is None or sg.spec.kind == "meme":
            return
        self._checkpoint("clip-length")
        if which == "duration":
            projects.set_clip(self.conn, sg.spec.id, duration=value)
        else:
            a, b = sg.spec.trim_start or 0.0, sg.spec.trim_end or sg.reader.duration
            if which == "from":
                a = min(value, b - 0.2)
            else:
                b = max(value, a + 0.2)
            projects.set_clip(self.conn, sg.spec.id, trim_start=round(a, 2), trim_end=round(b, 2))
        self._after_sequence_change()

    def _clip_sound_changed(self, volume: bool = False) -> None:
        sg = self.comp.segments[self.sel_clip] if self.comp else None
        if sg is None or sg.spec.kind != "video":
            return
        self._checkpoint("clip-sound" if volume else "")
        projects.set_clip(self.conn, sg.spec.id, mute=not self.clip_sound.isChecked(), volume=self.clip_vol.value() / 100)
        sg.spec.mute, sg.spec.volume = not self.clip_sound.isChecked(), self.clip_vol.value() / 100
        self.clip_vol_label.setText(f"{self.clip_vol.value()} %")
        self._sync_sound()
        self.changed.emit()

    def _span_clip(self) -> None:
        """The selected text is shown exactly while the selected clip is on screen."""
        layer, sg = self._selected_layer(), (self.comp.segments[self.sel_clip] if self.comp else None)
        if layer is None or sg is None:
            return
        self._checkpoint()
        layer.start, layer.end = round(sg.start, 2), round(sg.start + sg.dur, 2)
        self._mark_dirty("text")
        self._show(self.t)
        self._sync_controls()

    # ------------------------------------------------------------ the meme's length
    def _template_time(self) -> float:
        """The playhead as a position in the template (the meme may start later than the template does)."""
        return self.comp.meme_time(self.t) if self.comp else 0.0

    def _sync_trim(self) -> None:
        on = self.comp is not None
        for w in (self.trim_start, self.trim_end, self.trim_reset):
            w.setEnabled(on)
        if not on:
            self.trim_info.setText("")
            return
        dur = self.comp.template.duration
        for box, v in ((self.trim_start, self.comp.t0), (self.trim_end, self.comp.t1)):
            box.blockSignals(True)
            box.setRange(0.0, dur)
            box.setValue(v)
            box.blockSignals(False)
        self.trim_info.setText(f"The meme is {self.comp.meme_duration:.1f} s of the template's {dur:.1f} s. "
                               + ("The background loops under the meme. " if self.comp.plan.keyed else "")
                               + "Texts keep their times (change them below); the total length also counts the other clips.")

    def _trim_edited(self, which: str, value: float) -> None:
        if self.comp is None:
            return
        dur = self.comp.template.duration
        a, b = self.comp.t0, self.comp.t1
        if which == "start":
            a = min(max(value, 0.0), b - 0.2)
        else:
            b = max(min(value, dur), a + 0.2)
        self._checkpoint("trim")
        full = a <= 0.01 and b >= dur - 0.01
        projects.set_trim(self.conn, self.project["project_id"], None if full else round(a, 2), None if full else round(b, 2))
        self.project = projects.get(self.conn, self.project["project_id"])
        self._rebuild()
        self.changed.emit()

    def _trim_reset(self) -> None:
        if self.project is None:
            return
        self._checkpoint()
        projects.set_trim(self.conn, self.project["project_id"], None, None)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._rebuild()
        self.changed.emit()

    # ------------------------------------------------------------ when each text is shown
    def _sync_timeline(self) -> None:
        layers = self.comp.plan.layers if self.comp else []
        sel = self._selected_layer()
        segments = [(sg.start, sg.start + sg.dur, sg.spec.kind) for sg in self.comp.segments] if self.comp and len(self.comp.segments) > 1 else []
        self.timeline.set_data([(l.id, (l.text or "")[:40], l.start, l.end) for l in layers], self.comp.duration if self.comp else 1.0, self.t,
                               sel.id if sel else None, segments)
        on = sel is not None
        for w in (self.text_from, self.text_to, self.text_always, self.del_text_btn, self.find_btn, self.pick_btn, self.follow_box):
            w.setEnabled(on)
        self.add_text_btn.setEnabled(self.comp is not None)
        if on:
            always = sel.start is None and sel.end is None
            for box, v in ((self.text_from, sel.start or 0.0), (self.text_to, sel.end if sel.end is not None else self.comp.duration)):
                box.blockSignals(True)
                box.setRange(0.0, self.comp.duration)
                box.setValue(v)
                box.setEnabled(not always)
                box.blockSignals(False)
            self.text_always.blockSignals(True)
            self.text_always.setChecked(always)
            self.text_always.blockSignals(False)
        self.text_span_btn.setEnabled(on and self.comp is not None)
        self._sync_motion()
        self._sync_follow()

    def _timeline_selected(self, lid: int) -> None:
        self._set_target("text")
        for r in range(self.layers.rowCount()):
            if self.layers.item(r, 2).data(Qt.UserRole) == lid:
                self.layers.selectRow(r)

    def _timeline_changed(self, lid: int, start: float, end: float) -> None:
        layer = next((l for l in self.comp.plan.layers if l.id == lid), None) if self.comp else None
        if layer is None:
            return
        self._checkpoint("text-time")
        layer.start, layer.end = start, end
        self._mark_dirty("text")
        self._show(self.t)

    def _timeline_finished(self) -> None:
        self._flush()
        self._sync_controls()

    def _text_time_edited(self, which: str, value: float) -> None:
        layer = self._selected_layer()
        if layer is None:
            return
        self._checkpoint("text-time")
        a = layer.start if layer.start is not None else 0.0
        b = layer.end if layer.end is not None else self.comp.duration
        if which == "start":
            a = min(max(value, 0.0), b - 0.2)
        else:
            b = max(min(value, self.comp.duration), a + 0.2)
        layer.start, layer.end = round(a, 2), round(b, 2)
        self._mark_dirty("text")
        self._show(self.t)
        self._sync_controls()

    def _text_always_toggled(self, on: bool) -> None:
        layer = self._selected_layer()
        if layer is None:
            return
        self._checkpoint()
        layer.start, layer.end = (None, None) if on else (0.0, self.comp.duration)
        self._mark_dirty("text")
        self._show(self.t)
        self._sync_controls()

    def _add_text(self) -> None:
        if self.project is None:
            return
        self._checkpoint()
        lid = projects.add_layer(self.conn, self.project["project_id"], "Your text")
        self._fill_layers(select_id=lid)
        self._rebuild()
        self._refresh_summary()
        self.changed.emit()

    def _delete_text(self) -> None:
        layer = self._selected_layer()
        if layer is None:
            return
        self._checkpoint()
        projects.delete_layer(self.conn, layer.id)
        self._fill_layers()
        self._rebuild()
        self._refresh_summary()
        self.changed.emit()

    # ------------------------------------------------------------ where the text sits: as in the original, which may have moved
    def _layer_row(self):
        layer = self._selected_layer()
        return next((r for r in projects.layers(self.conn, self.project["project_id"]) if r["layer_id"] == layer.id), None) if layer and self.project else None

    def _sync_motion(self) -> None:
        row = self._layer_row()
        own = bool(self.meme and self.meme.get("own"))
        for w in (self.motion_box, self.motion_btn):
            w.setEnabled(row is not None)
        self.motion_btn.setVisible(not own)
        if row is None:
            self.position_note.setText("")
            return
        preset = self.project["text_position"] or "detected"
        motion = json.loads(row["motion_json"]) if row["motion_json"] else []
        self.motion_box.blockSignals(True)
        self.motion_box.setChecked(bool(row["use_motion"]) and bool(motion))
        self.motion_box.blockSignals(False)
        self.motion_box.setEnabled(bool(motion) and preset == "detected")
        if row["pos_x"] is not None:
            how = "Position: the place you gave it" + (" (it still moves like the original from there)" if motion and row["use_motion"] else "") + "."
        elif preset != "detected":
            how = f"Position: the preset “{POSITION_NAMES[preset]}” (it overrides the original's place and movement)."
        elif motion and row["use_motion"]:
            how = f"Position: it moves like the original text did ({len(motion)} measured positions)."
        elif row["x"] is not None:
            how = (f"Position: as in the Pyro video — the middle of where it was read (x {100 * (row['x'] + row['w'] / 2):.0f} %, "
                   f"y {100 * (row['y'] + row['h'] / 2):.0f} %). " + ("Its measured movement is switched off. " if motion else
                                                                   "It stayed there, or its movement was not measured (the button checks)."))
        else:
            how = "Position: no position was read from the Pyro video, so the default (near the top) is used."
        self.position_note.setText(how)
        self.motion_btn.setEnabled(not own and self.motion_job is None and row["start_ts"] is not None and bool(self.meme and self.meme.get("url")))
        self.motion_btn.setText("Cancel measuring" if self.motion_job is not None else "Measure the original's movement")
        if self.motion_job is not None:
            self.motion_btn.setEnabled(True)

    def _motion_toggled(self, on: bool) -> None:
        row = self._layer_row()
        if row is None:
            return
        self._checkpoint()
        projects.set_layer_use_motion(self.conn, row["layer_id"], on)
        self._rebuild()
        self.changed.emit()

    def _measure_motion(self) -> None:
        if self.motion_job is not None:
            return self.motion_job.cancel.set()
        row = self._layer_row()
        if row is None or row["start_ts"] is None or not (self.meme and self.meme.get("url")):
            return
        self._motion_layer = row["layer_id"]
        self.motion_job = _MotionJob(self.cfg, self.meme["url"], row["original_text"], row["start_ts"], row["end_ts"] if row["end_ts"] is not None else row["start_ts"] + 5.0)
        self.motion_job.sig.progress.connect(lambda d, n: (self.motion_progress.setRange(0, 100), self.motion_progress.setValue(int(100 * d / max(1, n)))))
        self.motion_job.sig.done.connect(self._on_motion_done)
        self.motion_progress.setRange(0, 0)
        self.motion_progress.setVisible(True)
        self._sync_motion()
        self.pool.start(self.motion_job)

    def _on_motion_done(self, path, error: str) -> None:
        lid, self.motion_job = self._motion_layer, None
        self.motion_progress.setVisible(False)
        if self.project is None or self._closed:
            return
        if error:
            self._sync_motion()
            self.position_note.setText("Could not measure it: " + ("cancelled." if error == "cancelled" else error))
            return
        self._checkpoint()
        projects.set_layer_motion(self.conn, lid, path)
        self._rebuild()
        if not path:
            self.position_note.setText("The text did not move in the Pyro video (or could not be found often enough to tell): it stays where it was read.")
        self.changed.emit()

    # ------------------------------------------------------------ a text that follows something in the meme
    def _find_objects(self) -> None:
        file = self._template_file()
        if self.comp is None or file is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.cands = tracking.candidates(file, self._template_time(), self._mask_file(), bool(self.project["greenscreen"]))
        finally:
            QApplication.restoreOverrideCursor()
        self._fill_candidates()

    def _fill_candidates(self) -> None:
        self.follow_box.blockSignals(True)
        self.follow_box.clear()
        self.follow_box.addItem("— choose what the text follows —")
        for c in self.cands:
            self.follow_box.addItem(f"{c.label}  ({c.score:.0%})")
        self.follow_box.blockSignals(False)
        self._candidate_chosen(0)

    def _candidate_chosen(self, index: int) -> None:
        """Outline the chosen candidate in the preview (as it is at the moment the candidates were looked for)."""
        self.follow_btn.setEnabled(index > 0 and self.track_job is None)
        if index <= 0 or self.comp is None:
            self.canvas.set_overlay(None, [])
            return
        x0, y0, x1, y1 = self.cands[index - 1].bbox
        a, b = self.comp.template_to_canvas(x0, y0), self.comp.template_to_canvas(x1, y1)
        self.canvas.set_overlay((a[0], a[1], b[0], b[1]), [])

    def _pick_toggled(self, on: bool) -> None:
        self.canvas.pick_mode = on
        self.follow_state.setText("Draw a rectangle around the object in the preview." if on else self.follow_state.text())

    def _picked(self, x0: float, y0: float, x1: float, y1: float) -> None:
        if self.comp is None:
            return
        a, b = self.comp.canvas_to_template(x0, y0), self.comp.canvas_to_template(x1, y1)
        box = (max(0.0, min(a[0], b[0])), max(0.0, min(a[1], b[1])), min(1.0, max(a[0], b[0])), min(1.0, max(a[1], b[1])))
        self.cands = [tracking.Candidate("The region you drew", box, 1.0)] + self.cands
        self.pick_btn.setChecked(False)
        self._fill_candidates()
        self.follow_box.setCurrentIndex(1)

    def _follow_clicked(self) -> None:
        if self.track_job is not None:
            return self.track_job.cancel.set()
        layer, index = self._selected_layer(), self.follow_box.currentIndex()
        file = self._template_file()
        if layer is None or file is None or index <= 0 or self.comp is None:
            return
        cand = self.cands[index - 1]
        start, end = layer.start or 0.0, layer.end if layer.end is not None else self.comp.duration
        t_from, t_to = self.comp.meme_time(start), self.comp.meme_time(end)
        t_ref = min(max(self._template_time(), t_from), t_to)
        self._track_meta = (layer.id, cand.label, t_ref, cand.bbox)
        self.track_job = _TrackJob(file, cand.bbox, t_ref, t_from, t_to)
        self.track_job.sig.progress.connect(lambda d, n: (self.follow_progress.setRange(0, 100), self.follow_progress.setValue(int(100 * d / max(1, n)))))
        self.track_job.sig.done.connect(self._on_track_done)
        self.follow_progress.setRange(0, 0)
        self.follow_progress.setVisible(True)
        self.follow_btn.setText("Cancel")
        self.pool.start(self.track_job)

    def _on_track_done(self, samples, error: str) -> None:
        layer_id, label, t_ref, bbox = self._track_meta
        self.track_job = None
        self.follow_progress.setVisible(False)
        self.follow_btn.setText("Follow it")
        self.canvas.set_overlay(None, [])
        if self.project is None or self._closed:
            return
        if error or not samples:
            self.follow_state.setText("Following was cancelled." if error == "cancelled" else f"Could not follow it: {error or 'nothing tracked'}")
            return
        self._checkpoint()
        projects.set_track(self.conn, layer_id, label, t_ref, bbox, samples)
        self._rebuild()
        self.changed.emit()

    def _unfollow(self) -> None:
        layer = self._selected_layer()
        if layer is None or layer.track is None:
            return
        self._checkpoint()
        projects.clear_track(self.conn, layer.id)
        self._rebuild()
        self.changed.emit()

    def _sync_follow(self) -> None:
        layer = self._selected_layer()
        tr = projects.track_of(self.conn, layer.id) if layer else None
        self.unfollow_btn.setEnabled(tr is not None)
        self.follow_btn.setEnabled(layer is not None and (self.follow_box.currentIndex() > 0 or self.track_job is not None))
        if tr:
            samples = json.loads(tr["samples_json"])
            self.follow_state.setText(f"This text follows: {tr['label']} ({len(samples)} positions, {samples[-1][0] - samples[0][0]:.1f} s tracked). "
                                      "It keeps its offset to the object while that moves.")
        elif not self.canvas.pick_mode:
            self.follow_state.setText("This text stays where it is. “Find objects” suggests something to follow.")

    # ------------------------------------------------------------ sound
    SND_FIELDS = {"meme": ("mute_template", "vol_template"), "bg": ("mute_background", "vol_background"), "music": ("mute_music", "vol_music")}

    def _sound_changed(self, kind: str, volume: int | None = None) -> None:
        """The on/off switch or the volume of the meme, the background video or the music changed."""
        if self.project is None:
            return
        box, slider, label = self.snd[kind]
        label.setText(f"{slider.value()} %")
        self._checkpoint(f"sound-{kind}" if volume is not None else "")
        mute_key, vol_key = self.SND_FIELDS[kind]
        projects.set_render_options(self.conn, self.project["project_id"], **{mute_key: not box.isChecked(), vol_key: slider.value() / 100})
        self.project = projects.get(self.conn, self.project["project_id"])
        if self.comp:
            for attr in ("mute_template", "mute_background", "mute_music"):
                setattr(self.comp.plan, attr, bool(self.project[attr]))
            for attr in ("vol_template", "vol_background", "vol_music"):
                setattr(self.comp.plan, attr, float(self.project[attr]))
            self._sync_sound()

    def _sync_sound(self) -> None:
        """Preview sound follows the plan: each sound plays only where it belongs in the sequence (Qt plays at most 100 %)."""
        plan, comp = (self.comp.plan, self.comp) if self.comp else (None, None)
        bg = plan.background if plan and plan.keyed and plan.background_is_video else None
        self.snd["bg"][0].setEnabled(bg is not None)
        self.snd["bg"][1].setEnabled(bg is not None)
        self.snd_meme.set(plan.template if plan else None, bool(plan and plan.mute_template), plan.vol_template if plan else 1.0)
        self.snd_bg.set(bg, bool(plan and plan.mute_background), plan.vol_background if plan else 1.0)
        self.snd_music.set(plan.music if plan else None, bool(plan and plan.mute_music), plan.vol_music if plan else 1.0)
        entries = []
        if comp:
            end = comp.meme_start + comp.meme_duration
            entries += [(self.snd_meme, comp.meme_start, end, comp.t0), (self.snd_bg, comp.meme_start, end, 0.0), (self.snd_music, 0.0, comp.duration, 0.0)]
            live = set()
            for sg in comp.segments:
                if sg.spec.kind == "video":
                    snd = self.snd_clips.setdefault(sg.spec.id, _Sound(self))
                    snd.set(sg.spec.path, sg.spec.mute, sg.spec.volume)
                    entries.append((snd, sg.start, sg.start + sg.dur, sg.spec.trim_start or 0.0))
                    live.add(sg.spec.id)
            for cid, snd in self.snd_clips.items():              # a clip that was removed must fall silent
                if cid not in live:
                    snd.set(None, True)
        for snd, *_rest in self._entries:
            snd.active = False
        self._entries = entries
        self._update_sound(force=True)

    def _update_sound(self, force: bool = False) -> None:
        """Start / stop each sound as the playhead enters / leaves the part of the sequence it belongs to."""
        for snd, a, b, off in self._entries:
            inside = a <= self.t <= b
            if inside and (force or not snd.active):
                (snd.play if self.playing else snd.seek)(off + self.t - a)
                snd.active = self.playing
            elif not inside and snd.active:
                snd.pause()
                snd.active = False

    def _assign_music(self, asset_id) -> None:
        if self.project is None or asset_id == self.project["music_asset_id"]:
            return
        self._checkpoint()
        projects.set_music(self.conn, self.project["project_id"], asset_id)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._refresh_music()
        if self.comp:
            self.comp.plan.music = assets.abs_path(self.cfg, assets.get(self.conn, asset_id)) if asset_id else None
            self._sync_sound()
        self.changed.emit()

    def _refresh_music(self) -> None:
        a = assets.get(self.conn, self.project["music_asset_id"])
        self.music_clear.setEnabled(bool(a))
        self.music_name.setText(f"♪ {a['filename']} · {a['duration_sec']:.0f} s" if a else "No music selected")

    # ------------------------------------------------------------ text layers
    def _fill_layers(self, select_id: int | None = None) -> None:
        keep = self.layers.currentRow()
        rows = projects.layers(self.conn, self.project["project_id"])
        self.layers.blockSignals(True)
        self.layers.setRowCount(len(rows))
        for i, r in enumerate(rows):
            when = f"{r['start_ts']:.1f}–{r['end_ts']:.1f}s" if r["start_ts"] is not None else "—"
            t = QTableWidgetItem(when)
            o = QTableWidgetItem(r["original_text"])
            o.setForeground(QColor(theme.MUTED))
            e = QTableWidgetItem(r["text"])
            e.setData(Qt.UserRole, r["layer_id"])
            for it in (t, o):
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            if r["edited_at"]:
                e.setForeground(QColor(theme.WARNING))
            for c, it in enumerate((t, o, e)):
                self.layers.setItem(i, c, it)
        self.layers.resizeRowsToContents()
        wanted = self.layers.horizontalHeader().height() + sum(self.layers.rowHeight(i) for i in range(len(rows))) + 8
        self.layers.setFixedHeight(max(78, min(wanted, 230)))        # as tall as its rows, never a half-empty box
        if rows:
            if select_id is not None:
                keep = next((i for i, r in enumerate(rows) if r["layer_id"] == select_id), keep)
            self.layers.selectRow(keep if 0 <= keep < len(rows) else 0)
        self.layers.blockSignals(False)

    def _edited(self, item: QTableWidgetItem) -> None:
        if item.column() != 2 or self.project is None:
            return
        self._checkpoint()
        try:
            projects.correct_layer(self.conn, item.data(Qt.UserRole), item.text())
        except ValueError:                               # empty text: put the stored text back
            pass
        self._fill_layers()
        self._rebuild()
        self._refresh_summary()
        self.changed.emit()

    def _restore_text(self) -> None:
        row = self.layers.currentRow()
        if row >= 0:
            self._checkpoint()
            projects.reset_layer(self.conn, self.layers.item(row, 2).data(Qt.UserRole))
            self._fill_layers()
            self._rebuild()
            self._refresh_summary()
            self.changed.emit()

    def _layer_clicked(self, row: int, _col: int) -> None:
        self._set_target("text")
        l = projects.layers(self.conn, self.project["project_id"])[row]
        if l["start_ts"] is not None:
            self.seek(l["start_ts"] + 0.05)

    def _options_changed(self, *_a) -> None:
        if self.project is None:
            return
        self._checkpoint()
        projects.set_render_options(self.conn, self.project["project_id"], self.position.currentData())
        self.project = projects.get(self.conn, self.project["project_id"])
        self._rebuild()

    # ------------------------------------------------------------ greenscreen + background
    def _refresh_green(self) -> None:
        p = self.project
        self.green.blockSignals(True)
        self.green.setChecked(bool(p["greenscreen"]))
        self.green.blockSignals(False)
        frac = p["greenscreen_suggested"]
        if frac is None:
            hint = "No template file to analyse yet — decide yourself."
        else:
            likely = frac >= self.cfg["library"]["greenscreen_min_fraction"]
            hint = (f"Suggestion (not a decision): {'greenscreen is likely' if likely else 'greenscreen is unlikely'} — "
                    f"{frac:.0%} of the template's frames are strongly green.")
        hint += "  " + ("You decided: yes." if p["greenscreen"] == 1 else "You decided: no." if p["greenscreen"] == 0 else "Not decided yet.")
        keyed = self._keyed()
        if keyed and not p["background_asset_id"]:
            hint += "  The checkerboard in the preview is what is transparent: choose or upload a background below."
        self.green_hint.setText(hint)
        self.bg_card.setVisible(keyed)
        self._refresh_cutout()

    # ------------------------------------------------------------ cut-out (background removal for memes without greenscreen)
    def _refresh_cutout(self) -> None:
        p = self.project
        has = sources.cutout_file(self.conn, self.cfg, p["source_id"]) is not None
        running = self.mask_job is not None
        self.cutout_box.setVisible(has)
        self.cutout_box.blockSignals(True)
        self.cutout_box.setChecked(bool(p["use_cutout"]) and has)
        self.cutout_box.blockSignals(False)
        self.cutout_model.setVisible(not has)
        self.cutout_btn.setVisible(not has)
        reason = cutout.unavailable()
        self.cutout_btn.setEnabled(bool(p["source_id"]) and not running and not reason and self._template_file() is not None)
        self.cutout_btn.setText("Cancel background removal" if running and self.mask_project == p["project_id"] else "Remove the background of this meme")
        if running and self.mask_project == p["project_id"]:
            self.cutout_btn.setEnabled(True)
        self.cutout_model.setEnabled(not running)
        self.cutout_progress.setVisible(running and self.mask_project == p["project_id"])
        src = self.conn.execute("SELECT cutout_model FROM sources WHERE source_id=?", (p["source_id"],)).fetchone() if p["source_id"] else None
        self.cutout_note.setText(reason if reason and not has else
                                 f"A stored cut-out exists for this template ({src['cutout_model'] or 'model unknown'}); every meme that uses this template can use it."
                                 if has else "")
        self.cutout_note.setVisible(bool(self.cutout_note.text()))

    def _cutout_toggled(self, on: bool) -> None:
        if self.project is None:
            return
        self._checkpoint()
        projects.set_render_options(self.conn, self.project["project_id"], use_cutout=on)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._after_keying_changed()

    def _after_keying_changed(self) -> None:
        """Greenscreen or the cut-out was switched: the picture, the background card and the automatic framing follow."""
        self._refresh_green()
        self._refresh_background()
        self._refresh_summary()
        self._rebuild()
        if self.xf_auto:
            QTimer.singleShot(0, lambda: self._auto_placement(record=False))
        self.changed.emit()

    def _cutout_clicked(self) -> None:
        if self.mask_job is not None:
            return self.mask_job.cancel.set()
        if self.project is None or not self.project["source_id"]:
            return
        self.mask_job, self.mask_project = _MaskJob(self.cfg, self.project["source_id"], self.cutout_model.currentData()), self.project["project_id"]
        self.mask_job.sig.progress.connect(self._on_mask_progress)
        self.mask_job.sig.done.connect(self._on_mask_done)
        self.cutout_progress.setRange(0, 100)
        self.cutout_progress.setValue(0)
        self.cutout_progress.setFormat("preparing the model…")
        self._refresh_cutout()
        self.pool.start(self.mask_job)

    def _on_mask_progress(self, done: int, total: int) -> None:
        self.cutout_progress.setValue(int(100 * done / max(1, total)))
        self.cutout_progress.setFormat(f"frame {done} / {total}  ·  %p %")

    def _on_mask_done(self, error: str) -> None:
        project_id, self.mask_job, self.mask_project = self.mask_project, None, None
        if self.project is None or self.project["project_id"] != project_id:
            return
        if not error:
            self._checkpoint()
            projects.set_render_options(self.conn, project_id, use_cutout=True)
            self.project = projects.get(self.conn, project_id)
            self._auto_cache.clear()
            self._after_keying_changed()
            return
        self._refresh_cutout()
        self.cutout_note.setText("Background removal cancelled." if error == "cancelled" else f"Background removal failed: {error}")
        self.cutout_note.setVisible(True)

    def _green_toggled(self, on: bool) -> None:
        if self.project is None:
            return
        self._checkpoint()
        projects.set_greenscreen(self.conn, self.project["project_id"], on)
        self.project = projects.get(self.conn, self.project["project_id"])
        self._after_keying_changed()

    def _assign(self, asset_id) -> None:
        if self.project is None or asset_id == self.project["background_asset_id"]:
            return
        self._checkpoint()
        projects.assign_background(self.conn, self.project["project_id"], asset_id)
        projects.set_bg_placement(self.conn, self.project["project_id"], 1.0, 0.0, 0.0)      # a new background starts filling the frame
        self.project = projects.get(self.conn, self.project["project_id"])
        self._apply_bg(1.0, 0.0, 0.0)
        self._refresh_green()
        self._refresh_background()
        self._refresh_summary()
        self._rebuild()
        self.changed.emit()

    def _refresh_background(self) -> None:
        a = assets.get(self.conn, self.project["background_asset_id"])
        self.bg_clear.setEnabled(bool(a))
        self.target_buttons["bg"].setEnabled(bool(a))
        if not a and self.target == "bg":
            self._set_target("meme")
        self.bg_pic.clear()
        if a:
            tp = assets.thumb_path(self.conn, self.cfg, a)
            if tp:
                self.bg_pic.setPixmap(QPixmap(str(tp)).scaled(96, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.bg_name.setText(f"{a['filename']}\n{a['kind'].replace('_', ' ')} · {a['width']}×{a['height']} · assigned {str(self.project['background_assigned_at'])[:16]}")
        else:
            self.bg_name.setText("No background selected")

    # ------------------------------------------------------------ render
    def _update_render_button(self) -> None:
        running = self.job is not None
        p = self.project
        waiting = bool(p and p["greenscreen"] and not p["background_asset_id"])
        if running and self.job_project == (p["project_id"] if p else None):
            self.render_btn.setText("Cancel render")
            self.render_btn.setEnabled(True)
            self.render_btn.setToolTip("")
        else:
            self.render_btn.setText("Render video")
            self.render_btn.setEnabled(self.comp is not None and not running and not waiting)
            self.render_btn.setToolTip("Choose a background first (greenscreen is on)." if waiting else
                                       "Another project is rendering." if running else "")
        self.quality.setEnabled(not running)
        self._refresh_next()
        show = running and p is not None and self.job_project == p["project_id"]
        self.progress.setVisible(show)
        self.current.setVisible(show)

    def _render_clicked(self) -> None:
        if self.job is not None:
            return self.cancel_event.set()
        self._flush()
        plan = planning.build_plan(self.conn, self.cfg, self.project["project_id"])
        if plan is None:
            return
        size = export.SIZES[self.quality.currentData()]
        out = planning.render_path(self.cfg, self.meme["id"], time.strftime("%Y%m%d-%H%M%S"))
        self.cancel_event = threading.Event()
        self.job, self.job_project, self.job_info = _RenderJob(plan, out, size, self.cancel_event), self.project["project_id"], (size, plan)
        self.job.sig.progress.connect(self._on_progress)
        self.job.sig.done.connect(self._on_done)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.current.setText("Starting…")
        self._update_render_button()
        self.pool.start(self.job)

    def _on_progress(self, done: int, total: int, element: str) -> None:
        self.progress.setValue(int(100 * done / max(1, total)))
        self.progress.setFormat(f"frame {done} / {total}  ·  %p %")
        self.current.setText(f"Now: {element}")
        self._refresh_next()

    def _on_done(self, path: str, error: str) -> None:
        (size, plan), project_id = self.job_info, self.job_project
        self.job = self.job_project = None
        self.progress.setVisible(False)
        if error == "cancelled":
            self.current.setText("Render cancelled — nothing was saved.")
            self.current.setVisible(True)
        elif error:
            self.current.setText(f"Render failed: {error}")
            self.current.setVisible(True)
        else:
            f = Path(path)
            p_row = projects.get(self.conn, project_id)
            overlay_title = pub_presets.project_overlay_text(self.conn, project_id) or (p_row["title"] if p_row else "") or f.stem
            rid = projects.add_render(
                self.conn, project_id, str(f.relative_to(assets.root(self.cfg))), size[0], size[1],
                round(self.comp.duration if self.comp else 0, 2), f.stat().st_size,
                {"greenscreen": plan.greenscreen, "background": plan.background.name if plan.background else None,
                 "meme": [plan.scale, plan.dx, plan.dy], "background_placement": [plan.bg_scale, plan.bg_dx, plan.bg_dy],
                 "sound": [s.name for s in export.audio_sources(plan)], "text_position": plan.text_position,
                 "fps": float(plan.fps or 30.0),
                 "texts": [{"text": l.text, "pos": l.pos, "scale": l.scale} for l in plan.layers]},
                title=overlay_title[:120],
                category=(p_row["category"] if p_row else "") or "",
                content_hash=assets.sha256_file(f),
                fps=float(plan.fps or 30.0),
            )
            projects.set_status(self.conn, project_id, "ready")                      # a rendered video is what "ready" means
            self.current.setText(f"Done: {f.name} ({f.stat().st_size / 1_048_576:.1f} MB) — ready in Publishing Center")
            self.current.setVisible(True)
            self.last_render[project_id] = str(f)                                    # the banner offers: publish, mark as done
            self.last_render_id[project_id] = rid
            self.changed.emit()
        if self.project and self.project["project_id"] == project_id:
            self._refresh_renders()
        self._update_render_button()

    # ------------------------------------------------------------ what to do next
    def _next_do(self, which: int) -> None:
        fn = self._next_actions[which]
        if fn:
            fn()

    def _focus_background(self) -> None:
        self.side_scroll.ensureWidgetVisible(self.bg_card)
        self.gallery.search.setFocus()

    def _set_done(self, project_id: int) -> None:
        projects.mark_done(self.conn, project_id)
        if self.project and self.project["project_id"] == project_id:
            self.project = projects.get(self.conn, project_id)
            self._refresh_summary()
        self.refresh_projects()
        self.changed.emit()

    def _refresh_next(self) -> None:
        """One sentence about where this meme stands and the one thing to do next (only when there is something worth saying)."""
        p, ns = self.project, self.next_step
        if p is None or self._template_file() is None:
            ns.setVisible(False)
            return
        pid = p["project_id"]
        frac = p["greenscreen_suggested"]
        likely = frac is not None and frac >= self.cfg["library"]["greenscreen_min_fraction"]
        if self.job is not None and self.job_project == pid:
            ns.set("busy", "Rendering… " + (self.current.text() or ""), "Cancel render")
            self._next_actions = (self.cancel_event.set, None)
        elif pid in self.last_render and p["review_status"] not in projects.HIDDEN:
            path = self.last_render[pid]
            rid = self.last_render_id.get(pid)
            ns.set("ok", f"Rendered {Path(path).name}. Ready to publish to YouTube Shorts.",
                   "Publish Short →" if rid else "Open video", "Mark as done")
            self._next_actions = (
                (lambda r=rid: self.publish_render.emit(r)) if rid else (lambda: self._open(path)),
                lambda: self._set_done(pid),
            )
        elif p["greenscreen"] is None and likely and not p["use_cutout"]:
            ns.set("info", f"This template looks like a greenscreen ({frac:.0%} of its frames are green). Key the green out?", "Yes, key it out", "No")
            self._next_actions = (lambda: self.green.setChecked(True), lambda: self._green_toggled(False))
        elif p["greenscreen"] and not p["background_asset_id"]:
            ns.set("warn", "The green needs a background to be replaced by. Choose or upload one, then render.", "Choose a background")
            self._next_actions = (self._focus_background, None)
        else:
            ns.setVisible(False)

    def _refresh_renders(self) -> None:
        self.renders.clear()
        for r in projects.renders(self.conn, self.project["project_id"]):
            full = assets.root(self.cfg) / r["path"]
            it = QListWidgetItem(f"{r['created_at'][:16].replace('T', ' ')}  ·  {r['width']}×{r['height']}  ·  {r['size_bytes'] / 1_048_576:.1f} MB"
                                 + ("" if full.exists() else "  (file missing)"))
            it.setData(Qt.UserRole, str(full))
            it.setData(Qt.UserRole + 1, r["render_id"])
            self.renders.addItem(it)
        if self.renders.count():
            self.renders.setCurrentRow(0)
        has = self.renders.count() > 0
        self.done_btn.setVisible(has and self.project["review_status"] != "done")     # "done" only makes sense once there is a video
        self.renders.setVisible(has)                       # nothing to list, nothing to open: no empty box
        for b in (self.open_btn, self.folder_btn, self.publish_btn):
            b.setEnabled(has)
            b.setVisible(has)

    def _publish_selected_render(self) -> None:
        it = self.renders.currentItem()
        if it is not None:
            rid = it.data(Qt.UserRole + 1)
            if rid is not None:
                self.publish_render.emit(int(rid))

    def _selected_render(self) -> str | None:
        it = self.renders.currentItem()
        return it.data(Qt.UserRole) if it else None

    @staticmethod
    def _open(path: str | None) -> None:
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ------------------------------------------------------------ project state
    def _refresh_summary(self) -> None:
        p = projects.get(self.conn, self.project["project_id"])
        self.project = p
        src = self.conn.execute("SELECT title, download_status FROM sources WHERE source_id=?", (p["source_id"],)).fetchone() if p["source_id"] else None
        layers = projects.layers(self.conn, p["project_id"])
        edited = sum(1 for l in layers if l["edited_at"])
        bg = assets.get(self.conn, p["background_asset_id"])
        gs = {1: "yes", 0: "no", None: "undecided"}[p["greenscreen"]]
        self._refresh_next()
        self.summary.setText(f"Status: {p['review_status'].replace('_', ' ')} · template: {src['title'] if src else '—'} · text layers: {len(layers)} "
                             f"({edited} corrected) · greenscreen: {gs}{' · background ' + bg['filename'] if bg else ''}")

    def deactivate(self) -> None:
        """Leaving the page: save, the preview stops and its file is released; a running render keeps going."""
        self._flush()
        self._stop()
        self._release()

    def shutdown(self) -> None:
        """Closing the window: save a pending move, also stop a running render (its half-written file is removed)."""
        self._flush()
        self._closed = True
        self.deactivate()
        if self.job is not None:
            self.cancel_event.set()
            self.pool.waitForDone(5000)
