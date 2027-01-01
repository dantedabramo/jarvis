"""Jarvis for Windows: runs the core, and is its eyes, ears and hands on this PC.
The two talk in JSON lines over stdin and stdout, exactly as on the Mac."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "core")]

import numpy as np  # noqa: E402
from hands import Hands, user32  # noqa: E402
from look import Cursor, EdgeGlow, Orb, Pill, icon  # noqa: E402
from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QAction, QGuiApplication, QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon  # noqa: E402
from sound import Sound  # noqa: E402
from window import Window  # noqa: E402

DATA = Path(os.environ.get("JARVIS_HOME") or Path(os.environ["LOCALAPPDATA"]) / "Jarvis")
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


class Keep:
    """The few things Windows itself looks after."""

    def get(self) -> str:
        import keyring

        try:
            return keyring.get_password("Jarvis calling account", "jarvis") or ""
        except Exception:
            return ""

    def set(self, secret: str) -> None:
        import keyring

        keyring.set_password("Jarvis calling account", "jarvis", secret)

    def login(self, on: bool | None) -> bool:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_ALL_ACCESS) as k:
            if on:
                winreg.SetValueEx(k, "Jarvis", 0, winreg.REG_SZ, f'"{sys.executable}" "{HERE / "app.py"}"')
            elif on is False:
                try:
                    winreg.DeleteValue(k, "Jarvis")
                except OSError:
                    pass
            try:
                return bool(winreg.QueryValueEx(k, "Jarvis"))
            except OSError:
                return False

    def settings(self, address: str) -> None:
        os.startfile(address)


class App(QObject):
    got = Signal(dict)  # from the core
    run = Signal(object)  # anything that has to happen on the window's own thread
    gone = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.keep = Keep()
        self.orb, self.glow, self.cursor, self.pill, self.window = Orb(), EdgeGlow(), Cursor(), Pill(), Window(self.keep)
        self.captions: list[str] = []
        self.paused = self.quitting = self.asking = False
        self.control = False
        self.core: subprocess.Popen | None = None
        self.out: queue.Queue = queue.Queue()
        self.restarts: list[float] = []
        self.run.connect(lambda f: f())
        self.got.connect(self.handle)
        self.gone.connect(self.ended)
        self.sound = Sound(self.send, lambda text: self.run.emit(lambda: self.spoke(text)), self.level, lambda text: self.run.emit(lambda: self.mic_trouble(text)))
        self.hands = Hands(self.fly, self.app_name)
        self.pill.stop.connect(self.cancel)
        self.pill.answer.connect(self.answered)
        self.window.send.connect(self.send)
        self.tray = QSystemTrayIcon(QIcon(icon()))
        menu = QMenu()
        for text, do in (("Open Jarvis", lambda: self.window.open()), ("Talk to Jarvis (Ctrl+Alt+J)", self.summon), ("Pause Listening", self.pause), ("Quit Jarvis", self.quit)):
            a = QAction(text, menu)
            a.triggered.connect(lambda _=False, do=do: do())
            menu.addAction(a)
            if text == "Pause Listening":
                self.pause_item = a
        self.menu = menu
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Jarvis")
        self.tray.activated.connect(lambda why: self.window.open() if why == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self.every = QTimer(self, interval=3000)
        self.every.timeout.connect(self.look_round)
        self.every.start()
        self.look_round()
        threading.Thread(target=self.hotkey, daemon=True).start()
        threading.Thread(target=self.watch_escape, daemon=True).start()
        self.launch()

    # ------------------------------------------------------------------ the core

    def launch(self) -> None:
        DATA.mkdir(parents=True, exist_ok=True)
        log = DATA / "jarvis.log"
        big = log.exists() and log.stat().st_size > 500_000
        python = Path(sys.executable).with_name("python.exe")
        self.core = subprocess.Popen(
            [str(python), "-X", "utf8", str(HERE.parent / "core/jarvis.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=log.open("w" if big else "a"), creationflags=0x08000000, env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})  # fmt: skip
        self.out = queue.Queue()
        threading.Thread(target=self._read, args=(self.core,), daemon=True).start()
        threading.Thread(target=self._write, args=(self.core, self.out), daemon=True).start()
        if secret := self.keep.get():
            self.send({"event": "phone", "password": secret})

    def _read(self, p: subprocess.Popen) -> None:
        for line in p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            # Sound can't wait for the window, and the window mustn't wait for it.
            if m.get("cmd") == "play":
                self.sound.play(m["id"], m["text"], np.frombuffer(base64.b64decode(m["pcm"]), "int16").astype("float32") / 32768)
            else:
                self.got.emit(m)
        self.gone.emit(p.wait())

    def _write(self, p: subprocess.Popen, out: queue.Queue) -> None:
        while (m := out.get()) is not None:
            try:
                p.stdin.write(json.dumps(m).encode() + b"\n")
                p.stdin.flush()
            except (OSError, ValueError):
                return

    def send(self, m: dict) -> None:
        self.out.put(m)

    def ended(self, code: int) -> None:
        self.out.put(None)
        self.sound.listen(False)
        self.sound.hush()
        self.state("idle")
        if self.quitting or code == 0:
            return QApplication.quit()
        self.restarts = [t for t in self.restarts if time.monotonic() - t < 120] + [time.monotonic()]
        if len(self.restarts) <= 3:
            return self.launch()
        self.window.say_trouble(f"Jarvis keeps stopping. Details are in {DATA / 'jarvis.log'}")
        self.window.open()

    def handle(self, m: dict) -> None:
        cmd, w = m.get("cmd"), self.window
        if cmd == "state":
            self.state(m["state"])
        elif cmd == "caption":
            self.orb.who, self.orb.caption = m["who"], m["text"]
        elif cmd == "level":
            self.orb.level = m["v"]
        elif cmd == "card":
            self.orb.show_card(m["title"], m["rows"], m["seconds"])
        elif cmd in ("chime", "hush"):
            getattr(self.sound, cmd)()
        elif cmd == "hold":
            self.sound.hold(m["seconds"], m["level"])
        elif cmd == "speaker":
            self.sound.stay = m["on"]
        elif cmd == "mic":
            self.sound.listen(m["on"])
        elif cmd == "task":
            self.task(m)
        elif cmd == "stopacting":
            self.hands.stop()
        elif cmd == "ask":
            self.asking = bool(m["text"])
            self.pill.put(m["text"], True) if m["text"] else self.pill.hide()
        elif cmd == "settings":
            w.load(m)
        elif cmd == "voiceknown":
            w.known, w.ready = m["on"], True
            w.refresh()
            if not m["on"]:
                w.open("Setup")
        elif cmd == "enroll":
            w.enrolling(m)
        elif cmd == "calls":
            w.planned(m["calls"])
        elif cmd == "phonestatus":
            w.phone_status(m["text"])
        elif cmd == "openphone":
            w.open("Phone")
        elif cmd == "opensettings":
            w.open("Settings")
        elif cmd == "setup":
            w.progress(m["text"], m["done"])
            if m["text"] and not w.isVisible():
                w.open("Setup")
        elif cmd == "notify":
            self.tray.showMessage(m["title"], m["text"], QIcon(icon()))
        elif cmd in ("snapshot", "whatsat", "act", "window", "selection", "replace"):
            self.hands.do(m, lambda ok, text, extra, n=m["id"]: self.send({**extra, "id": n, "ok": ok, "text": text}))

    # ----------------------------------------------------------------- on screen

    def state(self, name: str) -> None:
        self.orb.state = name
        here = name in ("listening", "thinking", "speaking")
        self.glow.light(1.0 if here else 0.45 if name == "control" else 0.0, name == "thinking")
        self.orb.appear(here)

    def spoke(self, text: str) -> None:
        self.captions = ([] if self.orb.state != "speaking" else self.captions)[-1:] + [text]
        self.state("speaking")
        self.orb.who, self.orb.caption = "jarvis", " ".join(self.captions)

    def level(self, v: float) -> None:
        if self.orb.state == "speaking":
            self.orb.level = v

    def task(self, m: dict) -> None:
        self.window.job(m)
        if m["background"]:
            return
        active = m["state"] in ("running", "waiting", "cancelling")
        self.control = active and m["control"]
        if m["state"] == "cancelling":
            self.hands.stop()
        if self.control and not self.asking:
            self.pill.put(m["step"] or m["title"], False)
        elif not active and not self.asking:
            self.pill.hide()
            self.cursor.leave()

    def fly(self, x: float, y: float) -> float:
        """Send his cursor somewhere; called from the hands' thread."""
        k = QGuiApplication.primaryScreen().devicePixelRatio()
        far = ((x / k - self.cursor.b.x()) ** 2 + (y / k - self.cursor.b.y()) ** 2) ** 0.5
        seconds = 0.22 + min(0.4, far / 2600)
        self.run.emit(lambda: self.cursor.fly(x / k, y / k, seconds))
        return seconds + 0.1

    @staticmethod
    def app_name(hwnd) -> tuple[str, str]:
        import windows

        return windows.owner(hwnd), windows.title(hwnd)

    def mic_trouble(self, text: str) -> None:
        self.window.say_trouble(text)
        self.window.mic_ok = not text
        self.window.refresh()

    def look_round(self) -> None:
        npm = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@anthropic-ai/claude-code"
        self.window.claude = bool(shutil.which("claude.exe") or (Path.home() / ".local/bin/claude.exe").exists() or next(npm.glob("**/claude.exe"), None))
        self.window.refresh()
        if all((self.window.claude, self.window.mic_ok, self.window.known)):
            self.every.setInterval(30000)

    # --------------------------------------------------------------- what you do

    def cancel(self) -> None:
        self.hands.stop()
        self.send({"event": "cancel"})

    def answered(self, yes: bool) -> None:
        self.pill.hide()
        self.asking = False
        self.send({"event": "answer", "yes": yes})

    def summon(self) -> None:
        if self.paused:
            self.pause()
        self.send({"event": "summon"})

    def pause(self) -> None:
        self.paused = not self.paused
        self.pause_item.setText("Resume Listening" if self.paused else "Pause Listening")
        self.send({"event": "pause", "on": self.paused})

    def quit(self) -> None:
        self.quitting = True
        self.out.put(None)
        if self.core and self.core.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.core.pid)], capture_output=True, creationflags=0x08000000)
        QApplication.quit()

    def hotkey(self) -> None:
        """Ctrl, Alt and J: talk without saying his name, or cut him off."""
        from ctypes import wintypes

        if not user32.RegisterHotKey(None, 1, 0x4003, ord("J")):
            return
        m = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
            if m.message == 0x0312:
                self.run.emit(self.summon)

    def watch_escape(self) -> None:
        import hands

        while True:
            time.sleep(0.05 if self.control else 0.3)
            if self.control and user32.GetAsyncKeyState(27) & 0x8000:
                if (ctypes.windll.kernel32.GetTickCount() - hands.mine[0]) & 0xFFFFFFFF > 400:  # not one he pressed himself
                    self.run.emit(self.cancel)
                    time.sleep(1)


def main() -> None:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("app.jarvis.assistant")
    once = ctypes.windll.kernel32.CreateMutexW(None, False, "JarvisAssistantRunning")
    if ctypes.windll.kernel32.GetLastError() == 183:
        other = user32.FindWindowW(None, "Jarvis")
        if other:
            user32.ShowWindow(ctypes.c_void_p(other), 5)
            user32.SetForegroundWindow(ctypes.c_void_p(other))
        return
    q = QApplication(sys.argv)
    q.setQuitOnLastWindowClosed(False)
    q.setWindowIcon(QIcon(icon()))
    app = App()
    if "--hidden" not in sys.argv:
        app.window.open("Activity" if app.window.claude else "Setup")
    if "--selftest" in sys.argv:
        import selftest

        selftest.start(app, Path(sys.argv[sys.argv.index("--selftest") + 1]))
    code = q.exec()
    del once
    sys.exit(code)


if __name__ == "__main__":
    main()
