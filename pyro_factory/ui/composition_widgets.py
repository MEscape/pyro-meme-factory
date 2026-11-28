"""Widgets of the composition studio: the preview canvas (drag / wheel / snapping overlay), the preview sound, and the Size / X / Y editor that
meme, background and text all share (spin boxes with arrows; dragging up or down on a number changes it quickly, Shift = fine)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QRectF, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QSlider, QWidget

from pyro_factory.ui import theme

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:                                  # no sound in the preview; the render does not depend on it
    QMediaPlayer = None


class PreviewCanvas(QWidget):
    """Draws one 9:16 picture as large as fits, centred, with a message when there is none. The mouse moves (drag) and scales (wheel) things
    in it; while dragging, the moved thing's outline and the guide lines it snaps to are drawn on top. Alt switches snapping off."""
    pressed = Signal(float, float)                 # cursor as a fraction of the picture
    dragged = Signal(float, float, bool)           # movement as a fraction of the picture size, snapping disabled
    wheeled = Signal(float, float, float, bool)    # wheel steps, cursor x / y as a fraction of the picture, over a text
    released = Signal()
    picked = Signal(float, float, float, float)    # a rectangle drawn in pick mode, as fractions of the picture

    def __init__(self) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.message = ""
        self.box: tuple | None = None
        self.hover_box: tuple | None = None            # outline of what a press at the cursor would grab
        self.guides: list = []
        self._last = None
        self.pick_mode = False
        self._pick_from: tuple[float, float] | None = None
        self.text_at = lambda fx, fy: False            # the page tells whether a point is on a text (wheel meaning)
        self.hover_at = lambda fx, fy: None            # the page tells what is under the cursor: (kind, box) or None
        self.setMouseTracking(True)
        self.setMinimumSize(200, 300)

    def show_image(self, img: QImage | None, message: str = "") -> None:
        self.image, self.message = img, message
        self.setCursor(Qt.OpenHandCursor if img is not None else Qt.ArrowCursor)
        self.update()

    def set_overlay(self, box: tuple | None, guides: list) -> None:
        self.box, self.guides = box, guides
        self.update()

    def _rect(self) -> QRect:
        h = self.height()
        w = round(h * 9 / 16)
        if w > self.width():
            w, h = self.width(), round(self.width() * 16 / 9)
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h)

    def _frac(self, pos) -> tuple[float, float]:
        r = self._rect()
        return (pos.x() - r.x()) / r.width(), (pos.y() - r.y()) / r.height()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#08090c"))
        if self.image is None:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect().adjusted(24, 0, -24, 0), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return
        r = self._rect()
        p.drawImage(r, self.image)
        p.setClipRect(r)
        if self.hover_box and self._last is None:
            p.setPen(QPen(QColor(91, 141, 239, 200), 1))
            x0, y0, x1, y1 = self.hover_box
            p.drawRect(QRect(round(r.x() + x0 * r.width()), round(r.y() + y0 * r.height()), round((x1 - x0) * r.width()), round((y1 - y0) * r.height())))
        if self.box:
            p.setPen(QPen(QColor(255, 255, 255, 190), 1, Qt.DashLine))
            x0, y0, x1, y1 = self.box
            p.drawRect(QRect(round(r.x() + x0 * r.width()), round(r.y() + y0 * r.height()), round((x1 - x0) * r.width()), round((y1 - y0) * r.height())))
        p.setPen(QPen(QColor("#ff4fa3"), 2))
        for kind, v in self.guides:
            if kind == "v":
                x = round(r.x() + v * r.width())
                p.drawLine(x, r.top(), x, r.bottom())
            else:
                y = round(r.y() + v * r.height())
                p.drawLine(r.left(), y, r.right(), y)

    def mousePressEvent(self, e) -> None:
        if self.image is not None and e.button() == Qt.LeftButton:
            if self.pick_mode:                                     # draw a rectangle instead of dragging something
                self._pick_from = self._frac(e.position())
                self.setCursor(Qt.CrossCursor)
                return
            self._last = e.position()
            self.setCursor(Qt.ClosedHandCursor)
            self.pressed.emit(*self._frac(e.position()))

    def mouseMoveEvent(self, e) -> None:
        r = self._rect()
        if self._pick_from is not None:
            fx, fy = self._frac(e.position())
            a, b = self._pick_from
            self.set_overlay((min(a, fx), min(b, fy), max(a, fx), max(b, fy)), [])
        elif self._last is not None:
            self.dragged.emit((e.position().x() - self._last.x()) / r.width(), (e.position().y() - self._last.y()) / r.height(),
                              bool(e.modifiers() & Qt.AltModifier))
            self._last = e.position()
        elif self.image is not None:
            if self.pick_mode:
                self.setCursor(Qt.CrossCursor)
                return
            hit = self.hover_at(*self._frac(e.position()))
            box = hit[1] if hit else None
            if box != self.hover_box:
                self.hover_box = box
                self.update()
            self.setCursor(Qt.SizeAllCursor if hit and hit[0] == "text" else Qt.OpenHandCursor)

    def leaveEvent(self, _e) -> None:
        if self.hover_box is not None:
            self.hover_box = None
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._pick_from is not None:
            a, b = self._pick_from
            fx, fy = self._frac(e.position())
            self._pick_from = None
            self.set_overlay(None, [])
            if abs(fx - a) > 0.01 and abs(fy - b) > 0.01:
                self.picked.emit(min(a, fx), min(b, fy), max(a, fx), max(b, fy))
            return
        if self._last is not None:
            self._last = None
            self.setCursor(Qt.OpenHandCursor)
            self.set_overlay(None, [])
            self.released.emit()

    def wheelEvent(self, e) -> None:
        if self.image is not None:
            fx, fy = self._frac(e.position())
            self.wheeled.emit(e.angleDelta().y() / 120, fx, fy, bool(self.text_at(fx, fy)))
            self.released.emit()


