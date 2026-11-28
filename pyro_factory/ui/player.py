"""Video pane. A Pyro video is STREAMED: yt-dlp finds TikTok's direct file address (about a second), a local range proxy hands it to the
media player (video/stream.py), playback starts with the first bytes and nothing is written to disk. The next video in the list is
resolved in the background, so paging is instant. Only if streaming fails is the video downloaded into a private temp folder (deleted
when the window closes). If that fails too, TikTok's public cover image (oEmbed, memory only) is shown with the reason.

(TikTok's embedded player does not work here: pip's Qt WebEngine cannot decode H.264/H.265, the only formats TikTok serves.)
"""

from __future__ import annotations

import html
import logging
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QStackedLayout, QStyle, QVBoxLayout, QWidget

from pyro_factory.video.fetch import AcquireError, NoVideo, Workspace, download, sweep_stale
from pyro_factory.video.stream import StreamProxy, resolve

log = logging.getLogger("pyro_factory")
PREFIX = "pyroui_"                       # distinct from the analysis prefix, so a running analysis never sweeps these
UI_FORMAT = "best[vcodec~='^(h264|avc)']/best[height<=720]/best"
HELP = "\n\nThe analysis uses the same download. Try:  pip install -U \"yt-dlp[default,curl-cffi]\""

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    MULTIMEDIA_ERROR = ""
except ImportError as _e:                # e.g. missing system libraries; the rest of the window keeps working
    MULTIMEDIA_ERROR = str(_e)


class _Signals(QObject):
    video = Signal(str, str, str)        # video id, file path, error
    stream = Signal(str, object, str)    # video id, Stream, error
    cover = Signal(str, bytes)           # video id, image bytes ("" id never)


class _Resolve(QRunnable):
    def __init__(self, vid: str, url: str, sig: _Signals) -> None:
        super().__init__()
        self.vid, self.url, self.sig = vid, url, sig

    def run(self) -> None:
        try:
            self.sig.stream.emit(self.vid, resolve(self.url, UI_FORMAT), "")
        except NoVideo as e:
            self.sig.stream.emit(self.vid, None, f"!{e}")      # "!" = final: do not try a download either
        except AcquireError as e:
            self.sig.stream.emit(self.vid, None, str(e))
        except Exception as e:           # never let a worker thread die silently
            self.sig.stream.emit(self.vid, None, f"{type(e).__name__}: {e}")


class _Download(QRunnable):
    def __init__(self, vid: str, url: str, dest: Path, cfg: dict, sig: _Signals) -> None:
        super().__init__()
        self.vid, self.url, self.dest, self.cfg, self.sig = vid, url, dest, cfg, sig

    def run(self) -> None:
        try:
            path, _ = download(self.url, self.dest, self.cfg, UI_FORMAT)
            self.sig.video.emit(self.vid, str(path), "")
        except AcquireError as e:
            self.sig.video.emit(self.vid, "", str(e))
        except Exception as e:           # never let a worker thread die silently
            self.sig.video.emit(self.vid, "", f"{type(e).__name__}: {e}")


class _Cover(QRunnable):
    def __init__(self, vid: str, url: str, sig: _Signals) -> None:
        super().__init__()
        self.vid, self.url, self.sig = vid, url, sig

    def run(self) -> None:
        try:
            import requests
            meta = requests.get("https://www.tiktok.com/oembed", params={"url": self.url}, timeout=15).json()
            img = requests.get(meta["thumbnail_url"], timeout=15)
            if img.ok:
                self.sig.cover.emit(self.vid, img.content)
        except Exception as e:           # the cover is a nicety
            log.info("No cover for %s: %s", self.vid, type(e).__name__)


