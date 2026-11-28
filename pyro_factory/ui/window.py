"""The review window: ranked list on the left, video + everything the engine knows on the right, one key per label."""

from __future__ import annotations

import logging
import signal

from PySide6.QtCore import QSettings, QSize, QThreadPool, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QStackedWidget, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QMainWindow,
                               QProgressBar, QPushButton, QScrollArea, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from pyro_factory.library import assets, projects
from pyro_factory.publish import references as pub_references, uploads as pub_uploads
from pyro_factory.review import learning
from pyro_factory.review.labels import set_label
from pyro_factory.review.results import build_results, write_results
from pyro_factory.ui import icons, theme
from pyro_factory.ui.components import Disclosure, EmptyState, PageHeader, Toast, button, card as _card, heading as _heading
from pyro_factory.ui.data import SORTS, STATUS_FILTERS, VERDICT_FILTERS, counts, headline, human, is_likely, select
from pyro_factory.ui import discover
from pyro_factory.ui.composition import CompositionPage
from pyro_factory.ui.library_view import LibraryPage
from pyro_factory.ui.player import PlayerPane, VideoCache
from pyro_factory.ui.publish_page import PublishPage
from pyro_factory.ui.research import ResearchPage
from pyro_factory.ui.settings_page import SettingsPage
from pyro_factory.ui.widgets import (FlowLayout, ScoreBreakdown, Timeline, VideoDelegate, VideoModel, chip, clear_layout, pill)

log = logging.getLogger("pyro_factory")
ACTIONS = [("meme", "Meme", "M"), ("not_meme", "Not meme", "N"), ("footage", "Footage", "F"), ("unsure", "Unsure", "U")]


def _text(obj: str = "") -> QLabel:
    t = QLabel()
    t.setWordWrap(True)
    t.setTextInteractionFlags(Qt.TextSelectableByMouse)
    if obj:
        t.setObjectName(obj)
    return t


