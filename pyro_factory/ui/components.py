"""Shared building blocks, so every screen looks and behaves the same: buttons, cards, page header, empty state, disclosure, toast."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLayout, QPushButton, QVBoxLayout, QWidget)

from pyro_factory.ui import icons, theme


def button(text: str = "", variant: str = "default", tip: str = "", icon: str | None = None) -> QPushButton:
    """The one way to make a button. variant: primary | default | ghost | danger."""
    b = QPushButton(text)
    if variant != "default":
        b.setProperty("variant", variant)
    if tip:
        b.setToolTip(tip)
    if icon:
        color = theme.ON_ACCENT if variant == "primary" else theme.MUTED
        b.setIcon(icons.icon(icon, color, size=16))
        b.setIconSize(QSize(16, 16))
    return b


def card(margins: tuple[int, int, int, int] = (16, 14, 16, 14), spacing: int = 8) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return f, lay


def heading(text: str) -> QLabel:
    """The small uppercase label above a group of fields."""
    h = QLabel(text.upper())
    h.setObjectName("h")
    return h


def divider() -> QFrame:
    d = QFrame()
    d.setObjectName("divider")
    d.setFixedHeight(1)
    return d


class PageHeader(QWidget):
    """Page title + one line saying what the page is for, and the page's main actions on the right (`actions` layout)."""

    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("pagetitle")
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)


class EmptyState(QWidget):
    """Shown instead of an empty screen: what is missing, why, and the one thing to do about it."""

    primary = Signal()
    secondary = Signal()

    def __init__(self, icon_name: str = "inbox", title: str = "", text: str = "", primary: str = "", secondary: str = "") -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        self.title = QLabel()
        self.title.setObjectName("title")
        self.title.setAlignment(Qt.AlignCenter)
        self.text = QLabel()
        self.text.setObjectName("muted")
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setWordWrap(True)
        self.text.setFixedWidth(440)
        self.primary_btn = button(variant="primary")
        self.secondary_btn = button()
        self.primary_btn.clicked.connect(self.primary)
        self.secondary_btn.clicked.connect(self.secondary)
        row = QHBoxLayout()
        row.setAlignment(Qt.AlignCenter)
        row.setSpacing(8)
        row.addWidget(self.primary_btn)
        row.addWidget(self.secondary_btn)
        lay.addWidget(self.icon, 0, Qt.AlignCenter)
        lay.addWidget(self.title, 0, Qt.AlignCenter)
        lay.addWidget(self.text, 0, Qt.AlignCenter)
        lay.addSpacing(6)
        lay.addLayout(row)
        self.set(icon_name, title, text, primary, secondary)

    def set(self, icon_name: str, title: str, text: str = "", primary: str = "", secondary: str = "") -> None:
        self.icon.setPixmap(icons.pixmap(icon_name, theme.FAINT, 40))
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))
        for b, label in ((self.primary_btn, primary), (self.secondary_btn, secondary)):
            b.setText(label)
            b.setVisible(bool(label))


class Disclosure(QWidget):
    """A section whose body is hidden until the title is clicked (progressive disclosure for the secondary details)."""

    def __init__(self, title: str, body: QWidget, expanded: bool = False) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.title, self.body = title.upper(), body
        self.head = QPushButton()
        self.head.setObjectName("disclose")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.clicked.connect(lambda: self.set_expanded(not self.body.isVisibleTo(self)))
        lay.addWidget(self.head)
        lay.addWidget(body)
        self.set_expanded(expanded)

    def set_expanded(self, on: bool) -> None:
        self.body.setVisible(on)
        self.head.setText(("▾  " if on else "▸  ") + self.title.replace("&", "&&"))      # "&" would be read as a shortcut marker


class Toast(QFrame):
    """A short message that floats at the bottom of the window and fades out by itself. It never blocks anything."""

    COLORS = {"info": theme.ACCENT, "ok": theme.SUCCESS, "warn": theme.WARNING, "error": theme.DANGER}

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("toast")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(10)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        self.label = QLabel()
        self.label.setWordWrap(True)
        lay.addWidget(self.dot, 0, Qt.AlignTop | Qt.AlignVCenter)
        lay.addWidget(self.label, 1)
        self.effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.effect)
        self.fade = QPropertyAnimation(self.effect, b"opacity", self)
        self.fade.setDuration(250)
        self.fade.setEasingCurve(QEasingCurve.OutCubic)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._hide)
        self.fade.finished.connect(self._done)
        self.hide()

    def show_message(self, text: str, kind: str = "info", ms: int = 6000) -> None:
        self.dot.setStyleSheet(f"background: {self.COLORS.get(kind, theme.ACCENT)}; border-radius: 4px;")
        self.label.setText(text)
        self.setFixedWidth(min(520, max(280, self.parentWidget().width() - 48)))
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()
        self.fade.stop()
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.start()
        self.timer.start(ms)

    def place(self) -> None:
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - 44)

    def _hide(self) -> None:
        self.fade.stop()
        self.fade.setStartValue(1.0)
        self.fade.setEndValue(0.0)
        self.fade.start()

    def _done(self) -> None:
        if self.effect.opacity() < 0.05:
            self.hide()


def fit_dialog(dialog) -> None:
    """The dialog is never smaller than its content (buttons and labels are not clipped, whatever the font)."""
    dialog.layout().setSizeConstraint(QLayout.SetMinimumSize)


class NextStep(QFrame):
    """The one line that says where the work stands and what to do next: a colour bar (kind), a sentence, and up to two actions.
    kinds: info (what to do next) · ok (done) · warn (blocked, with the way out) · busy (running)."""

    primary = Signal()
    secondary = Signal()
    ICON = {"info": "info", "ok": "check", "warn": "alert", "busy": "refresh"}

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("nextstep")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(18, 18)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.primary_btn = button(variant="primary")
        self.secondary_btn = button()
        self.primary_btn.clicked.connect(self.primary)
        self.secondary_btn.clicked.connect(self.secondary)
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.secondary_btn)
        lay.addWidget(self.primary_btn)
        self.setVisible(False)

    def set(self, kind: str, text: str, primary: str = "", secondary: str = "") -> None:
        color = {"info": theme.INFO, "ok": theme.SUCCESS, "warn": theme.WARNING, "busy": theme.ACCENT}[kind]
        self.setProperty("kind", kind)
        self.style().unpolish(self)
        self.style().polish(self)
        self.icon.setPixmap(icons.pixmap(self.ICON[kind], color, 18))
        self.text.setText(text)
        for b, label in ((self.primary_btn, primary), (self.secondary_btn, secondary)):
            b.setText(label)
            b.setVisible(bool(label))
        self.setVisible(bool(text))