class _Sound:
    """Plays the sound of one video file in the preview (no picture). Optional: without QtMultimedia the preview is silent."""

    def __init__(self, parent) -> None:
        self.path: Path | None = None
        self.active = False                          # playing right now because the playhead is inside its part of the sequence
        self.player = self.out = None
        if QMediaPlayer is not None:
            self.player, self.out = QMediaPlayer(parent), QAudioOutput(parent)
            self.player.setAudioOutput(self.out)
            self.player.setLoops(QMediaPlayer.Loops.Infinite)

    def set(self, path: Path | None, muted: bool, volume: float = 1.0) -> None:
        if self.player is None:
            return
        self.out.setMuted(muted or path is None)
        self.out.setVolume(max(0.0, min(1.0, volume)))              # Qt cannot amplify: above 100 % is only heard in the render
        if path != self.path:
            self.path = path
            self.player.setSource(QUrl.fromLocalFile(str(path)) if path else QUrl())

    def play(self, sec: float) -> None:
        if self.player is not None and self.path:
            self.player.setPosition(int(sec * 1000))
            self.player.play()

    def pause(self) -> None:
        if self.player is not None:
            self.player.pause()

    def seek(self, sec: float) -> None:
        if self.player is not None and self.path:
            self.player.setPosition(int(sec * 1000))


class ScrubSpin(QDoubleSpinBox):
    """A number with arrows that can also be dragged: press on the number and move up (more) or down (less). Shift = ten times finer."""

    def __init__(self, low: float, high: float, per_pixel: float, suffix: str = " %") -> None:
        super().__init__()
        self.setRange(low, high)
        self.setDecimals(1)
        self.setSingleStep(1.0)
        self.setSuffix(suffix)
        self.setKeyboardTracking(False)                 # typing commits with Enter
        self.setAlignment(Qt.AlignRight)
        self.per_pixel = per_pixel
        self._press: tuple[float, float] | None = None
        self._moved = False
        self.lineEdit().installEventFilter(self)
        self.lineEdit().setCursor(Qt.SizeVerCursor)
        self.setToolTip("Arrows or type to set it, or press on the number and drag up / down (Shift = fine).")

    def eventFilter(self, obj, e) -> bool:
        if obj is self.lineEdit():
            t = e.type()
            if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
                self._press, self._moved = (e.globalPosition().y(), self.value()), False
            elif t == QEvent.MouseMove and self._press is not None and e.buttons() & Qt.LeftButton:
                dy = self._press[0] - e.globalPosition().y()
                if abs(dy) > 3 or self._moved:
                    self._moved = True
                    k = self.per_pixel * (0.1 if e.modifiers() & Qt.ShiftModifier else 1.0)
                    self.setValue(self._press[1] + dy * k)
                    return True
            elif t == QEvent.MouseButtonRelease and self._press is not None:
                moved, self._press = self._moved, None
                if moved:
                    return True
        return super().eventFilter(obj, e)


