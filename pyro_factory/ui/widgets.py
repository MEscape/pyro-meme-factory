"""Reusable pieces of the review window: list model + delegate, chips, score breakdown, text timeline."""

from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QGridLayout, QHeaderView, QLabel, QLayout, QProgressBar, QSizePolicy,
                               QStyle, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pyro_factory.ui import theme
from pyro_factory.ui.data import COMPONENT_ORDER, headline, human

RECORD = Qt.UserRole


# ------------------------------------------------------------------ list
class VideoModel(QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        return self.rows[index.row()] if role == RECORD and index.isValid() else None

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def touch(self, row: int) -> None:
        self.dataChanged.emit(self.index(row), self.index(row))


class VideoDelegate(QStyledItemDelegate):
    H = 64

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), self.H)

    def paint(self, p: QPainter, opt, index) -> None:
        v = index.data(RECORD)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect.adjusted(4, 2, -4, -2))
        state = opt.state
        bg = theme.SELECT if state & QStyle.State_Selected else theme.HOVER if state & QStyle.State_MouseOver else theme.CARD
        path = QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.fillPath(path, QColor(bg))
        col = QColor(theme.VERDICT[v["auto_verdict"]])
        badge = QRectF(r.left() + 10, r.top() + (r.height() - 40) / 2, 44, 40)
        fill = QColor(col)
        fill.setAlpha(46)
        bp = QPainterPath()
        bp.addRoundedRect(badge, 8, 8)
        p.fillPath(bp, fill)
        p.setPen(col)
        f = QFont(opt.font)
        f.setPixelSize(17)
        f.setBold(True)
        p.setFont(f)
        p.drawText(badge, Qt.AlignCenter, f"{v['score']:.0f}")
        x = int(badge.right()) + 12
        label = v["review"]["label"]
        tag_text, tag_color = v["_tag"] if "_tag" in v else ((theme.LABEL_TEXT[label], theme.LABEL[label]) if label else ("", ""))
        tag_w = 0
        if tag_text:
            tf = QFont(opt.font)
            tf.setPixelSize(10)
            tf.setBold(True)
            tag_w = QFontMetrics(tf).horizontalAdvance(tag_text) + 14
            tag = QRectF(r.right() - tag_w - 8, r.top() + 8, tag_w, 17)
            tp = QPainterPath()
            tp.addRoundedRect(tag, 8, 8)
            p.fillPath(tp, QColor(tag_color))
            p.setFont(tf)
            p.setPen(QColor(theme.ON_ACCENT))
            p.drawText(tag, Qt.AlignCenter, tag_text)
            tag_w += 12
        title = QRect(x, int(r.top()) + 8, int(r.right()) - x - 10 - tag_w, 20)
        tf = QFont(opt.font)
        tf.setPixelSize(13)
        tf.setBold(True)
        p.setFont(tf)
        p.setPen(QColor(theme.TEXT))
        p.drawText(title, Qt.AlignVCenter | Qt.AlignLeft, QFontMetrics(tf).elidedText(headline(v), Qt.ElideRight, title.width()))
        sf = QFont(opt.font)
        sf.setPixelSize(11)
        p.setFont(sf)
        p.setPen(QColor(theme.MUTED))
        sub = f"@{v['creator']}  ·  ♥ {human(v['likes'])}  ·  ▶ {human(v['views'])}  ·  {theme.VERDICT_TEXT[v['auto_verdict']]}"
        sr = QRect(x, int(r.top()) + 31, int(r.right()) - x - 10, 18)
        p.drawText(sr, Qt.AlignVCenter | Qt.AlignLeft, QFontMetrics(sf).elidedText(sub, Qt.ElideRight, sr.width()))
        p.restore()


# ------------------------------------------------------------------ flow layout + chips
class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)
        self.invalidate()                                   # without this new chips keep their default 640x480 size until something else relayouts

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        if 0 <= i < len(self._items):
            self.invalidate()
            return self._items.pop(i)
        return None

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return self._lay(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        self._lay(rect, False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _lay(self, rect, test: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            sz = it.sizeHint()
            if x + sz.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self.spacing(), 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), sz))
            x += sz.width() + self.spacing()
            line = max(line, sz.height())
        return y + line - rect.y()


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().deleteLater()


def chip(text: str, kind: str = "category", tip: str = "", limit: int = 48) -> QLabel:
    text = text.replace("_", " ")
    shown = text if len(text) <= limit else text[:limit - 1].rstrip() + "…"
    c = QLabel(shown)
    c.setObjectName("chip")
    c.setProperty("kind", kind)
    if tip or shown != text:
        c.setToolTip((tip + "\n" if tip else "") + (text if shown != text else ""))
    return c