class VideoCache(QObject):
    ready = Signal(str)                  # a downloaded file is available
    streaming = Signal(str)              # a stream address is available
    failed = Signal(str, str)
    cover = Signal(str, bytes)

    def __init__(self, cfg: dict, keep: int = 4) -> None:
        super().__init__()
        self.cfg, self.keep = cfg, keep
        sweep_stale(cfg, max_age_sec=3600, prefix=PREFIX)
        self.ws = Workspace(cfg, PREFIX).__enter__()
        self.files: dict[str, Path] = {}
        self.streams: dict[str, str] = {}         # video id -> local proxy address
        self.errors: dict[str, str] = {}
        self.pending: set[str] = set()
        self.resolving: set[str] = set()
        self._urls: dict[str, str] = {}
        self.proxy: StreamProxy | None = None
        self._sig = _Signals()
        self._sig.video.connect(self._on_done)
        self._sig.stream.connect(self._on_stream)
        self._sig.cover.connect(self.cover)
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(3)

    def path(self, vid: str) -> Path | None:
        return self.files.get(vid)

    def stream_url(self, vid: str) -> str | None:
        return self.streams.get(vid)

    def stream(self, rec: dict, retry: bool = False) -> None:
        """Find the direct address of a video (no download). Emits `streaming` or `failed`."""
        vid = rec["id"]
        if vid in self.files or vid in self.streams or vid in self.resolving or vid in self.pending or (vid in self.errors and not retry):
            return
        self.errors.pop(vid, None)
        self._urls[vid] = rec["url"]
        self.resolving.add(vid)
        self._pool.start(_Resolve(vid, rec["url"], self._sig))

    def drop_stream(self, vid: str) -> None:
        self.streams.pop(vid, None)

    def request(self, rec: dict, retry: bool = False) -> None:
        """Download a video into the temp folder (fallback when streaming does not work)."""
        vid = rec["id"]
        if vid in self.files or vid in self.pending or (vid in self.errors and not retry):
            return
        self.errors.pop(vid, None)
        self.pending.add(vid)
        dest = self.ws.path / vid
        dest.mkdir(exist_ok=True)
        self._pool.start(_Download(vid, rec["url"], dest, self.cfg, self._sig))

    def request_cover(self, rec: dict) -> None:
        self._pool.start(_Cover(rec["id"], rec["url"], self._sig))

    def _on_stream(self, vid: str, stream, error: str) -> None:
        self.resolving.discard(vid)
        if self.ws.path is None:                                  # the window was closed while the lookup ran
            return
        if error.startswith("!"):
            self.errors[vid] = error[1:]
            self.failed.emit(vid, error[1:])
        elif error:
            self.request({"id": vid, "url": self._urls[vid]}, retry=True)       # cannot stream: download instead
        else:
            if self.proxy is None:
                self.proxy = StreamProxy()
            self.streams[vid] = self.proxy.add(stream)
            self.streaming.emit(vid)

    def _on_done(self, vid: str, path: str, error: str) -> None:
        self.pending.discard(vid)
        if error:
            self.errors[vid] = error
            self.failed.emit(vid, error)
        else:
            self.files[vid] = Path(path)
            self.ready.emit(vid)

    def trim(self, keep_ids: set[str]) -> None:
        """Delete cached files beyond `keep` (never the ones in keep_ids)."""
        for vid in [v for v in self.files if v not in keep_ids][:max(0, len(self.files) - self.keep)]:
            shutil.rmtree(self.files.pop(vid).parent, ignore_errors=True)

    def cleanup(self) -> None:
        self._pool.waitForDone(3000)
        if self.proxy:
            self.proxy.close()
        self.ws.cleanup()
        self.files.clear()


def _fmt(ms: int) -> str:
    s = max(0, ms) // 1000
    return f"{s // 60}:{s % 60:02d}"


