"""The Jarvis window on Windows: what he's doing, the phone, his memory, settings, setup."""

from __future__ import annotations

import time
import webbrowser

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QProgressBar, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)  # fmt: skip

STYLE = """
* { font-family: 'Segoe UI'; font-size: 10.5pt; color: #eee; }
QWidget#main, QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget { background: #1e1e20; border: 0; }
QListWidget { background: #242427; border: 0; padding: 10px 8px; outline: 0; }
QListWidget::item { padding: 9px 12px; border-radius: 7px; }
QListWidget::item:selected { background: #38383c; }
QLineEdit, QComboBox { background: #29292c; border: 1px solid #3c3c40; border-radius: 6px; padding: 7px 10px; }
QComboBox QAbstractItemView { background: #29292c; }
QPushButton { background: #3a3a3e; border: 0; border-radius: 7px; padding: 8px 15px; }
QPushButton:hover { background: #48484d; }
QPushButton:disabled { color: #777; background: #2b2b2e; }
QProgressBar { background: #333; border: 0; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #5ad1ff; border-radius: 3px; }
QLabel#title { font-size: 16pt; font-weight: 600; }
QLabel#note { color: #a0a0a6; }
QLabel#warn { background: #4a3512; color: #ffd08a; border-radius: 7px; padding: 10px 14px; }
QFrame#line { background: #333; max-height: 1px; }
"""
VOICES = (("British man", "bm_george"), ("Deep British man", "bm_lewis"), ("British woman", "bf_emma"), ("American man", "am_michael"), ("American woman", "af_heart"))
PAGES = ("Activity", "Phone", "Memory", "Settings", "Setup")


def label(text: str, kind: str = "", wrap: bool = True) -> QLabel:
    w = QLabel(text, wordWrap=wrap)
    w.setObjectName(kind)
    w.setTextFormat(Qt.PlainText)  # titles and answers may hold anything; never treat them as markup
    return w


def button(text: str, do) -> QPushButton:
    b = QPushButton(text)
    b.clicked.connect(lambda: do())
    return b


