"""Kompakte deutsche Verwaltung für Hashtag-Gruppen, YouTube-Keywords, Titel-Vorlagen, Beschreibungen & Stile."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pyro_factory.publish import presets, styles, validation
from pyro_factory.ui.components import button, card, fit_dialog, heading

TABS = ["Hashtags", "Titel", "Keywords & Vorlagen"]


class _GroupDialog(QDialog):
    def __init__(self, group: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Hashtag-Gruppe bearbeiten" if group else "Neue Hashtag-Gruppe")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(group["name"] if group else "")
        self.name.setAccessibleName("Gruppenname")
        self.desc = QLineEdit(group["description"] if group else "")
        self.desc.setAccessibleName("Beschreibung")
        self.tags = QPlainTextEdit(" ".join(group["tags"]) if group else "")
        self.tags.setFixedHeight(90)
        self.tags.setPlaceholderText("#pyro #pyromemes #feuerwerk #shorts")
        form.addRow("Name *", self.name)
        form.addRow("Kurzinfo", self.desc)
        form.addRow("Hashtags", self.tags)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        fit_dialog(self)


class _KeywordDialog(QDialog):
    def __init__(self, preset: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyword-Preset bearbeiten" if preset else "Neues Keyword-Preset")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(preset["name"] if preset else "")
        self.name.setAccessibleName("Preset-Name")
        self.kws = QPlainTextEdit(", ".join(preset["keywords"]) if preset else "")
        self.kws.setFixedHeight(90)
        self.kws.setPlaceholderText("pyro meme, feuerwerk meme, silvester meme")
        self.counter = QLabel("0 / 500 Zeichen")
        self.counter.setObjectName("hint")
        self.kws.textChanged.connect(self._update_count)
        self._update_count()
        form.addRow("Name *", self.name)
        form.addRow("YouTube-Tags", self.kws)
        form.addRow("Limit", self.counter)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        fit_dialog(self)

    def _update_count(self) -> None:
        parsed = validation.parse_tags_input(self.kws.toPlainText())
        c = validation.youtube_tags_char_count(parsed)
        self.counter.setText(f"{c} / {validation.MAX_TAGS_TOTAL_CHARS} Zeichen ({len(parsed)} Tags)")


class _TitleDialog(QDialog):
    def __init__(self, preset: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Titel-Vorlage bearbeiten" if preset else "Neue Titel-Vorlage")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.text = QLineEdit(preset["text"] if preset else "")
        self.text.setAccessibleName("Titeltext")
        self.text.setMaxLength(validation.MAX_TITLE_CHARS)
        self.counter = QLabel(f"{len(self.text.text())} / {validation.MAX_TITLE_CHARS}")
        self.counter.setObjectName("hint")
        self.text.textChanged.connect(lambda t: self.counter.setText(f"{len(t)} / {validation.MAX_TITLE_CHARS}"))
        self.category = QComboBox()
        self.category.setEditable(True)
        self.category.addItems(["relatable", "engagement", "insider", "pov", "savage", "shopping"])
        if preset:
            self.category.setCurrentText(preset["category"])
        form.addRow("Titel *", self.text)
        form.addRow("Länge", self.counter)
        form.addRow("Kategorie", self.category)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        fit_dialog(self)


class _DescTemplateDialog(QDialog):
    def __init__(self, tpl: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Beschreibung bearbeiten" if tpl else "Neue Beschreibungsvorlage")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(tpl["name"] if tpl else "")
        self.name.setAccessibleName("Vorlagenname")
        self.body = QPlainTextEdit(tpl["body"] if tpl else "{overlay_text}\n\nMarkiere deinen Pyro-Bro!\n\n{hashtags}")
        self.body.setFixedHeight(100)
        self.pin = QLineEdit(tpl["pinned_comment"] if tpl else "")
        self.pin.setAccessibleName("Angepinnter Kommentar")
        hint = QLabel("Platzhalter: {overlay_text}, {hook}, {hashtags}")
        hint.setObjectName("hint")
        form.addRow("Name *", self.name)
        form.addRow("Text *", self.body)
        form.addRow("", hint)
        form.addRow("Kommentar", self.pin)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        fit_dialog(self)


class PresetsPage(QWidget):
    """Übersichtliche deutsche Vorlagen-Verwaltung (eingebettet in Einstellungen)."""

    changed = Signal()
    notify = Signal(str, str)

    def __init__(self, conn, cfg: dict) -> None:
        super().__init__()
        self.conn, self.cfg = conn, cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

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
        self.pages.addWidget(self._build_hashtags_tab())
        self.pages.addWidget(self._build_titles_tab())
        self.pages.addWidget(self._build_more_tab())
        outer.addWidget(self.pages, 1)
        self.tabs.idClicked.connect(self.pages.setCurrentIndex)
        self.reload()

    def _build_hashtags_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.h_search = QLineEdit()
        self.h_search.setPlaceholderText("Hashtag-Gruppen oder #Tags suchen…")
        self.h_search.setAccessibleName("Hashtags suchen")
        self.h_search.setClearButtonEnabled(True)
        self.h_fav = QCheckBox("Favoriten")
        self.h_add_btn = button("+ Neue Gruppe", "primary", icon="plus")
        self.h_add_btn.clicked.connect(self._add_group)
        top.addWidget(self.h_search, 1)
        top.addWidget(self.h_fav)
        top.addWidget(self.h_add_btn)
        lay.addLayout(top)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.g_table = QTableWidget(0, 3)
        self.g_table.setHorizontalHeaderLabels(["★", "Gruppe", "Anzahl"])
        self.g_table.verticalHeader().hide()
        self.g_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.g_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.g_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.g_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.g_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.g_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.g_table.setShowGrid(False)
        split.addWidget(self.g_table)

        side, sl = card()
        self.g_title = QLabel("Gruppe auswählen")
        self.g_title.setObjectName("title")
        self.g_desc = QLabel()
        self.g_desc.setObjectName("muted")
        self.g_desc.setWordWrap(True)
        self.g_tags_preview = QPlainTextEdit()
        self.g_tags_preview.setReadOnly(True)
        self.g_tags_preview.setFixedHeight(110)
        add_row = QHBoxLayout()
        self.new_tag_edit = QLineEdit()
        self.new_tag_edit.setPlaceholderText("#hashtag hinzufügen…")
        self.new_tag_edit.setAccessibleName("Neuer Hashtag")
        self.new_tag_btn = button("Hinzufügen", "default")
        self.new_tag_btn.clicked.connect(self._add_tag_to_group)
        add_row.addWidget(self.new_tag_edit, 1)
        add_row.addWidget(self.new_tag_btn)
        gbtns = QHBoxLayout()
        self.h_copy_btn = button("Kopieren", "ghost", icon="copy")
        self.h_copy_btn.clicked.connect(self._copy_selected_group)
        self.g_fav_btn = button("Favorit", "ghost", icon="star")
        self.g_fav_btn.clicked.connect(self._toggle_group_fav)
        self.g_edit_btn = button("Bearbeiten")
        self.g_edit_btn.clicked.connect(self._edit_group)
        self.g_del_btn = button("Löschen", "danger")
        self.g_del_btn.clicked.connect(self._delete_group)
        for b in (self.h_copy_btn, self.g_fav_btn, self.g_edit_btn, self.g_del_btn):
            gbtns.addWidget(b)
        gbtns.addStretch(1)
        for x in (self.g_title, self.g_desc, self.g_tags_preview):
            sl.addWidget(x)
        sl.addLayout(add_row)
        sl.addLayout(gbtns)
        sl.addStretch(1)
        split.addWidget(side)
        split.setSizes([380, 500])
        lay.addWidget(split, 1)

        self.h_search.textChanged.connect(self._reload_hashtags)
        self.h_fav.toggled.connect(self._reload_hashtags)
        self.g_table.currentCellChanged.connect(lambda r, *_a: self._show_group(r))
        self._groups: list[dict] = []
        return w

    def _build_titles_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.t_search = QLineEdit()
        self.t_search.setPlaceholderText("Titel-Vorlagen suchen…")
        self.t_search.setAccessibleName("Titel-Vorlagen suchen")
        self.t_search.setClearButtonEnabled(True)
        self.t_fav = QCheckBox("Favoriten")
        self.t_add_btn = button("+ Neuer Titel", "primary", icon="plus")
        self.t_add_btn.clicked.connect(self._add_title)
        top.addWidget(self.t_search, 1)
        top.addWidget(self.t_fav)
        top.addWidget(self.t_add_btn)
        lay.addLayout(top)

        act = QHBoxLayout()
        self.t_fav_btn = button("Favorit", "ghost", icon="star")
        self.t_fav_btn.clicked.connect(self._toggle_title_fav)
        self.t_edit_btn = button("Bearbeiten")
        self.t_edit_btn.clicked.connect(self._edit_title)
        self.t_del_btn = button("Löschen", "danger")
        self.t_del_btn.clicked.connect(self._delete_title)
        for b in (self.t_fav_btn, self.t_edit_btn, self.t_del_btn):
            act.addWidget(b)
        act.addStretch(1)
        lay.addLayout(act)

        self.t_table = QTableWidget(0, 4)
        self.t_table.setHorizontalHeaderLabels(["★", "Titel-Vorlage", "Zeichen", "Kategorie"])
        self.t_table.verticalHeader().hide()
        self.t_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.t_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.t_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.t_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.t_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.t_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t_table.setShowGrid(False)
        lay.addWidget(self.t_table, 1)
        self.t_search.textChanged.connect(self._reload_titles)
        self.t_fav.toggled.connect(self._reload_titles)
        self._title_rows: list[dict] = []
        return w

    def _build_more_tab(self) -> QWidget:
        split = QSplitter()
        split.setChildrenCollapsible(False)

        # Links: YouTube-Keywords & Beschreibungen
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 6, 0)
        ll.setSpacing(8)

        kc, kl = card((12, 10, 12, 10), spacing=6)
        kl.addWidget(heading("YouTube-Keywords (Tags)"))
        krow = QHBoxLayout()
        self.k_add_btn = button("+ Neu", "primary", "Neues Keyword-Set", icon="plus")
        self.k_add_btn.clicked.connect(self._add_keyword_preset)
        self.k_edit_btn = button("Bearbeiten")
        self.k_edit_btn.clicked.connect(self._edit_keyword_preset)
        self.k_del_btn = button("Löschen", "danger")
        self.k_del_btn.clicked.connect(self._delete_keyword_preset)
        for b in (self.k_add_btn, self.k_edit_btn, self.k_del_btn):
            krow.addWidget(b)
        krow.addStretch(1)
        kl.addLayout(krow)
        self.k_table = QTableWidget(0, 3)
        self.k_table.setHorizontalHeaderLabels(["Preset", "Zeichen", "Tags"])
        self.k_table.verticalHeader().hide()
        self.k_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.k_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.k_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.k_table.setShowGrid(False)
        kl.addWidget(self.k_table, 1)
        ll.addWidget(kc, 1)

        dc, dl = card((12, 10, 12, 10), spacing=6)
        dl.addWidget(heading("Beschreibungen"))
        drow = QHBoxLayout()
        self.dt_add = button("+ Neu", "primary", "Neue Beschreibungsvorlage", icon="plus")
        self.dt_add.clicked.connect(self._add_desc_tpl)
        self.dt_edit = button("Bearbeiten")
        self.dt_edit.clicked.connect(self._edit_desc_tpl)
        self.dt_del = button("Löschen", "danger")
        self.dt_del.clicked.connect(self._delete_desc_tpl)
        for b in (self.dt_add, self.dt_edit, self.dt_del):
            drow.addWidget(b)
        drow.addStretch(1)
        dl.addLayout(drow)
        self.dt_table = QTableWidget(0, 2)
        self.dt_table.setHorizontalHeaderLabels(["Vorlage", "Vorschau"])
        self.dt_table.verticalHeader().hide()
        self.dt_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.dt_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.dt_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.dt_table.setShowGrid(False)
        dl.addWidget(self.dt_table, 1)
        ll.addWidget(dc, 1)
        split.addWidget(left)

        # Rechts: Meme-Stile & Stil-Lernen
        sc, sl = card((12, 10, 12, 10), spacing=6)
        sl.addWidget(heading("Meme-Stile"))
        srow = QHBoxLayout()
        self.learn_style_btn = button("Stil lernen", "primary", "Lernt Schrift, Farbe, Animation & FPS aus deinen Memes")
        self.learn_style_btn.clicked.connect(self._learn_style)
        self.s_fav_btn = button("Favorit", "ghost", icon="star")
        self.s_fav_btn.clicked.connect(self._toggle_style_fav)
        self.s_del_btn = button("Löschen", "danger")
        self.s_del_btn.clicked.connect(self._delete_style)
        for b in (self.learn_style_btn, self.s_fav_btn, self.s_del_btn):
            srow.addWidget(b)
        srow.addStretch(1)
        sl.addLayout(srow)
        self.s_table = QTableWidget(0, 4)
        self.s_table.setHorizontalHeaderLabels(["★", "Stil", "Schrift", "Anim"])
        self.s_table.verticalHeader().hide()
        self.s_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.s_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.s_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.s_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.s_table.setShowGrid(False)
        sl.addWidget(self.s_table, 1)
        split.addWidget(sc)
        split.setSizes([520, 420])

        self._kw_rows: list[dict] = []
        self._dt_rows: list[dict] = []
        self._style_rows: list = []
        return split

    def reload(self) -> None:
        presets.seed_all_presets(self.conn)
        styles.seed_styles(self.conn)
        self._reload_hashtags()
        self._reload_titles()
        self._reload_more()

    def _reload_hashtags(self) -> None:
        self._groups = presets.list_hashtag_groups(
            self.conn, query=self.h_search.text().strip(), favorites_only=self.h_fav.isChecked()
        )
        self.g_table.setRowCount(len(self._groups))
        for i, g in enumerate(self._groups):
            for c, v in enumerate(("★" if g["favorite"] else "", g["name"], str(len(g["tags"])))):
                self.g_table.setItem(i, c, QTableWidgetItem(v))
        if self._groups:
            self.g_table.selectRow(0)
            self._show_group(0)
        else:
            self._show_group(-1)

    def _show_group(self, row: int) -> None:
        g = self._groups[row] if 0 <= row < len(self._groups) else None
        if g is None:
            self.g_title.setText("Gruppe auswählen")
            self.g_desc.setText("")
            self.g_tags_preview.clear()
            return
        self.g_title.setText(f"{g['name']} ({len(g['tags'])})")
        self.g_desc.setText(g["description"] or "")
        self.g_tags_preview.setPlainText(" ".join(g["tags"]))

    def _current_group(self) -> dict | None:
        r = self.g_table.currentRow()
        return self._groups[r] if 0 <= r < len(self._groups) else None

    def _add_group(self) -> None:
        dlg = _GroupDialog(None, self)
        if dlg.exec() == QDialog.Accepted and dlg.name.text().strip():
            tags = dlg.tags.toPlainText().replace(",", " ").split()
            presets.create_hashtag_group(self.conn, dlg.name.text().strip(), tags, description=dlg.desc.text().strip())
            self._reload_hashtags()
            self.changed.emit()

    def _edit_group(self) -> None:
        g = self._current_group()
        if not g:
            return
        dlg = _GroupDialog(g, self)
        if dlg.exec() == QDialog.Accepted and dlg.name.text().strip():
            tags = dlg.tags.toPlainText().replace(",", " ").split()
            presets.create_hashtag_group(
                self.conn, dlg.name.text().strip(), tags, description=dlg.desc.text().strip(), group_id=g["group_id"]
            )
            self._reload_hashtags()
            self.changed.emit()

    def _add_tag_to_group(self) -> None:
        g = self._current_group()
        tag = self.new_tag_edit.text().strip()
        if g and tag:
            presets.add_hashtag_item(self.conn, g["group_id"], tag)
            self.new_tag_edit.clear()
            self._reload_hashtags()
            self.changed.emit()

    def _toggle_group_fav(self) -> None:
        g = self._current_group()
        if g:
            presets.toggle_group_favorite(self.conn, g["group_id"])
            self._reload_hashtags()
            self.changed.emit()

    def _delete_group(self) -> None:
        g = self._current_group()
        if g and QMessageBox.question(self, "Gruppe löschen", f"Gruppe „{g['name']}“ löschen?") == QMessageBox.Yes:
            presets.delete_hashtag_group(self.conn, g["group_id"])
            self._reload_hashtags()
            self.changed.emit()

    def _copy_selected_group(self) -> None:
        g = self._current_group()
        if g:
            QApplication.clipboard().setText(" ".join(g["tags"]))
            self.notify.emit(f"{len(g['tags'])} Hashtags kopiert.", "info")

    def _reload_titles(self) -> None:
        self._title_rows = presets.list_title_presets(
            self.conn, query=self.t_search.text().strip(), favorites_only=self.t_fav.isChecked()
        )
        self.t_table.setRowCount(len(self._title_rows))
        for i, tp in enumerate(self._title_rows):
            for c, v in enumerate(("★" if tp["favorite"] else "", tp["text"], f"{len(tp['text'])}/100", tp["category"])):
                self.t_table.setItem(i, c, QTableWidgetItem(v))

    def _add_title(self) -> None:
        dlg = _TitleDialog(None, self)
        if dlg.exec() == QDialog.Accepted and dlg.text.text().strip():
            presets.save_title_preset(self.conn, dlg.text.text().strip(), dlg.category.currentText().strip())
            self._reload_titles()
            self.changed.emit()

    def _edit_title(self) -> None:
        r = self.t_table.currentRow()
        if 0 <= r < len(self._title_rows):
            tp = self._title_rows[r]
            dlg = _TitleDialog(tp, self)
            if dlg.exec() == QDialog.Accepted and dlg.text.text().strip():
                presets.save_title_preset(self.conn, dlg.text.text().strip(), dlg.category.currentText().strip(), preset_id=tp["preset_id"])
                self._reload_titles()
                self.changed.emit()

    def _toggle_title_fav(self) -> None:
        r = self.t_table.currentRow()
        if 0 <= r < len(self._title_rows):
            presets.toggle_title_favorite(self.conn, self._title_rows[r]["preset_id"])
            self._reload_titles()
            self.changed.emit()

    def _delete_title(self) -> None:
        r = self.t_table.currentRow()
        if 0 <= r < len(self._title_rows):
            tp = self._title_rows[r]
            if QMessageBox.question(self, "Titel löschen", f"„{tp['text']}“ löschen?") == QMessageBox.Yes:
                presets.delete_title_preset(self.conn, tp["preset_id"])
                self._reload_titles()
                self.changed.emit()

    def _reload_more(self) -> None:
        self._kw_rows = presets.list_keyword_presets(self.conn)
        self.k_table.setRowCount(len(self._kw_rows))
        for i, kp in enumerate(self._kw_rows):
            chars = validation.youtube_tags_char_count(kp["keywords"])
            for c, v in enumerate((kp["name"], f"{chars}/500", ", ".join(kp["keywords"]))):
                self.k_table.setItem(i, c, QTableWidgetItem(v))

        self._dt_rows = presets.list_description_templates(self.conn)
        self.dt_table.setRowCount(len(self._dt_rows))
        for i, t in enumerate(self._dt_rows):
            for c, v in enumerate((t["name"], " ".join(t["body"].splitlines())[:65])):
                self.dt_table.setItem(i, c, QTableWidgetItem(v))

        self._style_rows = styles.list_styles(self.conn)
        self.s_table.setRowCount(len(self._style_rows))
        for i, s in enumerate(self._style_rows):
            for c, v in enumerate(("★" if s["favorite"] else "", s["name"], s["font_name"] or "Standard", s["animation"] or "none")):
                self.s_table.setItem(i, c, QTableWidgetItem(v))

    def _add_keyword_preset(self) -> None:
        dlg = _KeywordDialog(None, self)
        if dlg.exec() == QDialog.Accepted and dlg.name.text().strip():
            presets.save_keyword_preset(self.conn, dlg.name.text().strip(), dlg.kws.toPlainText())
            self._reload_more()
            self.changed.emit()

    def _edit_keyword_preset(self) -> None:
        r = self.k_table.currentRow()
        if 0 <= r < len(self._kw_rows):
            kp = self._kw_rows[r]
            dlg = _KeywordDialog(kp, self)
            if dlg.exec() == QDialog.Accepted and dlg.name.text().strip():
                presets.save_keyword_preset(self.conn, dlg.name.text().strip(), dlg.kws.toPlainText(), preset_id=kp["preset_id"])
                self._reload_more()
                self.changed.emit()

    def _delete_keyword_preset(self) -> None:
        r = self.k_table.currentRow()
        if 0 <= r < len(self._kw_rows):
            kp = self._kw_rows[r]
            if QMessageBox.question(self, "Löschen", f"Keyword-Set „{kp['name']}“ löschen?") == QMessageBox.Yes:
                presets.delete_keyword_preset(self.conn, kp["preset_id"])
                self._reload_more()
                self.changed.emit()

    def _add_desc_tpl(self) -> None:
        dlg = _DescTemplateDialog(None, self)
        if dlg.exec() == QDialog.Accepted and dlg.name.text().strip():
            presets.save_description_template(self.conn, dlg.name.text().strip(), dlg.body.toPlainText().strip(), pinned_comment=dlg.pin.text().strip())
            self._reload_more()
            self.changed.emit()

    def _edit_desc_tpl(self) -> None:
        r = self.dt_table.currentRow()
        if 0 <= r < len(self._dt_rows):
            t = self._dt_rows[r]
            dlg = _DescTemplateDialog(t, self)
            if dlg.exec() == QDialog.Accepted and dlg.name.text().strip():
                presets.save_description_template(
                    self.conn, dlg.name.text().strip(), dlg.body.toPlainText().strip(), pinned_comment=dlg.pin.text().strip(), template_id=t["template_id"]
                )
                self._reload_more()
                self.changed.emit()

    def _delete_desc_tpl(self) -> None:
        r = self.dt_table.currentRow()
        if 0 <= r < len(self._dt_rows):
            t = self._dt_rows[r]
            if QMessageBox.question(self, "Löschen", f"Vorlage „{t['name']}“ löschen?") == QMessageBox.Yes:
                presets.delete_description_template(self.conn, t["template_id"])
                self._reload_more()
                self.changed.emit()

    def _learn_style(self) -> None:
        res = styles.learn_preferred_style(self.conn)
        if not res["learned"]:
            self.notify.emit("Bearbeite oder rendere erst mindestens ein Meme, damit dein Stil gelernt werden kann.", "warn")
            return
        self._reload_more()
        self.changed.emit()
        self.notify.emit(f"Stil gelernt ({res['samples']} Projekt(e)): {res['font_name']} · {res['animation']}", "ok")

    def _toggle_style_fav(self) -> None:
        r = self.s_table.currentRow()
        if 0 <= r < len(self._style_rows):
            styles.toggle_favorite(self.conn, self._style_rows[r]["style_id"])
            self._reload_more()
            self.changed.emit()

    def _delete_style(self) -> None:
        r = self.s_table.currentRow()
        if 0 <= r < len(self._style_rows):
            s = self._style_rows[r]
            if QMessageBox.question(self, "Stil löschen", f"Stil „{s['name']}“ löschen?") == QMessageBox.Yes:
                styles.delete_style(self.conn, s["style_id"])
                self._reload_more()
                self.changed.emit()
