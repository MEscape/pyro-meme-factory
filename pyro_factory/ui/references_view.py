"""Vereinfachte Meme-Referenzbibliothek (Deutsch): Inspiration speichern, optional öffentliche Trends suchen & direkt ein Meme starten."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pyro_factory.publish import references, styles
from pyro_factory.ui.components import Disclosure, EmptyState, button, card, fit_dialog, heading
from pyro_factory.ui.data import human
from pyro_factory.ui.tasks import Background
from pyro_factory.ui.widgets import FlowLayout, chip, clear_layout


class ReferenceDialog(QDialog):
    def __init__(self, ref: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Referenz bearbeiten" if ref else "Meme-Referenz speichern")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(8)
        self.title = QLineEdit(ref["title"] if ref else "")
        self.title.setPlaceholderText("z.B. POV: Lidl am 29.12. um 06:59 Uhr")
        self.title.setAccessibleName("Referenz-Titel")
        self.platform = QComboBox()
        for key, label in references.PLATFORMS:
            self.platform.addItem(label, key)
        if ref and self.platform.findData(ref["platform"]) >= 0:
            self.platform.setCurrentIndex(self.platform.findData(ref["platform"]))
        self.url = QLineEdit(ref["source_url"] if ref else "")
        self.url.setPlaceholderText("https://…")
        self.url.setAccessibleName("Quell-URL")
        self.category = QComboBox()
        for key, label in styles.MEME_CATEGORIES:
            self.category.addItem(label, key)
        if ref and self.category.findData(ref["category"]) >= 0:
            self.category.setCurrentIndex(self.category.findData(ref["category"]))
        self.hashtags = QLineEdit(" ".join(ref["hashtags"]) if ref else "")
        self.hashtags.setPlaceholderText("#pyro #pyromemes #feuerwerk")
        self.hashtags.setAccessibleName("Hashtags")
        self.desc = QPlainTextEdit(ref["description"] if ref else "")
        self.desc.setFixedHeight(76)
        self.desc.setPlaceholderText("Idee, Format oder Notizen für deine eigene Version…")
        form.addRow("Titel *", self.title)
        form.addRow("Plattform", self.platform)
        form.addRow("URL", self.url)
        form.addRow("Kategorie", self.category)
        form.addRow("Hashtags", self.hashtags)
        form.addRow("Notizen", self.desc)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        fit_dialog(self)

    def _accept(self) -> None:
        if not self.title.text().strip():
            QMessageBox.warning(self, "Titel fehlt", "Bitte gib einen Titel ein.")
            return
        self.accept()

    def values(self) -> dict:
        return {
            "title": self.title.text().strip(),
            "platform": self.platform.currentData(),
            "source_url": self.url.text().strip(),
            "category": self.category.currentData(),
            "hashtags": self.hashtags.text().strip(),
            "description": self.desc.toPlainText().strip(),
        }


class ReferencesView(QWidget):
    create_meme_from_ref = Signal(int)
    notify = Signal(str, str)

    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        self.bg = Background(cfg)
        self.rows: list[dict] = []
        self.live_results: list[dict] = []
        self._busy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Referenzen suchen…")
        self.search.setAccessibleName("Referenzen durchsuchen")
        self.search.setClearButtonEnabled(True)
        self.platform_filter = QComboBox()
        self.platform_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.platform_filter.setMinimumContentsLength(10)
        self.platform_filter.addItem("Alle Plattformen", "")
        for k, label in references.PLATFORMS:
            self.platform_filter.addItem(label, k)
        self.fav_only = QCheckBox("Favoriten")
        self.add_btn = button("+ Referenz", "primary", "Neue Meme-Idee speichern", "plus")
        self.add_btn.clicked.connect(self._add_reference)
        for w, st in ((self.search, 1), (self.platform_filter, 0), (self.fav_only, 0), (self.add_btn, 0)):
            top.addWidget(w, st)
        outer.addLayout(top)

        # Trend-Suche sauber eingeklappt
        live_wrap = QWidget()
        lwl = QVBoxLayout(live_wrap)
        lwl.setContentsMargins(0, 4, 0, 0)
        lwl.setSpacing(6)
        drow = QHBoxLayout()
        self.live_source = QComboBox()
        self.live_source.addItem("YouTube Shorts (Metadaten)", "youtube_shorts")
        self.live_source.addItem("Reddit (öffentlich)", "reddit")
        self.live_query = QLineEdit("pyro meme feuerwerk")
        self.live_query.setPlaceholderText("Suchbegriff für öffentliche Trends…")
        self.live_query.setAccessibleName("Trend-Suche")
        self.live_btn = button("Suchen", "default", icon="research")
        self.live_btn.clicked.connect(self._run_live_search)
        drow.addWidget(self.live_source)
        drow.addWidget(self.live_query, 1)
        drow.addWidget(self.live_btn)
        lwl.addLayout(drow)
        self.live_status = QLabel("Nur öffentliche Metadaten zur Inspiration — es werden keine fremden Videos heruntergeladen.")
        self.live_status.setObjectName("hint")
        lwl.addWidget(self.live_status)
        dc, dl = card((12, 8, 12, 8))
        dl.addWidget(Disclosure("Öffentliche Pyro-Trends suchen (YouTube Shorts / Reddit)", live_wrap, expanded=False))
        outer.addWidget(dc)

        split = QSplitter()
        split.setChildrenCollapsible(False)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["★", "Titel", "Plattform", "Stats"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.empty = EmptyState("bookmark", "Keine Referenzen gefunden", "Speichere Memes aus Review oder lege eine eigene Idee an.", "+ Referenz")
        self.empty.primary.connect(self._add_reference)
        self.list_stack = QStackedWidget()
        self.list_stack.addWidget(self.table)
        self.list_stack.addWidget(self.empty)
        split.addWidget(self.list_stack)

        dcard, cl = card()
        self.d_title = QLabel("Referenz auswählen")
        self.d_title.setObjectName("title")
        self.d_title.setWordWrap(True)
        self.d_meta = QLabel()
        self.d_meta.setObjectName("muted")
        self.d_meta.setWordWrap(True)
        self.d_chips = FlowLayout()
        self.d_desc = QLabel()
        self.d_desc.setWordWrap(True)
        cl.addWidget(self.d_title)
        cl.addWidget(self.d_meta)
        cl.addLayout(self.d_chips)
        cl.addWidget(self.d_desc)
        cl.addStretch(1)

        a1 = QHBoxLayout()
        self.create_btn = button("Eigenes Meme erstellen →", "primary", icon="compose")
        self.create_btn.clicked.connect(self._create_meme)
        self.save_live_btn = button("Speichern", "primary", icon="bookmark")
        self.save_live_btn.clicked.connect(self._save_selected_live)
        self.save_live_btn.setVisible(False)
        a1.addWidget(self.create_btn)
        a1.addWidget(self.save_live_btn)
        a1.addStretch(1)
        cl.addLayout(a1)

        a2 = QHBoxLayout()
        self.fav_btn = button("Favorit", "ghost", icon="star")
        self.fav_btn.clicked.connect(self._toggle_fav)
        self.edit_btn = button("Bearbeiten", "ghost")
        self.edit_btn.clicked.connect(self._edit_reference)
        self.open_btn = button("Link ↗", "ghost", icon="external")
        self.open_btn.clicked.connect(self._open_url)
        self.del_btn = button("Löschen", "danger")
        self.del_btn.clicked.connect(self._delete_reference)
        for b in (self.fav_btn, self.edit_btn, self.open_btn, self.del_btn):
            a2.addWidget(b)
        a2.addStretch(1)
        cl.addLayout(a2)
        split.addWidget(dcard)
        split.setSizes([580, 380])
        outer.addWidget(split, 1)

        self.search.textChanged.connect(self.reload)
        self.platform_filter.currentIndexChanged.connect(self.reload)
        self.fav_only.toggled.connect(self.reload)
        self.table.currentCellChanged.connect(lambda r, *_a: self._show_row(r))
        self.reload()

    def reload(self) -> None:
        saved = references.list_references(
            self.conn, query=self.search.text().strip(), platform=self.platform_filter.currentData() or "", favorites_only=self.fav_only.isChecked()
        )
        self.rows = [{**x, "_live": True} for x in self.live_results] + [{**x, "_live": False} for x in saved]
        self.table.setRowCount(len(self.rows))
        plat_names = dict(references.PLATFORMS)
        for i, r in enumerate(self.rows):
            star = "NEU" if r["_live"] else ("★" if r.get("favorite") else "")
            eng = f"▶ {human(r['views'])}" if r.get("views") else (f"♥ {human(r['likes'])}" if r.get("likes") else "—")
            for c, v in enumerate((star, r["title"], plat_names.get(r["platform"], r["platform"]), eng)):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.list_stack.setCurrentIndex(0 if self.rows else 1)
        if self.rows:
            self.table.selectRow(0)
            self._show_row(0)
        else:
            self._show_row(-1)

    def _current(self) -> dict | None:
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _show_row(self, row: int) -> None:
        r = self.rows[row] if 0 <= row < len(self.rows) else None
        clear_layout(self.d_chips)
        if r is None:
            self.d_title.setText("Referenz auswählen")
            self.d_meta.setText("")
            self.d_desc.setText("")
            for b in (self.create_btn, self.save_live_btn, self.fav_btn, self.edit_btn, self.open_btn, self.del_btn):
                b.setEnabled(False)
            return
        is_live = bool(r.get("_live"))
        self.d_title.setText(r["title"])
        self.d_meta.setText(dict(references.PLATFORMS).get(r["platform"], r["platform"]) + (" · Suchergebnis" if is_live else ""))
        for h in (r.get("hashtags") or [])[:8]:
            self.d_chips.addWidget(chip(h, "format"))
        self.d_desc.setText(r.get("description") or r.get("original_caption") or "Keine Beschreibung.")
        self.create_btn.setVisible(not is_live)
        self.create_btn.setEnabled(not is_live)
        self.save_live_btn.setVisible(is_live)
        self.save_live_btn.setEnabled(is_live)
        self.fav_btn.setEnabled(not is_live)
        self.edit_btn.setEnabled(not is_live)
        self.del_btn.setEnabled(not is_live)
        self.open_btn.setEnabled(bool(r.get("source_url")))

    def _run_live_search(self) -> None:
        if self._busy:
            return
        q, src = self.live_query.text().strip(), self.live_source.currentData()
        if not q:
            return
        self._busy = True
        self.live_btn.setEnabled(False)
        self.live_status.setText(f"Suche nach „{q}“…")

        def work(_conn):
            return references.search_public_reddit(q, limit=10) if src == "reddit" else references.search_public_youtube_shorts(q, limit=10)

        def done(res, err):
            self._busy = False
            self.live_btn.setEnabled(True)
            if err:
                self.live_status.setText(f"Suche fehlgeschlagen: {err}")
                return
            self.live_results = res or []
            self.live_status.setText(f"{len(self.live_results)} Treffer gefunden — markieren & „Speichern“ klicken.")
            self.reload()

        self.bg.run(work, done)

    def _save_selected_live(self) -> None:
        r = self._current()
        if r and r.get("_live"):
            references.save_reference(
                self.conn, title=r["title"], platform=r["platform"], source_url=r.get("source_url", ""),
                description=r.get("description", ""), hashtags=r.get("hashtags", []), views=r.get("views", 0), likes=r.get("likes", 0), favorite=True,
            )
            self.live_results = [x for x in self.live_results if x is not r]
            self.notify.emit("Referenz gespeichert.", "ok")
            self.reload()

    def _add_reference(self) -> None:
        dlg = ReferenceDialog(None, self)
        if dlg.exec() == QDialog.Accepted:
            references.save_reference(self.conn, **dlg.values())
            self.reload()

    def _edit_reference(self) -> None:
        r = self._current()
        if r and not r.get("_live"):
            dlg = ReferenceDialog(r, self)
            if dlg.exec() == QDialog.Accepted:
                references.save_reference(self.conn, ref_id=r["ref_id"], **dlg.values())
                self.reload()

    def _toggle_fav(self) -> None:
        r = self._current()
        if r and not r.get("_live"):
            references.toggle_reference_favorite(self.conn, r["ref_id"])
            self.reload()

    def _delete_reference(self) -> None:
        r = self._current()
        if r and not r.get("_live") and QMessageBox.question(self, "Löschen", f"„{r['title']}“ löschen?") == QMessageBox.Yes:
            references.delete_reference(self.conn, r["ref_id"])
            self.reload()

    def _open_url(self) -> None:
        r = self._current()
        if r and r.get("source_url"):
            QDesktopServices.openUrl(QUrl(r["source_url"]))

    def _create_meme(self) -> None:
        r = self._current()
        if r and not r.get("_live"):
            self.create_meme_from_ref.emit(r["ref_id"])

    def shutdown(self) -> None:
        self.bg.close()
