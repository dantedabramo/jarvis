"""The line to Jarvis.app, which draws the interface and touches the screen."""

from __future__ import annotations

import itertools
import json
import os
import queue
import sys
import threading
import time


class ToolError(Exception):
    """Something couldn't be done; the text says why, in words fit to speak."""


class Hud:
    """Without the app (tests, terminal use) sending is a no-op."""

    def __init__(self) -> None:
        self.out = None
        self.replies: dict[int, queue.Queue] = {}
        self.lock = threading.Lock()
        self.ids = itertools.count(1)
        self.shown = ""
        self.on_event = lambda event: None

    @property
    def active(self) -> bool:
        return self.out is not None

    def connect(self) -> None:
        self.out = os.fdopen(os.dup(1), "w", buffering=1)
        os.dup2(2, 1)  # stray library prints must not corrupt the line

    def listen(self) -> None:
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in sys.stdin:
            m = json.loads(line)
            if "event" in m:
                self.on_event(m)
            elif m.get("id") in self.replies:
                self.replies[m["id"]].put(m)
        os._exit(0)  # the app has gone away

    def send(self, **msg) -> None:
        if self.out:
            with self.lock:
                self.out.write(json.dumps(msg) + "\n")

    def state(self, name: str) -> None:
        if name != self.shown:
            self.shown = name
            self.send(cmd="state", state=name)

    def caption(self, who: str, text: str) -> None:
        self.send(cmd="caption", who=who, text=text)

    def card(self, title: str, rows: list[list[str]], seconds: float = 14) -> None:
        import tasks

        if getattr(tasks.current(), "on_phone", False):
            return  # they are on the phone, not looking at the Mac
        self.send(cmd="card", title=title, rows=rows, seconds=seconds)

    def request(self, cmd: str, timeout: float = 15, **args) -> dict:
        import tasks

        if not self.active:
            raise ToolError("that needs the Jarvis app")
        n, q = next(self.ids), queue.Queue()
        self.replies[n] = q
        task = tasks.current()
        forget = task.on_cancel(lambda: q.put(None)) if task else lambda: None
        try:
            self.send(id=n, cmd=cmd, **args)
            m = q.get(timeout=timeout)
        except queue.Empty:
            raise ToolError("the screen helper didn't answer")
        finally:
            forget()
            del self.replies[n]
        if m is None:
            raise tasks.Cancelled
        if not m["ok"]:
            raise ToolError(m["text"])
        return m


HUD = Hud()


def log(text: str) -> None:
    # In the app, what is said appears on screen only; it is never logged.
    if not HUD.active:
        print(text, flush=True)


def note(text: str) -> None:
    """Diagnostics for jarvis.log: what happened, never what was said."""
    print(time.strftime("%H:%M:%S"), text, file=sys.stderr, flush=True)