class PlacementBox(QWidget):
    """Size, X and Y of one thing in the frame (meme, background or text). X / Y are the CENTRE of the thing in percent of the frame
    (50 / 50 = middle). Emits changed(field, percent) when you edit a field; set_values() updates them without emitting."""
    changed = Signal(str, float)

    def __init__(self, size_range: tuple[int, int]) -> None:
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(*size_range)
        self.size = ScrubSpin(size_range[0], size_range[1], 1.0)
        self.x = ScrubSpin(-100, 200, 0.25)
        self.y = ScrubSpin(-100, 200, 0.25)
        grid.addWidget(QLabel("Size"), 0, 0)
        grid.addWidget(self.slider, 0, 1, 1, 3)
        grid.addWidget(self.size, 0, 4)
        grid.addWidget(QLabel("X"), 1, 0)
        grid.addWidget(self.x, 1, 1, 1, 2)
        grid.addWidget(QLabel("Y"), 1, 3, Qt.AlignRight)
        grid.addWidget(self.y, 1, 4)
        grid.setColumnStretch(1, 1)
        self.slider.valueChanged.connect(lambda v: self.changed.emit("size", float(v)))
        self.size.valueChanged.connect(lambda v: self.changed.emit("size", v))
        self.x.valueChanged.connect(lambda v: self.changed.emit("x", v))
        self.y.valueChanged.connect(lambda v: self.changed.emit("y", v))
        self.slider.valueChanged.connect(lambda v: self._set(self.size, v))
        self.size.valueChanged.connect(lambda v: self._set(self.slider, round(v)))

    @staticmethod
    def _set(widget, value) -> None:
        widget.blockSignals(True)
        widget.setValue(value)
        widget.blockSignals(False)

    def set_values(self, size: float | None, x: float | None, y: float | None) -> None:
        """Percent values; None greys the whole box out."""
        on = size is not None
        self.setEnabled(on)
        if on:
            for w, v in ((self.slider, round(size)), (self.size, size), (self.x, x), (self.y, y)):
                self._set(w, v)


