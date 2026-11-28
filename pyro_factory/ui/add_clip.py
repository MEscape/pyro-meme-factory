"""Add a video or image from the library to the sequence of a meme (it follows the others with a black fade)."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from pyro_factory.library import assets
from pyro_factory.ui.components import button, fit_dialog
from pyro_factory.ui.gallery import AssetGallery


class AddClipDialog(QDialog):
    """After exec(): `asset_id` (None = nothing chosen) and `seconds` (how long an image is shown)."""

    def __init__(self, parent, conn, cfg: dict) -> None:
        super().__init__(parent)
        self.conn, self.asset_id, self.seconds = conn, None, 3.0
        self.setWindowTitle("Add a video or image")
        self.setMinimumSize(560, 520)
        lay = QVBoxLayout(self)
        head = QLabel("Add a video or image")
        head.setObjectName("pagetitle")
        lay.addWidget(head)
        hint = QLabel("Choose a video or image from your library (or upload one). It is added after the others with a black fade; you can move it "
                      "before the meme later.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.gallery = AssetGallery(conn, cfg, templates=True)
        self.gallery.selected.connect(self._chosen)
        lay.addWidget(self.gallery, 1)
        row = QHBoxLayout()
        self.dur_label = QLabel("An image is shown for")
        self.dur = QDoubleSpinBox()
        self.dur.setRange(0.5, 60.0)
        self.dur.setValue(3.0)
        self.dur.setSuffix(" s")
        self.dur.setSingleStep(0.5)
        self.add = button("Add to the sequence", "primary")
        self.add.setEnabled(False)
        cancel = button("Cancel", "ghost")
        row.addWidget(self.dur_label)
        row.addWidget(self.dur)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.add)
        lay.addLayout(row)
        fit_dialog(self)
        self.add.clicked.connect(self._add)
        cancel.clicked.connect(self.reject)
        self.gallery.list.itemDoubleClicked.connect(lambda _it: self._add())
        self._chosen(None)

    def _chosen(self, asset_id) -> None:
        a = assets.get(self.conn, asset_id) if asset_id else None
        self.add.setEnabled(a is not None)
        is_image = bool(a) and a["kind"] == "background_image"
        self.dur.setVisible(is_image)
        self.dur_label.setVisible(is_image)

    def _add(self) -> None:
        aid = self.gallery.current_id()
        if aid:
            self.asset_id, self.seconds = aid, self.dur.value()
            self.accept()