def pill(text: str, color: str) -> QLabel:
    c = QColor(color)
    p = QLabel(text)
    p.setObjectName("pill")
    p.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},0.18); color: {color};")
    return p


# ------------------------------------------------------------------ score breakdown
class ScoreBreakdown(QWidget):
    """One row per score component: value bar, weighted contribution, evidence (tooltip has the full text)."""

    def __init__(self) -> None:
        super().__init__()
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(5)
        self.rows: dict[str, tuple] = {}
        for i, name in enumerate(COMPONENT_ORDER):
            n = QLabel(name.replace("_", " "))
            n.setFixedWidth(80)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setFixedWidth(100)
            val = QLabel()
            val.setFixedWidth(40)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            ev = QLabel()
            ev.setObjectName("hint")
            ev.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            for c, w in enumerate((n, bar, val, ev)):
                g.addWidget(w, i, c)
            self.rows[name] = (n, bar, val, ev)
        g.setColumnStretch(3, 1)

    def show_components(self, comps: dict) -> None:
        for name, widgets in self.rows.items():
            c = comps.get(name)
            for w in widgets:
                w.setVisible(c is not None)
            if c is None:
                continue
            n, bar, val, ev = widgets
            v, contrib = c.get("value"), c.get("contribution")
            bar.setValue(0 if v is None else round(v * 100))
            known = v is not None
            bar.setStyleSheet("" if known else f"QProgressBar {{ background: {theme.HOVER}; }}")
            val.setText(f"+{contrib:.1f}" if contrib is not None else "—")
            ev.setText(", ".join(c.get("evidence", [])[:4]) if known else "unknown (not scored)")
            tip = f"{name}: value {'—' if v is None else format(v, '.2f')} × weight {c.get('weight') or 0:.2f}\n" + "\n".join(c.get("evidence", []))
            for w in widgets:
                w.setToolTip(tip)


# ------------------------------------------------------------------ text timeline
class Timeline(QWidget):
    """The creator's overlay text with start/end seconds (raw OCR incl. background text on request).
    Click a row to jump there; the rows showing right now are highlighted."""

    seek = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.raw = QCheckBox("Show all raw OCR text")
        self.raw.setToolTip("Including packaging and background text, not only the creator's overlay")
        lay.addWidget(self.raw)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Time", "Type", "Text"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setMinimumHeight(150)
        lay.addWidget(self.table)
        self._overlay: list[dict] = []
        self._obs: list[dict] = []
        self._shown: list[dict] = []
        self._active: set[int] = set()
        self.raw.toggled.connect(self._fill)
        self.table.cellClicked.connect(self._clicked)

    def set_rows(self, overlay: list[dict], obs: list[dict]) -> None:
        self._overlay, self._obs = overlay, obs
        self.raw.blockSignals(True)
        self.raw.setChecked(False)
        self.raw.blockSignals(False)
        self._fill()

    def _fill(self) -> None:
        if self.raw.isChecked():
            self._shown = [{"from": o["from"], "to": o["to"], "type": o["kind"].replace("_", " "), "text": o["text"].replace("\n", " / "),
                            "tip": f"OCR confidence {o.get('ocr_confidence') or 0:.2f}"} for o in self._obs]
        else:
            self._shown = [{"from": o["from"], "to": o["to"], "type": "overlay", "tip": "text as read by the AI; time from matching OCR",
                            "text": o["text"]} for o in self._overlay]
        self.table.setRowCount(len(self._shown))
        for i, o in enumerate(self._shown):
            when = f"{o['from']:.1f}–{o['to']:.1f}s" if o["from"] is not None else "—"
            for c, text in enumerate((when, o["type"], o["text"])):
                it = QTableWidgetItem(text)
                if c == 1:
                    it.setForeground(QColor(theme.MUTED))
                it.setToolTip(o["tip"])
                self.table.setItem(i, c, it)
        self.table.resizeRowsToContents()
        self._active = set()

    def _clicked(self, row: int, _col: int) -> None:
        if self._shown[row]["from"] is not None:
            self.seek.emit(self._shown[row]["from"])

    def highlight(self, sec: float) -> None:
        now = {i for i, o in enumerate(self._shown) if o["from"] is not None and o["from"] - 0.25 <= sec <= o["to"] + 0.25}
        if now == self._active:
            return
        for i in self._active ^ now:
            for c in range(3):
                it = self.table.item(i, c)
                if it:
                    it.setBackground(QColor("#1f3a2c") if i in now else QColor(0, 0, 0, 0))
        self._active = now
