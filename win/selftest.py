"""app.py --selftest <folder>: checks the installed program on a real Windows desktop,
without needing a microphone, a person or Claude. Results go in the folder."""

from __future__ import annotations

import queue
import subprocess
import threading
import time
import traceback
from pathlib import Path


def start(app, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []

    def check(name: str, ok, more="") -> None:
        lines.append(f"{'PASS' if ok else 'FAIL'} {name} {more}".strip())
        (folder / "results.txt").write_text("\n".join(lines) + "\n", "utf-8")

    def ask(**m):
        q: queue.Queue = queue.Queue()
        app.hands.do(m, lambda *r: q.put(r))
        return q.get(timeout=30)

    def on_screen(f) -> None:
        done = threading.Event()
        app.run.emit(lambda: (f(), done.set()))
        done.wait(20)

    def until(f, limit: float) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if f():
                return True
            time.sleep(0.2)
        return False

    def work() -> None:
        import tools
        import windows

        check("models arrive and the core starts", until(lambda: app.window.ready, 900))
        for page in ("Activity", "Phone", "Memory", "Settings", "Setup"):
            on_screen(lambda: app.window.open(page))
            time.sleep(0.5)
            on_screen(lambda: app.window.grab().save(str(folder / f"{page}.png")))
        on_screen(app.window.hide)
        check("leaves out what only a Mac has", "run_applescript" not in tools.TOOLS and "act" in tools.TOOLS)
        check("finds installed apps", len(windows.installed_apps()) > 3, f"{len(windows.installed_apps())} apps")
        p = subprocess.Popen(["notepad.exe"])
        check("sees an open app", until(lambda: windows.running("Notepad"), 20), windows.open_apps())
        hwnd = (windows.theirs("Notepad") or [0])[0]
        windows.user32.SetForegroundWindow(hwnd)
        until(lambda: "notepad" in windows.front_app().lower(), 5)
        ok, text, snap = ask(cmd="snapshot")
        check("reads the screen", ok and len(snap["elements"]) > 3, f"{snap.get('app')}: {len(snap.get('elements', []))} things. {text}")
        boxes = [i for i, e in enumerate(snap.get("elements", [])) if e["role"] in ("field", "text area")]
        began = time.monotonic()
        said = "Good evening, sir. Ünïcode too."
        if boxes:
            r = ask(cmd="act", kind="type", index=boxes[0], snap=snap["snap"], text=said)
            check("types with his own cursor", r[0], f"{time.monotonic() - began:.1f}s {r[1]}")
            check("presses keys", *ask(cmd="act", kind="press", text="ctrl+a")[:2])
            check("reads the selected text", said in ask(cmd="selection")[1], ask(cmd="selection")[1])
            ask(cmd="replace", text="Rewritten.")
            ask(cmd="act", kind="press", text="ctrl+a")
            check("rewrites the selected text", "Rewritten." in ask(cmd="selection")[1], ask(cmd="selection")[1])
        else:
            check("finds the text box", False, [e["role"] for e in snap.get("elements", [])][:30])
        check("moves windows", *ask(cmd="window", action="left")[:2])
        on_screen(lambda: (app.state("speaking"), setattr(app.orb, "caption", "Good evening, sir. Everything is in working order.")))
        on_screen(lambda: app.cursor.fly(500, 300, 0.3))
        time.sleep(1.5)
        on_screen(lambda: app.orb.grab().save(str(folder / "orb.png")))
        windows.picture(folder / "screen.jpg", 1400)
        check("takes a picture of the screen", (folder / "screen.jpg").stat().st_size > 5000)
        on_screen(lambda: app.state("idle"))
        subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"], capture_output=True)
        p.wait(5)
        check("the core is still running", app.core.poll() is None)

    def run() -> None:
        try:
            work()
        except Exception:
            check("finished", False, traceback.format_exc()[-1500:])
        app.run.emit(app.quit)

    threading.Thread(target=run, daemon=True).start()