class TextTimeline(QWidget):
    """When each text is shown: one bar per text along the length of the meme. Drag a bar's ends to change when it appears and disappears, drag
    the bar to move it, click the empty area to jump there. A text without times is shown the whole time (a dashed bar)."""
    selected = Signal(int)                       # layer id
    changed = Signal(int, object, object)        # layer id, start, end (seconds of the finished video) while dragging
    finished = Signal()
    seek = Signal(float)

    ROW, TOP, EDGE = 18, 16, 7

    def __init__(self) -> None:
        super().__init__()
        self.segments: list[tuple[float, float, str]] = []         # (start, end, label) of the clips: faint bands behind the text bars
        self.rows: list[tuple[int, str, float | None, float | None]] = []
        self.length, self.playhead, self.sel = 1.0, 0.0, None
        self._drag: dict | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(self.TOP + self.ROW + 6)

    def set_data(self, rows: list, length: float, playhead: float, selected: int | None, segments: list | None = None) -> None:
        self.rows, self.length, self.playhead, self.sel = rows, max(length, 0.1), playhead, selected
        self.segments = segments or []
        self.setFixedHeight(self.TOP + self.ROW * max(1, min(len(rows), 8)) + 6)
        self.update()

    def _x(self, t: float) -> float:
        return 6 + (self.width() - 12) * min(max(t / self.length, 0.0), 1.0)

    def _t(self, x: float) -> float:
        return min(max((x - 6) / max(1, self.width() - 12), 0.0), 1.0) * self.length

    def _bar(self, i: int) -> QRectF:
        _id, _l, a, b = self.rows[i]
        x0, x1 = self._x(a or 0.0), self._x(self.length if b is None else b)
        return QRectF(x0, self.TOP + i * self.ROW + 2, max(4.0, x1 - x0), self.ROW - 4)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0f1218"))
        for k, (a, b, _label) in enumerate(self.segments):          # the clips, as alternating bands, so a text can be lined up with them
            if k % 2:
                p.fillRect(QRectF(self._x(a), self.TOP - 2, self._x(b) - self._x(a), self.height() - self.TOP + 2), QColor(255, 255, 255, 10))
        p.setPen(QColor(theme.MUTED))
        step = 1 if self.length <= 12 else 5 if self.length <= 60 else 10
        for k in range(0, int(self.length) + 1, step):
            x = self._x(k)
            p.drawLine(int(x), self.TOP - 4, int(x), self.TOP - 1)
            p.drawText(int(x) + 2, 11, f"{k}s")
        for i, (lid, label, a, b) in enumerate(self.rows[:8]):
            r = self._bar(i)
            always = a is None and b is None
            col = QColor(theme.ACCENT if lid == self.sel else "#46556f")
            p.setPen(QPen(QColor("#9db8f5"), 1, Qt.DashLine) if always else QPen(Qt.NoPen))
            p.setBrush(QColor(col.red(), col.green(), col.blue(), 90 if always else 255))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor("#e7e9ee"))
            p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, label)
        x = self._x(self.playhead)
        p.setPen(QPen(QColor("#ff4fa3"), 2))
        p.drawLine(int(x), 0, int(x), self.height())

    def _hit(self, pos) -> tuple[int, str] | None:
        for i in range(min(len(self.rows), 8)):
            r = self._bar(i)
            if r.adjusted(-2, 0, 2, 0).contains(pos):
                edge = "start" if pos.x() <= r.left() + self.EDGE else "end" if pos.x() >= r.right() - self.EDGE else "move"
                return i, edge
        return None

    def mousePressEvent(self, e) -> None:
        hit = self._hit(e.position())
        if hit is None:
            self.seek.emit(self._t(e.position().x()))
            return
        i, mode = hit
        lid, _l, a, b = self.rows[i]
        self.selected.emit(lid)
        self._drag = {"i": i, "mode": mode, "t": self._t(e.position().x()), "a": a if a is not None else 0.0, "b": b if b is not None else self.length}

    def mouseMoveEvent(self, e) -> None:
        d = self._drag
        if d is None:
            hit = self._hit(e.position())
            self.setCursor(Qt.SizeHorCursor if hit and hit[1] != "move" else Qt.OpenHandCursor if hit else Qt.ArrowCursor)
            return
        t = self._t(e.position().x())
        delta = t - d["t"]
        a, b = d["a"], d["b"]
        if d["mode"] == "start":
            a = min(max(a + delta, 0.0), b - 0.2)
        elif d["mode"] == "end":
            b = max(min(b + delta, self.length), a + 0.2)
        else:
            span = b - a
            a = min(max(a + delta, 0.0), self.length - span)
            b = a + span
        a, b = round(a, 1), round(b, 1)
        lid = self.rows[d["i"]][0]
        self.rows[d["i"]] = (lid, self.rows[d["i"]][1], a, b)
        self.changed.emit(lid, a, b)
        self.update()

    def mouseReleaseEvent(self, _e) -> None:
        if self._drag is not None:
            self._drag = None
            self.finished.emit()


KIND_COLOR = {"meme": "#3d8f5a", "video": "#4a6fb5", "image": "#a5733a"}