class DetailPane(QScrollArea):
    """Everything about one video, top to bottom: verdict, the text, the joke, labels, score reasons, timeline, AI notes."""

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setMaximumWidth(980)                               # lines stay readable on a very wide screen
        self.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 10, 0)
        col.setSpacing(10)

        head, hl = _card()
        top = QHBoxLayout()
        self.score = QLabel()
        self.score.setObjectName("score")
        self.score.setFixedWidth(92)
        mid = QVBoxLayout()
        self.badges = QHBoxLayout()
        self.badges.setSpacing(6)
        self.sub = QLabel()
        self.sub.setObjectName("muted")
        self.creator = QPushButton()
        self.creator.setObjectName("link")
        self.stats = QLabel()
        self.stats.setObjectName("muted")
        self.open = QPushButton("Open on TikTok ↗")
        self.open.setObjectName("link")
        self.save_ref_btn = QPushButton("★ Save Reference")
        self.save_ref_btn.setObjectName("link")
        self.save_ref_btn.setToolTip("Save this video to your Meme Reference Library for inspiration")
        self.meta = FlowLayout(spacing=14)                      # wraps in a narrow window instead of widening the pane
        for w in (self.creator, self.stats, self.open, self.save_ref_btn):
            self.meta.addWidget(w)
        mid.addLayout(self.badges)
        mid.addWidget(self.sub)
        mid.addLayout(self.meta)
        top.addWidget(self.score, 0, Qt.AlignTop)
        top.addLayout(mid, 1)
        hl.addLayout(top)
        self.warn = FlowLayout()
        hl.addLayout(self.warn)
        col.addWidget(head)

        said, sl = _card()
        sl.addWidget(_heading("What the video says"))
        self.said = _text("quote")
        sl.addWidget(self.said)
        self.caption = _text("hint")
        sl.addWidget(self.caption)
        sl.addWidget(_heading("The joke"))
        self.joke = _text()
        sl.addWidget(self.joke)
        self.desc = _text("muted")
        sl.addWidget(self.desc)
        self.chips = FlowLayout()
        sl.addLayout(self.chips)
        col.addWidget(said)

        why, wl = _card()
        wl.addWidget(_heading("Why this score"))
        self.breakdown = ScoreBreakdown()
        wl.addWidget(self.breakdown)
        self.caps = QLabel()
        self.caps.setObjectName("muted")
        self.caps.setWordWrap(True)
        wl.addWidget(self.caps)
        col.addWidget(why)

        tl, tll = _card()
        tll.addWidget(_heading("Overlay text over time  (click to jump)"))
        self.timeline = Timeline()
        tll.addWidget(self.timeline)
        col.addWidget(tl)

        ai, al = _card()
        self.notes = _text("muted")
        al.addWidget(Disclosure("AI & pipeline notes", self.notes))     # secondary: closed until asked for
        col.addWidget(ai)
        col.addStretch(1)
        self.rec = None
        self.open.clicked.connect(lambda: self.rec and QDesktopServices.openUrl(QUrl(self.rec["url"])))
        self.creator.clicked.connect(lambda: self.rec and QDesktopServices.openUrl(QUrl(f"https://www.tiktok.com/@{self.rec['creator']}")))

    def show_record(self, v: dict | None) -> None:
        self.rec = v
        self.widget().setVisible(v is not None)
        if v is None:
            return
        col = theme.VERDICT[v["auto_verdict"]]
        self.score.setText(f"{v['score']:.0f}")
        self.score.setStyleSheet(f"color: {col};")
        clear_layout(self.badges)
        self.badges.addWidget(pill(theme.VERDICT_TEXT[v["auto_verdict"]], col))
        if v["class"]:
            self.badges.addWidget(chip(v["class"]))
        self.badges.addStretch(1)
        self.sub.setText(f"confidence {v['confidence']:.0%}  ·  {v['platform']}" + ("  ·  new this run" if v["new_this_run"] else ""))
        self.creator.setText(f"@{v['creator']}")
        self.stats.setText(f"♥ {human(v['likes'])}    ▶ {human(v['views'])}    {v['upload_date']}")
        clear_layout(self.warn)
        if v["possible_reuploads"]:
            self.warn.addWidget(chip(f"possible re-upload of {', '.join(v['possible_reuploads'][:2])}", "warn"))
        if v["error"]:
            self.warn.addWidget(chip(f"error: {v['error'][:90]}", "warn"))
        self.said.setText("\n".join(f"“{' '.join(t.split())}”" for t in v["on_screen_text_ai"]) or f"“{headline(v)}”")
        self.caption.setText("caption: " + v["caption"] if v["caption"] else "")
        self.caption.setVisible(bool(v["caption"]))
        self.joke.setText(v["joke"] if v["joke"] and v["joke"] != "n/a" else "—")
        self.desc.setText(v["description"])
        self.desc.setVisible(bool(v["description"]))
        clear_layout(self.chips)
        for kind, items in (("category", v["categories"]), ("format", v["formats"]), ("humor", v["humor_mechanisms"])):
            for x in items:
                self.chips.addWidget(chip(x, kind))
        for ref in v["references_unverified"][:2]:
            self.chips.addWidget(chip(ref[:70], "warn", "AI guess, not verified"))
        self.breakdown.show_components(v["components"])
        self.caps.setText(("Capped: " + ", ".join(v["caps"])) if v["caps"] else "")
        self.caps.setVisible(bool(v["caps"]))
        self.timeline.set_rows(v["overlay"], v["on_screen_text"])
        tri = v["ai"].get("triage") or {}
        lines = []
        if tri:
            lines.append(f"Triage: {tri.get('verdict')} ({(tri.get('confidence') or 0):.0%}) — {tri.get('reason', '')}")
        lines.append(f"Analysis: {v['ai'].get('status') or 'none'}  ·  {v['ai'].get('model') or '—'}  ·  ${v['ai'].get('cost_usd', 0):.5f}")
        lines.append("Found via: " + (", ".join(v["discovery_paths"]) or "—"))
        self.notes.setText("\n".join(lines))
        self.verticalScrollBar().setValue(0)


