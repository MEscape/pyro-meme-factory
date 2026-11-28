"""Preparing a downloaded template BEFORE it is persisted to the library: choose the section of the video to keep (a video is often too long
or holds several memes) and, for a meme that is not on a greenscreen, whether to remove its background. Nothing is stored until you save;
cancelling throws the download away.
"""

from __future__ import annotations

import logging
import threading

import cv2
import numpy as np
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSlider, QStyle, QVBoxLayout)

from pyro_factory import db
from pyro_factory.config import resolve
from pyro_factory.library import cutout, sources
from pyro_factory.render.compose import checkerboard
from pyro_factory.ui import theme
from pyro_factory.ui.components import fit_dialog
from pyro_factory.ui.data import human_duration

log = logging.getLogger("pyro_factory")

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    MULTIMEDIA = True
except ImportError:
    MULTIMEDIA = False


class _PreviewSignals(QObject):
    done = Signal(object, str)                 # QImage | None, error


class _PreviewJob(QRunnable):
    def __init__(self, path, t: float, model: str) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.path, self.t, self.model = path, t, model
        self.sig = _PreviewSignals()

    def run(self) -> None:
        try:
            frame, mask = cutout.preview(self.path, self.t, self.model)
            h, w = frame.shape[:2]
            a = (mask.astype(np.float32) / 255.0)[:, :, None]
            out = (frame * a + checkerboard(w, h) * (1 - a)).astype(np.uint8)
            self.sig.done.emit(QImage(out.data, w, h, 3 * w, QImage.Format_BGR888).copy(), "")
        except Exception as e:
            self.sig.done.emit(None, f"{type(e).__name__}: {e}")