class SequenceStrip(QWidget):
    """The finished video as a row of clips (the meme, videos, images) along the time axis. Click selects, drag a clip's right edge to change how
    long it is, drag a clip sideways to put it before or after another. Black fades are shown where clips join."""
    selected = Signal(int)                       # index
    resized = Signal(int, float)                 # index, new length in seconds (on release)
    reordered = Signal(int, int)                 # from index, to index

    H = 46

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[str, str, float]] = []   # (kind, label, seconds)
        self.fade = 0.5
        self.sel = 0
        self._drag: dict | None = None
        self.setFixedHeight(self.H)
        self.setMouseTracking(True)

    def set_data(self, items: list, selected: int, fade: float) -> None:
        self.items, self.sel, self.fade = items, selected, fade
        self.update()

    def _total(self) -> float:
        return max(sum(d for _k, _l, d in self.items), 0.1)

    def _rects(self, lengths: list[float] | None = None) -> list[QRectF]:
        lengths = lengths or [d for _k, _l, d in self.items]
        total, w, x, out = max(sum(lengths), 0.1), self.width() - 12, 6.0, []
        for d in lengths:
            out.append(QRectF(x, 4, max(8.0, w * d / total), self.H - 8))
            x += w * d / total
        return out

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0f1218"))
        lengths = [d for _k, _l, d in self.items]
        if self._drag and self._drag["mode"] == "resize":
            lengths = list(lengths)
            lengths[self._drag["i"]] = self._drag["len"]
        for i, (r, (kind, label, _d)) in enumerate(zip(self._rects(lengths), self.items)):
            p.setBrush(QColor(KIND_COLOR.get(kind, "#555")))
            p.setPen(QPen(QColor("#ffffff"), 2) if i == self.sel else QPen(QColor("#0f1218"), 1))
            rr = r.translated(self._drag["dx"], 0) if self._drag and self._drag["mode"] == "move" and self._drag["i"] == i else r
            p.drawRoundedRect(rr, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.drawText(rr.adjusted(6, 2, -4, -2), Qt.AlignLeft | Qt.AlignTop, f"{label}")
            p.setPen(QColor("#dfe6f5"))
            p.drawText(rr.adjusted(6, 2, -4, -4), Qt.AlignLeft | Qt.AlignBottom, f"{lengths[i]:.1f} s")
            if i < len(self.items) - 1 and self.fade > 0:                 # the black fade at a join
                p.fillRect(QRectF(rr.right() - 5, rr.top() + 2, 10, rr.height() - 4), QColor(0, 0, 0, 170))

    def _hit(self, pos) -> tuple[int, str] | None:
        for i, r in enumerate(self._rects()):
            if r.adjusted(-3, 0, 3, 0).contains(pos):
                return i, ("edge" if pos.x() >= r.right() - 8 else "body")
        return None

    def mousePressEvent(self, e) -> None:
        hit = self._hit(e.position())
        if hit is None:
            return
        i, part = hit
        self.sel = i
        self.selected.emit(i)
        self._drag = {"i": i, "mode": "resize" if part == "edge" else "move", "x": e.position().x(), "dx": 0.0, "len": self.items[i][2]}
        self.update()

    def mouseMoveEvent(self, e) -> None:
        d = self._drag
        if d is None:
            hit = self._hit(e.position())
            self.setCursor(Qt.SizeHorCursor if hit and hit[1] == "edge" else Qt.OpenHandCursor if hit else Qt.ArrowCursor)
            return
        if d["mode"] == "resize":
            per_px = self._total() / max(1, self.width() - 12)
            d["len"] = max(0.2, self.items[d["i"]][2] + (e.position().x() - d["x"]) * per_px)
        else:
            d["dx"] = e.position().x() - d["x"]
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["mode"] == "resize":
            if abs(d["len"] - self.items[d["i"]][2]) > 0.04:
                self.resized.emit(d["i"], round(d["len"], 1))
        else:
            centres = [r.center().x() for r in self._rects()]
            x = centres[d["i"]] + d["dx"]
            target = min(range(len(centres)), key=lambda k: abs(centres[k] - x))
            if target != d["i"] and abs(d["dx"]) > 12:
                self.reordered.emit(d["i"], target)
        self.update()
