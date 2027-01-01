"""What Jarvis is doing, and how to stop it.

Everything that takes time runs as a Task with an explicit state. There is at most
one foreground task. Cancelling is a request the task must honour: its `cancel`
event is set, every registered stopper runs at once (kill the model, the shell
command, the cursor), and the state only becomes CANCELLED when the work has
really ended.
"""

from __future__ import annotations

import itertools
import sys
import threading
import time
import traceback
from collections import deque
from enum import Enum


class State(str, Enum):
    RUNNING = "running"
    WAITING = "waiting"  # needs an answer from the user
    CANCELLING = "cancelling"  # asked to stop, not stopped yet
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"  # replaced by a newer request
    COMPLETED = "completed"
    FAILED = "failed"


ACTIVE = {State.RUNNING, State.WAITING, State.CANCELLING}


class Cancelled(Exception):
    pass


class Task:
    _ids = itertools.count(1)

    def __init__(self, title: str, publish) -> None:
        self.id = next(self._ids)
        self.title = title
        self.state = State.RUNNING
        self.detail = ""
        self.steps: list[dict] = []  # {"text", "state": running | done | failed | stopped}
        self.undos: list = []  # callables that reverse what was done, oldest first
        self.control = False  # using the cursor or looking at the screen
        self.background = False  # a job running alongside, with no one to ask
        self.answer = ""  # what was said at the end
        self.started = time.monotonic()
        self.wall = time.time()
        self.ended = 0.0
        self.done = threading.Event()
        self._cancel = threading.Event()
        self._final = State.CANCELLED
        self._stoppers: dict[int, object] = {}
        self._lock = threading.RLock()
        self._publish = publish

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        """Call between steps: raises if the task has been told to stop."""
        if self._cancel.is_set():
            raise Cancelled

    def sleep(self, seconds: float) -> None:
        if self._cancel.wait(seconds):
            raise Cancelled

    def on_cancel(self, stop) -> object:
        """Register something to stop immediately on cancel. Returns a remover."""
        with self._lock:
            key = id(stop)
            if not self._cancel.is_set():
                self._stoppers[key] = stop
                return lambda: self._stoppers.pop(key, None)
        stop()
        return lambda: None

    def step(self, text: str) -> dict:
        self.check()
        s = {"text": text, "state": "running"}
        self.steps.append(s)
        self._publish(self)
        return s

    def end_step(self, s: dict, ok: bool, text: str = "") -> None:
        s["state"] = "done" if ok else "stopped" if self.cancelled else "failed"
        s["result"] = text
        self._publish(self)

    def waiting(self, on: bool) -> None:
        with self._lock:
            if self.state in (State.RUNNING, State.WAITING):
                self.state = State.WAITING if on else State.RUNNING
        self._publish(self)

    def request_cancel(self, final: State = State.CANCELLED) -> None:
        with self._lock:
            if not self.active or self._cancel.is_set():
                return
            self.state, self._final = State.CANCELLING, final
            self._cancel.set()
            stoppers, self._stoppers = list(self._stoppers.values()), {}
        self._publish(self)
        for stop in stoppers:
            try:
                stop()
            except Exception:  # one stubborn part must not keep the others running
                traceback.print_exc(file=sys.stderr)

    def finish(self, state: State, detail: str = "") -> None:
        with self._lock:
            self.state = self._final if self.cancelled else state
            self.detail = detail
            self.ended = time.monotonic()
            self._stoppers = {}
            for s in self.steps:
                if s["state"] == "running":
                    s["state"] = "stopped"
        self._publish(self)
        self.done.set()

    def undo(self) -> list[str]:
        """Reverse what can be reversed, newest first. Returns what is true now."""
        undos, self.undos = self.undos, []
        return [u() for u in reversed(undos)]

    def completed_steps(self) -> list[str]:
        return [s["text"] for s in self.steps if s["state"] == "done"]


_local = threading.local()


def current() -> Task | None:
    """The task the calling thread is working for."""
    return getattr(_local, "task", None)


class working_for:
    """Attach this thread to a task, so low-level helpers can be stopped with it."""

    def __init__(self, task: Task | None) -> None:
        self.task = task

    def __enter__(self):
        self.old, _local.task = current(), self.task

    def __exit__(self, *_):
        _local.task = self.old


class TaskManager:
    def __init__(self, publish=lambda task: None) -> None:
        self.publish = publish
        self.task: Task | None = None
        self.history: deque[Task] = deque(maxlen=20)
        self._lock = threading.RLock()

    @property
    def active(self) -> Task | None:
        t = self.task
        return t if t and t.active else None

    @property
    def last(self) -> Task | None:
        return self.history[-1] if self.history else None

    def start(self, title: str, work) -> Task:
        """Run work(task) in the background, replacing whatever was running."""
        with self._lock:
            self.cancel(State.INTERRUPTED)
            if self.active:
                raise RuntimeError("the previous task is still stopping")
            task = self.task = Task(title, self.publish)
            self.history.append(task)
        self.publish(task)  # from this moment it can be seen, and stopped
        threading.Thread(target=self._run, args=(task, work), daemon=True).start()
        return task

    def _run(self, task: Task, work) -> None:
        with working_for(task):
            try:
                detail = work(task) or ""
                task.finish(State.COMPLETED, detail)
            except Cancelled:
                task.finish(State.CANCELLED)
            except Exception as exc:
                if not task.cancelled:  # killed helpers fail noisily; that's expected
                    traceback.print_exc(file=sys.stderr)
                task.finish(State.FAILED, str(exc))

    def cancel(self, final: State = State.CANCELLED, timeout: float = 4) -> Task | None:
        """Stop the running task and wait until it really has. None if idle."""
        task = self.active
        if task:
            task.request_cancel(final)
            task.done.wait(timeout)
        return task
