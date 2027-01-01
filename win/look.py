"""What Jarvis looks like on Windows: the orb, the light round the screen, his cursor."""

from __future__ import annotations

import ctypes
import math
import sys
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QConicalGradient, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

CYAN, AMBER = QColor(90, 209, 255), QColor(255, 184, 77)


def shade(c: QColor, a: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def smooth(x: float) -> float:
    t = min(1.0, max(0.0, x))
    return t * t * (3 - 2 * t)


class Glass(QWidget):
    """A see-through window that never takes clicks or the keyboard, and doesn't
    appear in the pictures Jarvis takes of the screen."""

    def __init__(self, clicks: bool = False) -> None:
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint
        super().__init__(None, flags if clicks else flags | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

    def showEvent(self, event) -> None:
        if sys.platform == "win32":
            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(self.winId())), 0x11)


class Orb(Glass):
    def __init__(self) -> None:
        super().__init__()
        self.state, self.level, self.shown, self.caption, self.who, self.card = "idle", 0.0, 0.0, "", "", None
        self.fade = self.goal = 0.0
        self.clock = QTimer(self, interval=33)
        self.clock.timeout.connect(self._tick)
        self.card_over = QTimer(self, singleShot=True)
        self.card_over.timeout.connect(lambda: setattr(self, "card", None))

    def appear(self, on: bool) -> None:
        self.goal = float(on)
        if on and not self.isVisible():
            s = QGuiApplication.primaryScreen().geometry()
            self.setGeometry(QRect(s.center().x() - 480, s.center().y() - 300, 960, 600))
            self.show()
            self.clock.start()

    def show_card(self, title: str, rows: list, seconds: float) -> None:
        self.card = (title, rows[:9]) if rows else None
        self.card_over.start(int(seconds * 1000))

    def _tick(self) -> None:
        self.fade += (self.goal - self.fade) * 0.3
        self.shown += (self.level - self.shown) * 0.3
        if not self.goal and self.fade < 0.02:  # gone means gone: nothing is drawn any more
            self.clock.stop()
            self.card = None
            return self.hide()
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.fade)
        t, c = time.monotonic(), AMBER if self.state == "thinking" else CYAN
        p.save()
        p.translate(480, 300)
        p.scale(180 / 170 * (0.7 + 0.3 * self.fade), 180 / 170 * (0.7 + 0.3 * self.fade))
        energy, spin, breathe = min(1.0, self.shown), t * (2.6 if self.state == "thinking" else 0.6), math.sin(t * 1.8) * 0.03
        g = QRadialGradient(0, 0, 84)
        g.setColorAt(0.1, shade(c, 0.3 + energy * 0.3))
        g.setColorAt(1, shade(c, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), 84, 84)
        p.setBrush(QColor(0, 0, 0, 153))
        p.drawEllipse(QPointF(0, 0), 62, 62)
        wave = QPainterPath()
        for i in range(121):
            a = i / 120 * 2 * math.pi
            r = 45 + breathe * 45 + (math.sin(a * 5 + t * 6) * 0.6 + math.sin(a * 9 - t * 8) * 0.4) * energy * 13
            q = QPointF(math.cos(a) * r, math.sin(a) * r)
            wave.lineTo(q) if i else wave.moveTo(q)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(c, 2))
        p.drawPath(wave)
        for r, n, gap, way, width in ((59, 3, 0.35, 1, 3), (67, 8, 0.25, -0.7, 1.5)):
            p.setPen(QPen(shade(c, 0.75), width, Qt.SolidLine, Qt.RoundCap))
            for i in range(n):
                p.drawArc(QRectF(-r, -r, 2 * r, 2 * r), int(-math.degrees(i * 2 * math.pi / n + spin * way) * 16), int(-360 / n * (1 - gap) * 16))
        p.setPen(QPen(shade(c, 0.4), 1))
        for i in range(48):
            a, r = i / 48 * 2 * math.pi, 76 if i % 4 else 79
            p.drawLine(QPointF(math.cos(a) * 73, math.sin(a) * 73), QPointF(math.cos(a) * r, math.sin(a) * r))
        core = 26 + energy * 13 + breathe * 30
        g = QRadialGradient(0, 0, core)
        for at, col in ((0, QColor("white")), (0.5, c), (1, shade(c, 0))):
            g.setColorAt(at, col)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), core, core)
        p.restore()
        if self.caption:
            self._words(p)
        if self.card:
            self._card(p, c)

    def _words(self, p: QPainter) -> None:
        p.setFont(QFont("Segoe UI", 13, QFont.Medium))
        wrap = Qt.AlignHCenter | Qt.TextWordWrap
        box = p.fontMetrics().boundingRect(QRect(0, 0, 490, 400), int(wrap), self.caption)
        r = QRect(480 - box.width() // 2, 412, box.width() + 2, min(box.height(), 150))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 200))
        p.drawRoundedRect(r.adjusted(-16, -10, 16, 10), 14, 14)
        p.setPen(QColor(255, 255, 255, 190 if self.who == "you" else 255))
        p.drawText(r, int(wrap), self.caption)

    def _card(self, p: QPainter, c: QColor) -> None:
        title, rows = self.card
        r = QRect(620, 300 - (30 + 44 * len(rows)) // 2, 320, 50 + 44 * len(rows))
        p.setPen(QPen(shade(c, 0.4), 1))
        p.setBrush(QColor(0, 0, 0, 205))
        p.drawRoundedRect(r, 16, 16)
        p.setPen(c)
        p.setFont(QFont("Segoe UI", 11, QFont.DemiBold))
        p.drawText(r.adjusted(18, 14, -18, 0), title)
        for i, row in enumerate(rows):
            y = r.top() + 44 + 44 * i
            p.setPen(QColor(255, 255, 255, 150))
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(QRect(638, y, 284, 16), row[0] if row else "")
            p.setPen(QColor("white"))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRect(638, y + 15, 284, 20), p.fontMetrics().elidedText(row[-1] if row else "", Qt.ElideRight, 284))


class EdgeGlow(Glass):
    """A soft light round the screen while he's with you. Drawn once and then only
    faded, so it costs next to nothing."""

    def __init__(self) -> None:
        super().__init__()
        self.goal, self.now, self.thinking, self.art = 0.0, 0.0, False, {}
        self.clock = QTimer(self, interval=33)
        self.clock.timeout.connect(self._tick)

    def light(self, strength: float, thinking: bool) -> None:
        self.goal = strength
        if thinking != self.thinking:
            self.thinking = thinking
            self.update()
        if strength and not self.isVisible():
            self.setGeometry(QGuiApplication.primaryScreen().geometry())
            self.setWindowOpacity(0)
            self.show()
        self.clock.start()

    def _tick(self) -> None:
        self.now += (self.goal - self.now) * 0.25
        if abs(self.now - self.goal) < 0.01:
            self.now = self.goal
            self.clock.stop()
        self.setWindowOpacity(self.now)
        if not self.now:
            self.hide()

    def paintEvent(self, _) -> None:
        key = (self.width(), self.height(), self.thinking)
        if key not in self.art:
            self.art = {k: v for k, v in self.art.items() if k[:2] == key[:2]} | {key: self._draw()}
        QPainter(self).drawPixmap(0, 0, self.art[key])

    def _draw(self) -> QPixmap:
        pix = QPixmap(self.size())
        pix.fill(Qt.transparent)
        a, b = (AMBER, QColor(255, 55, 95)) if self.thinking else (CYAN, QColor(77, 115, 255))
        g = QConicalGradient(self.width() / 2, self.height() / 2, 40)
        for at, col in ((0, a), (0.25, shade(a, 0.35)), (0.5, b), (0.75, shade(a, 0.35)), (1, a)):
            g.setColorAt(at, col)
        p = QPainter(pix)
        p.setBrush(Qt.NoBrush)
        for i in range(30):
            p.setOpacity((1 - i / 30) ** 2.2 * (1 if i < 2 else 0.75))
            p.setPen(QPen(g, 1))
            p.drawRect(QRectF(i + 0.5, i + 0.5, self.width() - 2 * i - 1, self.height() - 2 * i - 1))
        p.end()
        return pix


class Cursor(Glass):
    """His own cursor. It is a small window that moves, not a layer over the screen."""

    R = 40

    def __init__(self) -> None:
        super().__init__()
        self.resize(150, 90)
        self.start, self.a, self.b, self.took = 0.0, None, QPointF(600, 60), 0.3
        self.clock = QTimer(self, interval=16)
        self.clock.timeout.connect(self._tick)
        self.over = QTimer(self, singleShot=True)
        self.over.timeout.connect(self.leave)

    def fly(self, x: float, y: float, seconds: float) -> None:
        self.a, self.b = QPointF(self.b), QPointF(x, y)
        self.start, self.took = time.monotonic(), seconds
        self._tick()
        self.show()
        self.clock.start()
        self.over.start(14000)

    def leave(self) -> None:
        self.clock.stop()
        self.hide()

    def _tick(self) -> None:
        since = time.monotonic() - self.start
        k = smooth(since / self.took)
        at = self.a + (self.b - self.a) * k
        self.move(int(at.x()) - self.R, int(at.y()) - self.R)
        self.update()
        if since > self.took + 0.6:
            self.clock.stop()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        since = (time.monotonic() - self.start - self.took) / 0.5
        if 0 <= since < 1:  # a ripple where he clicks
            p.setPen(QPen(shade(CYAN, 1 - since), 2))
            p.drawEllipse(QPointF(self.R, self.R), 6 + 28 * since, 6 + 28 * since)
        arrow = QPainterPath(QPointF(self.R, self.R))
        for x, y in ((0, 20), (5, 15.5), (9, 23), (12.5, 21), (8.5, 14), (15, 14)):
            arrow.lineTo(self.R + x, self.R + y)
        arrow.closeSubpath()
        p.setPen(QPen(QColor(0, 0, 0, 180), 1.5))
        p.setBrush(CYAN)
        p.drawPath(arrow)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 180))
        p.drawRoundedRect(QRectF(self.R + 15, self.R + 21, 46, 18), 6, 6)
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.drawText(QRectF(self.R + 15, self.R + 21, 46, 18), Qt.AlignCenter, "Jarvis")