class PlayerPane(QWidget):
    position = Signal(float)             # seconds, for the text timeline

    def __init__(self, cache: VideoCache, muted: bool = False) -> None:
        super().__init__()
        self.cache, self.rec = cache, None
        self.player = None
        self._streamed: str | None = None          # id of the video that is currently played from the stream proxy
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.stack = QStackedLayout()
        box = QWidget()
        box.setObjectName("stagebox")
        box.setAttribute(Qt.WA_StyledBackground, True)
        bl = QVBoxLayout(box)
        self.cover = QLabel()
        self.cover.setAlignment(Qt.AlignCenter)
        self.msg = QLabel()
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setWordWrap(True)
        self.msg.setObjectName("muted")
        self.retry = QPushButton("Try again")
        self.web = QPushButton("Open on TikTok")
        self.web.clicked.connect(lambda: self.rec and QDesktopServices.openUrl(QUrl(self.rec["url"])))
        self.retry.clicked.connect(self._retry)
        bl.setContentsMargins(12, 12, 12, 12)
        bl.addStretch(1)
        bl.addWidget(self.cover, 0, Qt.AlignCenter)
        bl.addWidget(self.msg)                                  # full width, so the wrapped text gets its full height
        bl.addWidget(self.retry, 0, Qt.AlignCenter)
        bl.addWidget(self.web, 0, Qt.AlignCenter)
        bl.addStretch(1)
        self.stack.addWidget(box)
        if not MULTIMEDIA_ERROR:
            self.video = QVideoWidget()
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setMuted(muted)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video)
            self.player.setLoops(QMediaPlayer.Loops.Infinite)
            self.stack.addWidget(self.video)
        lay.addLayout(self.stack, 1)
        bar = QHBoxLayout()
        self.play = QPushButton()
        self.play.setObjectName("icon")
        self.play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.slider = QSlider(Qt.Horizontal)
        self.time = QLabel("0:00/0:00")
        self.time.setObjectName("hint")
        self.play.setToolTip("Play / pause (Space)")
        self.mute = QPushButton()
        self.mute.setToolTip("Mute / unmute")
        self.mute.setObjectName("icon")
        self._mute_icon(muted)
        for w, s in ((self.play, 0), (self.slider, 1), (self.time, 0), (self.mute, 0)):
            bar.addWidget(w, s)
        lay.addLayout(bar)
        self.controls = [self.play, self.slider, self.time, self.mute]
        if self.player:
            self.play.clicked.connect(self.toggle)
            self.mute.clicked.connect(self._toggle_mute)
            self.slider.sliderMoved.connect(self.player.setPosition)
            self.player.positionChanged.connect(self._on_position)
            self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
            self.player.errorOccurred.connect(self._on_player_error)
        cache.ready.connect(self._on_ready)
        cache.streaming.connect(self._on_streaming)
        cache.failed.connect(self._on_failed)
        cache.cover.connect(self._on_cover)
        self._status("Select a video")

    @property
    def muted(self) -> bool:
        return bool(self.player and self.audio.isMuted())

    def _status(self, text: str, retry: bool = False, web: bool = False) -> None:
        self.stack.setCurrentIndex(0)
        self.msg.setText(text)
        self.retry.setVisible(retry)
        self.web.setVisible(web)
        self.cover.clear()
        self.cover.setVisible(False)
        for w in self.controls:
            w.setEnabled(False)
        self._streamed = None
        if self.player:
            self.player.stop()

    def show_record(self, rec: dict | None) -> None:
        self.rec = rec
        if rec is None:
            return self._status("Nothing selected")
        if not self.player:
            return self._status(f"Video playback unavailable here ({MULTIMEDIA_ERROR.splitlines()[0][:120]}).", web=True)
        if self.cache.path(rec["id"]):
            return self._play(rec["id"])
        if self.cache.stream_url(rec["id"]):
            return self._play_stream(rec["id"])
        if rec["id"] in self.cache.errors:
            return self._on_failed(rec["id"], self.cache.errors[rec["id"]])
        self._status("Loading…")
        self.cache.stream(rec)

    def show_file(self, path: Path | None, empty_text: str = "No video") -> None:
        """Play a local file (a library template). `None` shows `empty_text`."""
        self.rec = None
        if path is None or not self.player:
            return self._status(empty_text if path is None else "Video playback unavailable here.")
        self.stack.setCurrentIndex(1)
        for w in self.controls:
            w.setEnabled(True)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def message(self, text: str) -> None:
        self.rec = None
        self._status(text)

    def prefetch(self, rec: dict | None) -> None:
        """Look up the stream address of a video that is probably opened next (no download, no playback)."""
        if rec and self.player:
            self.cache.stream(rec)

    def _retry(self) -> None:
        if self.rec:
            self._status("Loading…")
            self.cache.stream(self.rec, retry=True)

    def _show_player(self, source: QUrl) -> None:
        self.stack.setCurrentIndex(1)
        for w in self.controls:
            w.setEnabled(True)
        self.player.setSource(source)
        self.player.play()

    def _play(self, vid: str) -> None:
        self._streamed = None
        self._show_player(QUrl.fromLocalFile(str(self.cache.path(vid))))

    def _play_stream(self, vid: str) -> None:
        self._streamed = vid
        self._show_player(QUrl(self.cache.stream_url(vid)))

    def _on_ready(self, vid: str) -> None:
        if self.rec and self.rec["id"] == vid and self.player:
            self._play(vid)

    def _on_streaming(self, vid: str) -> None:
        if self.rec and self.rec["id"] == vid and self.player and not self.cache.path(vid):
            self._play_stream(vid)

    def _on_player_error(self, _error, text: str) -> None:
        """A stream that the player refuses (expired address, codec...) is replaced by a download of the same video."""
        vid, self._streamed = self._streamed, None
        if vid and self.rec and self.rec["id"] == vid:
            self.cache.drop_stream(vid)
            self._status("Streaming failed, downloading instead…")
            self.cache.request(self.rec, retry=True)
        else:
            self._status(f"Cannot play this file: {text}", web=True)

    def _on_failed(self, vid: str, error: str) -> None:
        if self.rec and self.rec["id"] == vid:
            self._status("<b>This video could not be loaded.</b><br><span style='font-size:11px'>" + html.escape(f"{error}{HELP}").replace("\n", "<br>")
                         + "</span>", retry=True, web=True)
            self.cache.request_cover(self.rec)

    def _on_cover(self, vid: str, data: bytes) -> None:
        pix = QPixmap()
        if self.rec and self.rec["id"] == vid and self.msg.isVisible() and pix.loadFromData(data):
            self.cover.setPixmap(pix.scaledToWidth(220, Qt.SmoothTransformation))
            self.cover.setVisible(True)

    def _on_position(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{_fmt(ms)}/{_fmt(self.player.duration())}")
        self.position.emit(ms / 1000)

    def toggle(self) -> None:
        if self.player and self.player.source().isValid():
            self.player.pause() if self.player.isPlaying() else self.player.play()

    def seek(self, sec: float) -> None:
        if self.player and self.player.source().isValid():
            self.player.setPosition(int(sec * 1000))

    def _toggle_mute(self) -> None:
        self.audio.setMuted(not self.audio.isMuted())
        self._mute_icon(self.audio.isMuted())

    def _mute_icon(self, muted: bool) -> None:
        self.mute.setIcon(self.style().standardIcon(QStyle.SP_MediaVolumeMuted if muted else QStyle.SP_MediaVolume))

    def shutdown(self) -> None:
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
