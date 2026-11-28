"""Library view: every original template, background and song you keep, with where they are used. Nothing is deleted here."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pyro_factory.library import assets
from pyro_factory.publish import styles, uploads
from pyro_factory.ui import theme
from pyro_factory.ui.components import EmptyState, button, card
from pyro_factory.ui.data import human_duration
from pyro_factory.ui.gallery import AssetGallery

STATUS_TEXT = {"done": "in library", "link_only": "link only", "failed": "failed", "interrupted": "interrupted", "downloading": "downloading", "none": "—"}
TABS = ["Templates", "Backgrounds", "Music", "Rendered Videos"]


class LibraryPage(QWidget):
    changed = Signal()
    open_research = Signal()                   # "find a template" from the empty state: the window opens the Research page
    open_publish = Signal(int)                 # render_id -> open Publishing Center with this video preloaded

    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        bar = QHBoxLayout()
        bar.setSpacing(0)
        self.tabs = QButtonGroup(self)
        for i, name in enumerate(TABS):
            b = QPushButton(name)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setProperty("pos", "first" if i == 0 else "last" if i == len(TABS) - 1 else "mid")
            b.setFocusPolicy(Qt.TabFocus)
            self.tabs.addButton(b, i)
            bar.addWidget(b)
        bar.addStretch(1)
        outer.addLayout(bar)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        self.tabs.idClicked.connect(self.pages.setCurrentIndex)

        # ---- templates: table + details of the selected one
        page = QWidget()
        split = QSplitter(page)
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 10, 0)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search title or channel…")
        self.find.setClearButtonEnabled(True)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Title", "Channel", "Length", "Status", "Memes", "Source"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.empty = EmptyState("film", "No templates yet", "A template is the original video behind a Pyro meme. "
                                "Find it in Research and add it to your library.", "Go to Research")
        self.empty.primary.connect(self.open_research)
        self.templates = QStackedWidget()
        self.templates.addWidget(self.table)
        self.templates.addWidget(self.empty)
        ll.addWidget(self.find)
        ll.addWidget(self.templates, 1)
        split.addWidget(left)

        self.side, sl = card()
        side = self.side
        self.pic = QLabel()
        self.pic.setObjectName("stage")
        self.pic.setAlignment(Qt.AlignCenter)
        self.pic.setFixedHeight(190)
        self.name = QLabel("Select a template to see its details.")
        self.name.setObjectName("title")
        self.name.setWordWrap(True)
        self.detail = QLabel()                                             # kept: the plain-text summary of the selected template
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.open_btn = button("Open source page", tip="Open the video on its original website", icon="external")
        self.open_btn.clicked.connect(self._open)
        self.open_btn.setEnabled(False)
        self.folder_btn = button("Show file", tip="Show the stored file in your file manager")
        self.folder_btn.clicked.connect(self._show_file)
        self.folder_btn.setEnabled(False)
        row = QHBoxLayout()
        row.addWidget(self.open_btn)
        row.addWidget(self.folder_btn)
        row.addStretch(1)
        for w in (self.pic, self.name, self.detail):
            sl.addWidget(w)
        sl.addStretch(1)
        sl.addLayout(row)
        side.setMinimumWidth(300)
        split.addWidget(side)
        split.setStretchFactor(0, 1)
        split.setSizes([760, 380])
        self.pages.addWidget(page)

        # ---- backgrounds and music
        self.gallery = AssetGallery(conn, cfg)
        self.gallery.uploaded.connect(lambda *_a: self.changed.emit())
        self.music = AssetGallery(conn, cfg, audio=True)
        self.music.uploaded.connect(lambda *_a: self.changed.emit())
        self.pages.addWidget(self.gallery)
        self.pages.addWidget(self.music)

        # ---- rendered videos (content library)
        rpage = QWidget()
        rl = QVBoxLayout(rpage)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        rtop = QHBoxLayout()
        rtop.setSpacing(8)
        self.r_find = QLineEdit()
        self.r_find.setPlaceholderText("Search rendered videos, overlay text, styles…")
        self.r_find.setAccessibleName("Search rendered videos")
        self.r_find.setClearButtonEnabled(True)
        self.r_cat = QComboBox()
        self.r_cat.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.r_cat.setMinimumContentsLength(12)
        self.r_cat.addItem("All categories", "")
        for k, lbl in styles.MEME_CATEGORIES:
            self.r_cat.addItem(lbl, k)
        self.r_status = QComboBox()
        self.r_status.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.r_status.setMinimumContentsLength(12)
        self.r_status.addItem("All upload statuses", "")
        self.r_status.addItem("Not uploaded", "not_uploaded")
        self.r_status.addItem("Published / Scheduled", "published")
        self.r_status.addItem("Failed", "failed")
        self.r_fav = QCheckBox("Favorites")
        self.r_fav_btn = button("Favorite", "default", "Toggle favorite on selected rendered video", "star")
        self.r_fav_btn.clicked.connect(self._toggle_render_fav)
        self.r_open_btn = button("Open Video", "default")
        self.r_open_btn.clicked.connect(self._open_render_file)
        self.r_pub_btn = button("Publish Short →", "primary", "Send this rendered video to the Publishing Center", "upload")
        self.r_pub_btn.clicked.connect(self._publish_selected_render)
        for w, st in ((self.r_find, 1), (self.r_cat, 0), (self.r_status, 0), (self.r_fav, 0)):
            rtop.addWidget(w, st)
        rl.addLayout(rtop)
        ract = QHBoxLayout()
        ract.setSpacing(8)
        for w in (self.r_fav_btn, self.r_open_btn, self.r_pub_btn):
            ract.addWidget(w)
        ract.addStretch(1)
        rl.addLayout(ract)
        self.r_table = QTableWidget(0, 7)
        self.r_table.setHorizontalHeaderLabels(["★", "Title / Overlay", "Category", "Format", "Duration", "Upload Status", "Created"])
        self.r_table.verticalHeader().hide()
        self.r_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.r_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.r_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.r_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.r_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.r_table.setShowGrid(False)
        self.r_table.cellDoubleClicked.connect(lambda *_: self._publish_selected_render())
        self.r_empty = EmptyState("film", "No rendered videos yet", "Compose a meme and click Render video — finished Shorts appear here automatically.")
        self.r_stack = QStackedWidget()
        self.r_stack.addWidget(self.r_table)
        self.r_stack.addWidget(self.r_empty)
        rl.addWidget(self.r_stack, 1)
        self.pages.addWidget(rpage)

        self.find.textChanged.connect(self.reload)
        self.r_find.textChanged.connect(self._reload_renders)
        self.r_cat.currentIndexChanged.connect(self._reload_renders)
        self.r_status.currentIndexChanged.connect(self._reload_renders)
        self.r_fav.toggled.connect(self._reload_renders)
        self.table.currentCellChanged.connect(lambda r, *_a: self._show(r))
        self.rows: list = []
        self.render_rows: list[dict] = []
        self.reload()

    def reload(self, *_a) -> None:
        words = self.find.text().lower().split()
        rows = self.conn.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM projects p WHERE p.source_id=s.source_id) AS memes, a.size_bytes AS size_bytes, a.path AS apath "
            "FROM sources s LEFT JOIN assets a ON a.asset_id=s.file_asset_id ORDER BY s.source_id DESC").fetchall()
        everything = len(rows)
        self.rows = [r for r in rows if all(w in f"{r['title']} {r['channel']}".lower() for w in words)]
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            section = f" [{r['section_start']:.1f}–{r['section_end']:.1f} s]" if r["section_start"] is not None else ""
            vals = [(r["title"] or r["platform_video_id"]) + section + (" ✂ cut-out" if r["cutout_asset_id"] else ""), r["channel"], human_duration(r["duration_sec"]),
                    STATUS_TEXT.get(r["download_status"], r["download_status"]), str(r["memes"]), r["platform"]]
            for c, v in enumerate(vals):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.gallery.reload()
        self.music.reload()
        self._reload_renders()
        self.find.setVisible(bool(everything))
        self.templates.setCurrentIndex(0 if self.rows else 1)
        self.side.setVisible(bool(everything))                      # nothing to show details of
        if everything and not self.rows:
            self.empty.set("research", "Nothing matches the search", "", "")
        elif not everything:
            self.empty.set("film", "No templates yet", "A template is the original video behind a Pyro meme. Find it in Research and add it "
                           "to your library.", "Go to Research")
        self._counts(everything)
        if self.rows:
            self.table.selectRow(0)
        else:
            self._show(-1)

    def _reload_renders(self) -> None:
        self.render_rows = uploads.list_all_renders(
            self.conn,
            self.cfg,
            query=self.r_find.text().strip(),
            category=self.r_cat.currentData() or "",
            favorites_only=self.r_fav.isChecked(),
            upload_filter=self.r_status.currentData() or "",
        )
        self.r_table.setRowCount(len(self.render_rows))
        for i, r in enumerate(self.render_rows):
            vals = [
                "★" if r["favorite"] else "",
                r["effective_title"],
                r["effective_category"] or "—",
                f"{r['width']}×{r['height']} @ {int(r.get('fps') or 30)}fps",
                human_duration(r["duration_sec"]),
                r["upload_status"].replace("_", " ").upper(),
                str(r["created_at"])[:16].replace("T", " "),
            ]
            for c, v in enumerate(vals):
                self.r_table.setItem(i, c, QTableWidgetItem(v))
        self.r_stack.setCurrentIndex(0 if self.render_rows else 1)
        if self.render_rows:
            self.r_table.selectRow(0)
        has = bool(self.render_rows)
        for b in (self.r_fav_btn, self.r_open_btn, self.r_pub_btn):
            b.setEnabled(has)

    def _current_render(self) -> dict | None:
        r = self.r_table.currentRow()
        return self.render_rows[r] if 0 <= r < len(self.render_rows) else None

    def _toggle_render_fav(self) -> None:
        r = self._current_render()
        if r:
            uploads.toggle_render_favorite(self.conn, r["render_id"])
            self._reload_renders()

    def _open_render_file(self) -> None:
        r = self._current_render()
        if r and Path(r["abs_path"]).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(r["abs_path"]))

    def _publish_selected_render(self) -> None:
        r = self._current_render()
        if r:
            self.open_publish.emit(r["render_id"])

    def _counts(self, templates: int) -> None:
        """The tab titles carry how much is in each section."""
        total_renders = self.conn.execute("SELECT COUNT(*) FROM renders").fetchone()[0]
        for i, n in enumerate((templates, self.gallery.list.count(), self.music.list.count(), total_renders)):
            self.tabs.button(i).setText(f"{TABS[i]}  {n}" if n else TABS[i])

    def _show(self, row: int) -> None:
        r = self.rows[row] if 0 <= row < len(self.rows) else None
        self.open_btn.setEnabled(r is not None)
        self.folder_btn.setEnabled(bool(r and r["apath"]))
        self.pic.clear()
        if r is None:
            self.name.setText("Select a template to see its details.")
            self.detail.setText("")
            self.pic.setText("")
            return
        a = assets.get(self.conn, r["file_asset_id"]) if r["file_asset_id"] else None
        tp = assets.thumb_path(self.conn, self.cfg, a) if a else None
        pix = QPixmap(str(tp)) if tp else QPixmap()
        if not pix.isNull():
            self.pic.setPixmap(pix.scaled(self.pic.width() or 300, 190, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.pic.setText("no thumbnail")
        path = assets.root(self.cfg) / r["apath"] if r["apath"] else None
        self.name.setText(r["title"] or r["platform_video_id"])
        self.detail.setText(f"{r['channel']} · {human_duration(r['duration_sec'])}\n\n"
                            + (f"File: {path} ({r['size_bytes'] / 1_048_576:.1f} MB)" if path else f"No file — {r['download_status']}: {r['download_error'] or '—'}")
                            + f"\nAdded {str(r['created_at'])[:16]} · used by {r['memes']} meme project(s)\n{r['url']}")

    def _open(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            QDesktopServices.openUrl(QUrl(self.rows[row]["url"]))

    def _show_file(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self.rows) and self.rows[row]["apath"]:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str((assets.root(self.cfg) / self.rows[row]["apath"]).parent)))