class Pill(Glass):
    """What he's doing with the cursor, with a Stop button; or a question to answer."""

    stop, answer = Signal(), Signal(bool)

    def __init__(self) -> None:
        super().__init__(clicks=True)
        self.words = QLabel(wordWrap=True)
        self.words.setStyleSheet("color:white; font:10pt 'Segoe UI'; background:transparent;")
        self.buttons = {n: QPushButton(n) for n in ("Yes", "No", "Stop")}
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 12, 14, 12)
        row.addWidget(self.words, 1)
        for n, b in self.buttons.items():
            b.setStyleSheet(f"QPushButton{{color:{'black' if n == 'Yes' else 'white'}; background:{CYAN.name() if n == 'Yes' else '#4a4a4f'}; border:0; border-radius:8px;"
                            "padding:7px 14px; font:600 10pt 'Segoe UI';}")  # fmt: skip
            row.addWidget(b)
        self.buttons["Stop"].clicked.connect(self.stop)
        self.buttons["Yes"].clicked.connect(lambda: self.answer.emit(True))
        self.buttons["No"].clicked.connect(lambda: self.answer.emit(False))

    def put(self, text: str, asking: bool) -> None:
        self.words.setText(text)
        for n, b in self.buttons.items():
            b.setVisible((n != "Stop") == asking)
        self.setFixedWidth(460)
        self.adjustSize()
        s = QGuiApplication.primaryScreen().availableGeometry()
        self.move(s.center().x() - 230, s.top() + 24)
        self.show()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(shade(CYAN, 0.35), 1))
        p.setBrush(QColor(20, 20, 24, 240))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 18, 18)


def icon(size: int = 64) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 64
    p.setBrush(QColor(12, 18, 28))
    p.setPen(QPen(CYAN, 4 * k))
    p.drawEllipse(QRectF(4 * k, 4 * k, 56 * k, 56 * k))
    g = QRadialGradient(32 * k, 32 * k, 18 * k)
    for at, col in ((0, QColor("white")), (0.6, CYAN), (1, shade(CYAN, 0))):
        g.setColorAt(at, col)
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawEllipse(QPointF(32 * k, 32 * k), 18 * k, 18 * k)
    p.end()
    return pix


if __name__ == "__main__":  # python look.py Jarvis.ico : draws the program's icon
    app = QApplication(sys.argv)
    icon(256).save(sys.argv[1])
