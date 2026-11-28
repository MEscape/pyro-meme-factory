"""Upload-Verlauf & YouTube Shorts Analytics (kompakt, deutschsprachig, eingebettet in Publish)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pyro_factory.publish import oauth, uploads, youtube_api
from pyro_factory.ui.components import Disclosure, EmptyState, button, card, heading
from pyro_factory.ui.data import human
from pyro_factory.ui.tasks import Background

STATUS_DE = {
    "published": "Hochgeladen",
    "scheduled": "Geplant",
    "queued": "Warteschlange",
    "uploading": "Lädt hoch…",
    "failed": "Fehlgeschlagen",
    "cancelled": "Abgebrochen",
}


class HistoryPage(QWidget):
    """Übersichtlicher Verlauf aller YouTube-Shorts-Uploads + echte YouTube Analytics."""

    open_publish = Signal()
    notify = Signal(str, str)

    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        self.bg = Background(cfg)
        self._busy = False
        self.rows: list[dict] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # Kompakte 4-KPI-Leiste
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        self.kpis: dict[str, QLabel] = {}
        for key, title in (
            ("renders", "Gerendert"),
            ("published", "Hochgeladen"),
            ("total_views", "Aufrufe"),
            ("total_likes", "Likes"),
        ):
            c, cl = card((12, 8, 12, 8), spacing=2)
            lbl = QLabel(title.upper())
            lbl.setObjectName("h")
            val = QLabel("0")
            val.setObjectName("pagetitle")
            cl.addWidget(lbl)
            cl.addWidget(val)
            kpi_row.addWidget(c, 1)
            self.kpis[key] = val
        outer.addLayout(kpi_row)

        # Filter & Aktionen
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Titel, Hashtags oder URL suchen…")
        self.search.setAccessibleName("Upload-Verlauf durchsuchen")
        self.search.setClearButtonEnabled(True)
        self.status_box = QComboBox()
        self.status_box.addItem("Alle Status", "")
        for st in ("published", "scheduled", "queued", "failed"):
            self.status_box.addItem(STATUS_DE[st], st)
        self.refresh_analytics_btn = button("Analytics aktualisieren", "primary", "Aufrufe & Likes live über YouTube Data API v3 abrufen", "refresh")
        self.refresh_analytics_btn.clicked.connect(self._refresh_analytics)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status_box)
        bar.addWidget(self.refresh_analytics_btn)
        outer.addLayout(bar)

        act = QHBoxLayout()
        act.setSpacing(8)
        self.open_url_btn = button("Auf YouTube öffnen ↗", "default", icon="external")
        self.open_url_btn.clicked.connect(self._open_selected_url)
        self.copy_url_btn = button("Link kopieren", "ghost", icon="copy")
        self.copy_url_btn.clicked.connect(self._copy_selected_url)
        self.del_btn = button("Löschen", "danger")
        self.del_btn.clicked.connect(self._delete_selected)
        for w in (self.open_url_btn, self.copy_url_btn, self.del_btn):
            act.addWidget(w)
        act.addStretch(1)
        outer.addLayout(act)

        # Haupttabelle
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Status", "Titel", "Datum", "Aufrufe", "Likes", "YouTube-Link / Fehler"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.cellDoubleClicked.connect(lambda *_: self._open_selected_url())

        self.empty = EmptyState(
            "history",
            "Noch keine Shorts hochgeladen",
            "Rendere ein Meme in Compose und lade es im Tab „Hochladen“ direkt auf YouTube Shorts hoch.",
            "Zum Upload",
        )
        self.empty.primary.connect(self.open_publish)
        self.hist_stack = QStackedWidget()
        self.hist_stack.addWidget(self.table)
        self.hist_stack.addWidget(self.empty)
        outer.addWidget(self.hist_stack, 1)

        # Kategorie-Vergleich eingeklappt (optional)
        perf_wrap = QWidget()
        pl = QVBoxLayout(perf_wrap)
        pl.setContentsMargins(0, 0, 0, 0)
        self.perf_table = QTableWidget(0, 5)
        self.perf_table.setHorizontalHeaderLabels(["Kategorie", "Stil", "Shorts", "Aufrufe", "Likes"])
        self.perf_table.verticalHeader().hide()
        self.perf_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.perf_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.perf_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.perf_table.setShowGrid(False)
        self.perf_table.setFixedHeight(130)
        pl.addWidget(self.perf_table)
        pcard, pcl = card((12, 8, 12, 8))
        pcl.addWidget(Disclosure("Statistik nach Kategorie & Stil", perf_wrap, expanded=False))
        outer.addWidget(pcard)

        self.search.textChanged.connect(self.reload)
        self.status_box.currentIndexChanged.connect(self.reload)
        self.table.currentCellChanged.connect(lambda *_: self._sync_buttons())
        self.reload()

    def reload(self) -> None:
        summary = uploads.dashboard_summary(self.conn)
        for k, lbl in self.kpis.items():
            lbl.setText(human(summary.get(k, 0)))

        self.rows = uploads.list_uploads(self.conn, status=self.status_box.currentData() or "", query=self.search.text().strip())
        self.table.setRowCount(len(self.rows))
        for i, u in enumerate(self.rows):
            dt = str(u.get("uploaded_at") or u.get("created_at") or "")[:16].replace("T", " ")
            tail = u["youtube_url"] or (f"Fehler: {u['error_message']}" if u["error_message"] else "—")
            vals = [
                STATUS_DE.get(u["status"], u["status"]),
                u["title"],
                dt,
                human(u["views"]),
                human(u["likes"]),
                tail,
            ]
            for c, v in enumerate(vals):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.hist_stack.setCurrentIndex(0 if self.rows else 1)
        if self.rows:
            self.table.selectRow(0)
        self._sync_buttons()

        perf = uploads.category_performance(self.conn)
        self.perf_table.setRowCount(len(perf))
        for i, p in enumerate(perf):
            for c, v in enumerate((p["category"], p["style_name"], str(p["videos"]), human(p["views"]), human(p["likes"]))):
                self.perf_table.setItem(i, c, QTableWidgetItem(v))

    def _current(self) -> dict | None:
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _sync_buttons(self) -> None:
        u = self._current()
        has_url = bool(u and u.get("youtube_url"))
        self.open_url_btn.setEnabled(has_url)
        self.copy_url_btn.setEnabled(has_url)
        self.del_btn.setEnabled(u is not None)

    def _open_selected_url(self) -> None:
        u = self._current()
        if u and u.get("youtube_url"):
            QDesktopServices.openUrl(QUrl(u["youtube_url"]))

    def _copy_selected_url(self) -> None:
        u = self._current()
        if u and u.get("youtube_url"):
            QApplication.clipboard().setText(u["youtube_url"])
            self.notify.emit(f"Link kopiert: {u['youtube_url']}", "info")

    def _delete_selected(self) -> None:
        u = self._current()
        if u and QMessageBox.question(self, "Eintrag löschen", f"„{u['title']}“ aus dem lokalen Verlauf entfernen?") == QMessageBox.Yes:
            uploads.delete_upload(self.conn, u["upload_id"])
            self.reload()

    def _refresh_analytics(self) -> None:
        if self._busy:
            return
        published = [u for u in uploads.list_uploads(self.conn) if u.get("youtube_video_id")]
        if not published:
            self.notify.emit("Noch keine hochgeladenen Videos zum Aktualisieren vorhanden.", "info")
            return
        self._busy = True
        self.refresh_analytics_btn.setEnabled(False)
        by_channel: dict[str, list[str]] = {}
        for u in published:
            if u.get("channel_id"):
                by_channel.setdefault(u["channel_id"], []).append(u["youtube_video_id"])

        def work(conn):
            total_updated = 0
            for ch_id, vids in by_channel.items():
                token = oauth.get_valid_access_token(self.cfg, ch_id)
                stats = youtube_api.fetch_video_statistics(token, vids)
                total_updated += uploads.update_video_analytics(conn, stats)
            return total_updated

        def done(count, err):
            self._busy = False
            self.refresh_analytics_btn.setEnabled(True)
            if err:
                self.notify.emit(f"Analytics-Fehler: {err}", "error")
                return
            self.reload()
            self.notify.emit(f"Analytics für {count} Short(s) aktualisiert.", "ok")

        self.bg.run(work, done)

    def shutdown(self) -> None:
        self.bg.close()