class Window(QWidget):
    send = Signal(dict)

    def __init__(self, keep) -> None:
        super().__init__()
        self.keep = keep  # where the calling password lives: get(), set(text), login(on or None)
        self.jobs: dict[int, dict] = {}
        self.known, self.claude, self.mic_ok, self.ready = True, False, True, False
        self.setObjectName("main")
        self.setWindowTitle("Jarvis")
        self.setStyleSheet(STYLE)
        self.resize(880, 620)
        self.menu = QListWidget()
        self.menu.addItems(PAGES)
        self.menu.setFixedWidth(180)
        self.pages = QStackedWidget()
        self.trouble = label("", "warn")
        self.loading, self.bar = label("", "note"), QProgressBar(maximum=1000, textVisible=False)
        for w in (self.trouble, self.loading, self.bar):
            w.hide()
        side = QVBoxLayout()
        for w, stretch in ((self.trouble, 0), (self.loading, 0), (self.bar, 0), (self.pages, 1)):
            side.addWidget(w, stretch)
        side.setContentsMargins(26, 24, 26, 16)
        whole = QHBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.addWidget(self.menu)
        whole.addLayout(side, 1)
        for make in (self._activity, self._phone, self._memory, self._settings, self._setup):
            self.pages.addWidget(make())
        self.menu.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.menu.setCurrentRow(0)

    def open(self, page: str = "") -> None:
        if page:
            self.menu.setCurrentRow(PAGES.index(page))
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:  # closing the window leaves him listening
        event.ignore()
        self.hide()

    def _page(self, title: str, note: str) -> tuple[QScrollArea, QVBoxLayout]:
        inside = QWidget()
        box = QVBoxLayout(inside)
        box.setSpacing(14)
        box.setContentsMargins(0, 0, 12, 0)
        if title:
            box.addWidget(label(title, "title"))
        if note:
            box.addWidget(label(note, "note"))
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(inside)
        return scroll, box

    def set(self, key: str, value) -> None:
        self.send.emit({"event": "set", "key": key, "value": value})

    def say_trouble(self, text: str) -> None:
        self.trouble.setText(text)
        self.trouble.setVisible(bool(text))

    def progress(self, text: str, done: float) -> None:
        self.loading.setText(text)
        self.bar.setValue(int(done * 1000))
        self.loading.setVisible(bool(text))
        self.bar.setVisible(bool(text))

    # ----------------------------------------------------------------- activity

    def _activity(self) -> QWidget:
        page, box = self._page("", "")
        row, self.ask = QHBoxLayout(), QLineEdit(placeholderText="Type a request, or just say “Jarvis…”")
        self.ask.returnPressed.connect(self._typed)
        row.addWidget(self.ask, 1)
        row.addWidget(button("Send", self._typed))
        box.addLayout(row)
        self.list = QVBoxLayout()
        self.list.setSpacing(10)
        box.addLayout(self.list)
        box.addStretch(1)
        self._show_jobs()
        return page

    def _typed(self) -> None:
        if text := self.ask.text().strip():
            self.send.emit({"event": "type", "text": text})
            self.ask.clear()

    def job(self, m: dict) -> None:
        if m["title"] in ("Reporting", "Undoing", "Timer"):
            return
        self.jobs[m["id"]] = m
        while len(self.jobs) > 60:
            self.jobs.pop(min(self.jobs))
        if self.isVisible():
            self._show_jobs()

    def showEvent(self, _) -> None:
        self._show_jobs()

    @staticmethod
    def clear(box) -> None:
        while box.count():
            item = box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                Window.clear(item.layout())

    def _show_jobs(self) -> None:
        self.clear(self.list)
        if not self.jobs:
            self.list.addWidget(label("Nothing yet. Say “Jarvis, what can you do?”", "note"))
        for n in sorted(self.jobs, reverse=True)[:30]:
            m = self.jobs[n]
            active = m["state"] in ("running", "waiting", "cancelling")
            mark = {"completed": "✓", "failed": "!", "running": "…", "waiting": "?"}.get(m["state"], "–")
            row, words = QHBoxLayout(), QVBoxLayout()
            sign = label(mark, wrap=False)
            sign.setStyleSheet(f"color: {'#ffb84d' if mark == '!' else '#5ad1ff'}; font-weight: 700;")
            sign.setFixedWidth(22)
            row.addWidget(sign, 0, Qt.AlignTop)
            words.addWidget(label(m["title"][:1].upper() + m["title"][1:]))
            if more := (m["step"] if active or m["state"] == "failed" else m.get("answer") or m["step"]):
                words.addWidget(label(more, "note"))
            row.addLayout(words, 1)
            if active:
                stop = {"event": "stopjob", "id": n} if m.get("background") else {"event": "cancel"}
                row.addWidget(button("Stop", lambda e=stop: self.send.emit(e)), 0, Qt.AlignTop)
            else:
                row.addWidget(label(time.strftime("%I:%M %p", time.localtime(m["at"])).lstrip("0"), "note", False), 0, Qt.AlignTop)
            self.list.addLayout(row)
            line = QFrame()
            line.setObjectName("line")
            self.list.addWidget(line)

    # -------------------------------------------------------------------- phone

    def _phone(self) -> QWidget:
        page, box = self._page("Phone", "Jarvis can ring your phone for a real conversation, and you can ring him. Calls go over the internet between two free "
                               "Linphone accounts, so they cost nothing.")  # fmt: skip
        box.addWidget(label("1.  Make two free accounts, one for you and one for Jarvis. Each needs its own email address."))
        box.addWidget(button("Open the Sign-Up Page", lambda: webbrowser.open("https://subscribe.linphone.org/register/email")), 0, Qt.AlignLeft)
        box.addWidget(label("2.  Install Linphone on your phone, sign in with your account, and allow notifications."))
        box.addWidget(label("3.  Enter the accounts here. The password is kept in Windows Credential Manager."))
        form = QFormLayout()
        self.me, self.him, self.secret = QLineEdit(placeholderText="sam.phone"), QLineEdit(placeholderText="jarvis.sam"), QLineEdit(echoMode=QLineEdit.Password)
        for name, w in (("Your username", self.me), ("Jarvis's username", self.him), ("Jarvis's password", self.secret)):
            form.addRow(name, w)
        box.addLayout(form)
        self.ring, self.answer = QCheckBox("Let Jarvis ring me when he needs an answer and I'm not at the PC"), QCheckBox("Let me ring Jarvis (keeps a connection open)")
        for w in (self.ring, self.answer):
            w.setChecked(True)
            box.addWidget(w)
        row = QHBoxLayout()
        self.test = button("Ring Me Now", lambda: self.send.emit({"event": "testcall"}))
        self.test.setEnabled(False)
        row.addWidget(button("Save and Check", self._save_phone))
        row.addWidget(self.test)
        row.addStretch(1)
        box.addLayout(row)
        self.phone_state, self.calls = label(""), label("", "note")
        box.addWidget(self.phone_state)
        box.addWidget(self.calls)
        box.addStretch(1)
        return page

    def _save_phone(self) -> None:
        if not (self.me.text().strip() and self.him.text().strip()):
            return self.phone_state.setText("Both usernames are needed.")
        if self.secret.text():
            self.keep.set(self.secret.text())
            self.secret.clear()
        self.secret.setPlaceholderText("Saved" if self.keep.get() else "")
        self.phone_state.setText("Checking…")
        m = {"event": "phone", "jarvis": self.him.text().strip(), "me": self.me.text().strip(), "answer": self.answer.isChecked(), "ring": self.ring.isChecked(), "check": True}
        self.send.emit(m | ({"password": p} if (p := self.keep.get()) else {}))

    def phone_status(self, text: str) -> None:
        self.test.setEnabled(text == "ok")
        self.phone_state.setText("Jarvis is signed in." if text == "ok" else text[:1].upper() + text[1:])

    def planned(self, calls: list[dict]) -> None:
        self.calls.setText("\n".join(["Planned calls", *(f"{time.strftime('%a %I:%M %p', time.localtime(c['at']))}   {c['message']}" for c in calls)]) if calls else "")

    # ------------------------------------------------------------------- memory

    def _memory(self) -> QWidget:
        page, box = self._page("Memory", "What you've asked Jarvis to remember. Say “Jarvis, remember that…” to add something.")
        self.facts = QVBoxLayout()
        box.addLayout(self.facts)
        box.addStretch(1)
        return page

    # ----------------------------------------------------------------- settings

    def _settings(self) -> QWidget:
        page, box = self._page("Settings", "")
        form = QFormLayout()
        form.setVerticalSpacing(14)
        self.only, self.login = QCheckBox("Only answer my voice"), QCheckBox("Open when I sign in")
        self.only.clicked.connect(lambda on: self.set("owner_only", on))
        self.login.clicked.connect(lambda on: self.keep.login(on))
        self.name = QLineEdit()
        self.name.editingFinished.connect(lambda: self.set("name", self.name.text().strip()))
        self.choices = {
            "follow_up": (("Never", 0), ("10 seconds", 10), ("20 seconds", 20)),
            "quiet": (("Always", "off"), ("Not during music or calls", "auto"), ("Never, show replies", "on")),
            "voice": VOICES,
            "speed": (("Relaxed", 0.95), ("Normal", 1.05), ("Quick", 1.2)),
        }  # fmt: skip
        self.boxes: dict[str, QComboBox] = {}
        for key, options in self.choices.items():
            c = self.boxes[key] = QComboBox()
            for text, value in options:
                c.addItem(text, value)
            c.activated.connect(lambda _, k=key, c=c: self.set(k, c.currentData()))
        form.addRow("Listening", self.only)
        form.addRow("Your voice", button("Teach It Again", self._teach))
        form.addRow("After a reply, listen without his name", self.boxes["follow_up"])
        form.addRow("Talk without his name", QLabel("Ctrl + Alt + J"))
        form.addRow("Stop him", QLabel("say “stop”, or Esc while he uses the PC"))
        form.addRow("Speak aloud", self.boxes["quiet"])
        form.addRow("Voice", self.boxes["voice"])
        form.addRow("Speed", self.boxes["speed"])
        form.addRow("What he calls you", self.name)
        form.addRow("", self.login)
        box.addLayout(form)
        box.addWidget(label("Your voice never leaves this PC and is never saved. What you ask goes to Claude as text, with files, app contents or a picture of the "
                            "screen when a request needs them. Simple commands stay here.", "note"))  # fmt: skip
        box.addStretch(1)
        return page

    def load(self, m: dict) -> None:
        self.only.setChecked(m["owner_only"])
        self.login.setChecked(self.keep.login(None))
        self.name.setText(m["name"])
        for key, c in self.boxes.items():
            c.setCurrentIndex(max(0, c.findData(m[key])))
        p = m.get("phone", {})
        self.me.setText(p.get("me", ""))
        self.him.setText(p.get("jarvis", ""))
        self.ring.setChecked(p.get("ring", True))
        self.answer.setChecked(p.get("answer", True))
        self.secret.setPlaceholderText("Saved" if self.keep.get() else "")
        self.clear(self.facts)
        if not m["facts"]:
            self.facts.addWidget(label("Nothing yet.", "note"))
        for f in m["facts"]:
            row = QHBoxLayout()
            row.addWidget(label(f), 1)
            row.addWidget(button("Forget", lambda f=f: self.send.emit({"event": "forget", "fact": f})))
            self.facts.addLayout(row)

    # -------------------------------------------------------------------- setup

    def _setup(self) -> QWidget:
        page, box = self._page("Setup", "A few one-time steps.")
        self.steps = {}
        for key, name, why, text, do in (
            ("claude", "Claude", "Does the thinking. Install Claude Code, then open a terminal, type claude, and sign in.", "Get It…", lambda: webbrowser.open("https://claude.com/claude-code")),
            ("mic", "Microphone", "To hear you. Nothing is recorded. Turn on access for desktop apps.", "Open Settings…", lambda: self.keep.settings("ms-settings:privacy-microphone")),
            ("voice", "Your voice", "So that he answers only to you. Takes half a minute, somewhere quiet.", "Start", self._teach),
        ):  # fmt: skip
            row, words, b, sign = QHBoxLayout(), QVBoxLayout(), button(text, do), QLabel("○")
            sign.setFixedWidth(24)
            words.addWidget(label(name))
            words.addWidget(label(why, "note"))
            row.addWidget(sign, 0, Qt.AlignTop)
            row.addLayout(words, 1)
            row.addWidget(b, 0, Qt.AlignTop)
            box.addLayout(row)
            self.steps[key] = (sign, b)
        self.read, self.line = label("", "note"), label("", "title")
        box.addWidget(self.read)
        box.addWidget(self.line)
        box.addStretch(1)
        return page

    def refresh(self) -> None:
        for key, ok in (("claude", self.claude), ("mic", self.mic_ok), ("voice", self.known)):
            sign, b = self.steps[key]
            sign.setText("✓" if ok else "○")
            sign.setStyleSheet(f"color: {'#4cd964' if ok else '#888'}; font-weight: 700;")
            b.setVisible(not ok)
        self.steps["voice"][1].setEnabled(self.ready)

    def _teach(self) -> None:
        if self.ready:
            self.known = False
            self.refresh()
            self.menu.setCurrentRow(4)
            self.send.emit({"event": "retrain"})

    def enrolling(self, m: dict) -> None:
        step, of = m["step"], m["of"]
        reading = 1 <= step <= of
        self.read.setText(f"Read this aloud, the way you normally talk ({step} of {of})" if reading else "")
        self.line.setText(m["line"] if reading else "")
        if step > of:
            self.known = True
        self.refresh()
