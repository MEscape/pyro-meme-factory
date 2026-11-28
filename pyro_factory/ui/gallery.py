"""Asset gallery (backgrounds / templates) with search, type filter, preview info and upload. Shared by the composition and library views."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from pyro_factory.library import assets
from pyro_factory.ui.components import EmptyState

FILTERS = [("All", ("background_image", "background_video")), ("Images", ("background_image",)), ("Videos", ("background_video",))]
EXT_FILTER = "Media (*.jpg *.jpeg *.png *.webp *.bmp *.mp4 *.mov *.webm *.mkv *.avi *.m4v)"
AUDIO_FILTER = "Audio (*.mp3 *.wav *.m4a *.aac *.ogg *.oga *.opus *.flac *.wma)"


def describe(conn, cfg: dict, a) -> str:
    size = f"{a['size_bytes'] / 1_048_576:.1f} MB"
    dur = f" · {a['duration_sec']:.1f} s" if a["duration_sec"] else ""
    dims = f" · {a['width']}×{a['height']}" if a["width"] else ""
    return (f"{a['filename']}\n{a['kind'].replace('_', ' ')}{dims}{dur} · {size}\n"
            f"used by {assets.usage(conn, a['asset_id'])} project(s) · added {str(a['created_at'])[:10]}\n{assets.abs_path(cfg, a)}")


class AssetGallery(QWidget):
    selected = Signal(int)                 # asset id (single click)
    uploaded = Signal(int, bool)           # asset id, created (False = identical content was already in the library)

    def __init__(self, conn, cfg: dict, audio: bool = False, templates: bool = False) -> None:
        """Backgrounds (images and videos) by default; `audio=True` makes it the music library; `templates=True` also lists the template videos
        (to use one as a clip)."""
        super().__init__()
        self.conn, self.cfg, self.audio = conn, cfg, audio
        self.filters = [("All", ("audio",))] if audio else (
            [("All", ("background_image", "background_video", "template_video")), ("Images", ("background_image",)), ("Videos", ("background_video",)),
             ("Templates", ("template_video",))] if templates else FILTERS)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search music…" if audio else "Search videos and images…" if templates else "Search backgrounds…")
        self.search.setClearButtonEnabled(True)
        self.filter = QComboBox()
        for text, _k in self.filters:
            self.filter.addItem(text)
        self.filter.setVisible(not audio)
        self.upload_btn = QPushButton("Upload…")
        self.upload_btn.setToolTip("Add music from your computer" if audio else "Add images or videos from your computer")
        bar.addWidget(self.search, 1)
        bar.addWidget(self.filter)
        bar.addWidget(self.upload_btn)
        lay.addLayout(bar)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(120, 72))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setSpacing(6)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setWordWrap(True)
        self.list.setMinimumHeight(170)
        self.empty = EmptyState("music" if audio else "image", "No music yet" if audio else "No backgrounds yet",
                                "Songs you add here can play under your meme. Identical files are stored once." if audio else
                                "Images and videos you add here can replace a greenscreen or be added as clips. Identical files are stored once.",
                                "Upload music…" if audio else "Upload…")
        self.empty.primary.connect(self.pick_files)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.list)
        self.stack.addWidget(self.empty)
        lay.addWidget(self.stack, 1)
        self.info = QLabel("Nothing selected")
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.search.textChanged.connect(self.reload)
        self.filter.currentIndexChanged.connect(self.reload)
        self.upload_btn.clicked.connect(self.pick_files)
        self.list.currentItemChanged.connect(self._current)
        self.reload()

    def reload(self, *_a, select: int | None = None) -> None:
        kinds = self.filters[self.filter.currentIndex()][1]
        self.list.clear()
        for a in assets.list_assets(self.conn, kinds, self.search.text()):
            it = QListWidgetItem(("▶ " if a["kind"] == "background_video" else "♪ " if a["kind"] == "audio" else "") + a["filename"])
            it.setData(Qt.UserRole, a["asset_id"])
            tp = assets.thumb_path(self.conn, self.cfg, a)
            if tp:
                it.setIcon(QIcon(QPixmap(str(tp)).scaled(120, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            it.setToolTip(describe(self.conn, self.cfg, a))
            self.list.addItem(it)
            if a["asset_id"] == select:
                self.list.setCurrentItem(it)
        n = self.list.count()
        searching = bool(self.search.text()) or self.filter.currentIndex() > 0
        self.stack.setCurrentIndex(1 if not n and not searching else 0)             # nothing at all: a message and the Upload action
        self.search.setVisible(bool(n) or searching)
        self.upload_btn.setVisible(bool(n) or searching)                          # the empty state carries its own Upload action
        self.filter.setVisible(not self.audio and (bool(n) or searching))
        self.info.setVisible(bool(n) or searching)
        if not n:
            self.info.setText("Nothing matches the search.")
        elif select is None:
            self.info.setText(f"{n} item(s). Click one to select it.")

    def current_id(self) -> int | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _current(self, item, _prev) -> None:
        if item is None:
            return
        aid = item.data(Qt.UserRole)
        self.info.setText(describe(self.conn, self.cfg, assets.get(self.conn, aid)))
        self.selected.emit(aid)

    def pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add music to the library" if self.audio else "Add backgrounds to the library", "",
                                                AUDIO_FILTER if self.audio else EXT_FILTER)
        self.import_paths(paths)

    def import_paths(self, paths: list[str]) -> list[int]:
        """Import files (identical content is reused, not copied again). Returns the asset ids; problems are shown, not raised."""
        ids, problems, reused = [], [], 0
        for p in paths:
            try:
                from pathlib import Path
                path = Path(p)
                a, created = assets.import_file(self.conn, self.cfg, path, assets.kind_for(path, "audio" if self.audio else "background"))
                ids.append(a["asset_id"])
                reused += 0 if created else 1
                self.uploaded.emit(a["asset_id"], created)
            except (assets.AssetError, OSError) as e:
                problems.append(str(e))
        self.reload(select=ids[-1] if ids else None)
        if reused:
            self.info.setText(f"{reused} file(s) were already in the library (identical content) and were reused, not copied again.")
        if problems:
            QMessageBox.warning(self, "Some files were not added", "\n".join(problems))
        return ids
