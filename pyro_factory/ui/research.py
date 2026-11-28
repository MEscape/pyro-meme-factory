"""Research view: pick a discovered Pyro meme (left), see it and its template (centre), find and choose the original (right)."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QListView, QMessageBox, QProgressBar,
                               QPushButton, QScrollArea, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from pyro_factory.ai.client import available
from pyro_factory.library import identify, projects, search, sources
from pyro_factory.library.search import Candidate
from pyro_factory.ui import theme
from pyro_factory.ui.components import EmptyState, NextStep
from pyro_factory.ui.data import group, human, human_duration, select
from pyro_factory.ui.dialogs import DuplicateDialog
from pyro_factory.ui.new_meme import NewMemeDialog
from pyro_factory.ui.prepare import CommitJob, PrepareDialog
from pyro_factory.ui.player import PREFIX, UI_FORMAT, PlayerPane, VideoCache
from pyro_factory.ui.references_view import ReferencesView
from pyro_factory.ui.tasks import Background, Thumbs
from pyro_factory.ui.widgets import FlowLayout, Timeline, VideoDelegate, VideoModel, chip, clear_layout, pill
from pyro_factory.ui.youtube import YoutubePreview, open_on_youtube_button
from pyro_factory.video.fetch import AcquireError, Workspace, download

log = logging.getLogger("pyro_factory")
STATUS_TEXT = {"new": "NEW", "researching": "SEARCHING", "source_selected": "SOURCE", "no_source": "NO SOURCE", "ready": "READY", "done": "DONE",
               "discarded": "DISCARDED"}
STATUS_COLOR = {"new": "#6b7280", "researching": theme.WARNING, "source_selected": theme.INFO, "no_source": theme.DANGER, "ready": theme.SUCCESS,
                "done": "#2f9e5b", "discarded": "#4b5563"}
VERDICT_BTN = [("selected", "✓ Correct", theme.SUCCESS), ("incorrect", "✗ Incorrect", theme.DANGER), ("uncertain", "? Uncertain", theme.WARNING)]
SCORE_TIP = ("Text estimate only. It combines how many query words appear in the title/channel, whether the length is plausible for a clip "
             "and the search rank. It is not a visual comparison and nothing here is verified — you decide.")
AI_TIP = ("The AI looked at this result's thumbnail next to frames of the meme and estimated whether it is the same original clip. "
          "It cannot identify people and it can be wrong — check the preview yourself.")


def http_bytes(url: str) -> bytes | None:
    try:
        import requests
        r = requests.get(url, timeout=15)
        return r.content if r.ok else None
    except Exception:
        return None


class CandidateCard(QFrame):
    preview = Signal(object)
    decided = Signal(object, str)

    def __init__(self, row, thumbs: Thumbs) -> None:
        super().__init__()
        self.row, self.thumbs = row, thumbs
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        self.pic = QLabel()
        self.pic.setFixedSize(112, 63)
        self.pic.setStyleSheet(f"background: {theme.VIDEO_BG}; border-radius: 6px;")
        self.pic.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.pic, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = QLabel(row["title"])
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-weight: 600;")
        self.title.setToolTip(row["title"])
        top.addWidget(self.title, 1)
        if row["ai_match"] is not None:
            m = row["ai_match"]
            badge = pill(f"AI look-alike {m:.0%}", theme.SUCCESS if m >= 0.7 else theme.WARNING if m >= 0.4 else "#6b7280")
            badge.setToolTip(AI_TIP)
            top.addWidget(badge, 0, Qt.AlignTop)
        col.addLayout(top)
        meta = QLabel(f"{row['channel'] or 'channel unknown'}  ·  {human_duration(row['duration_sec'])}")
        meta.setObjectName("muted")
        col.addWidget(meta)
        if row["ai_reason"]:
            why = QLabel(row["ai_reason"])
            why.setWordWrap(True)
            why.setToolTip(AI_TIP)
            col.addWidget(why)
        self.reason = QLabel(f"text estimate ≈ {row['score']:.0f} — {row['reason']}")
        self.reason.setObjectName("hint")
        self.reason.setWordWrap(True)
        self.reason.setToolTip(SCORE_TIP)
        col.addWidget(self.reason)
        self.flags = QHBoxLayout()
        self.flags.setSpacing(6)
        col.addLayout(self.flags)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.buttons: dict[str, QPushButton] = {}
        for key, text, color in VERDICT_BTN:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setToolTip("Click again to take the decision back.")
            b.setStyleSheet(f"QPushButton {{ padding: 4px 9px; }} QPushButton:checked {{ background: {color}; color: {theme.ON_ACCENT}; border-color: {color}; font-weight: 600; }}")
            b.clicked.connect(lambda _c=False, k=key: self.decided.emit(self.row, k))
            btns.addWidget(b)
            self.buttons[key] = b
        btns.addStretch(1)
        col.addLayout(btns)
        lay.addLayout(col, 1)
        self.set_state(row["verdict"], row["download_status"])
        self.refresh_thumb()

    def mousePressEvent(self, e) -> None:                 # anywhere on the card (not on a button) previews the video
        self.preview.emit(self.row)
        super().mousePressEvent(e)

    def set_active(self, on: bool) -> None:
        self.setStyleSheet(f"QFrame#card {{ border: 1px solid {theme.ACCENT if on else theme.BORDER}; }}")

    def refresh_thumb(self) -> None:
        pix = self.thumbs.get(self.row["thumbnail_url"])
        if pix:
            self.pic.setPixmap(pix.scaled(112, 63, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))

    def set_state(self, verdict: str | None, download_status: str | None) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == verdict)
        clear_layout(self.flags)
        if download_status:
            self.flags.addWidget(chip("in library" if download_status == "done" else f"in library ({download_status.replace('_', ' ')})", "format"))
        self.setGraphicsEffect(None)
        if verdict == "incorrect":                          # stays visible (nothing is hidden), just quieter
            fade = QGraphicsOpacityEffect(self)
            fade.setOpacity(0.55)
            self.setGraphicsEffect(fade)


class ResearchPage(QWidget):
    open_composition = Signal(str)             # meme id
    changed = Signal()                         # a project changed (statuses, source)
    open_review = Signal()                     # the empty state sends the user back to label some videos

    def __init__(self, conn, cfg: dict, cache: VideoCache, connector=None, download_fn=None, fetch_thumb=None, ai_fn=None,
                 rank_fn=None, frames_fn=None, prepare_fn=None) -> None:
        super().__init__()
        self.conn, self.cfg, self.cache = conn, cfg, cache
        self.connector = connector or search.YouTubeSearch()
        self.download_fn, self.fetch_thumb, self.ai_fn = download_fn, fetch_thumb or http_bytes, ai_fn
        self.rank_fn, self.frames_fn = rank_fn, frames_fn or self._get_frames   # injectable for tests (no network, no AI)
        self.prepare_fn = prepare_fn                                            # staged -> sources.Prepared | None; default: the preparation dialog
        self.commit_job: CommitJob | None = None
        self.staged = None                                                      # a download waiting in its private folder for the preparation
        self._frames: dict[str, list[bytes]] = {}                                # frames of the Pyro memes, memory only
        self.bg = Background(cfg)
        self.thumbs = Thumbs()
        self.thumbs.ready.connect(lambda _u: [c.refresh_thumb() for c in self.cards])
        self.videos: list[dict] = []
        self.meme: dict | None = None
        self.project = None
        self.qid: int | None = None
        self.cards: list[CandidateCard] = []
        self.active_card: CandidateCard | None = None
        self.busy = False

        split = QSplitter()
        split.setChildrenCollapsible(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(0)
        self.mode_tabs = QButtonGroup(self)
        for i, label in enumerate(("Template Finder", "Meme References")):
            b = QPushButton(label)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setProperty("pos", "first" if i == 0 else "last")
            b.setFocusPolicy(Qt.TabFocus)
            self.mode_tabs.addButton(b, i)
            mode_row.addWidget(b)
        mode_row.addStretch(1)
        outer.addLayout(mode_row)

        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(split)
        self.references_view = ReferencesView(conn, cfg)
        self.mode_stack.addWidget(self.references_view)
        outer.addWidget(self.mode_stack, 1)
        self.mode_tabs.idClicked.connect(self._switch_mode)

        split.addWidget(self._left())
        inner = QSplitter()                                                    # the meme (centre) and the search for its original (right)
        inner.setChildrenCollapsible(False)
        inner.addWidget(self._centre())
        inner.addWidget(self._right())
        inner.setSizes([430, 560])
        inner.setStretchFactor(0, 3)
        inner.setStretchFactor(1, 4)
        self.empty = EmptyState("research", "No memes to research", "", "Go to Review", "+ New meme")
        self.empty.primary.connect(self.open_review)
        self.empty.secondary.connect(self.new_meme)
        self.rest = QStackedWidget()                                           # the work, or one message when the list is empty
        self.rest.addWidget(inner)
        self.rest.addWidget(self.empty)
        split.addWidget(self.rest)
        split.setSizes([270, 1100])
        split.setStretchFactor(1, 1)
        self.pyro.position.connect(self.timeline.highlight)
        self.timeline.seek.connect(self.pyro.seek)

    # ------------------------------------------------------------ layout
    def _left(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 6, 0)
        w.setMaximumWidth(300)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search memes…")
        self.find.setClearButtonEnabled(True)
        row = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItems(["To research", "Everything"])
        self.status = QComboBox()
        self.status.addItem("Active", "active")                     # everything that is not done or discarded
        self.status.addItem("Any status", "")
        for k, t in STATUS_TEXT.items():
            self.status.addItem(t.title(), k)
        row.addWidget(self.scope)
        row.addWidget(self.status)
        self.new_btn = QPushButton("+ New meme")
        self.new_btn.setToolTip("Make a meme of your own (no Pyro meme to copy): from a template in the library, or search for one here.")
        self.new_btn.clicked.connect(self.new_meme)
        lay_new = self.new_btn
        self.model = VideoModel()
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setItemDelegate(VideoDelegate())
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.count = QLabel()
        self.count.setObjectName("hint")
        for x in (self.find,):
            lay.addWidget(x)
        lay.addLayout(row)
        lay.addWidget(lay_new)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.count)
        self.find.textChanged.connect(self.refilter)
        self.scope.currentIndexChanged.connect(self.refilter)
        self.status.currentIndexChanged.connect(self.refilter)
        self.list.selectionModel().currentChanged.connect(lambda cur, _p: self._select(cur.row()))
        return w

    def _centre(self) -> QWidget:
        w = QWidget()
        w.setMinimumWidth(372)                                                  # both players and their controls fit side by side
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 0, 6, 0)
        lay.setSpacing(8)
        players = QHBoxLayout()
        players.setSpacing(10)
        left, right = QVBoxLayout(), QVBoxLayout()
        self.pyro = PlayerPane(self.cache)
        self.pyro.time.hide()                                                   # the narrow Pyro player has no room for the clock
        self.pyro.setFixedWidth(172)
        self.template = PlayerPane(self.cache)
        for box, title, pane in ((left, "PYRO MEME", self.pyro), (right, "ORIGINAL TEMPLATE", self.template)):
            h = QLabel(title)
            h.setObjectName("h")
            box.addWidget(h)
            box.addWidget(pane, 1)
        players.addLayout(left)
        players.addLayout(right, 1)
        players_box = QWidget()
        players_box.setLayout(players)
        players_box.setFixedHeight(310)
        lay.addWidget(players_box)
        self.template_note = QLabel()
        self.template_note.setObjectName("hint")
        self.template_note.setWordWrap(True)
        lay.addWidget(self.template_note)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(8)
        self.head = QHBoxLayout()
        col.addLayout(self.head)
        self.quote = QLabel()
        self.quote.setObjectName("quote")
        self.quote.setWordWrap(True)
        self.quote.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.desc = QLabel()
        self.desc.setObjectName("muted")
        self.desc.setWordWrap(True)
        self.chips = FlowLayout()
        self.guess = QLabel()
        self.guess.setWordWrap(True)
        self.guess.setObjectName("guess")
        for x in (self.quote, self.desc):
            col.addWidget(x)
        col.addLayout(self.chips)
        col.addWidget(self.guess)
        h = QLabel("OVERLAY TEXT OVER TIME")
        h.setObjectName("h")
        col.addWidget(h)
        self.timeline = Timeline()
        col.addWidget(self.timeline)
        lay.addWidget(scroll, 1)
        bar = QHBoxLayout()
        self.compose_btn = QPushButton("Open composition →")
        self.compose_btn.setObjectName("act")
        self.compose_btn.clicked.connect(lambda: self.meme and self.open_composition.emit(self.meme["id"]))
        self.retry_btn = QPushButton("Retry download")
        self.retry_btn.clicked.connect(self.retry_download)
        self.discard_btn = QPushButton("Discard")
        self.discard_btn.setToolTip("Take this meme out of the lists by hand. Nothing is deleted, and a discovered video is not found or analysed again.")
        self.discard_btn.clicked.connect(self.discard_meme)
        self.restore_btn = QPushButton("Bring back")
        self.restore_btn.clicked.connect(self.restore_meme)
        bar.addWidget(self.retry_btn)
        bar.addWidget(self.discard_btn)
        bar.addWidget(self.restore_btn)
        bar.addStretch(1)
        bar.addWidget(self.compose_btn)
        lay.addLayout(bar)
        return w

    def _right(self) -> QWidget:
        w = QWidget()
        w.setMinimumWidth(400)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 0, 0, 0)
        lay.setSpacing(8)
        h = QLabel("FIND THE ORIGINAL (YOUTUBE)")
        h.setObjectName("h")
        lay.addWidget(h)
        row = QHBoxLayout()
        self.query = QComboBox()
        self.query.setEditable(True)
        self.query.setInsertPolicy(QComboBox.NoInsert)
        self.query.lineEdit().setPlaceholderText("Search query — edit it, add keywords, try another template name…")
        self.query.lineEdit().returnPressed.connect(self.search_clicked)
        self.query.activated.connect(lambda i: self.show_history(i))
        self.go = QPushButton("Search")
        self.go.clicked.connect(self.search_clicked)
        self.append_meme = QCheckBox("+ meme")
        self.append_meme.setChecked(True)
        self.append_meme.setToolTip("Add the word “meme” to the end of every query (YouTube finds the original clips much better with it).")
        row.addWidget(self.query, 1)
        row.addWidget(self.append_meme)
        row.addWidget(self.go)
        lay.addLayout(row)
        self.next_step = NextStep()                                 # where this meme stands and the one thing to do next
        self.next_step.primary.connect(lambda: self._next_primary())
        self._next_primary = lambda: None
        lay.addWidget(self.next_step)
        self.suggest_row = FlowLayout()                            # one click on a suggested query searches for it
        lay.addLayout(self.suggest_row)
        self.preview = YoutubePreview()
        self.preview.setMinimumHeight(120)
        self.preview.setMaximumHeight(180)
        self.preview_title = QLabel()
        self.preview_title.setObjectName("hint")
        self.preview_title.setWordWrap(True)
        self.preview_link = open_on_youtube_button(lambda: self.preview_url)
        self.preview_url = ""
        lay.addWidget(self.preview)
        prow = QHBoxLayout()
        prow.addWidget(self.preview_title, 1)
        prow.addWidget(self.preview_link)
        lay.addLayout(prow)
        self.results = QScrollArea()
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.results.setWidgetResizable(True)
        self.results.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.results.setWidget(body)
        self.results_lay = QVBoxLayout(body)
        self.results_lay.setContentsMargins(0, 0, 8, 0)
        self.results_lay.setSpacing(8)
        self.results_lay.addStretch(1)
        lay.addWidget(self.results, 1)
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        lay.addWidget(self.banner)
        lay.addWidget(self.progress)
        bar = QHBoxLayout()
        self.more = QPushButton("More candidates")
        self.more.clicked.connect(self.more_clicked)
        self.nomatch = QPushButton("No match found")
        self.nomatch.setToolTip("Confirm that no matching original exists. The searches stay in the history and you can search again at any time.")
        self.nomatch.clicked.connect(self.no_match)
        self.add = QPushButton("Add to library")
        self.add.setObjectName("act")
        self.add.clicked.connect(lambda: self.add_to_library())
        for b in (self.more, self.nomatch):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.add)
        lay.addLayout(bar)
        return w

    # ------------------------------------------------------------ list
    def set_videos(self, videos: list[dict]) -> None:
        self.videos = videos
        self.refilter()

    def _worth(self, v: dict) -> bool:
        lab = v["review"]["label"]
        return lab == "meme" or (not lab and group(v) in ("meme", "maybe"))

    def refilter(self, *_a) -> None:
        keep = self.meme["id"] if self.meme else None
        ov = projects.overview(self.conn)
        own = [projects.own_record(r) for r in projects.own_projects(self.conn)]              # memes made here, listed first
        rows = own + select(self.videos, "all", "all", self.find.text().strip(), 0.0, "score")
        if self.find.text().strip():
            rows = [v for v in rows if not v.get("own") or all(w in v["title"].lower() for w in self.find.text().lower().split())]
        if self.scope.currentIndex() == 0:
            rows = [v for v in rows if v.get("own") or self._worth(v)]
        want = self.status.currentData()
        out = []
        for v in rows:
            st = (ov.get(v["id"]) or {}).get("status", "new")
            if want == "active" and st in projects.HIDDEN or want not in ("", "active") and st != want:
                continue
            v["_tag"] = (STATUS_TEXT[st], STATUS_COLOR[st]) if not v.get("own") else ("OWN · " + STATUS_TEXT[st], STATUS_COLOR[st])
            out.append(v)
        self.model.set_rows(out)
        self.count.setText(f"{len(out)} meme(s)")
        self.rest.setCurrentIndex(0 if out else 1)
        if not out:
            filtered = bool(self.find.text().strip()) or self.scope.currentIndex() != 1 or self.status.currentData() != ""
            if self.find.text().strip():
                self.empty.set("research", "No meme matches the search", "", "")
            else:
                self.empty.set("research", "No memes to research yet", "Videos you label as Meme in Review show up here, ready for the "
                               "search for their original template. You can also start with a meme of your own.", "Go to Review", "+ New meme")
        ids = [v["id"] for v in out]
        if out:
            self.list.setCurrentIndex(self.model.index(ids.index(keep) if keep in ids else 0))
        else:
            self._select(-1)

    # ------------------------------------------------------------ selecting a meme
    def _select(self, row: int) -> None:
        v = self.model.rows[row] if 0 <= row < len(self.model.rows) else None
        self.meme = v
        self.cache.trim({v["id"]} if v else set())
        if v is not None and v.get("own"):
            self.pyro.message("Your own meme — made in the composition, there is no Pyro video to copy.")
        else:
            self.pyro.show_record(v)
        self._set_suggestions([])
        self._clear_results()
        self.banner.setVisible(False)
        self.preview.clear()
        self.preview_title.setText("")
        self.preview_url = ""
        if v is None:
            self.project = None
            self.template.message("Select a meme")
            return
        self.project = projects.ensure(self.conn, v["id"])
        projects.seed_layers(self.conn, self.project["project_id"], v["overlay"])
        self._show_meme(v)
        self._show_template()
        self._load_history()
        self._update_buttons()

    def _show_meme(self, v: dict) -> None:
        clear_layout(self.head)
        col = theme.VERDICT[v["auto_verdict"]]
        self.head.addWidget(pill(f"{v['score']:.0f}  {theme.VERDICT_TEXT[v['auto_verdict']]}", col))
        c = QLabel(f"@{v['creator']}  ·  ♥ {human(v['likes'])}  ·  ▶ {human(v['views'])}")
        c.setObjectName("muted")
        self.head.addWidget(c)
        self.head.addStretch(1)
        self.quote.setText("\n".join(f"“{' '.join(t.split())}”" for t in v["on_screen_text_ai"]) or "(no overlay text read)")
        self.desc.setText(v["description"] or "")
        clear_layout(self.chips)
        for kind, items in (("category", v["categories"]), ("format", v["formats"]), ("humor", v["humor_mechanisms"])):
            for x in items:
                self.chips.addWidget(chip(x, kind))
        self.timeline.set_rows(v["overlay"], v["on_screen_text"])
        self._show_guess()

    def _show_guess(self) -> None:
        p = projects.get(self.conn, self.project["project_id"])
        refs = self.meme["references_unverified"]
        parts = []
        if p["template_guess"] and p["template_guess"].lower() != "unknown":
            parts.append(f"<b>Possible template:</b> {p['template_guess']} <span style='color:{theme.MUTED}'>— AI estimate "
                         f"{(p['template_confidence'] or 0):.0%}, not verified. {p['template_reasoning']}</span>")
        elif p["template_guess"]:
            parts.append("<b>Possible template:</b> the AI could not identify one from the description.")
        if refs:
            parts.append(f"<b>From the analysis (unverified):</b> {'; '.join(refs)}")
        if not parts:
            parts.append("<b>Possible template:</b> none identified yet — the search below starts from the description and the overlay text.")
        self.guess.setText("<br>".join(parts))

    def _show_template(self) -> None:
        p = projects.get(self.conn, self.project["project_id"])
        self.project = p
        src = self.conn.execute("SELECT * FROM sources WHERE source_id=?", (p["source_id"],)).fetchone() if p["source_id"] else None
        file = sources.source_file(self.conn, self.cfg, p["source_id"]) if src else None
        if file:
            self.template.show_file(file)
            self.template_note.setText(f"Library: {src['title']} — {src['channel']} ({src['platform']} {src['platform_video_id']})")
        elif src:
            self.template.message(f"Source linked but the file is missing:\n{src['download_status']}: {src['download_error'] or '—'}")
            self.template_note.setText(f"Linked source: {src['title']} — {src['url']}")
        else:
            self.template.message("No template selected yet" if p["review_status"] != "no_source" else "Marked: no matching source found")
            self.template_note.setText("")
        self.retry_btn.setVisible(bool(src) and not file)

    # ------------------------------------------------------------ search
    def _load_history(self) -> None:
        pid = self.project["project_id"]
        hist = search.history(self.conn, pid)
        self.query.clear()
        for h in hist:
            self.query.addItem(h["query"], h["query_id"])
        if hist:
            self.query.setCurrentIndex(0)
            self._show_candidates(hist[0]["query_id"])
            self._suggestions_from_rules()
        elif self.meme.get("own"):                               # nothing to describe: you say what to look for
            self.query.setCurrentText("")
            self._note("Type what to look for (the name of the clip or meme) and press Search.", "info")
        else:
            self.query.setCurrentText("")
            self._auto_start()

    def _set_suggestions(self, items: list[tuple[str, str]]) -> None:
        clear_layout(self.suggest_row)
        if not items:
            return
        label = QLabel("Try:")
        label.setObjectName("hint")
        self.suggest_row.addWidget(label)
        for q, why in items[:6]:
            b = QPushButton(q if len(q) <= 44 else q[:43].rstrip() + "…")          # one line, whatever the query; the full query is in the tooltip
            b.setObjectName("chipbtn")
            b.setToolTip(f"{q}\n{why}" if why else q)
            b.clicked.connect(lambda _c=False, text=q: self.run_query(text, "auto"))
            self.suggest_row.addWidget(b)

    def _suggestions_from_rules(self) -> None:
        self._set_suggestions([(search.with_meme(q), why) for q, why in search.rule_queries(self.meme)])

    def _ranking_possible(self) -> bool:
        return bool(self.cfg["ai"]["research"]["visual_rank"] and (self.rank_fn or self.ai_fn or available(self.cfg)))

    def _get_frames(self, meme: dict) -> list[bytes]:
        """A few frames of the Pyro meme for the AI: from the stream or file already in use, else from one temporary download.
        Kept in memory only (the video itself is never stored)."""
        if meme["id"] in self._frames:
            return self._frames[meme["id"]]
        r = self.cfg["ai"]["research"]
        src = self.cache.path(meme["id"]) or self.cache.stream_url(meme["id"])
        frames = identify.sample_frames(src, r["frames"], r["frame_max_side"]) if src else []
        if not frames:
            try:
                with Workspace(self.cfg, PREFIX) as ws:
                    path, _ = download(meme["url"], ws.path, self.cfg, UI_FORMAT)
                    frames = identify.sample_frames(path, r["frames"], r["frame_max_side"])
            except AcquireError as e:
                log.info("No frames for the AI (%s)", e)
        if frames:
            self._frames[meme["id"]] = frames
        return frames

    def _auto_start(self) -> None:
        """First time this meme is opened: the AI looks at it, builds queries, and the best ones are searched together and ranked."""
        pid, meme, ai = self.project["project_id"], self.meme, self.ai_fn
        self._busy("Looking at the meme and searching YouTube…")

        def work(conn):
            frames = self.frames_fn(meme) if (ai or available(self.cfg)) else []
            sugg = search.suggest_queries(conn, self.cfg, pid, meme, frames, ai=ai)
            if not sugg:
                return sugg, None
            qid, _rows = search.run_search(conn, self.cfg, pid, sugg[0][0], self.connector, "auto", also=tuple(q for q, _ in sugg[1:3]),
                                           frames=frames, fetch_thumb=self.fetch_thumb, rank_fn=self.rank_fn)
            return sugg, qid

        def done(result, error):
            if self.project is None or self.project["project_id"] != pid:
                return
            self._busy("")
            self._show_guess()
            if error:
                self._note(f"Search failed: {error}", "warn")
                return
            sugg, qid = result
            self._set_suggestions(sugg)
            if qid is None:
                return self._note("No automatic query could be built from this meme — type one above.", "info")
            self.query.setCurrentText(sugg[0][0])
            projects.mark_researching(self.conn, pid)
            self._load_query_items(pid)
            self._show_candidates(qid)
            self.changed.emit()
        self.bg.run(work, done)

    def search_clicked(self) -> None:
        self.run_query(self.query.currentText(), "manual")

    def more_clicked(self) -> None:
        n = self.cfg["library"]["search_results"]
        self.run_query(self.query.currentText(), "manual", limit=(len(self.cards) or n) + n)

    def run_query(self, text: str, origin: str, limit: int | None = None) -> None:
        text = " ".join(text.split())
        if self.append_meme.isChecked():
            text = search.with_meme(text)
        if not text or self.project is None or self.busy:
            return
        pid, meme = self.project["project_id"], self.meme
        self.query.setCurrentText(text)
        self._busy(f"Searching YouTube for “{text}”…")

        def work(conn):
            frames = self.frames_fn(meme) if self._ranking_possible() else []
            qid, _rows = search.run_search(conn, self.cfg, pid, text, self.connector, origin, limit, frames=frames,
                                           fetch_thumb=self.fetch_thumb, rank_fn=self.rank_fn)
            return qid

        def done(qid, error):
            if self.project is None or self.project["project_id"] != pid:
                return
            self._busy("")
            if error:
                self._note(f"Search failed: {error}", "warn")
                self._load_query_items(pid)
                return
            projects.mark_researching(self.conn, pid)
            self._load_query_items(pid)
            self._show_candidates(qid)
            self.changed.emit()
        self.bg.run(work, done)

    def _load_query_items(self, pid: int) -> None:
        cur = self.query.currentText()
        self.query.blockSignals(True)
        self.query.clear()
        for h in search.history(self.conn, pid):
            self.query.addItem(h["query"], h["query_id"])
        self.query.setCurrentText(cur)
        self.query.blockSignals(False)

    def show_history(self, index: int) -> None:
        qid = self.query.itemData(index)
        if qid:
            self._show_candidates(qid)

    def _clear_results(self) -> None:
        for c in self.cards:
            c.deleteLater()
        self.cards = []

    def _show_candidates(self, qid: int) -> None:
        self.qid = qid
        self._clear_results()
        rows = search.candidates(self.conn, qid)
        q = self.conn.execute("SELECT * FROM search_queries WHERE query_id=?", (qid,)).fetchone()
        for r in rows:
            card = CandidateCard(r, self.thumbs)
            card.preview.connect(self._preview)
            card.decided.connect(self._decide)
            self.results_lay.insertWidget(self.results_lay.count() - 1, card)
            self.cards.append(card)
        if not rows:
            self._note(("Search failed: " + q["error"]) if q and q["error"] else "No results for this query. YouTube returns nothing for very long queries — use fewer, more specific words and search again.", "info")
        elif q and q["note"]:
            self._note(q["note"], "warn" if "failed" in q["note"] or "skipped" in q["note"] else "info")
        else:
            self.banner.setVisible(False)
        if rows:
            self._preview(rows[0], play=False)             # the best candidate is loaded (not playing) when the list appears
        self._update_buttons()

    def _preview(self, row, play: bool = True) -> None:
        self.preview.show_video(row["platform_video_id"], play)
        self.preview_title.setText(f"{row['title']} — {row['channel']}")
        self.preview_url = row["url"]
        for c in self.cards:
            c.set_active(c.row["candidate_id"] == row["candidate_id"])

    # ------------------------------------------------------------ decisions
    def _decide(self, row, verdict: str) -> None:
        pid, key = self.project["project_id"], (row["platform"], row["platform_video_id"])
        if projects.decisions(self.conn, pid).get(key) == verdict:      # clicking the active verdict again takes it back
            projects.clear_decision(self.conn, pid, *key)
            self._show_template()
        else:
            projects.decide(self.conn, pid, *key, verdict)
        self.cards_refresh()
        self.changed.emit()

    def cards_refresh(self) -> None:
        d = projects.decisions(self.conn, self.project["project_id"])
        for c in self.cards:
            r = c.row
            s = self.conn.execute("SELECT download_status FROM sources WHERE platform=? AND platform_video_id=?", (r["platform"], r["platform_video_id"])).fetchone()
            c.set_state(d.get((r["platform"], r["platform_video_id"])), s["download_status"] if s else None)
        self._update_buttons()

    def _selected_candidate(self) -> Candidate | None:
        sel = [k for k, v in projects.decisions(self.conn, self.project["project_id"]).items() if v == "selected"]
        if not sel:
            return None
        row = self.conn.execute("SELECT * FROM search_candidates WHERE project_id=? AND platform=? AND platform_video_id=? ORDER BY candidate_id DESC LIMIT 1",
                                (self.project["project_id"], *sel[0])).fetchone()
        return search.to_candidate(row) if row else None

    def _update_buttons(self) -> None:
        has = self.project is not None
        cand = self._selected_candidate() if has else None
        src = self.conn.execute("SELECT 1 FROM projects WHERE project_id=? AND source_id IS NOT NULL", (self.project["project_id"],)).fetchone() if has else None
        self.add.setEnabled((bool(cand) and not self.busy and not src) or self.commit_job is not None)
        self.add.setToolTip("" if cand else "Mark one result as “Correct source” first.")
        self.nomatch.setEnabled(has and not self.busy)
        self.more.setEnabled(has and not self.busy and bool(self.cards))
        self.go.setEnabled(has and not self.busy)
        self.compose_btn.setEnabled(bool(src))
        self.compose_btn.setVisible(bool(src))                      # nothing to compose until the template is in the library
        self.add.setVisible(bool(cand) and not src or self.commit_job is not None)
        for b in (self.more, self.nomatch):
            b.setVisible(has and not src and bool(self.cards))
        self._refresh_next(has, cand, bool(src))
        st = self.project["review_status"] if has and self.project else ""
        self.discard_btn.setVisible(has and st not in projects.HIDDEN)
        self.restore_btn.setVisible(has and st in projects.HIDDEN)
        if has and self.project:
            self.project = projects.get(self.conn, self.project["project_id"])

    def _refresh_next(self, has: bool, cand, src: bool) -> None:
        ns = self.next_step
        if not has:
            ns.setVisible(False)
        elif src:
            ns.set("ok", "This meme has its original template in your library.", "Open in Compose")
            self._next_primary = lambda: self.meme and self.open_composition.emit(self.meme["id"])
        elif self.commit_job is not None or self.busy:
            ns.setVisible(False)
        elif cand:
            ns.set("info", f"Add “{cand.title}” to your library? You can trim it before it is saved.", "Add to library")
            self._next_primary = lambda: self.add_to_library()
        elif self.cards:
            ns.set("info", "Click a result to preview it, then mark the clip that matches as ✓ Correct.")
        else:
            ns.setVisible(False)

    def no_match(self) -> None:
        if self.project is None:
            return
        n = len(search.history(self.conn, self.project["project_id"]))
        ok = QMessageBox.question(self, "No matching source", f"Confirm that no matching original was found after {n} search(es)?\n"
                                  "The searches stay in the history and you can search again at any time.")
        if ok == QMessageBox.Yes:
            projects.no_source_found(self.conn, self.project["project_id"], f"no match after {n} search(es)")
            self._show_template()
            self._note("Marked: no matching source found.", "info")
            self.changed.emit()

    # ------------------------------------------------------------ own memes, discard
    def new_meme(self) -> None:
        dlg = NewMemeDialog(self, self.conn)
        if dlg.exec() != NewMemeDialog.Accepted:
            return
        pid = projects.create_own(self.conn, dlg.title_text, dlg.source_id)
        meme_id = projects.get(self.conn, pid)["meme_id"]
        self.changed.emit()
        if dlg.source_id and not dlg.search:
            self.open_composition.emit(meme_id)
        else:
            self.select_meme(meme_id)

    def select_meme(self, meme_id: str) -> None:
        """Show a meme (also an own one) in the list and open it."""
        self.status.setCurrentIndex(0)
        self.scope.setCurrentIndex(0)
        self.find.clear()
        self.refilter()
        ids = [v["id"] for v in self.model.rows]
        if meme_id in ids:
            self.list.setCurrentIndex(self.model.index(ids.index(meme_id)))

    def discard_meme(self) -> None:
        if self.project is None:
            return
        ok = QMessageBox.question(self, "Discard this meme", "Take this meme out of the lists?\nNothing is deleted: it stays in the database, so a discovered "
                                  "video is not found or analysed again. You can bring it back from the “Discarded” filter.")
        if ok == QMessageBox.Yes:
            projects.discard(self.conn, self.project["project_id"])
            self.changed.emit()
            self.refilter()

    def restore_meme(self) -> None:
        if self.project is None:
            return
        projects.restore(self.conn, self.project["project_id"])
        self.changed.emit()
        self.refilter()

    # ------------------------------------------------------------ add to library
    def add_to_library(self, accept_similar: bool = False, new_section: bool = False) -> None:
        """Step 1: duplicate check and download into a private folder; step 2: the preparation (section, background removal); step 3: save."""
        if self.commit_job is not None:                          # the button reads "Cancel saving" while a template is being cut
            self.commit_job.cancel.set()
            return
        cand = self._selected_candidate()
        if cand is None or self.busy:
            return
        pid, dl, ft = self.project["project_id"], self.download_fn, self.fetch_thumb
        self._busy(f"Checking for duplicates, then downloading “{cand.title[:60]}”…")

        def work(conn):
            return sources.stage(conn, self.cfg, pid, cand, download_fn=dl, fetch_thumb=ft, accept_similar=accept_similar, new_section=new_section)

        def done(res, error):
            self._busy("")
            if error or res is None:
                self._note(f"Could not add to the library: {error}", "warn")
            elif isinstance(res, sources.Staged):
                self._prepare(res, cand)
            else:
                self._after_add(res, cand)
        self.bg.run(work, done)

    def _prepare(self, staged: sources.Staged, cand: Candidate) -> None:
        """The download is ready but NOT in the library: choose the section and the background removal first."""
        self.staged = staged
        if self.prepare_fn is not None:
            prepared = self.prepare_fn(staged)
        else:
            dlg = PrepareDialog(self, staged)
            prepared = dlg.prepared if dlg.exec() == PrepareDialog.Accepted else None
        if prepared is None:
            sources.discard(staged)
            self.staged = None
            self._note("Cancelled — nothing was added to the library.", "info")
            return
        self.commit_job = CommitJob(self.cfg, staged, prepared)
        self.commit_job.sig.progress.connect(self._commit_progress)
        self.commit_job.sig.done.connect(lambda res, c=cand: self._commit_done(res, c))
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.add.setText("Cancel saving")
        self.add.setEnabled(True)
        self._note("Preparing the template…", "info")
        self.bg.pool.start(self.commit_job)

    def _commit_progress(self, what: str, fraction: float) -> None:
        self.progress.setValue(int(100 * fraction))
        self._note(f"{what}… {int(100 * fraction)} %", "info")

    def _commit_done(self, res, cand: Candidate) -> None:
        self.commit_job, self.staged = None, None
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.add.setText("Add to library")
        if self.project is None:
            return
        self._after_add(res, cand)

    def _after_add(self, res: sources.AddResult, cand: Candidate) -> None:
        if res.status == "added":
            self._note("Added to the library. Open the composition to continue.", "ok")
        elif res.status == "link_only":
            self._note(f"Source saved as a link only — the file could not be downloaded: {res.error}. Use “Retry download” later.", "warn")
        elif res.status == "failed":
            self._note("Cancelled — nothing was added to the library." if "cancelled" in res.error else f"Could not add it: {res.error}", "warn")
        else:                                                    # duplicate / similar: the user decides
            dlg = DuplicateDialog(self, self.conn, self.cfg, cand, res.check, self.thumbs.get(cand.thumbnail_url))
            dlg.exec()
            if dlg.choice == "use_existing" and dlg.chosen_source_id:
                sources.link_source(self.conn, self.project["project_id"], dlg.chosen_source_id)
                self._note("Linked to the existing library entry.", "ok")
            elif dlg.choice == "add_anyway":
                return self.add_to_library(accept_similar=True)
            elif dlg.choice == "new_section":
                return self.add_to_library(new_section=True)
            else:
                self._note("Nothing was added.", "info")
        self.project = projects.get(self.conn, self.project["project_id"])
        self._show_template()
        self.cards_refresh()
        self.changed.emit()

    def retry_download(self) -> None:
        p = projects.get(self.conn, self.project["project_id"]) if self.project else None
        if not p or not p["source_id"] or self.busy:
            return
        sid, dl = p["source_id"], self.download_fn
        self._busy("Retrying the download…")
        self.bg.run(lambda conn: sources.retry_download(conn, self.cfg, sid, dl),
                    lambda res, err: (self._busy(""), self._note(f"Retry failed: {err}" if err else
                                                                 "Downloaded." if res.status == "added" else f"Still not available: {res.error}",
                                                                 "warn" if err or res.status != "added" else "ok"),
                                      self._show_template(), self.cards_refresh(), self.changed.emit()))

    # ------------------------------------------------------------ small helpers
    def _busy(self, text: str) -> None:
        self.busy = bool(text)
        self.progress.setVisible(self.busy)
        if text:
            self._note(text, "info")
        elif self.banner.text().startswith(("Searching", "Looking", "Checking", "Retrying")):
            self.banner.setVisible(False)
        self._update_buttons() if self.project else None

    def _note(self, text: str, kind: str) -> None:
        color = {"ok": theme.SUCCESS, "warn": theme.WARNING, "info": theme.MUTED}[kind]
        self.banner.setStyleSheet(f"color: {color}; background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 8px; padding: 8px 10px;")
        self.banner.setText(text)
        self.banner.setVisible(True)

    def _switch_mode(self, idx: int) -> None:
        self.mode_stack.setCurrentIndex(idx)
        if idx == 1:
            self.deactivate()
            self.references_view.reload()

    def deactivate(self) -> None:
        """Leaving the page: stop every playing video."""
        self.pyro.shutdown()
        self.template.shutdown()
        self.preview.clear()

    def shutdown(self) -> None:
        if self.commit_job is not None:
            self.commit_job.cancel.set()
            self.bg.pool.waitForDone(10000)
        if self.staged is not None:                              # a download that was never prepared or saved
            sources.discard(self.staged)
        self.bg.closed = True
        self.deactivate()
        self.references_view.shutdown()
        self.bg.close()
