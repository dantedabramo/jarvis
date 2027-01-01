"""Longer work that carries on in the background while the user gets on with things."""

from __future__ import annotations

import threading

import mac
import tasks
from brain import OPUS, Brain, Mind, Unavailable, explain
from link import ToolError, note
from tasks import State

LIMIT = 3  # at once; more would slow the Mac


class Jobs:
    def __init__(self, brain: Brain, publish, call) -> None:
        self.brain, self.publish, self.call = brain, publish, call
        self.all: list[tasks.Task] = []

    def running(self) -> list[tasks.Task]:
        return [t for t in self.all if t.active]

    def start(self, goal: str, call_when_done: bool = False) -> str:
        if len(self.running()) >= LIMIT:
            raise ToolError(f"{LIMIT} jobs are already running; one has to finish or be stopped first")
        t = tasks.Task(goal[:90], self.publish)
        t.background = True
        self.all = [*self.all[-20:], t]
        self.publish(t)
        threading.Thread(target=self._run, args=(t, goal, call_when_done), daemon=True).start()
        return "the job has started; the user will be told when it's done"

    def _run(self, t: tasks.Task, goal: str, call: bool) -> None:
        said: list[str] = []
        with tasks.working_for(t):
            mind = None
            # Keep the Mac from dozing off while there is work to do.
            sleep_again = mac.stay_awake()
            try:
                mind = Mind(self.brain.server, background=True)
                mind.ask(self.brain.message(f"Job: {goal}", alone=True), OPUS, t, said.append)
                # What comes after the last tool is the summary.
                t.answer = " ".join("".join(said).split("\n\f")[-1].split())[-900:]
                t.finish(State.COMPLETED, t.answer)
            except tasks.Cancelled:
                t.finish(State.CANCELLED)
            except Unavailable as exc:
                t.finish(State.FAILED, explain(str(exc)))
            except Exception as exc:
                note(f"job failed: {type(exc).__name__}: {exc}")
                t.finish(State.FAILED, str(exc)[:200])
            finally:
                sleep_again()
                if mind:
                    mind.kill()
        if t.state is State.CANCELLED:
            return
        result = t.answer if t.state is State.COMPLETED else f"It didn't work out: {t.detail}."
        self.brain.record("Jarvis", f"[background job finished: {t.title}] {result}")
        if call:
            self.call(f"It's Jarvis. That job you gave me is done. {result}")
        try:
            mac.notify(t.title[:60], result[:220])
        except (ToolError, OSError):
            pass  # it is in the window as well

    def status(self) -> str:
        if not self.all:
            return "no background jobs so far"
        lines = []
        for t in self.all[-6:]:
            doing = t.steps[-1]["text"] if t.active and t.steps else ""
            lines.append(f"{t.title}: {t.state.value}" + (f", now {doing.lower()}, {len(t.steps)} steps so far" if doing else "") + (f". Result: {t.answer or t.detail}" if not t.active else ""))
        return "\n".join(lines)

    def stop(self, which: str = "") -> str:
        words = which.lower().split()
        hit = [t for t in self.running() if all(w in t.title.lower() for w in words)] or (self.running() if not words else [])
        if not hit:
            raise ToolError("no running job matches that")
        for t in hit:
            t.request_cancel()
        for t in hit:
            t.done.wait(4)
        return f"stopped {len(hit)}"
