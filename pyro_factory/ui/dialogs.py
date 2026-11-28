"""Duplicate inspection dialog: the candidate on the left, the existing library entries (with the reasons) on the right.
Nothing is merged silently; the user decides."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from pyro_factory.library import assets, sources
from pyro_factory.library.search import Candidate
from pyro_factory.ui import theme
from pyro_factory.ui.components import fit_dialog
from pyro_factory.ui.data import human_duration


def _entry(title: str, lines: list[str], pix: QPixmap | None, head: str) -> QFrame:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 12, 14, 12)
    h = QLabel(head.upper())
    h.setObjectName("h")
    lay.addWidget(h)
    pic = QLabel()
    pic.setAlignment(Qt.AlignCenter)
    pic.setMinimumSize(280, 158)
    if pix and not pix.isNull():
        pic.setPixmap(pix.scaled(280, 158, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    else:
        pic.setText("no thumbnail")
        pic.setObjectName("muted")
    lay.addWidget(pic)
    t = QLabel(title)
    t.setWordWrap(True)
    t.setObjectName("title")
    lay.addWidget(t)
    for ln in lines:
        lb = QLabel(ln)
        lb.setWordWrap(True)
        lb.setObjectName("muted")
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(lb)
    lay.addStretch(1)
    return f


class DuplicateDialog(QDialog):
    """result: "use_existing" | "add_anyway" | "new_section" | "cancel" (see `choice`), plus `chosen_source_id`."""

    def __init__(self, parent, conn, cfg: dict, cand: Candidate, check: sources.DuplicateResult, cand_pix: QPixmap | None) -> None:
        super().__init__(parent)
        self.choice, self.chosen_source_id = "cancel", None
        dup = check.outcome == "duplicate"
        self.setWindowTitle("Already in the library" if dup else "Possible duplicate")
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        title = QLabel("This video already exists" if dup else "This looks like a video you already have")
        title.setObjectName("pagetitle")
        title.setStyleSheet(f"color: {theme.VERDICT['maybe' if not dup else 'rejected_by_ai']};")
        lay.addWidget(title)
        sub = QLabel("Same video — nothing will be downloaded again unless you want another part of it." if dup else
                     "Please compare both entries. They are only merged if you say so; otherwise they stay two separate library entries.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(_entry(cand.title or cand.video_id, [f"{cand.channel} · {human_duration(cand.duration)}", cand.url], cand_pix, "Selected candidate"), 1)
        for m in check.matches[:2]:
            s = m.source
            a = assets.get(conn, s["file_asset_id"])
            tp = assets.thumb_path(conn, cfg, a) if a else None
            lines = [f"{s['channel']} · {human_duration(s['duration_sec'])}", s["url"],
                     f"file: {assets.abs_path(cfg, a)}" if a else f"no file ({s['download_status']}: {s['download_error'] or '—'})",
                     "Why: " + "; ".join(m.reasons)]
            row.addWidget(_entry(s["title"] or s["platform_video_id"], lines, QPixmap(str(tp)) if tp else None, "Already in your library"), 1)
            self.chosen_source_id = self.chosen_source_id or s["source_id"]
        lay.addLayout(row)
        btns = QHBoxLayout()
        btns.addStretch(1)
        use = QPushButton("Use the existing entry")
        use.setObjectName("act")
        use.clicked.connect(lambda: self._done("use_existing"))
        btns.addWidget(use)
        if not dup:
            add = QPushButton("They are different — add anyway")
            add.clicked.connect(lambda: self._done("add_anyway"))
            btns.addWidget(add)
        else:
            part = QPushButton("Add another section of this video")
            part.setToolTip("The video can hold several memes: download it again and keep a different part as its own template.")
            part.clicked.connect(lambda: self._done("new_section"))
            btns.addWidget(part)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(lambda: self._done("cancel"))
        btns.addWidget(cancel)
        lay.addLayout(btns)
        fit_dialog(self)

    def _done(self, choice: str) -> None:
        self.choice = choice
        self.accept()
