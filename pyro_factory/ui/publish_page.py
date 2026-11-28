"""YouTube Shorts Publishing Center (vereinfacht, rein Deutsch): Video wählen → 1-Klick Titel & Hashtags → Hochladen."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from PySide6.QtCore import QDateTime, QObject, QRunnable, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pyro_factory import db
from pyro_factory.library import assets
from pyro_factory.publish import oauth, presets, uploads, validation, youtube_api
from pyro_factory.ui import theme
from pyro_factory.ui.components import Disclosure, NextStep, button, card, heading
from pyro_factory.ui.data import human_duration
from pyro_factory.ui.history_page import HistoryPage
from pyro_factory.ui.widgets import FlowLayout, clear_layout

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    HAVE_MEDIA = True
except ImportError:
    HAVE_MEDIA = False

log = logging.getLogger("pyro_factory")


class _UploadSignals(QObject):
    progress = Signal(int, int, int, str)
    done = Signal(int, object, str)


class _UploadJob(QRunnable):
    def __init__(self, cfg: dict, upload_row: dict, cancel: threading.Event, uploader_fn=None) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.cfg, self.row, self.cancel, self.uploader_fn = cfg, upload_row, cancel, uploader_fn
        self.sig = _UploadSignals()

    def run(self) -> None:
        uid = self.row["upload_id"]
        try:
            if self.uploader_fn is not None:
                res = self.uploader_fn(self.row, self._prog, self.cancel)
            else:
                token = oauth.get_valid_access_token(self.cfg, self.row["channel_id"])
                res = youtube_api.upload_video(
                    token,
                    self.row["file_path"],
                    title=self.row["title"],
                    description=self.row["description"],
                    tags=self.row["tags"],
                    category_id=self.row["category_id"] or "23",
                    privacy_status=self.row["privacy_status"] or "private",
                    publish_at=self.row["publish_at"] or "",
                    progress=self._prog,
                    cancel=self.cancel,
                )
                thumb = (self.row.get("thumbnail_path") or "").strip()
                if thumb and Path(thumb).is_file():
                    self._prog(1, 1, "Lade eigenes Thumbnail hoch…")
                    try:
                        youtube_api.set_thumbnail(token, res["video_id"], thumb)
                    except Exception as te:
                        res["thumbnail_warning"] = str(te)
            self.sig.done.emit(uid, res, "")
        except youtube_api.UploadCancelled:
            self.sig.done.emit(uid, None, "cancelled")
        except Exception as e:
            self.sig.done.emit(uid, None, str(e))

    def _prog(self, done: int, total: int, msg: str) -> None:
        self.sig.progress.emit(self.row["upload_id"], done, total, msg)


class PublishPage(QWidget):
    """Zwei klare Tabs: Hochladen (30-Sekunden-Workflow) | Verlauf & Statistik."""

    open_settings = Signal()
    open_compose = Signal()
    uploads_changed = Signal()
    notify = Signal(str, str)

    def __init__(self, conn, cfg: dict, uploader_fn=None) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        self.uploader_fn = uploader_fn
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self._job: _UploadJob | None = None
        self._cancel = threading.Event()
        self._queue_running = False
        self._last_failed_upload_id: int | None = None
        self._last_published_url: str = ""

        self.renders_list: list[dict] = []
        self.current_render: dict | None = None
        self.custom_video_path: str = ""
        self.current_overlay_text: str = ""
        self.current_meme_category: str = ""
        self.current_style_name: str = ""
        self.active_hashtags: list[str] = []
        self.selected_group_ids: set[int] = set()
        self.channels: list[dict] = []
        self._dups: list[dict] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # Top 2-Tab Switcher: Hochladen | Verlauf & Statistik
        bar = QHBoxLayout()
        bar.setSpacing(0)
        self.mode_tabs = QButtonGroup(self)
        for i, lbl in enumerate(("Hochladen", "Verlauf & Statistik")):
            b = QPushButton(lbl)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setProperty("pos", "first" if i == 0 else "last")
            b.setFocusPolicy(Qt.TabFocus)
            self.mode_tabs.addButton(b, i)
            bar.addWidget(b)
        bar.addStretch(1)
        outer.addLayout(bar)

        self.mode_stack = QStackedWidget()
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_left_pane())
        split.addWidget(self._build_right_pane())
        split.setSizes([280, 840])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        self.mode_stack.addWidget(split)

        self.history = HistoryPage(conn, cfg)
        self.history.open_publish.connect(lambda: self._switch_mode(0))
        self.history.notify.connect(self.notify)
        self.mode_stack.addWidget(self.history)
        outer.addWidget(self.mode_stack, 1)
        self.mode_tabs.idClicked.connect(self._switch_mode)

        self.reload()

    def _switch_mode(self, idx: int) -> None:
        self.mode_stack.setCurrentIndex(idx)
        self.mode_tabs.button(idx).setChecked(True)
        if idx == 1:
            self._stop_preview()
            self.history.reload()

    # ------------------------------------------------------------------ Links: Gerenderte Videos + eingeklappte Warteschlange
    def _build_left_pane(self) -> QWidget:
        w = QWidget()
        w.setMinimumWidth(230)
        w.setMaximumWidth(330)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(8)

        rcard, rl = card((12, 10, 12, 10), spacing=6)
        head = QHBoxLayout()
        head.addWidget(heading("Fertige Videos"))
        head.addStretch(1)
        self.pick_local_btn = button("+ MP4", "ghost", "Lokale Videodatei auswählen")
        self.pick_local_btn.clicked.connect(self._pick_local_video)
        head.addWidget(self.pick_local_btn)
        rl.addLayout(head)

        frow = QHBoxLayout()
        frow.setSpacing(6)
        self.render_search = QLineEdit()
        self.render_search.setPlaceholderText("Suchen…")
        self.render_search.setAccessibleName("Gerenderte Videos suchen")
        self.render_search.setClearButtonEnabled(True)
        self.render_filter = QComboBox()
        self.render_filter.addItem("Alle", "")
        self.render_filter.addItem("Bereit", "not_uploaded")
        self.render_filter.addItem("Online", "published")
        frow.addWidget(self.render_search, 1)
        frow.addWidget(self.render_filter)
        rl.addLayout(frow)

        self.render_widget = QListWidget()
        self.render_widget.currentRowChanged.connect(self._on_render_selected)
        rl.addWidget(self.render_widget, 1)
        lay.addWidget(rcard, 1)

        # Warteschlange kompakt eingeklappt
        q_body = QWidget()
        qbl = QVBoxLayout(q_body)
        qbl.setContentsMargins(0, 0, 0, 0)
        qbl.setSpacing(6)
        self.queue_list = QListWidget()
        self.queue_list.setMaximumHeight(110)
        qbl.addWidget(self.queue_list)
        qbtns = QHBoxLayout()
        self.run_queue_btn = button("Alle starten", "default")
        self.run_queue_btn.clicked.connect(self._start_batch_queue)
        self.retry_q_btn = button("Retry", "ghost")
        self.retry_q_btn.clicked.connect(self._retry_selected_queue)
        self.del_q_btn = button("Entfernen", "danger")
        self.del_q_btn.clicked.connect(self._remove_selected_queue)
        for b in (self.run_queue_btn, self.retry_q_btn, self.del_q_btn):
            qbtns.addWidget(b)
        qbl.addLayout(qbtns)
        qcard, ql = card((12, 8, 12, 8))
        self.queue_fold = Disclosure("Warteschlange (Batch)", q_body, expanded=False)
        ql.addWidget(self.queue_fold)
        lay.addWidget(qcard)

        self.render_search.textChanged.connect(self._reload_renders)
        self.render_filter.currentIndexChanged.connect(self._reload_renders)
        return w

    # ------------------------------------------------------------------ Rechts: Vorschau + 3 einfache Schritte + Upload
    def _build_right_pane(self) -> QWidget:
        wrap = QWidget()
        v = QVBoxLayout(wrap)
        v.setContentsMargins(6, 0, 0, 0)
        v.setSpacing(8)

        self.banner = NextStep()
        self.banner.primary.connect(lambda: self._banner_do(0))
        self.banner.secondary.connect(lambda: self._banner_do(1))
        self._banner_actions: tuple = (None, None)
        v.addWidget(self.banner)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 8)
        col.setSpacing(10)

        # ---- Kompakte Video-Vorschau
        pcard, pl = card((12, 10, 12, 10), spacing=8)
        prow = QHBoxLayout()
        prow.setSpacing(12)

        pv_col = QVBoxLayout()
        pv_col.setSpacing(4)
        self.preview_thumb = QLabel("Kein Video")
        self.preview_thumb.setObjectName("stage")
        self.preview_thumb.setAlignment(Qt.AlignCenter)
        self.preview_thumb.setFixedSize(90, 160)
        self.video_widget = None
        self.media_player = None
        self.audio_out = None
        if HAVE_MEDIA:
            self.video_widget = QVideoWidget()
            self.video_widget.setFixedSize(90, 160)
            self.video_widget.setVisible(False)
            self.media_player = QMediaPlayer(self)
            self.audio_out = QAudioOutput(self)
            self.media_player.setAudioOutput(self.audio_out)
            self.media_player.setVideoOutput(self.video_widget)
            pv_col.addWidget(self.video_widget)
        pv_col.addWidget(self.preview_thumb)
        pv_btns = QHBoxLayout()
        self.play_btn = button("▶", "ghost", "Vorschau abspielen / pausieren")
        self.play_btn.setAccessibleName("Vorschau abspielen")
        self.play_btn.clicked.connect(self._toggle_preview_play)
        self.open_vid_btn = button("Öffnen", "ghost", "Video im Systemplayer öffnen")
        self.open_vid_btn.clicked.connect(self._open_current_video)
        pv_btns.addWidget(self.play_btn)
        pv_btns.addWidget(self.open_vid_btn)
        pv_col.addLayout(pv_btns)
        prow.addLayout(pv_col)

        info_col = QVBoxLayout()
        info_col.setSpacing(6)
        self.vid_title_lbl = QLabel("Wähle links ein gerendertes Video (oder + MP4)")
        self.vid_title_lbl.setObjectName("title")
        self.vid_title_lbl.setWordWrap(True)
        self.vid_meta_lbl = QLabel()
        self.vid_meta_lbl.setObjectName("muted")
        self.vid_meta_lbl.setWordWrap(True)
        self.overlay_info_lbl = QLabel()
        self.overlay_info_lbl.setObjectName("hint")
        self.overlay_info_lbl.setWordWrap(True)
        self.auto_build_btn = button("✨ Auto-Ausfüllen", "default", "Titel, Hashtags, Tags & Beschreibung automatisch aus dem Meme füllen")
        self.auto_build_btn.clicked.connect(self._auto_build_metadata)
        info_col.addWidget(self.vid_title_lbl)
        info_col.addWidget(self.vid_meta_lbl)
        info_col.addWidget(self.overlay_info_lbl)
        info_col.addWidget(self.auto_build_btn, 0, Qt.AlignLeft)
        info_col.addStretch(1)
        prow.addLayout(info_col, 1)
        pl.addLayout(prow)
        col.addWidget(pcard)

        # ---- 1. Titel (One-Click Presets + Overlay-Text + Hashtags)
        tcard, tl = card((12, 10, 12, 10), spacing=8)
        thead = QHBoxLayout()
        thead.addWidget(heading("1. Titel"))
        thead.addStretch(1)
        self.title_counter = QLabel("0 / 100")
        self.title_counter.setObjectName("hint")
        thead.addWidget(self.title_counter)
        tl.addLayout(thead)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("1-Klick Vorlage wählen, Overlay-Text nutzen oder Titel tippen…")
        self.title_edit.setAccessibleName("YouTube Short Titel")
        self.title_edit.textChanged.connect(self._validate_live)
        tl.addWidget(self.title_edit)

        t_actions = QHBoxLayout()
        t_actions.setSpacing(6)
        self.use_overlay_tags_btn = button("Overlay + #Hashtags", "default", "Meme-Text + Top-Hashtags (immer ≤ 100 Zeichen)")
        self.use_overlay_tags_btn.clicked.connect(lambda: self._apply_overlay_title(True))
        self.use_overlay_plain_btn = button("Nur Overlay", "ghost", "Nur den Meme-Text als Titel nutzen")
        self.use_overlay_plain_btn.clicked.connect(lambda: self._apply_overlay_title(False))
        self.rand_title_btn = button("🎲 Zufall", "ghost", "Zufällige deutsche Titel-Vorlage wählen")
        self.rand_title_btn.clicked.connect(self._random_title)
        self.title_preset_combo = QComboBox()
        self.title_preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.title_preset_combo.setMinimumContentsLength(18)
        self.title_preset_combo.activated.connect(self._title_combo_chosen)
        for w in (self.use_overlay_tags_btn, self.use_overlay_plain_btn, self.rand_title_btn, self.title_preset_combo):
            t_actions.addWidget(w)
        tl.addLayout(t_actions)
        col.addWidget(tcard)

        # ---- 2. Hashtags (6 deutsche 1-Klick-Gruppen)
        hcard, hl = card((12, 10, 12, 10), spacing=8)
        hhead = QHBoxLayout()
        hhead.addWidget(heading("2. Hashtags"))
        hhead.addStretch(1)
        self.hashtag_counter = QLabel("0 / 15")
        self.hashtag_counter.setObjectName("hint")
        hhead.addWidget(self.hashtag_counter)
        hl.addLayout(hhead)

        self.group_buttons_flow = FlowLayout(spacing=6)
        hl.addLayout(self.group_buttons_flow)

        hrow = QHBoxLayout()
        hrow.setSpacing(6)
        self.hashtags_edit = QLineEdit()
        self.hashtags_edit.setPlaceholderText("#pyro #pyromemes #feuerwerk #shorts")
        self.hashtags_edit.setAccessibleName("Aktive Hashtags")
        self.hashtags_edit.textChanged.connect(self._on_hashtags_text_changed)
        self.trim_tags_btn = button("Top 5", "ghost", "Auf die 5 wichtigsten Shorts-Hashtags kürzen")
        self.trim_tags_btn.clicked.connect(lambda: self._trim_hashtags(5))
        self.copy_tags_btn = button("Kopieren", "ghost", "Hashtags kopieren", "copy")
        self.copy_tags_btn.clicked.connect(self._copy_hashtags)
        self.clear_tags_btn = button("Leeren", "ghost")
        self.clear_tags_btn.clicked.connect(self._clear_hashtags)
        for w, st in ((self.hashtags_edit, 1), (self.trim_tags_btn, 0), (self.copy_tags_btn, 0), (self.clear_tags_btn, 0)):
            hrow.addWidget(w, st)
        hl.addLayout(hrow)

        # Einzelne Hashtags & Kombos sauber eingeklappt
        extra_h = QWidget()
        ehl = QVBoxLayout(extra_h)
        ehl.setContentsMargins(0, 0, 0, 0)
        ehl.setSpacing(6)
        hctrl = QHBoxLayout()
        self.tag_search = QLineEdit()
        self.tag_search.setPlaceholderText("Einzelne #Hashtags filtern…")
        self.tag_search.setAccessibleName("Einzelne Hashtags filtern")
        self.tag_search.setClearButtonEnabled(True)
        self.tag_search.textChanged.connect(self._refresh_hashtag_chips)
        self.combo_box = QComboBox()
        self.combo_box.activated.connect(self._apply_saved_combo)
        self.save_combo_btn = button("Kombo speichern", "ghost")
        self.save_combo_btn.clicked.connect(self._save_combo)
        hctrl.addWidget(self.tag_search, 1)
        hctrl.addWidget(self.combo_box)
        hctrl.addWidget(self.save_combo_btn)
        ehl.addLayout(hctrl)
        self.indiv_chips_flow = FlowLayout(spacing=4)
        ehl.addLayout(self.indiv_chips_flow)
        hl.addWidget(Disclosure("Einzelne Hashtags & gespeicherte Kombos", extra_h, expanded=False))
        col.addWidget(hcard)

        # ---- 3. Beschreibung, Kanal & Sichtbarkeit
        dcard, dl = card((12, 10, 12, 10), spacing=8)
        dhead = QHBoxLayout()
        dhead.addWidget(heading("3. Beschreibung & Sichtbarkeit"))
        dhead.addStretch(1)
        self.desc_counter = QLabel("0 / 5000")
        self.desc_counter.setObjectName("hint")
        dhead.addWidget(self.desc_counter)
        dl.addLayout(dhead)

        dt_row = QHBoxLayout()
        self.desc_tpl_box = QComboBox()
        self.apply_tpl_btn = button("Vorlage anwenden", "default")
        self.apply_tpl_btn.clicked.connect(self._apply_desc_template)
        self.sync_tags_desc_btn = button("+ Hashtags", "ghost", "Aktive Hashtags ohne Duplikate anhängen")
        self.sync_tags_desc_btn.clicked.connect(self._append_hashtags_to_desc)
        dt_row.addWidget(self.desc_tpl_box, 1)
        dt_row.addWidget(self.apply_tpl_btn)
        dt_row.addWidget(self.sync_tags_desc_btn)
        dl.addLayout(dt_row)

        self.desc_edit = QPlainTextEdit()
        self.desc_edit.setFixedHeight(84)
        self.desc_edit.setPlaceholderText("Beschreibung für deinen YouTube Short…")
        self.desc_edit.textChanged.connect(self._validate_live)
        dl.addWidget(self.desc_edit)

        pub_row = QHBoxLayout()
        pub_row.setSpacing(8)
        self.channel_box = QComboBox()
        self.channel_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.channel_box.setMinimumContentsLength(16)
        self.privacy_box = QComboBox()
        self.privacy_box.addItem("Privat", "private")
        self.privacy_box.addItem("Nicht gelistet", "unlisted")
        self.privacy_box.addItem("Öffentlich", "public")
        self.privacy_box.currentIndexChanged.connect(self._validate_live)
        self.connect_shortcut_btn = button("Konto…", "ghost", "YouTube-Kanal in den Einstellungen verbinden")
        self.connect_shortcut_btn.clicked.connect(self.open_settings)
        pub_row.addWidget(QLabel("Kanal:"))
        pub_row.addWidget(self.channel_box, 1)
        pub_row.addWidget(QLabel("Sichtbarkeit:"))
        pub_row.addWidget(self.privacy_box)
        pub_row.addWidget(self.connect_shortcut_btn)
        dl.addLayout(pub_row)

        # ---- Erweitert (YouTube-Tags, Zeitplan, Thumbnail, Kategorie, Kommentar) eingeklappt!
        adv = QWidget()
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 4, 0, 0)
        al.setSpacing(8)

        khead = QHBoxLayout()
        khead.addWidget(QLabel("YouTube-Tags / Keywords (separat von #Hashtags):"))
        khead.addStretch(1)
        self.tags_counter = QLabel("0 / 500 Zeichen")
        self.tags_counter.setObjectName("hint")
        khead.addWidget(self.tags_counter)
        al.addLayout(khead)
        self.kw_presets_flow = FlowLayout(spacing=6)
        al.addLayout(self.kw_presets_flow)
        krow = QHBoxLayout()
        self.yt_tags_edit = QLineEdit()
        self.yt_tags_edit.setPlaceholderText("pyro meme, feuerwerk meme, silvester meme…")
        self.yt_tags_edit.setAccessibleName("YouTube Tags und Keywords")
        self.yt_tags_edit.textChanged.connect(self._validate_live)
        self.trim_yt_tags_btn = button("Auf ≤ 500 kürzen", "ghost")
        self.trim_yt_tags_btn.clicked.connect(self._trim_yt_tags)
        krow.addWidget(self.yt_tags_edit, 1)
        krow.addWidget(self.trim_yt_tags_btn)
        al.addLayout(krow)

        aform = QFormLayout()
        aform.setSpacing(6)
        self.yt_cat_box = QComboBox()
        for cid, label in validation.YOUTUBE_CATEGORIES:
            self.yt_cat_box.addItem(f"{label} ({cid})", cid)
        sch_row = QHBoxLayout()
        self.schedule_chk = QCheckBox("Später veröffentlichen")
        self.schedule_dt = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.schedule_dt.setCalendarPopup(True)
        self.schedule_dt.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.schedule_dt.setEnabled(False)
        self.schedule_chk.toggled.connect(self._schedule_toggled)
        self.schedule_dt.dateTimeChanged.connect(self._validate_live)
        sch_row.addWidget(self.schedule_chk)
        sch_row.addWidget(self.schedule_dt)
        sch_row.addStretch(1)

        thumb_row = QHBoxLayout()
        self.thumb_edit = QLineEdit()
        self.thumb_edit.setPlaceholderText("Optionales Thumbnail (JPG/PNG, ≤ 2 MB)…")
        self.thumb_edit.setAccessibleName("Thumbnail-Pfad")
        self.thumb_edit.textChanged.connect(self._validate_live)
        tb = button("Wählen…", "default")
        tb.clicked.connect(self._pick_thumbnail)
        tc = button("×", "ghost", "Thumbnail entfernen")
        tc.setAccessibleName("Thumbnail entfernen")
        tc.clicked.connect(self.thumb_edit.clear)
        thumb_row.addWidget(self.thumb_edit, 1)
        thumb_row.addWidget(tb)
        thumb_row.addWidget(tc)

        pin_row = QHBoxLayout()
        self.pinned_edit = QLineEdit()
        self.pinned_edit.setPlaceholderText("Optionaler angepinnter Kommentar…")
        self.pinned_edit.setAccessibleName("Angepinnter Kommentar")
        cp = button("Kopieren", "ghost", icon="copy")
        cp.clicked.connect(lambda: QApplication.clipboard().setText(self.pinned_edit.text()))
        pin_row.addWidget(self.pinned_edit, 1)
        pin_row.addWidget(cp)

        aform.addRow("Kategorie", self.yt_cat_box)
        aform.addRow("Zeitplan", sch_row)
        aform.addRow("Thumbnail", thumb_row)
        aform.addRow("Kommentar", pin_row)
        al.addLayout(aform)
        dl.addWidget(Disclosure("Erweitert: YouTube-Tags, Zeitplan, Thumbnail & Kommentar", adv, expanded=False))
        col.addWidget(dcard)
        col.addStretch(1)
        v.addWidget(scroll, 1)

        # ---- Feste Upload-Leiste unten
        ucard, ul = card((12, 10, 12, 10), spacing=6)
        self.val_label = QLabel()
        self.val_label.setWordWrap(True)
        ul.addWidget(self.val_label)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setVisible(False)
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName("hint")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setVisible(False)
        ul.addWidget(self.progress)
        ul.addWidget(self.status_lbl)

        ubtns = QHBoxLayout()
        ubtns.setSpacing(8)
        self.upload_btn = button("Auf YouTube Shorts hochladen", "primary", "Direkt über offizielle YouTube Data API v3 hochladen", "upload")
        self.upload_btn.clicked.connect(self._upload_now_clicked)
        self.queue_btn = button("In Warteschlange", "default")
        self.queue_btn.clicked.connect(self._add_to_queue)
        self.retry_btn = button("Erneut versuchen", "default")
        self.retry_btn.clicked.connect(self._retry_last_failed)
        self.retry_btn.setVisible(False)
        self.open_published_btn = button("Short öffnen ↗", "ghost", icon="external")
        self.open_published_btn.clicked.connect(lambda: self._last_published_url and QDesktopServices.openUrl(QUrl(self._last_published_url)))
        self.open_published_btn.setVisible(False)
        for b in (self.upload_btn, self.queue_btn, self.retry_btn, self.open_published_btn):
            ubtns.addWidget(b)
        ubtns.addStretch(1)
        ul.addLayout(ubtns)
        v.addWidget(ucard)
        return wrap

    # ------------------------------------------------------------------ Laden & Presets
    def reload(self) -> None:
        presets.seed_all_presets(self.conn)
        self._reload_channels()
        self._reload_presets_ui()
        self._reload_renders()
        self._reload_queue()
        self.history.reload()
        self._validate_live()

    def _reload_channels(self) -> None:
        prev = self.channel_box.currentData()
        self.channels = uploads.list_channels(self.conn)
        self.channel_box.clear()
        if not self.channels:
            self.channel_box.addItem("Kein YouTube-Kanal verbunden", "")
        else:
            for ch in self.channels:
                self.channel_box.addItem(f"{ch['title']}" + (" ★" if ch["is_default"] else ""), ch["channel_id"])
            if prev and self.channel_box.findData(prev) >= 0:
                self.channel_box.setCurrentIndex(self.channel_box.findData(prev))

    def _reload_presets_ui(self) -> None:
        t_items = presets.list_title_presets(self.conn)
        self.title_preset_combo.clear()
        self.title_preset_combo.addItem("Titel-Vorlage wählen…", "")
        for p in t_items:
            self.title_preset_combo.addItem(("★ " if p["favorite"] else "") + p["text"], p["text"])

        clear_layout(self.group_buttons_flow)
        self._group_buttons: dict[int, QPushButton] = {}
        for g in presets.list_hashtag_groups(self.conn):
            b = QPushButton(f"+ {g['name']}")
            b.setObjectName("chipbtn")
            b.setCheckable(True)
            b.setChecked(g["group_id"] in self.selected_group_ids)
            b.setToolTip(f"{g['description']}\n{' '.join(g['tags'][:8])}")
            b.clicked.connect(lambda checked, gid=g["group_id"]: self._toggle_hashtag_group(gid, checked))
            self.group_buttons_flow.addWidget(b)
            self._group_buttons[g["group_id"]] = b

        self.combo_box.clear()
        self.combo_box.addItem("Kombos…", None)
        for c in presets.list_saved_combos(self.conn):
            self.combo_box.addItem(f"{c['name']} ({len(c['hashtags'])})", c["combo_id"])

        self._refresh_hashtag_chips()

        clear_layout(self.kw_presets_flow)
        for kp in presets.list_keyword_presets(self.conn):
            b = QPushButton(f"+ {kp['name']}")
            b.setObjectName("chipbtn")
            b.clicked.connect(lambda _c=False, kws=kp["keywords"]: self._insert_keyword_preset(kws))
            self.kw_presets_flow.addWidget(b)

        self.desc_tpl_box.clear()
        for dt in presets.list_description_templates(self.conn):
            self.desc_tpl_box.addItem(dt["name"], dt["template_id"])

        pi = self.privacy_box.findData(db.get_state(self.conn, "publish_default_privacy", "private"))
        if pi >= 0:
            self.privacy_box.setCurrentIndex(pi)

    def _refresh_hashtag_chips(self) -> None:
        clear_layout(self.indiv_chips_flow)
        items = presets.list_hashtags(self.conn, query=self.tag_search.text().strip(), limit=24)
        active_lower = {h.lower() for h in self.active_hashtags}
        for it in items:
            tag = it["display_tag"] or f"#{it['tag']}"
            b = QPushButton(tag)
            b.setObjectName("chipbtn")
            b.setCheckable(True)
            b.setChecked(tag.lower() in active_lower)
            b.clicked.connect(lambda checked, t=tag: self._toggle_single_hashtag(t, checked))
            self.indiv_chips_flow.addWidget(b)

    def _reload_renders(self) -> None:
        keep_id = self.current_render["render_id"] if self.current_render else None
        self.renders_list = uploads.list_all_renders(
            self.conn, self.cfg, query=self.render_search.text().strip(), upload_filter=self.render_filter.currentData() or ""
        )
        self.render_widget.blockSignals(True)
        self.render_widget.clear()
        sel_row = -1
        for i, r in enumerate(self.renders_list):
            st = {"published": "✓ Online", "scheduled": "⏰ Geplant", "failed": "✗ Fehler", "not_uploaded": "● Bereit"}.get(r["upload_status"], r["upload_status"])
            it = QListWidgetItem(f"{r['effective_title'][:38]}\n{st} · {human_duration(r['duration_sec'])} · {(r['size_bytes'] or 0) / 1_048_576:.1f} MB")
            it.setData(Qt.UserRole, r["render_id"])
            self.render_widget.addItem(it)
            if r["render_id"] == keep_id:
                sel_row = i
        self.render_widget.blockSignals(False)
        if sel_row >= 0:
            self.render_widget.setCurrentRow(sel_row)
        elif self.renders_list and not self.custom_video_path:
            self.render_widget.setCurrentRow(0)
            self._on_render_selected(0)

    def select_render(self, render_id: int) -> None:
        self._switch_mode(0)
        self.custom_video_path = ""
        self.render_search.clear()
        self.render_filter.setCurrentIndex(0)
        self._reload_renders()
        for i, r in enumerate(self.renders_list):
            if r["render_id"] == render_id:
                self.render_widget.setCurrentRow(i)
                self._on_render_selected(i)
                return

    def _on_render_selected(self, row: int) -> None:
        if row < 0 or row >= len(self.renders_list):
            return
        self.custom_video_path = ""
        self.current_render = self.renders_list[row]
        r = self.current_render
        self._load_video_context(
            video_path=r["abs_path"], title=r["effective_title"], overlay_text=r["overlay_text"],
            category=r["effective_category"], style_name=r.get("style_name") or "",
            project_id=r["project_id"], render_id=r["render_id"],
            meta_line=f"{r['width']}×{r['height']} · {human_duration(r['duration_sec'])} · {(r['size_bytes'] or 0) / 1_048_576:.1f} MB",
        )

    def _pick_local_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Video für YouTube Shorts wählen", "", "Videos (*.mp4 *.mov *.mkv *.webm)")
        if not path:
            return
        p = Path(path)
        self.current_render = None
        self.custom_video_path = str(p)
        try:
            meta = assets.probe(p, "background_video")
            ml = f"{meta['width']}×{meta['height']} · {human_duration(meta['duration_sec'])} · {p.stat().st_size / 1_048_576:.1f} MB"
        except Exception:
            ml = f"{p.stat().st_size / 1_048_576:.1f} MB"
        self._load_video_context(
            video_path=str(p), title=p.stem, overlay_text="", category="", style_name="",
            project_id=None, render_id=None, meta_line=ml,
        )

    def _load_video_context(self, *, video_path: str, title: str, overlay_text: str, category: str, style_name: str, project_id, render_id, meta_line: str) -> None:
        self._stop_preview()
        self.current_overlay_text = overlay_text
        self.current_meme_category = category
        self.current_style_name = style_name
        self.vid_title_lbl.setText(title)
        self.vid_meta_lbl.setText(meta_line)
        self.overlay_info_lbl.setText(f"Overlay-Text: „{overlay_text}“" if overlay_text else "")
        self.overlay_info_lbl.setVisible(bool(overlay_text))
        self.use_overlay_tags_btn.setEnabled(bool(overlay_text))
        self.use_overlay_plain_btn.setEnabled(bool(overlay_text))

        vp = Path(video_path)
        if vp.is_file():
            frame = assets.grab_frame(vp, "background_video", at=0.2)
            if frame is not None:
                import cv2
                from PySide6.QtGui import QImage
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                h, w = rgb.shape[:2]
                img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
                self.preview_thumb.setPixmap(QPixmap.fromImage(img).scaled(90, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            if self.media_player is not None:
                self.media_player.setSource(QUrl.fromLocalFile(str(vp)))
        else:
            self.preview_thumb.clear()
            self.preview_thumb.setText("Datei fehlt")

        self._dups = uploads.find_duplicate_uploads(self.conn, file_path=vp if vp.is_file() else None, render_id=render_id, project_id=project_id)
        self._refresh_banner()
        self._auto_build_metadata()

    def _active_video_path(self) -> str:
        return self.custom_video_path or (self.current_render["abs_path"] if self.current_render else "")

    def _toggle_preview_play(self) -> None:
        if not HAVE_MEDIA or self.media_player is None or not self._active_video_path():
            self._open_current_video()
            return
        if self.media_player.playbackState() == QMediaPlayer.PlayingState:
            self._stop_preview()
        else:
            self.preview_thumb.setVisible(False)
            self.video_widget.setVisible(True)
            self.media_player.play()
            self.play_btn.setText("⏸")

    def _stop_preview(self) -> None:
        if HAVE_MEDIA and self.media_player is not None:
            self.media_player.stop()
            if self.video_widget is not None:
                self.video_widget.setVisible(False)
            self.preview_thumb.setVisible(True)
            self.play_btn.setText("▶")

    def _open_current_video(self) -> None:
        vp = self._active_video_path()
        if vp and Path(vp).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(vp))

    # ------------------------------------------------------------------ Metadata Actions
    def _auto_build_metadata(self) -> None:
        pid = self.current_render["project_id"] if self.current_render else None
        pkg = presets.suggest_metadata_for_project(
            self.conn, project_id=pid, overlay_text=self.current_overlay_text, category=self.current_meme_category
        )
        self.current_meme_category = pkg["meme_category"]
        self.selected_group_ids = set(pkg["hashtag_group_ids"])
        for gid, b in getattr(self, "_group_buttons", {}).items():
            b.blockSignals(True)
            b.setChecked(gid in self.selected_group_ids)
            b.blockSignals(False)
        self.active_hashtags = list(pkg["hashtags"])
        self.hashtags_edit.blockSignals(True)
        self.hashtags_edit.setText(" ".join(self.active_hashtags))
        self.hashtags_edit.blockSignals(False)
        self.title_edit.setText(pkg["title"])
        self.yt_tags_edit.setText(", ".join(pkg["tags"]))
        self.desc_edit.setPlainText(pkg["description"])
        self.pinned_edit.setText(pkg["pinned_comment"])
        self._refresh_hashtag_chips()
        self._validate_live()

    def _apply_overlay_title(self, include_hashtags: bool) -> None:
        if self.current_overlay_text:
            tags = self.active_hashtags[:3] if include_hashtags else []
            self.title_edit.setText(validation.build_overlay_title(self.current_overlay_text, tags, include_hashtags=include_hashtags))

    def _select_title_preset(self, text: str, suggested_groups: list[str] | None = None) -> None:
        self.title_edit.setText(text)
        presets.record_title_used(self.conn, text)
        if suggested_groups:
            all_groups = {g["name"]: g for g in presets.list_hashtag_groups(self.conn)}
            gids = [all_groups[n]["group_id"] for n in suggested_groups if n in all_groups]
            if gids:
                self._set_active_hashtags(presets.combine_hashtag_groups(self.conn, gids, self.active_hashtags, max_tags=6))

    def _title_combo_chosen(self, idx: int) -> None:
        txt = self.title_preset_combo.itemData(idx)
        if txt:
            self._select_title_preset(txt)

    def _random_title(self) -> None:
        pick = presets.random_title_preset(self.conn, exclude_text=self.title_edit.text().strip())
        if pick:
            self._select_title_preset(pick["text"], pick.get("suggested_groups"))

    def _toggle_hashtag_group(self, group_id: int, checked: bool) -> None:
        if checked:
            self.selected_group_ids.add(group_id)
            group_tags = presets.combine_hashtag_groups(self.conn, [group_id])
            self._set_active_hashtags(validation.dedupe_hashtags(self.active_hashtags + group_tags[:4]))
        else:
            self.selected_group_ids.discard(group_id)
            group_tags = {h.lower() for h in presets.combine_hashtag_groups(self.conn, [group_id])}
            self._set_active_hashtags([h for h in self.active_hashtags if h.lower() not in group_tags])

    def _toggle_single_hashtag(self, tag: str, checked: bool) -> None:
        merged = validation.dedupe_hashtags(self.active_hashtags + [tag]) if checked else [h for h in self.active_hashtags if h.lower() != tag.lower()]
        self._set_active_hashtags(merged)

    def _set_active_hashtags(self, tags: list[str]) -> None:
        self.active_hashtags = validation.dedupe_hashtags(tags)
        self.hashtags_edit.blockSignals(True)
        self.hashtags_edit.setText(" ".join(self.active_hashtags))
        self.hashtags_edit.blockSignals(False)
        self._refresh_hashtag_chips()
        self._validate_live()

    def _on_hashtags_text_changed(self, txt: str) -> None:
        self.active_hashtags = validation.dedupe_hashtags(txt.replace(",", " ").split())
        self._validate_live()

    def _trim_hashtags(self, n: int) -> None:
        self._set_active_hashtags(self.active_hashtags[:n])

    def _clear_hashtags(self) -> None:
        self.selected_group_ids.clear()
        for b in getattr(self, "_group_buttons", {}).values():
            b.blockSignals(True)
            b.setChecked(False)
            b.blockSignals(False)
        self._set_active_hashtags([])

    def _copy_hashtags(self) -> None:
        QApplication.clipboard().setText(" ".join(self.active_hashtags))
        self.notify.emit(f"{len(self.active_hashtags)} Hashtag(s) kopiert.", "info")

    def _save_combo(self) -> None:
        if not self.active_hashtags:
            return
        name, ok = QInputDialog.getText(self, "Kombo speichern", "Name für diese Hashtag-Kombo:")
        if ok and name.strip():
            presets.save_hashtag_combo(self.conn, name.strip(), self.active_hashtags, validation.parse_tags_input(self.yt_tags_edit.text()))
            self._reload_presets_ui()
            self.notify.emit(f"Kombo „{name.strip()}“ gespeichert.", "ok")

    def _apply_saved_combo(self, idx: int) -> None:
        cid = self.combo_box.itemData(idx)
        if not cid:
            return
        c = next((x for x in presets.list_saved_combos(self.conn) if x["combo_id"] == cid), None)
        if c:
            self._set_active_hashtags(c["hashtags"])
            if c["keywords"]:
                self.yt_tags_edit.setText(", ".join(c["keywords"]))

    def _insert_keyword_preset(self, keywords: list[str]) -> None:
        merged = validation.trim_tags_to_limit(validation.parse_tags_input(self.yt_tags_edit.text()) + keywords, validation.MAX_TAGS_TOTAL_CHARS)
        self.yt_tags_edit.setText(", ".join(merged))

    def _trim_yt_tags(self) -> None:
        self.yt_tags_edit.setText(", ".join(validation.trim_tags_to_limit(validation.parse_tags_input(self.yt_tags_edit.text()))))

    def _apply_desc_template(self) -> None:
        tid = self.desc_tpl_box.currentData()
        t = next((x for x in presets.list_description_templates(self.conn) if x["template_id"] == tid), None)
        if not t:
            return
        self.desc_edit.setPlainText(
            presets.render_description_template(t["body"], hook=self.title_edit.text().strip(), overlay_text=self.current_overlay_text, hashtags=self.active_hashtags)
        )
        if t.get("pinned_comment"):
            self.pinned_edit.setText(t["pinned_comment"])

    def _append_hashtags_to_desc(self) -> None:
        self.desc_edit.setPlainText(validation.append_hashtags_to_description(self.desc_edit.toPlainText(), self.active_hashtags))

    def _schedule_toggled(self, on: bool) -> None:
        self.schedule_dt.setEnabled(on)
        if on:
            self.privacy_box.setCurrentIndex(self.privacy_box.findData("private"))
            self.privacy_box.setEnabled(False)
        else:
            self.privacy_box.setEnabled(True)
        self._validate_live()

    def _pick_thumbnail(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Thumbnail wählen (≤ 2 MB)", "", "Bilder (*.jpg *.jpeg *.png *.gif)")
        if path:
            self.thumb_edit.setText(path)

    # ------------------------------------------------------------------ Validierung & Upload
    def _current_publish_at(self) -> str:
        return validation.format_publish_at(self.schedule_dt.dateTime().toPython()) if self.schedule_chk.isChecked() else ""

    def _validate_live(self) -> validation.ValidationResult:
        vp = self._active_video_path()
        res = validation.validate_upload_package(
            title=self.title_edit.text(), description=self.desc_edit.toPlainText(), tags=self.yt_tags_edit.text(),
            category_id=self.yt_cat_box.currentData() or "23", privacy_status=self.privacy_box.currentData() or "private",
            publish_at=self._current_publish_at(), video_path=vp if vp else None,
            thumbnail_path=self.thumb_edit.text().strip() or None,
            width=self.current_render["width"] if self.current_render else None,
            height=self.current_render["height"] if self.current_render else None,
            duration_sec=self.current_render["duration_sec"] if self.current_render else None,
        )
        self.title_counter.setText(f"{res.title_chars} / {validation.MAX_TITLE_CHARS}")
        self.title_counter.setStyleSheet(
            f"color: {theme.DANGER if res.title_chars > validation.MAX_TITLE_CHARS or res.title_chars == 0 else theme.WARNING if res.title_chars >= validation.WARN_TITLE_CHARS else theme.MUTED};"
        )
        self.desc_counter.setText(f"{res.description_chars} / {validation.MAX_DESCRIPTION_CHARS}")
        self.desc_counter.setStyleSheet(f"color: {theme.DANGER if res.description_chars > validation.MAX_DESCRIPTION_CHARS else theme.MUTED};")
        self.tags_counter.setText(f"{res.tags_chars} / {validation.MAX_TAGS_TOTAL_CHARS} Zeichen ({res.tag_count})")
        self.tags_counter.setStyleSheet(f"color: {theme.DANGER if res.tags_chars > validation.MAX_TAGS_TOTAL_CHARS else theme.MUTED};")
        self.hashtag_counter.setText(f"{res.hashtag_count} / {validation.MAX_HASHTAGS_POLICY}")
        self.hashtag_counter.setStyleSheet(
            f"color: {theme.DANGER if res.hashtag_count > validation.MAX_HASHTAGS_POLICY else theme.WARNING if res.hashtag_count > validation.RECOMMENDED_SHORTS_HASHTAGS else theme.SUCCESS if res.hashtag_count > 0 else theme.MUTED};"
        )
        if not vp:
            self.val_label.setText("Wähle links ein gerendertes Video oder klicke „+ MP4“.")
            self.val_label.setStyleSheet(f"color: {theme.MUTED};")
            self.upload_btn.setEnabled(False)
            self.queue_btn.setEnabled(False)
            return res
        if not res.ok:
            self.val_label.setText("✗ Bitte korrigieren: " + " · ".join(res.errors))
            self.val_label.setStyleSheet(f"color: {theme.DANGER};")
        elif res.warnings:
            self.val_label.setText("✓ Bereit · Hinweis: " + " · ".join(res.warnings))
            self.val_label.setStyleSheet(f"color: {theme.WARNING};")
        else:
            self.val_label.setText("✓ Alle YouTube-Limits geprüft — bereit zum Hochladen!")
            self.val_label.setStyleSheet(f"color: {theme.SUCCESS};")
        busy = self._job is not None
        self.upload_btn.setEnabled(res.ok or busy)
        self.queue_btn.setEnabled(res.ok and not busy)
        return res

    def _refresh_banner(self) -> None:
        if self._dups:
            first = self._dups[0]
            self.banner.set(
                "warn",
                f"Duplikat-Warnung: Video wurde bereits hochgeladen ({first.get('youtube_url') or first['title']}).",
                "Short öffnen" if first.get("youtube_url") else "",
            )
            self._banner_actions = (lambda u=first.get("youtube_url"): u and QDesktopServices.openUrl(QUrl(u)), None)
        elif not self.channels and self.uploader_fn is None:
            self.banner.set("info", "Verbinde zuerst deinen YouTube-Kanal in den Einstellungen für direkten Upload.", "YouTube verbinden")
            self._banner_actions = (self.open_settings.emit, None)
        else:
            self.banner.setVisible(False)

    def _banner_do(self, idx: int) -> None:
        if self._banner_actions[idx]:
            self._banner_actions[idx]()

    def _build_upload_record(self, status: str = "queued") -> int | None:
        res = self._validate_live()
        if not res.ok:
            QMessageBox.warning(self, "Validierung", "\n".join(res.errors))
            return None
        ch_id = self.channel_box.currentData() or ""
        if not ch_id and self.uploader_fn is None:
            if QMessageBox.question(self, "Kein Kanal verbunden", "YouTube-Kanal jetzt in den Einstellungen verbinden?") == QMessageBox.Yes:
                self.open_settings.emit()
            return None
        if self._dups:
            first = self._dups[0]
            if QMessageBox.question(self, "Duplikat erkannt", f"Dieses Video wurde bereits hochgeladen:\n{first['title']}\n\nTrotzdem erneut hochladen?") != QMessageBox.Yes:
                return None

        presets.record_hashtags_used(self.conn, self.active_hashtags, list(self.selected_group_ids))
        presets.record_title_used(self.conn, self.title_edit.text().strip())
        return uploads.create_upload(
            self.conn, file_path=self._active_video_path(), title=self.title_edit.text().strip(),
            description=self.desc_edit.toPlainText(), hashtags=self.active_hashtags,
            tags=validation.parse_tags_input(self.yt_tags_edit.text()), category_id=self.yt_cat_box.currentData() or "23",
            meme_category=self.current_meme_category, style_name=self.current_style_name,
            privacy_status=self.privacy_box.currentData() or "private", publish_at=self._current_publish_at(),
            thumbnail_path=self.thumb_edit.text().strip(), pinned_comment=self.pinned_edit.text().strip(),
            channel_id=ch_id, channel_title=self.channel_box.currentText() if ch_id else "",
            render_id=self.current_render["render_id"] if self.current_render else None,
            project_id=self.current_render["project_id"] if self.current_render else None, status=status,
        )

    def _add_to_queue(self) -> None:
        if self._build_upload_record("queued") is not None:
            self._reload_queue()
            self.queue_fold.set_expanded(True)
            self.notify.emit("Zur Warteschlange hinzugefügt.", "ok")
            self.uploads_changed.emit()

    def _upload_now_clicked(self) -> None:
        if self._job is not None:
            self._cancel.set()
            self.status_lbl.setText("Upload wird abgebrochen…")
            return
        uid = self._build_upload_record("queued")
        if uid is not None:
            self._reload_queue()
            self._start_upload_job(uid)

    def _start_upload_job(self, upload_id: int) -> None:
        row = uploads.get_upload(self.conn, upload_id)
        if row is None:
            return
        uploads.update_upload_state(self.conn, upload_id, status="uploading", progress=0.0, error_message="", inc_attempts=True)
        self._cancel = threading.Event()
        self._job = _UploadJob(self.cfg, row, self._cancel, uploader_fn=self.uploader_fn)
        self._job.sig.progress.connect(self._on_upload_progress)
        self._job.sig.done.connect(self._on_upload_done)
        self.upload_btn.setText("Abbrechen")
        self.queue_btn.setEnabled(False)
        self.retry_btn.setVisible(False)
        self.open_published_btn.setVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.status_lbl.setText(f"Starte Upload: {row['title'][:48]}…")
        self.status_lbl.setVisible(True)
        self._reload_queue()
        self.pool.start(self._job)

    def _on_upload_progress(self, upload_id: int, done: int, total: int, msg: str) -> None:
        pct = int(100 * done / max(1, total))
        self.progress.setValue(pct)
        self.progress.setFormat(f"{pct} %")
        self.status_lbl.setText(msg)
        uploads.update_upload_state(self.conn, upload_id, progress=pct / 100.0)

    def _on_upload_done(self, upload_id: int, res, error: str) -> None:
        self._job = None
        self.upload_btn.setText("Auf YouTube Shorts hochladen")
        self.progress.setVisible(False)
        if error == "cancelled":
            uploads.update_upload_state(self.conn, upload_id, status="cancelled", error_message="Abgebrochen")
            self.status_lbl.setText("Upload abgebrochen.")
            self._queue_running = False
            self.notify.emit("Upload abgebrochen.", "warn")
        elif error:
            uploads.update_upload_state(self.conn, upload_id, status="failed", error_message=error)
            self._last_failed_upload_id = upload_id
            self.retry_btn.setVisible(True)
            self.status_lbl.setText(f"Fehler: {error}")
            self.notify.emit(f"Upload fehlgeschlagen: {error}", "error")
        else:
            st = res.get("status", "published")
            url = res.get("url", "")
            uploads.update_upload_state(
                self.conn, upload_id, status=st, progress=1.0, youtube_video_id=res.get("video_id", ""),
                youtube_url=url, error_message="", uploaded=True,
            )
            self._last_published_url = url
            self._last_failed_upload_id = None
            self.open_published_btn.setVisible(bool(url))
            self.status_lbl.setText(f"✓ Online auf YouTube Shorts: {url}")
            self.notify.emit(f"Veröffentlicht: {url}", "ok")

        self._reload_queue()
        self._reload_renders()
        self.history.reload()
        self._validate_live()
        self.uploads_changed.emit()

        if self._queue_running and error != "cancelled":
            self._run_next_queued()

    def _retry_last_failed(self) -> None:
        if self._last_failed_upload_id and self._job is None:
            self._start_upload_job(self._last_failed_upload_id)

    def _reload_queue(self) -> None:
        self.queue_list.clear()
        rows = [u for u in uploads.list_uploads(self.conn) if u["status"] in ("queued", "uploading", "failed")]
        for u in rows:
            icon = {"queued": "⋯", "uploading": "⬆", "failed": "✗"}.get(u["status"], "•")
            it = QListWidgetItem(f"{icon} {u['title'][:34]}")
            it.setData(Qt.UserRole, u["upload_id"])
            self.queue_list.addItem(it)
        self.run_queue_btn.setEnabled(any(u["status"] == "queued" for u in rows) and self._job is None)

    def _start_batch_queue(self) -> None:
        if self._job is None:
            self._queue_running = True
            self._run_next_queued()

    def _run_next_queued(self) -> None:
        queued = uploads.list_uploads(self.conn, status="queued")
        if not queued:
            self._queue_running = False
            return
        self._start_upload_job(queued[-1]["upload_id"])

    def _retry_selected_queue(self) -> None:
        it = self.queue_list.currentItem()
        if it and self._job is None:
            self._start_upload_job(it.data(Qt.UserRole))

    def _remove_selected_queue(self) -> None:
        it = self.queue_list.currentItem()
        if it and self._job is None:
            uploads.delete_upload(self.conn, it.data(Qt.UserRole))
            self._reload_queue()
            self.uploads_changed.emit()

    def deactivate(self) -> None:
        self._stop_preview()

    def shutdown(self) -> None:
        self._stop_preview()
        self._cancel.set()
        self.history.shutdown()
        self.pool.waitForDone(5000)