class PrepareDialog(QDialog):
    """`prepared` (a sources.Prepared) after accept(); the caller discards the staged download when it is None."""

    def __init__(self, parent, staged: sources.Staged) -> None:
        super().__init__(parent)
        self.staged, self.prepared = staged, None
        self.length = staged.duration or 0.0
        self.setWindowTitle("Prepare the template before it is saved to the library")
        self.setMinimumWidth(720)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        title = QLabel(staged.cand.title or staged.cand.video_id)
        title.setObjectName("title")
        title.setWordWrap(True)
        lay.addWidget(title)
        sub = QLabel("Keep only the part you need (the video may be long or contain several memes) and, if the meme is not on a greenscreen, "
                     "remove its background. Both are stored with the template, so they are done once and reused. Nothing is saved until you press Save.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        self.player = self.video = self.audio = None
        if MULTIMEDIA:
            self.video = QVideoWidget()
            self.video.setMinimumHeight(300)
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setMuted(True)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video)
            self.player.setSource(QUrl.fromLocalFile(str(staged.path)))
            self.player.positionChanged.connect(self._on_position)
            self.player.durationChanged.connect(self._on_duration)
            lay.addWidget(self.video, 1)
        else:
            lay.addWidget(QLabel("The video preview needs QtMultimedia; set the section by the numbers below."))

        bar = QHBoxLayout()
        self.play = QPushButton()
        self.play.setObjectName("icon")
        self.play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.play.clicked.connect(self._toggle)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, int(self.length * 1000) or 1000)
        self.slider.sliderMoved.connect(self._seek)
        self.time = QLabel("0:00")
        self.time.setObjectName("hint")
        self.sound = QCheckBox("Sound")
        self.sound.toggled.connect(lambda on: self.audio and self.audio.setMuted(not on))
        for w, st in ((self.play, 0), (self.slider, 1), (self.time, 0), (self.sound, 0)):
            bar.addWidget(w, st)
        lay.addLayout(bar)

        row = QHBoxLayout()
        row.addWidget(QLabel("Start"))
        self.start = QDoubleSpinBox()
        self.end = QDoubleSpinBox()
        for box in (self.start, self.end):
            box.setRange(0.0, max(self.length, 0.1))
            box.setDecimals(1)
            box.setSingleStep(0.1)
            box.setSuffix(" s")
            box.setKeyboardTracking(False)
        self.start.setValue(0.0)
        self.end.setValue(self.length)
        set_start, set_end = QPushButton("◀ set to here"), QPushButton("set to here ▶")
        set_start.clicked.connect(lambda: self.start.setValue(self._now()))
        set_end.clicked.connect(lambda: self.end.setValue(self._now()))
        row.addWidget(self.start)
        row.addWidget(set_start)
        row.addStretch(1)
        self.span = QLabel()
        self.span.setObjectName("muted")
        row.addWidget(self.span)
        row.addStretch(1)
        row.addWidget(set_end)
        row.addWidget(self.end)
        row.addWidget(QLabel("End"))
        lay.addLayout(row)
        self.loop = QCheckBox("Play only the chosen section (loop)")
        self.loop.setChecked(True)
        lay.addWidget(self.loop)
        self.start.valueChanged.connect(self._range_changed)
        self.end.valueChanged.connect(self._range_changed)

        self.cut = QCheckBox("Remove the background (the meme is NOT on a greenscreen)")
        reason = cutout.unavailable()
        self.cut.setEnabled(not reason)
        self.cut.toggled.connect(self._range_changed)
        lay.addWidget(self.cut)
        row = QHBoxLayout()
        self.model = QComboBox()
        for key, (_n, label) in cutout.MODELS.items():
            self.model.addItem(label, key)
        self.preview_btn = QPushButton("Preview the cut-out at this moment")
        self.preview_btn.setEnabled(not reason)
        self.preview_btn.clicked.connect(self._preview)
        row.addWidget(self.model)
        row.addWidget(self.preview_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.pic = QLabel()
        self.pic.setAlignment(Qt.AlignCenter)
        self.pic.setVisible(False)
        lay.addWidget(self.pic)
        self.note = QLabel(reason)
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.save = QPushButton("Save to library")
        self.save.setObjectName("act")
        self.save.clicked.connect(self._save)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        cancel.setProperty("variant", "ghost")
        btns.addWidget(cancel)
        btns.addWidget(self.save)                               # the primary action sits last, as in every dialog
        lay.addLayout(btns)
        fit_dialog(self)
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self._job = None
        self._range_changed()
        if self.player:
            self.player.setLoops(QMediaPlayer.Loops.Infinite)
            self.player.play()

    # ---- player
    def _now(self) -> float:
        return (self.player.position() / 1000) if self.player else self.slider.value() / 1000

    def _toggle(self) -> None:
        if self.player:
            self.player.pause() if self.player.isPlaying() else self.player.play()

    def _seek(self, ms: int) -> None:
        if self.player:
            self.player.setPosition(ms)

    def _on_duration(self, ms: int) -> None:
        if ms and not self.length:
            self.length = ms / 1000
            for box in (self.start, self.end):
                box.setRange(0.0, self.length)
            self.end.setValue(self.length)
            self.slider.setRange(0, ms)

    def _on_position(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{human_duration(ms / 1000)} / {human_duration(self.length)}")
        if self.loop.isChecked() and self.player and self.end.value() > self.start.value() and (ms / 1000 >= self.end.value() or ms / 1000 < self.start.value() - 0.3):
            self.player.setPosition(int(self.start.value() * 1000))

    # ---- the section
    def _range_changed(self, *_a) -> None:
        a, b = self.start.value(), self.end.value()
        ok = b - a >= 0.2
        self.span.setText(f"keeps {b - a:.1f} s of {self.length:.1f} s" if ok else "the end must come after the start")
        self.save.setEnabled(ok)
        if self.cut.isChecked() and ok:
            frames = (b - a) * 15
            self.note.setText(f"Removing the background takes about {frames * 0.8 / 60:.1f} min for this section on a typical PC "
                              "(the first use downloads the model).")

    def _preview(self) -> None:
        self.preview_btn.setEnabled(False)
        self.note.setText("Cutting out this picture…")
        self._job = _PreviewJob(self.staged.path, self._now(), self.model.currentData())
        self._job.sig.done.connect(self._preview_done)
        self.pool.start(self._job)

    def _preview_done(self, image, error: str) -> None:
        self.preview_btn.setEnabled(True)
        if image is None:
            self.note.setText(f"Preview failed: {error}")
            return
        self.pic.setPixmap(QPixmap.fromImage(image).scaledToHeight(240, Qt.SmoothTransformation))
        self.pic.setVisible(True)
        self.note.setText("This is what stays (the checkerboard is what is removed). Try the better model if the edges are poor.")

    def _save(self) -> None:
        self.prepared = sources.Prepared(self.start.value(), self.end.value(), self.cut.isChecked(), self.model.currentData())
        self.accept()

    def done(self, code: int) -> None:
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        self.pool.waitForDone(5000)
        super().done(code)


class _CommitSignals(QObject):
    progress = Signal(str, float)
    done = Signal(object)                      # sources.AddResult


class CommitJob(QRunnable):
    """Cut, remove the background and write the library entry (own database connection, own thread)."""

    def __init__(self, cfg: dict, staged: sources.Staged, prepared: sources.Prepared) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.cfg, self.staged, self.prepared = cfg, staged, prepared
        self.cancel = threading.Event()
        self.sig = _CommitSignals()

    def run(self) -> None:
        conn = None
        try:
            conn = db.connect(resolve(self.cfg, "database"))
            self.sig.done.emit(sources.commit(conn, self.cfg, self.staged, self.prepared, self.sig.progress.emit, self.cancel))
        except Exception as e:
            log.exception("saving the template failed")
            sources.discard(self.staged)
            self.sig.done.emit(sources.AddResult("failed", None, None, f"{type(e).__name__}: {e}"))
        finally:
            if conn is not None:
                conn.close()
