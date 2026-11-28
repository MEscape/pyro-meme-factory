"""Einstellungen: YouTube-Konto (Google OAuth 2.0) + deutsche Vorlagen-Verwaltung in zwei klaren Tabs."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pyro_factory import db
from pyro_factory.config import resolve
from pyro_factory.publish import oauth, uploads, validation, youtube_api
from pyro_factory.ui import theme
from pyro_factory.ui.components import Disclosure, button, card, heading
from pyro_factory.ui.data import human
from pyro_factory.ui.presets_page import PresetsPage
from pyro_factory.video.fetch import ffmpeg_exe

SETUP_STEPS_DE = [
    "1. Google Cloud Console (https://console.cloud.google.com/) öffnen und Projekt wählen oder erstellen.",
    "2. Unter APIs & Dienste → Bibliothek nach „YouTube Data API v3“ suchen und aktivieren.",
    "3. OAuth-Zustimmungsbildschirm → Extern wählen und dein Google-Konto unter Testnutzer eintragen.",
    "4. Anmeldedaten → + Anmeldedaten erstellen → OAuth-Client-ID → Typ: Desktop-App.",
    "5. JSON-Datei (client_secret_….json) herunterladen und unten importieren.",
    "6. Auf „YouTube-Kanal verbinden“ klicken und im Browser bestätigen (Tokens werden verschlüsselt gespeichert).",
]


class _OAuthSignals(QObject):
    status = Signal(str)
    done = Signal(object, str)


class _OAuthConnectJob(QRunnable):
    def __init__(self, cfg: dict, client: oauth.OAuthClientConfig, cancel: threading.Event) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.cfg, self.client, self.cancel = cfg, client, cancel
        self.sig = _OAuthSignals()

    def run(self) -> None:
        try:
            self.sig.status.emit("Warte auf Google-Anmeldung im Browser…")
            token = oauth.authorize_interactive(
                self.client,
                timeout_sec=180,
                cancel=self.cancel,
                on_url=lambda _u: self.sig.status.emit("Browser geöffnet — Zugriff auf YouTube im Browser erlauben…"),
            )
            self.sig.status.emit("Lade YouTube-Kanaldaten…")
            channel = youtube_api.fetch_my_channel(token.access_token)
            oauth.save_channel_token(self.cfg, channel["channel_id"], token)
            self.sig.done.emit(channel, "")
        except Exception as e:
            self.sig.done.emit(None, str(e))


class SettingsPage(QWidget):
    """Zwei übersichtliche Tabs: YouTube-Konto & Standards | Vorlagen (Hashtags, Titel, Stile)."""

    channels_changed = Signal()
    presets_changed = Signal()
    notify = Signal(str, str)

    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self._oauth_job: _OAuthConnectJob | None = None
        self._oauth_cancel = threading.Event()
        self.channels: list[dict] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # Top Segmented Tabs
        bar = QHBoxLayout()
        bar.setSpacing(0)
        self.tabs = QButtonGroup(self)
        for i, label in enumerate(("YouTube & Konto", "Vorlagen & Stile")):
            b = QPushButton(label)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setProperty("pos", "first" if i == 0 else "last")
            b.setFocusPolicy(Qt.TabFocus)
            self.tabs.addButton(b, i)
            bar.addWidget(b)
        bar.addStretch(1)
        outer.addLayout(bar)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_account_tab())
        self.presets_page = PresetsPage(conn, cfg)
        self.presets_page.changed.connect(self.presets_changed)
        self.presets_page.notify.connect(self.notify)
        self.stack.addWidget(self.presets_page)
        outer.addWidget(self.stack, 1)
        self.tabs.idClicked.connect(self._switch_tab)
        self.reload()

    def _build_account_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 10, 10)
        col.setSpacing(12)

        # 1. YouTube OAuth Card (simpel & klar)
        yt_card, yl = card()
        yl.addWidget(heading("YouTube-Verbindung (OAuth 2.0)"))
        self.cred_status = QLabel()
        self.cred_status.setWordWrap(True)
        yl.addWidget(self.cred_status)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.import_json_btn = button("client_secret.json importieren…", "default", "OAuth-JSON aus der Google Cloud Console laden")
        self.import_json_btn.clicked.connect(self._import_json)
        self.connect_btn = button("YouTube-Kanal verbinden", "primary", "YouTube-Kanal im Browser über Google OAuth autorisieren", "upload")
        self.connect_btn.clicked.connect(self._connect_channel)
        self.cancel_oauth_btn = button("Abbrechen", "danger")
        self.cancel_oauth_btn.clicked.connect(lambda: self._oauth_cancel.set())
        self.cancel_oauth_btn.setVisible(False)
        for b in (self.import_json_btn, self.connect_btn, self.cancel_oauth_btn):
            act_row.addWidget(b)
        act_row.addStretch(1)
        yl.addLayout(act_row)

        self.oauth_status = QLabel()
        self.oauth_status.setObjectName("hint")
        self.oauth_status.setWordWrap(True)
        yl.addWidget(self.oauth_status)

        # Anleitung eingeklappt
        guide_wrap = QWidget()
        gl = QVBoxLayout(guide_wrap)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(6)
        guide = QLabel("\n".join(SETUP_STEPS_DE))
        guide.setObjectName("muted")
        guide.setWordWrap(True)
        gl.addWidget(guide)
        open_cloud = button("Google Cloud Console öffnen ↗", "ghost", icon="external")
        open_cloud.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://console.cloud.google.com/apis/credentials")))
        gl.addWidget(open_cloud, 0, Qt.AlignLeft)
        yl.addWidget(Disclosure("Anleitung: Google Cloud OAuth einrichten", guide_wrap, expanded=False))

        # Manuelle Eingabe eingeklappt
        man_wrap = QWidget()
        ml = QVBoxLayout(man_wrap)
        ml.setContentsMargins(0, 0, 0, 0)
        mform = QFormLayout()
        self.client_id = QLineEdit()
        self.client_id.setPlaceholderText("1234567890-xxxx.apps.googleusercontent.com")
        self.client_id.setAccessibleName("OAuth Client ID")
        self.client_secret = QLineEdit()
        self.client_secret.setEchoMode(QLineEdit.Password)
        self.client_secret.setPlaceholderText("GOCSPX-…")
        self.client_secret.setAccessibleName("OAuth Client Secret")
        mform.addRow("Client ID", self.client_id)
        mform.addRow("Client Secret", self.client_secret)
        ml.addLayout(mform)
        mrow = QHBoxLayout()
        save_man = button("Speichern", "default")
        save_man.clicked.connect(self._save_manual_creds)
        clear_man = button("Zugangsdaten entfernen", "danger")
        clear_man.clicked.connect(self._clear_creds)
        mrow.addWidget(save_man)
        mrow.addWidget(clear_man)
        mrow.addStretch(1)
        ml.addLayout(mrow)
        yl.addWidget(Disclosure("Client ID & Secret manuell eingeben", man_wrap, expanded=False))
        col.addWidget(yt_card)

        # 2. Verbundene Kanäle
        ch_card, cl = card()
        cl.addWidget(heading("Verbundene YouTube-Kanäle"))
        self.ch_table = QTableWidget(0, 4)
        self.ch_table.setHorizontalHeaderLabels(["Kanal", "Handle", "Abos", "Standard"])
        self.ch_table.verticalHeader().hide()
        self.ch_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.ch_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.ch_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.ch_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ch_table.setShowGrid(False)
        self.ch_table.setFixedHeight(110)
        cl.addWidget(self.ch_table)
        ch_btns = QHBoxLayout()
        self.def_ch_btn = button("Als Standard")
        self.def_ch_btn.clicked.connect(self._set_default_channel)
        self.test_ch_btn = button("Verbindung testen")
        self.test_ch_btn.clicked.connect(self._test_channel)
        self.disc_ch_btn = button("Trennen", "danger")
        self.disc_ch_btn.clicked.connect(self._disconnect_channel)
        for b in (self.def_ch_btn, self.test_ch_btn, self.disc_ch_btn):
            ch_btns.addWidget(b)
        ch_btns.addStretch(1)
        cl.addLayout(ch_btns)
        col.addWidget(ch_card)

        # 3. Standardwerte + Diagnose eingeklappt
        def_card, dl = card()
        dl.addWidget(heading("Standard-Einstellungen"))
        drow = QHBoxLayout()
        drow.setSpacing(10)
        self.def_privacy = QComboBox()
        for k, lbl in (("private", "Privat"), ("unlisted", "Nicht gelistet"), ("public", "Öffentlich")):
            self.def_privacy.addItem(lbl, k)
        self.def_fps = QComboBox()
        for fps in (24, 30, 60):
            self.def_fps.addItem(f"{fps} FPS", str(fps))
        save_prefs = button("Speichern", "default")
        save_prefs.clicked.connect(self._save_prefs)
        drow.addWidget(QLabel("Sichtbarkeit:"))
        drow.addWidget(self.def_privacy)
        drow.addWidget(QLabel("Render-FPS:"))
        drow.addWidget(self.def_fps)
        drow.addWidget(save_prefs)
        drow.addStretch(1)
        dl.addLayout(drow)
        self.diag_label = QLabel()
        self.diag_label.setObjectName("muted")
        self.diag_label.setWordWrap(True)
        dl.addWidget(Disclosure("Systemdiagnose", self.diag_label, expanded=False))
        col.addWidget(def_card)
        col.addStretch(1)
        return scroll

    def _switch_tab(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        if idx == 1:
            self.presets_page.reload()

    def reload(self) -> None:
        client = oauth.load_client_config(self.cfg)
        if client:
            self.client_id.setText(client.client_id)
            self.client_secret.setText(client.client_secret)
            self.cred_status.setText(f"✓ OAuth-Zugangsdaten gespeichert ({client.client_id[:26]}…)")
            self.cred_status.setStyleSheet(f"color: {theme.SUCCESS};")
        else:
            self.client_id.clear()
            self.client_secret.clear()
            self.cred_status.setText("Noch keine Google OAuth-Datei importiert. Lade client_secret.json aus Google Cloud.")
            self.cred_status.setStyleSheet(f"color: {theme.WARNING};")

        self.channels = uploads.list_channels(self.conn)
        self.ch_table.setRowCount(len(self.channels))
        for i, ch in enumerate(self.channels):
            vals = [ch["title"], ch["handle"] or ch["channel_id"], human(ch["subscriber_count"]), "✓" if ch["is_default"] else ""]
            for c, v in enumerate(vals):
                self.ch_table.setItem(i, c, QTableWidgetItem(v))
        if self.channels:
            self.ch_table.selectRow(0)
        for b in (self.def_ch_btn, self.test_ch_btn, self.disc_ch_btn):
            b.setEnabled(bool(self.channels))

        for box, key, fallback in ((self.def_privacy, "publish_default_privacy", "private"), (self.def_fps, "render_default_fps", "30")):
            idx = box.findData(db.get_state(self.conn, key, fallback))
            if idx >= 0:
                box.setCurrentIndex(idx)

        ff = ffmpeg_exe() or "Nicht gefunden"
        ai_ok = "Aktiv" if os.environ.get(self.cfg["ai"]["env_var"], "").strip() else "Nicht gesetzt (.env)"
        self.diag_label.setText(
            f"FFmpeg: {ff}\nDatenbank: {resolve(self.cfg, 'database')} (Schema v{db.SCHEMA_VERSION})\n"
            f"OpenRouter AI: {ai_ok} · Verbundene Kanäle: {len(self.channels)}"
        )

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Google OAuth client_secret.json wählen", "", "JSON (*.json)")
        if not path:
            return
        try:
            client = oauth.parse_client_secret_json(Path(path))
            oauth.save_client_config(self.cfg, client)
            self.notify.emit("OAuth-Zugangsdaten verschlüsselt gespeichert.", "ok")
            self.reload()
        except Exception as e:
            QMessageBox.warning(self, "Ungültige Datei", str(e))

    def _save_manual_creds(self) -> None:
        cid = self.client_id.text().strip()
        if not cid:
            QMessageBox.warning(self, "Fehlende Client ID", "Bitte OAuth Client ID eingeben oder JSON importieren.")
            return
        oauth.save_client_config(self.cfg, oauth.OAuthClientConfig(client_id=cid, client_secret=self.client_secret.text().strip()))
        self.notify.emit("OAuth-Zugangsdaten gespeichert.", "ok")
        self.reload()

    def _clear_creds(self) -> None:
        if QMessageBox.question(self, "Entfernen", "Gespeicherte OAuth-Zugangsdaten löschen?") == QMessageBox.Yes:
            oauth.clear_client_config(self.cfg)
            self.reload()

    def _connect_channel(self) -> None:
        if self._oauth_job is not None:
            return
        client = oauth.load_client_config(self.cfg)
        if client is None:
            QMessageBox.information(self, "Zugangsdaten fehlen", "Bitte zuerst deine client_secret.json importieren (siehe Anleitung).")
            return
        self._oauth_cancel = threading.Event()
        self._oauth_job = _OAuthConnectJob(self.cfg, client, self._oauth_cancel)
        self._oauth_job.sig.status.connect(self.oauth_status.setText)
        self._oauth_job.sig.done.connect(self._on_oauth_done)
        self.connect_btn.setEnabled(False)
        self.cancel_oauth_btn.setVisible(True)
        self.pool.start(self._oauth_job)

    def _on_oauth_done(self, channel, error: str) -> None:
        self._oauth_job = None
        self.connect_btn.setEnabled(True)
        self.cancel_oauth_btn.setVisible(False)
        if error:
            self.oauth_status.setText(f"Fehlgeschlagen: {error}")
            self.notify.emit(f"YouTube-Verbindung fehlgeschlagen: {error}", "error")
            return
        uploads.save_channel(self.conn, channel, set_default=True)
        self.oauth_status.setText(f"Verbunden: {channel['title']}")
        self.notify.emit(f"YouTube-Kanal verbunden: {channel['title']}", "ok")
        self.reload()
        self.channels_changed.emit()

    def _selected_channel(self) -> dict | None:
        r = self.ch_table.currentRow()
        return self.channels[r] if 0 <= r < len(self.channels) else None

    def _set_default_channel(self) -> None:
        ch = self._selected_channel()
        if ch:
            uploads.set_default_channel(self.conn, ch["channel_id"])
            self.reload()
            self.channels_changed.emit()

    def _test_channel(self) -> None:
        ch = self._selected_channel()
        if not ch:
            return
        try:
            token = oauth.get_valid_access_token(self.cfg, ch["channel_id"])
            fresh = youtube_api.fetch_my_channel(token)
            uploads.save_channel(self.conn, fresh)
            self.reload()
            self.notify.emit(f"Verbindung OK: {fresh['title']}", "ok")
        except Exception as e:
            self.notify.emit(f"Test fehlgeschlagen: {e}", "error")

    def _disconnect_channel(self) -> None:
        ch = self._selected_channel()
        if not ch:
            return
        if QMessageBox.question(self, "Kanal trennen", f"YouTube-Kanal „{ch['title']}“ trennen?") != QMessageBox.Yes:
            return
        tok = oauth.load_channel_token(self.cfg, ch["channel_id"])
        if tok and tok.refresh_token:
            oauth.revoke_token(tok.refresh_token)
        oauth.delete_channel_token(self.cfg, ch["channel_id"])
        uploads.remove_channel(self.conn, ch["channel_id"])
        self.reload()
        self.channels_changed.emit()

    def _save_prefs(self) -> None:
        db.set_state(self.conn, "publish_default_privacy", str(self.def_privacy.currentData()))
        db.set_state(self.conn, "render_default_fps", str(self.def_fps.currentData()))
        self.notify.emit("Standard-Einstellungen gespeichert.", "ok")

    def shutdown(self) -> None:
        self._oauth_cancel.set()
        self.pool.waitForDone(3000)
