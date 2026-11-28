"""Make a meme of your own: name it and start from a template that is already in your library, or look for a template first (the Research view's
search, without a Pyro meme to copy). Backgrounds, music and texts are added in the composition, exactly as for a discovered meme."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from pyro_factory.ui.components import button, fit_dialog
from pyro_factory.ui.data import human_duration


class NewMemeDialog(QDialog):
    """After exec(): `title`, `source_id` (the chosen library template, or None) and `search` (True = look for a template first)."""

    def __init__(self, parent, conn) -> None:
        super().__init__(parent)
        self.title_text, self.source_id, self.search = "", None, False
        self.setWindowTitle("New meme")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel("Make your own meme")
        head.setObjectName("pagetitle")
        lay.addWidget(head)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name of the meme")
        lay.addWidget(self.name)
        sub = QLabel("Start from a template in your library, or search for one.")
        sub.setObjectName("muted")
        lay.addWidget(sub)
        self.list = QListWidget()
        self.list.setMinimumHeight(200)
        rows = conn.execute("SELECT * FROM sources WHERE download_status='done' AND file_asset_id IS NOT NULL ORDER BY source_id DESC").fetchall()
        for r in rows:
            part = f" [{r['section_start']:.1f}–{r['section_end']:.1f} s]" if r["section_start"] is not None else ""
            it = QListWidgetItem(f"{r['title'] or r['platform_video_id']}{part}{'  ✂ cut-out' if r['cutout_asset_id'] else ''}  ·  {human_duration(r['duration_sec'])}")
            it.setData(Qt.UserRole, r["source_id"])
            self.list.addItem(it)
        if not rows:
            lay.addWidget(self._hint("No templates in the library yet — search for one instead."))
        lay.addWidget(self.list)
        row = QHBoxLayout()
        self.use = button("Use this template", "primary")
        self.use.setEnabled(False)
        self.find = button("Search for another template…")
        cancel = button("Cancel", "ghost")
        row.addWidget(self.find)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.use)
        lay.addLayout(row)
        fit_dialog(self)
        self.list.currentItemChanged.connect(lambda it, _p: self.use.setEnabled(it is not None))
        self.list.itemDoubleClicked.connect(lambda _it: self._use())
        self.use.clicked.connect(self._use)
        self.find.clicked.connect(self._search)
        cancel.clicked.connect(self.reject)

    @staticmethod
    def _hint(text: str) -> QLabel:
        h = QLabel(text)
        h.setObjectName("muted")
        h.setWordWrap(True)
        return h

    def _use(self) -> None:
        it = self.list.currentItem()
        if it is not None:
            self.title_text, self.source_id = self.name.text().strip() or it.text().split("  ")[0][:60], it.data(Qt.UserRole)
            self.accept()

    def _search(self) -> None:
        self.title_text, self.search = self.name.text().strip() or "My meme", True
        self.accept()