class ReviewWindow(QMainWindow):
    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        self.settings = QSettings("pyro-factory", "review")
        self.setWindowTitle("Pyro Factory")
        self.cache = VideoCache(cfg)
        assets.recover(conn, cfg)                           # half-finished imports/downloads of an earlier crash
        self.videos: list[dict] = []
        self.current: dict | None = None
        self.job: discover.DiscoverJob | None = None        # a running "find new memes"
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)
        self.auto_discover = False                          # run() switches this on from the config; tests never search the web

        root = QWidget()                                    # the review page
        root.setObjectName("root")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        outer.addLayout(self._toolbar())

        split = QSplitter()
        split.setChildrenCollapsible(False)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 6, 0)
        self.model = VideoModel()
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setItemDelegate(VideoDelegate())
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        for w, stretch in ((self.status, 4), (self.sort, 4), (self.minscore, 3)):
            controls.addWidget(w, stretch)
        ll.addLayout(controls)
        ll.addWidget(self.list, 1)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        rl.setSpacing(10)
        mid = QHBoxLayout()
        mid.setSpacing(14)
        self.player = PlayerPane(self.cache, muted=self.settings.value("muted", False, type=bool))
        self.player.setFixedWidth(310)
        self.detail = DetailPane()
        mid.addWidget(self.player)
        mid.addWidget(self.detail, 1)
        rl.addLayout(mid, 1)
        rl.addLayout(self._action_bar())
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([380, 960])
        self.body = QStackedWidget()                        # the workspace, or one clear message when there is nothing to show
        self.body.addWidget(split)
        self.empty = EmptyState()
        self.empty.primary.connect(lambda: self._empty_do(0))
        self.empty.secondary.connect(lambda: self._empty_do(1))
        self._empty_actions: tuple = (None, None)
        self.body.addWidget(self.empty)
        outer.addWidget(self.body, 1)

        self._build_shell(root)
        self.detail.timeline.seek.connect(self.player.seek)
        self.detail.save_ref_btn.clicked.connect(self._save_current_as_reference)
        self.player.position.connect(self.detail.timeline.highlight)
        self.list.selectionModel().currentChanged.connect(lambda cur, _prev: self._select(cur.row()))
        self._shortcuts()
        self._accessibility()
        self._page_hint(0)
        self.list.setFocus()                                    # the keyboard starts in the list, not on the first button
        self.reload()
        geo = self.settings.value("geometry")
        self.restoreGeometry(geo) if geo else self.resize(1400, 860)
        self.setMinimumSize(1180, 680)

    # ------------------------------------------------------------ pages
    PAGES = [("Review", "review", "Judge what the engine found. Every label teaches the ranking."),
             ("Research", "research", "Original-Templates finden oder Pyro-Meme-Referenzen speichern."),
             ("Compose", "compose", "Text, Stil, Hintergrund und Musik kombinieren und als 9:16 Short rendern."),
             ("Library", "library", "Alle Templates, Hintergründe, Musik und fertigen Videos."),
             ("Publish", "upload", "Fertigen Short auswählen, Titel & Hashtags mit 1 Klick wählen und direkt auf YouTube hochladen."),
             ("Settings", "settings", "YouTube-Konto (OAuth 2.0) verbinden und deutsche Hashtag-, Titel- & Stil-Vorlagen verwalten.")]
    HINTS = ["M meme  ·  N not meme  ·  F footage  ·  U unsure  ·  J / K or ↑ / ↓ move  ·  Space play  ·  / search  ·  F5 reload",
             "Klicke auf einen Treffer für Vorschau  ·  ✓ Correct bestätigt  ·  Tab „Meme References“ für Inspiration",
             "Ziehen = verschieben  ·  Mausrad = Größe  ·  Alt = frei  ·  Ctrl+Z / Ctrl+Y  ·  Publish Short → direkt hochladen",
             "Doppelklick auf ein gerendertes Video öffnet es direkt im Publishing Center",
             "1. Video wählen  ·  2. Titel & Hashtags (1 Klick)  ·  3. Auf YouTube Shorts hochladen  ·  Tab „Verlauf & Statistik“",
             "client_secret.json importieren  ·  YouTube-Kanal verbinden  ·  Tab „Vorlagen & Stile“ für deutsche Presets"]

    def _build_shell(self, review_page: QWidget) -> None:
        """Navigation rail on the left (the workflow: Review → Research → Compose, then the Library), one page header, the page."""
        shell = QWidget()
        shell.setObjectName("root")
        row = QHBoxLayout(shell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.side = side = QFrame()
        side.setObjectName("sidebar")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 16, 10, 12)
        sl.setSpacing(4)
        mark = QLabel()                                          # a small firework burst: the only ornament in the window
        mark.setPixmap(icons.pixmap("spark", theme.ACCENT, 26))
        mark.setFixedSize(26, 26)
        self.brand = QLabel("Pyro Factory")
        self.brand.setObjectName("brand")
        self.tagline = QLabel("German pyro memes")
        self.tagline.setObjectName("hint")
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(mark, 0, Qt.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(self.brand)
        names.addWidget(self.tagline)
        head.addLayout(names)
        head.addStretch(1)
        self.brand_box = head
        sl.addLayout(head)
        sl.addSpacing(18)
        self.nav = QButtonGroup(self)
        self.nav_badges: list[QLabel] = []
        for i, (name, icon, _sub) in enumerate(self.PAGES):
            if i in (3, 4):
                sl.addSpacing(10)
            b = QPushButton("  " + name)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setIcon(icons.icon(icon, theme.MUTED, theme.ACCENT))
            b.setIconSize(QSize(18, 18))
            b.setToolTip(f"{name}  (Ctrl+{i + 1})")
            b.setFocusPolicy(Qt.TabFocus)                      # reachable with Tab (visible ring); a mouse click leaves no ring behind
            bl = QHBoxLayout(b)
            bl.setContentsMargins(0, 0, 10, 0)
            badge = QLabel()
            badge.setObjectName("navbadge")
            badge.setVisible(False)
            bl.addStretch(1)
            bl.addWidget(badge)
            self.nav.addButton(b, i)
            self.nav_badges.append(badge)
            sl.addWidget(b)
        sl.addStretch(1)
        self.collapse_btn = button("", "ghost", tip="Collapse or expand the navigation", icon="chevrons")
        self.collapse_btn.setFocusPolicy(Qt.TabFocus)
        self.collapse_btn.setAccessibleName("Collapse or expand the navigation")
        self.collapse_btn.clicked.connect(self._toggle_sidebar)
        sl.addWidget(self.collapse_btn)
        row.addWidget(side)

        content = QWidget()
        content.setObjectName("root")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 16, 20, 10)
        lay.setSpacing(12)
        self.header = PageHeader(*self.PAGES[0][::2])
        self.review_actions = QWidget()                      # only the Review page has these
        ra = QHBoxLayout(self.review_actions)
        ra.setContentsMargins(0, 0, 0, 0)
        ra.setSpacing(10)
        for w in (self.progress_text, self.progress, self.find_btn):
            ra.addWidget(w)
        self.header.actions.addWidget(self.review_actions)
        lay.addWidget(self.header)
        self.stack = QStackedWidget()
        self.research = ResearchPage(self.conn, self.cfg, self.cache)
        self.composition = CompositionPage(self.conn, self.cfg)
        self.library = LibraryPage(self.conn, self.cfg)
        self.publish = PublishPage(self.conn, self.cfg)
        self.settings_page = SettingsPage(self.conn, self.cfg)
        self.history = self.publish.history
        self.presets = self.settings_page.presets_page
        for page in (review_page, self.research, self.composition, self.library, self.publish, self.settings_page):
            self.stack.addWidget(page)
        lay.addWidget(self.stack, 1)
        row.addWidget(content, 1)
        self.setCentralWidget(shell)

        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.statusBar().addWidget(self.hint, 1)             # transient messages (showMessage) replace it while they are shown
        self.statusBar().addPermanentWidget(self.job_label)  # a running search is visible on every page, in either navigation width
        self.toast = Toast(shell)
        self.nav.idClicked.connect(self.goto)
        self.research.open_composition.connect(self.open_composition)
        self.research.references_view.create_meme_from_ref.connect(self._create_from_reference)
        self.research.references_view.notify.connect(self.notify)
        self.composition.lookup = lambda meme_id: next((v for v in self.videos if v["id"] == meme_id), None)
        self.composition.new_meme_search.connect(self._new_meme_search)
        self.composition.publish_render.connect(self.open_publish)
        self.composition.changed.connect(self._on_composition_changed)
        self.research.changed.connect(self.library.reload)
        self.library.open_research.connect(lambda: self.goto(1))
        self.library.open_publish.connect(self.open_publish)
        self.research.open_review.connect(lambda: self.goto(0))
        self.composition.open_research.connect(lambda: self.goto(1))
        self.publish.open_settings.connect(lambda: self.goto(5))
        self.publish.open_compose.connect(lambda: self.goto(2))
        self.publish.uploads_changed.connect(self._on_uploads_changed)
        self.publish.notify.connect(self.notify)
        self.settings_page.channels_changed.connect(self.publish.reload)
        self.settings_page.presets_changed.connect(self._on_presets_changed)
        self.settings_page.notify.connect(self.notify)
        self._page = 0
        self._compose_from: str | None = None
        self.sidebar_pref = self.settings.value("sidebar", "auto")           # auto | expanded | collapsed
        self._compact: bool | None = None
        self._apply_sidebar()

    def _want_compact(self) -> bool:
        return {"collapsed": True, "expanded": False}.get(self.sidebar_pref, self.width() < 1500)

    def _apply_sidebar(self) -> None:
        """Wide window: icons and names. Narrower window (a laptop): icons only, so the pages keep their room."""
        compact = self._want_compact()
        if compact == self._compact:
            return
        self._compact = compact
        self.side.setFixedWidth(64 if compact else 200)
        for w in (self.brand, self.tagline):
            w.setVisible(not compact)
        for i, b in enumerate(self.nav.buttons()):
            b.setText("" if compact else "  " + self.PAGES[i][0])
            b.setProperty("compact", compact)
            b.style().unpolish(b)
            b.style().polish(b)
        for badge in self.nav_badges:
            badge.setVisible(not compact and bool(badge.text()))

    def _toggle_sidebar(self) -> None:
        self.sidebar_pref = "expanded" if self._compact else "collapsed"
        self.settings.setValue("sidebar", self.sidebar_pref)
        self._apply_sidebar()

    def notify(self, text: str, kind: str = "info", ms: int = 7000) -> None:
        """Feedback for something that finished: a floating message (and the status line, for the keyboard-only user)."""
        self.statusBar().showMessage(text, ms)
        self.toast.show_message(text, kind, ms)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if hasattr(self, "side") and self.sidebar_pref == "auto":
            self._apply_sidebar()
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.place()

    def _page_hint(self, index: int) -> None:
        self.hint.setText(self.HINTS[index])
        self.header.title.setText(self.PAGES[index][0])
        self.header.subtitle.setText(self.PAGES[index][2])
        self.review_actions.setVisible(index == 0)

    def _update_badges(self) -> None:
        todo = sum(1 for v in self.videos if is_likely(v) and not v["review"]["label"])
        self.nav_badges[0].setText(str(todo))
        self.nav_badges[0].setVisible(todo > 0 and not self._compact)
        self.nav.button(0).setToolTip(f"Review  (Ctrl+1)" + (f" — {todo} to review" if todo else ""))
        if len(self.nav_badges) > 4:
            ready_pub = pub_uploads.unuploaded_render_count(self.conn)
            self.nav_badges[4].setText(str(ready_pub) if ready_pub else "")
            self.nav_badges[4].setVisible(ready_pub > 0 and not self._compact)
            self.nav.button(4).setToolTip("Publish  (Ctrl+5)" + (f" — {ready_pub} ready to upload" if ready_pub else ""))

    def _enter_composition(self) -> None:
        """Compose opened from the navigation: the meme just picked in Research, else the one already open, else the latest one."""
        picked = self.research.meme["id"] if self.research.meme else None
        if picked and picked != self._compose_from:
            self._compose_from = picked
            target = self.research.meme
        else:
            target = self.composition.meme or self.composition.latest()
        self.composition.reload_libraries()
        self.composition.set_meme(target)

    def goto(self, index: int, load: bool = True) -> None:
        """Leave the current page (stop its media), enter the new one (refresh from the database)."""
        if index == self._page:
            return
        if self._page == 0:
            self.player.shutdown()
        elif self._page == 1:
            self.research.deactivate()
        elif self._page == 2:
            self.composition.deactivate()
        elif self._page == 4:
            self.publish.deactivate()
        self._page = index
        self.stack.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        self._page_hint(index)
        if index == 0:
            self.player.show_record(self.current)
        elif index == 1:
            self.research.set_videos(self.videos)
        elif index == 2 and load:
            self._enter_composition()
        elif index == 3:
            self.library.reload()
        elif index == 4 and load:
            self.publish.reload()
        elif index == 5:
            self.settings_page.reload()

    def open_composition(self, meme_id: str) -> None:
        self.research.deactivate()
        self._page = 1
        self._compose_from = meme_id
        self.goto(2, load=False)
        self.composition.set_meme(self.composition.record(meme_id))

    def open_publish(self, render_id: int) -> None:
        """Jump straight to the Publishing Center with the selected rendered Short preloaded."""
        self.goto(4, load=False)
        self.publish.reload()
        self.publish.select_render(render_id)

    def _create_from_reference(self, ref_id: int) -> None:
        _pid, meme_id = pub_references.create_project_from_reference(self.conn, ref_id)
        self.notify("Created new original meme project from reference — pick a template to start!", "ok")
        self._new_meme_search(meme_id)

    def _on_composition_changed(self) -> None:
        self.library.reload()
        self._update_badges()

    def _on_uploads_changed(self) -> None:
        self.history.reload()
        self.library.reload()
        self._update_badges()

    def _on_presets_changed(self) -> None:
        self.publish.reload()
        self.composition.refresh_styles()

    def _new_meme_search(self, meme_id: str) -> None:
        """A new own meme that still needs a template: the Research search (without a Pyro meme to copy) is where it is found."""
        self.goto(1)
        self.research.select_meme(meme_id)

    # ------------------------------------------------------------ layout
    def _toolbar(self) -> QHBoxLayout:
        """The filter row of the Review page. The page's own actions (progress, find new memes) live in the page header."""
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search text, joke, creator…   ( / )")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(200)
        self.seg = QButtonGroup(self)
        self.seg.setExclusive(True)
        self.segbox = segbox = QHBoxLayout()
        segbox.setSpacing(0)
        for i, (key, text) in enumerate(VERDICT_FILTERS):
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setProperty("key", key)
            b.setProperty("pos", "first" if i == 0 else "last" if i == len(VERDICT_FILTERS) - 1 else "mid")
            b.setFocusPolicy(Qt.TabFocus)
            b.setChecked(key == "likely")
            self.seg.addButton(b)
            segbox.addWidget(b)
        bar.addLayout(segbox)
        bar.addStretch(1)
        bar.addWidget(self.search)
        self.status = QComboBox()
        for key, text in STATUS_FILTERS:
            self.status.addItem(text, key)
        self.status.setToolTip("Which videos: still to review, already labelled, or everything")
        self.sort = QComboBox()
        for key, text in SORTS:
            self.sort.addItem("Sort: " + text, key)
        self.minscore = QSpinBox()
        self.minscore.setRange(0, 100)
        self.minscore.setPrefix("Score ≥ ")
        self.minscore.setToolTip("Hide videos below this score")
        for w, width in ((self.status, 96), (self.sort, 96), (self.minscore, 90)):
            w.setMinimumWidth(width)

        self.find_btn = button("Find new memes", "primary", tip="Search TikTok for new videos (monitored creators, keywords, hashtags), "
                               "then analyse what was found. Same as: python main.py discover")
        self.find_btn.clicked.connect(self.toggle_discovery)
        self.reload_btn = button("", "ghost", tip="Reload from the database (F5)", icon="refresh")
        self.reload_btn.clicked.connect(self.reload)
        self.progress_text = QLabel()
        self.progress_text.setObjectName("muted")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(110)
        self.progress.setTextVisible(False)
        self.job_label = QLabel()
        self.job_label.setObjectName("hint")
        self.search.textChanged.connect(self.refilter)
        self.seg.buttonClicked.connect(lambda _b: self.refilter())
        self.status.currentIndexChanged.connect(self.refilter)
        self.sort.currentIndexChanged.connect(self.refilter)
        self.minscore.valueChanged.connect(self.refilter)
        return bar

    def _action_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.act: dict[str, QPushButton] = {}
        for key, text, k in ACTIONS:
            b = QPushButton(f"{text}   {k}")
            b.setCheckable(True)
            c = theme.LABEL[key]
            b.setStyleSheet(f"QPushButton {{ border-color: {c}66; font-weight: 600; padding: 9px 18px; }} QPushButton:hover {{ background: {c}22; border-color: {c}; }} "
                            f"QPushButton:checked {{ background: {c}; color: {theme.ON_ACCENT}; border-color: {c}; }}")
            b.setToolTip(f"Label this video “{text}” ({k}) and go to the next one")
            b.clicked.connect(lambda _c=False, key=key: self.label(key))
            bar.addWidget(b)
            self.act[key] = b
        self.note = QLineEdit()
        self.note.setPlaceholderText("Optional note for the next label (saved with it)…")
        bar.addWidget(self.note, 1)
        self.research_btn = button("Research this meme →", tip="Find the original template behind this meme")   # only for what you called a meme
        self.research_btn.setVisible(False)
        self.research_btn.clicked.connect(self._research_current)
        bar.addWidget(self.research_btn)
        for icon, step, tip in (("◀", -1, "Previous video (K)"), ("▶", 1, "Next video (J)")):
            b = QPushButton(icon)
            b.setObjectName("icon")
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, s=step: self.move(s))
            bar.addWidget(b)
        return bar

    def _accessibility(self) -> None:
        """Names for what has no visible text, and a tab order that follows the picture (tabs → search → list controls → list → labels)."""
        self.status.setAccessibleName("Which videos to show")
        self.sort.setAccessibleName("Sort order")
        self.minscore.setAccessibleName("Minimum score")
        self.list.setAccessibleName("Videos")
        for i, b in enumerate(self.nav.buttons()):
            b.setAccessibleName(self.PAGES[i][0])
        for b in self.findChildren(QPushButton):
            if not b.text().strip() and not b.accessibleName():
                b.setAccessibleName(b.toolTip() or "Button")
        for e in self.findChildren(QLineEdit):
            if not e.accessibleName() and e.placeholderText():
                e.setAccessibleName(e.placeholderText().split("…")[0].strip())
        chain = [*self.seg.buttons(), self.search, self.status, self.sort, self.minscore, self.list, self.player.play, self.player.mute,
                 *self.act.values(), self.note, self.research_btn]
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def _shortcuts(self) -> None:
        def bind(key, fn):
            QShortcut(QKeySequence(key), self, activated=fn)
        for key, _t, k in ACTIONS:
            bind(k, lambda key=key: self.label(key))
        for k, s in (("J", 1), ("Down", 1), ("K", -1), ("Up", -1)):
            bind(k, lambda s=s: self.move(s))
        for i in range(len(self.PAGES)):
            bind(f"Ctrl+{i + 1}", lambda i=i: self.goto(i))
        bind("Space", lambda: self._page == 0 and self.player.toggle())
        bind("/", lambda: self._page == 0 and self.search.setFocus())
        bind("F5", self.reload)
        bind("Escape", self.list.setFocus)

    # ------------------------------------------------------------ data
    def reload(self) -> None:
        keep = self.current["id"] if self.current else None
        self.videos = build_results(self.conn, self.cfg)["videos"]
        self.refilter(keep=keep)

    def _update_counts(self) -> None:
        """The numbers on the verdict tabs follow the other filters (status, search, minimum score)."""
        n = counts(self.videos, self.status.currentData(), self.search.text().strip(), self.minscore.value())
        for b in self.seg.buttons():
            key = b.property("key")
            b.setText(f"{dict(VERDICT_FILTERS)[key]} {n[key]}")
            b.setMinimumWidth(0)
            b.setMinimumWidth(b.sizeHint().width())                 # as wide as its text needs, so no tab is ever clipped
        self.segbox.invalidate()                                    # tab widths follow their new counts

    def refilter(self, *_a, keep: str | None = None) -> None:
        keep = keep or (self.current["id"] if self.current else None)
        self._update_counts()
        verdict = self.seg.checkedButton().property("key")
        rows = select(self.videos, verdict, self.status.currentData(), self.search.text().strip(), self.minscore.value(), self.sort.currentData())
        self.model.set_rows(rows)
        self.body.setCurrentIndex(0 if rows else 1)
        if not rows:
            self._set_empty(verdict)
        self._progress()
        self._update_badges()
        ids = [v["id"] for v in rows]
        row = ids.index(keep) if keep in ids else 0
        if rows:
            self.list.setCurrentIndex(self.model.index(row))
        else:
            self._select(-1)

    def _progress(self) -> None:
        done = sum(1 for v in self.videos if v["review"]["label"])
        self.progress_text.setText(f"{done} / {len(self.videos)} labelled  ")
        self.progress.setRange(0, max(1, len(self.videos)))
        self.progress.setValue(done)

    # ------------------------------------------------------------ selection and labels
    def _select(self, row: int) -> None:
        v = self.model.rows[row] if 0 <= row < len(self.model.rows) else None
        self.current = v
        self.detail.show_record(v)
        self.player.show_record(v)
        self.note.clear()
        self._mark(v["review"]["label"] if v else "")
        if v:
            self.cache.trim({v["id"]})
            for nxt in self.model.rows[row + 1:row + 3]:
                self.player.prefetch(nxt)

    def _mark(self, label: str) -> None:
        for key, b in self.act.items():
            b.setChecked(key == label)
        self.research_btn.setVisible(label == "meme")              # the next step exists only for a meme

    def _research_current(self) -> None:
        if self.current is not None:
            self.goto(1)
            self.research.select_meme(self.current["id"])

    def _save_current_as_reference(self) -> None:
        if self.current is None:
            return
        pub_references.save_from_discovered_meme(self.conn, self.current)
        self.research.references_view.reload()
        self.notify("Saved to your Meme Reference Library (Research → Meme References).", "ok")

    def move(self, step: int) -> None:
        if self._page != 0:
            return
        row = self.list.currentIndex().row() + step
        if 0 <= row < self.model.rowCount():
            self.list.setCurrentIndex(self.model.index(row))

    def label(self, name: str) -> None:
        v = self.current
        if v is None or self._page != 0:
            return
        note = self.note.text().strip()
        if v["review"]["label"] != name or note:
            learned = set_label(self.conn, self.cfg, v["id"], name, note)
            v["review"] = {"label": name, "note": note or v["review"]["note"]}
            self._show_learned(learned)
        row = self.list.currentIndex().row()
        self.model.touch(row)
        self._mark(name)
        self._update_counts()
        self._progress()
        self._maybe_auto_discover()
        nxt = next((r for r in range(row + 1, self.model.rowCount()) if not self.model.rows[r]["review"]["label"]), row + 1)
        if nxt < self.model.rowCount():
            self.list.setCurrentIndex(self.model.index(nxt))

    def _show_learned(self, learned: dict) -> None:
        """Say what the label taught, and bring the scores on screen up to date (same order until the next filter change)."""
        parts = []
        if learned["hashtags"]:
            parts.append("new search hashtags: " + " ".join("#" + h for h in learned["hashtags"][:4]))
        if learned["rescored"]:
            parts.append(f"ranking updated ({learned['rescored']} scores)")
            fresh = {r["id"]: r for r in build_results(self.conn, self.cfg)["videos"]}
            for v in self.videos:
                new, tag = fresh.get(v["id"]), v.get("_tag")
                if new:
                    v.clear()
                    v.update(new)
                    if tag:
                        v["_tag"] = tag
            if self.model.rowCount():
                self.model.dataChanged.emit(self.model.index(0), self.model.index(self.model.rowCount() - 1))
        if parts:
            self.notify("Learned from your label — " + " · ".join(parts), "info", 5000)

    # ------------------------------------------------------------ finding new memes
    def _set_empty(self, verdict: str) -> None:
        """One message in place of an empty workspace: what is missing and the one thing to do about it."""
        searching = self.job is not None
        find = "Stop searching" if searching else "Find new memes"
        if not self.videos:
            self.empty.set("inbox", "No videos yet", "Pyro Factory searches TikTok for German pyro memes and analyses what it finds. "
                           "This takes a few minutes and runs in the background.", find)
            self._empty_actions = (self.toggle_discovery, None)
        elif verdict == "likely" and self.status.currentData() == "open" and not self.search.text().strip() and not self.minscore.value():
            self.empty.set("review", "All caught up", "Everything worth reviewing is labelled. AI-rejected and low-score videos are in their "
                           "own tabs and are never deleted.", find, "Show all videos")
            self._empty_actions = (self.toggle_discovery, self._show_everything)
        else:
            self.empty.set("research", "Nothing matches these filters", "Try another tab, lower the minimum score or clear the search.",
                           "Clear filters")
            self._empty_actions = (self._clear_filters, None)

    def _empty_do(self, which: int) -> None:
        fn = self._empty_actions[which]
        if fn:
            fn()

    def _show_everything(self) -> None:
        self.status.setCurrentIndex(self.status.findData("all"))
        next(b for b in self.seg.buttons() if b.property("key") == "all").click()

    def _clear_filters(self) -> None:
        self.search.clear()
        self.minscore.setValue(0)
        self.status.setCurrentIndex(self.status.findData("open"))
        next(b for b in self.seg.buttons() if b.property("key") == "likely").click()

    def toggle_discovery(self) -> None:
        if self.job is not None:
            self.job.stop.set()
            self.find_btn.setEnabled(False)
            self.job_label.setText("Stopping after the current step…")
        else:
            self.start_discovery()

    def start_discovery(self) -> None:
        if self.job is not None:
            return
        self.job = discover.DiscoverJob(self.cfg)
        self.job.sig.progress.connect(self.job_label.setText)
        self.job.sig.done.connect(self._discovery_done)
        self.find_btn.setText("Stop searching")
        self.job_label.setText("Searching for new videos…")
        if self.body.currentIndex() == 1:
            self._set_empty(self.seg.checkedButton().property("key"))
        self.pool.start(self.job)

    def _discovery_done(self, r: dict) -> None:
        self.job = None
        self.find_btn.setText("Find new memes")
        self.find_btn.setEnabled(True)
        self.job_label.clear()
        if r.get("error"):
            self.notify(f"Search failed: {r['error']}", "error", 15000)
            if self.body.currentIndex() == 1:
                self._set_empty(self.seg.checkedButton().property("key"))
            return
        self.reload()
        text = (f"{'Stopped. ' if r['stopped'] else ''}Found {r['new']} new video(s) · analysed {r['analysed']} · AI-rejected {r['rejected']}"
                f"{' · failed ' + str(r['failed']) if r['failed'] else ''} · AI cost ${r['cost']:.4f}")
        if r["terms"]:
            text += " · new search terms: " + ", ".join(r["terms"][:4])
        if r["note"]:
            text += f" · {r['note']}"
        self.notify(text, "warn" if r["stopped"] else "ok", 20000)

    def _maybe_auto_discover(self) -> None:
        """Everything worth reviewing is labelled: look for more by itself (at most once per cycle interval)."""
        if (self.auto_discover and self.job is None and self.videos and discover.due(self.conn, self.cfg)
                and not any(is_likely(v) and not v["review"]["label"] for v in self.videos)):
            self.notify("Everything worth reviewing is done — looking for new memes…", "info", 8000)
            self.start_discovery()

    # ------------------------------------------------------------ shutdown
    def closeEvent(self, e) -> None:
        self.shutdown()
        super().closeEvent(e)

    def shutdown(self) -> None:
        """Also runs on Ctrl+C / SIGTERM (via app.quit), so temporary videos never outlive the window. Safe to call twice."""
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("muted", self.player.muted)
        if self.job is not None:                                     # stop searching/analysing; its temp video is removed by the analyser
            self.job.stop.set()
            self.pool.waitForDone(30000)
        self.player.shutdown()
        self.research.shutdown()
        self.composition.shutdown()
        self.publish.shutdown()
        self.settings_page.shutdown()
        self.cache.cleanup()
        try:
            write_results(self.conn, self.cfg)                       # keep results/latest.json in step with the labels
        except OSError as err:
            log.warning("Could not rewrite results JSON: %s", err)


def run(conn, cfg: dict) -> int:
    learning.rescore(conn, cfg)                                      # the ranking reflects everything your labels taught so far
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(theme.QSS)
    win = ReviewWindow(conn, cfg)
    win.auto_discover = cfg["ui"]["auto_discover"]
    win.show()
    QTimer.singleShot(2500, win._maybe_auto_discover)               # nothing left to review at start-up: look for more
    app.aboutToQuit.connect(win.shutdown)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: app.quit())
    tick = QTimer()                                                  # lets Python see the signal while Qt runs its loop
    tick.start(250)
    tick.timeout.connect(lambda: None)
    return app.exec()
