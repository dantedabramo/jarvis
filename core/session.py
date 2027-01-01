"""The conversation: who is speaking, whether it is for Jarvis, and what to do.

The rule is simple. Jarvis acts when the owner's voice says his name, and otherwise
stays out of the way. Only two things work without it: answering a question he has
just asked, and telling him to stop.

One thread listens all the time and never blocks on work. Requests run as tasks
(tasks.py) in the background, so "stop" is heard and obeyed at any moment.
"""

from __future__ import annotations

import base64
import gc
import queue
import random
import re
import threading
import time

import numpy as np

import computer
import mac
import power
import skills
import tasks
import tools
from brain import HARD, Brain
from hearing import RATE, Mic
from jobs import Jobs
from link import HUD, ToolError, log, note
from phonecall import Line
from speech import Ears, Interrupted, Speaker
from store import MEM
from tasks import Cancelled, State
from voiceid import VoiceID

WAKE = re.compile(r"\b(?:(?:j|g|ch|h)ar?[vb]i[sz]+|j[ae]r?v[aeiu]s+|jar[ -]?vis)\b(?:'s)?[\s,.!?:;-]*", re.I)
LEAD = r"^\W*(?:(?:no|please|just|okay|ok|oh|hey|wait|actually|jarvis|sir|um|uh|now|and|so|i said|can you|could you|would you)\W+)*"
TAIL = r"(?:\W+(?:please|now|right now|jarvis|sir|thanks|thank you|immediately|already|for me))*\W*$"
WORK = r"(?:\W+(?:it|that|this|everything|all of (?:it|that)|what you(?:'re| are) doing|(?:the|that|this|your|my|current|last) (?:task|operation|request|action|thing|job|process|command|one)|doing (?:that|this|it)|working|going))?"
# Said on its own, this is always about what Jarvis is doing, never a new request.
CANCEL = re.compile(LEAD + r"(?:cancel|abort|halt|never ?mind|forget (?:it|that|about it)|call it off|scrap (?:it|that)|don't do (?:it|that)|do not do (?:it|that))" + WORK + TAIL, re.I)
STOP = re.compile(LEAD + r"(?:stop|wait|hold on|hang on|pause|quit it|enough|that's enough|be quiet|quiet|shush|shut up|stop (?:it|that|talking|there))" + WORK + TAIL, re.I)
# What "stop" turns into under his own voice; only used while he is talking
SOUNDS_LIKE_STOP = re.compile(r"^\W*(?:stone|stuff|step|stock|stopped|stomp|top|store|start|so stop|story)\W*$", re.I)
BYE = re.compile(LEAD + r"(?:thanks|thank you|thank you very much|thanks a lot|that's all|that is all|that will be all|that'll be all|goodbye|good ?bye|bye|good night|go away|nothing|no thanks|no thank you|i'm good|we're done|dismissed)" + r"(?:\W+(?:that's all|that will be all|for now|so much))?" + TAIL, re.I)
STATUS = re.compile(r"^\W*(?:what(?:'re| are) you doing|how(?:'s| is) (?:it|that) going|are you (?:done|finished|still working|there)|what(?:'s| is) (?:the status|happening|taking so long)|(?:is it|are we) done|how much longer)\b", re.I)
YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|confirm|go ahead|do it|of course|please do|absolutely|correct|that's right|okay|ok)\b", re.I)
NO = re.compile(r"\b(?:no|nope|don't|do not|cancel|stop|wait|never ?mind|wrong)\b", re.I)
QUIT = re.compile(r"^\W*(?:quit|exit|shut yourself down|(?:quit|close|turn off|shut down) (?:jarvis|yourself))\W*$", re.I)
DICTATE = re.compile(r"^\W*(?:start|take|begin)(?: a)? (?:dictation|dictating)\W*$", re.I)

ENGAGED = 7.0  # seconds to go on after saying just his name
BRIEF = 2.0  # a word or two, as measured with the quiet around it
COOL = 45.0  # seconds of quiet before the speech models are let go
ACKS = ("On it.", "Right away, sir.", "One moment.")
PHRASES = [
    "Jarvis, open my calendar and tell me what's next.",
    "Hey Jarvis, turn the volume down a little.",
    "The quick brown fox jumps over the lazy dog.",
    "Jarvis, what's the weather going to be like tomorrow?",
    "I'd like you to remember what my voice sounds like.",
    "Jarvis, take a screenshot.",
    "Yes, go ahead and do it.",
    "Cancel that, Jarvis.",
]


# Goes with words said to him without his name, when they may have been for someone else.
UNNAMED = "(Said straight after or over your last reply, without your name. If it is clearly meant for someone else in the room, or is only a murmur like 'mm' or 'cool', answer with exactly NOT_FOR_ME and do nothing. Otherwise just answer it, and don't mention this note.)\n"
NO_ANSWER = "the user didn't answer, so nothing was done; tell them that, and don't try another way round it"


def verdict(text: str) -> bool:
    """What an answer to "Shall I...?" means. People don't only say yes or no: "yes, but
    make it eight" and "send it to Sam instead" go back to be acted on."""
    words = re.findall(r"[\w']+", text)
    twist = re.search(r"\b(?:but|instead|except|actually|change|make it|rather|only|not that|different|first|wait|what|which|who|why|how)\b", text, re.I)
    if YES.search(text) and not NO.search(text) and not twist:
        return True
    if NO.search(text) and not twist and len(words) <= 6:
        return False
    raise ToolError(f'this was not done, because instead of yes the user answered: "{text}". Do what that asks, or answer it if it is a question')


def addressed(text: str) -> str | None:
    """What was said to him, without his name ("" if only the name). None if he wasn't
    being spoken to: "I told Jarvis about it" is about him, not to him."""
    for m in WAKE.finditer(text):
        said = _to_him(text, m)
        if said is not None:
            return said
    return None


def _to_him(text: str, m: re.Match) -> str | None:
    lead = text[: m.start()].rstrip()
    before, rest = lead.strip(" ,."), text[m.end() :].strip()
    greeting = re.fullmatch(r"(?:(?:hey|hi|hello|ok|okay|yo|so|um|uh|and|now|no|wait|alright|good (?:morning|evening|afternoon))\W*){0,3}", before, re.I)
    if greeting:
        keep = before if re.search(r"\b(?:no|wait)\b", before, re.I) and rest else ""
        return f"{keep} {rest}".strip()
    # His name opening a new sentence: whatever came before was for someone else.
    fresh = re.search(r"[.!?\u2026](?:\s*(?:hey|ok|okay|so|um|uh|and|yo|hi)\b,?)?$", lead, re.I)
    if fresh and re.search(r"\w", rest) and not re.match(r"(?:is|was|has|does|did|can't|won't|isn't|doesn't|didn't|just|said|says|and i|keeps|never|always)\b", rest, re.I):
        return rest
    if not re.search(r"\w", re.sub(r"^(?:please|thanks|thank you|now|for me)\b", "", rest, flags=re.I)):
        return before  # "what time is it, Jarvis?"
    # Set off by commas in the middle: "what's the weather, Jarvis, in Boston?"
    if lead.endswith(",") and re.search(r",\s*$", m[0]) and not re.search(r"\b(?:said|says|told|called|named|like|with|and|or)\W*$", before, re.I):
        return f"{before} {rest}"
    return None


UNFINISHED = re.compile(
    r"\b(?:and|but|or|so|to|the|a|an|of|for|with|my|your|in|on|at|is|are|that|because|if|then|like|um|uh|er|about|from|by|into|called|"
    r"named|says?|saying|than|as|when|while|which|who|what|where|how|i|it's|i'm|can you|could you|could|would|should|will|can|we|you|jarvis)\W*$", re.I)  # fmt: skip


def pause_after(text: str) -> float:
    """How long a silence means the user has finished, judging by the words."""
    if not text:
        return 0.8
    said = addressed(text) or text
    if CANCEL.match(said) or STOP.match(said) or BYE.match(said) or tools.instant(said):
        return 0.3
    if UNFINISHED.search(text) or text.rstrip().endswith(("...", "-", ",")):
        return 1.3
    return 0.38 if len(said.split()) >= 3 else 0.6


class Sentences:
    """Turns streamed text into whole sentences, with at most one "sir"."""

    SIR = re.compile(r",\s*sir\b(?=\s*[,.!?;:]|\s*$)|^sir,\s*", re.I)

    def __init__(self, speak) -> None:
        self.speak, self.pending, self.said = speak, "", []

    def feed(self, piece: str) -> None:
        self.pending += piece
        *done, self.pending = re.split(r"(?<=[.!?])\s+|\n+", self.pending)
        for part in done:
            self._say(part)
        # Start on the opening words of a long first sentence instead of waiting for
        # the end of it, and never prepare a very long stretch in one go.
        while m := re.match(r"(.{16,}?[,;:\u2014])\s+(?!sir\b)(?=\S+\s+\S)" if not self.said else r"(.{70,}?[,;:\u2014])\s+(?!sir\b)(?=\S+\s+\S)", self.pending):
            self._say(m[1])
            self.pending = self.pending[m.end() :]

    def close(self) -> None:
        self._say(self.pending)
        self.pending = ""

    def _say(self, s: str) -> None:
        s = " ".join(re.sub(r"[*_#`]|https?://\S+", "", s).split())
        if any(re.search(r"\bsir\b", x, re.I) for x in self.said):
            s = self.SIR.sub("", s).strip()
        if re.search(r"\w", s):
            if not self.said or self.said[-1][-1] in ".!?":
                s = s[0].upper() + s[1:]
            self.said.append(s)
            self.speak(s)


class Session:
    def __init__(self) -> None:
        self.speaker, self.ears, self.voice, self.mic = Speaker(), Ears(), VoiceID(), Mic()
        self.tasks = tasks.TaskManager(self.publish)
        self.brain = Brain()
        self.line = tools.phone = Line(self)
        self.jobs = tools.jobs = Jobs(self.brain, self.publish, lambda words: self.line.plan(words))
        self.collector: queue.Queue | None = None  # a task is waiting to hear an answer
        self.asking: queue.Queue | None = None  # the same, over the phone
        self.phone_say = None  # speaks down the phone while a call is on
        self.awake = False  # the orb is up and the models are loaded
        self.open_until = 0.0  # until then his name isn't needed
        self.cut_in = 0.0  # the same, just after "wait", but without showing it
        self.active_at = time.monotonic()
        self.typed = False
        self.undisturbed = 0.0  # until then, people talking nearby hardly disturb him
        self.paused, self.summoned, self.quitting = threading.Event(), threading.Event(), threading.Event()
        tools.confirm = computer.confirm = power.confirm = self.confirm
        tools.manager = self.tasks
        HUD.on_event = self.event
        self.hush_check()

    # ------------------------------------------------------------ from the app

    def event(self, m: dict) -> None:
        kind = m["event"]
        if kind == "mic":
            ref = m.get("ref")
            self.mic.feed(base64.b64decode(m["pcm"]), base64.b64decode(ref) if ref else None)
        elif kind in ("playing", "played"):
            getattr(self.speaker, kind)(m["id"])
        elif kind == "note":
            note(m["text"])
        elif kind == "sleep":  # the Mac is going to sleep: let everything go
            self.open_until, self.active_at = 0.0, -COOL
            threading.Thread(target=self.tasks.cancel, daemon=True).start()
        elif kind == "cancel":
            threading.Thread(target=self.cancel, args=("button",), daemon=True).start()
        elif kind == "answer":
            if self.collector:
                self.collector.put(bool(m["yes"]))
            if self.speaker.busy:
                self.speaker.stop()
        elif kind == "stopjob":
            for t in self.jobs.running():
                if t.id == m["id"]:
                    t.request_cancel()
        elif kind == "pause":
            (self.paused.set if m["on"] else self.paused.clear)()
        elif kind == "summon":
            self.summoned.set()
        elif kind == "type" and m["text"].strip():
            threading.Thread(target=self.request, args=(m["text"].strip(), True), daemon=True).start()
        elif kind == "retrain":
            threading.Thread(target=self.start, args=("Learning your voice", self.enroll), daemon=True).start()
        elif kind == "phone":
            threading.Thread(target=self.phone_settings, args=(m,), daemon=True).start()
        elif kind == "testcall":
            self.line.plan("Hello sir, this is Jarvis. The line works. You can ask me anything, or just say goodbye.")
        elif kind == "forget" and m["fact"] in MEM.facts:
            MEM.facts.remove(m["fact"])
            MEM.save()
            self.brain.release()
            HUD.send(cmd="settings", **MEM.settings())
        elif kind == "set" and m["key"] in MEM.DEFAULTS:
            setattr(MEM, m["key"], type(MEM.DEFAULTS[m["key"]])(m["value"]))
            MEM.save()
            if m["key"] == "name":
                self.brain.release()
            self.hush_check()

    def phone_settings(self, m: dict) -> None:
        if "jarvis" in m:  # at launch only the password comes; the rest is already saved here
            MEM.phone = {k: m[k] for k in ("jarvis", "me", "answer", "ring", "server", "port", "tls") if m.get(k) not in (None, "")}
            MEM.save()
        self.line.configure(m.get("password"))
        if m.get("check"):
            HUD.send(cmd="phonestatus", text=self.line.test())

    def publish(self, t: tasks.Task) -> None:
        """Show what is going on, in the window and, for cursor work, the pill."""
        running = [s["text"] for s in t.steps if s["state"] == "running"]
        step = (running or [s["text"] for s in t.steps] or [""])[-1]
        if t.state is State.FAILED and t.detail:
            step = t.detail
        HUD.send(cmd="task", id=t.id, title=t.title, state=t.state.value, step=step, control=t.control, show=t.control, background=t.background,
                 answer=t.answer, steps=[[s["text"], s["state"]] for s in t.steps[-30:]], at=t.wall, seconds=round((t.ended or time.monotonic()) - t.started, 1))  # fmt: skip
        if t.control and t.state is State.RUNNING and not self.speaker.audible:
            HUD.state("control")

    # ---------------------------------------------------------------- speaking

    def hush_check(self) -> None:
        """Decide whether to speak aloud or only on screen."""
        self.speaker.silent = self.typed or MEM.quiet == "on" or (MEM.quiet == "auto" and bool(mac.sound_app()))

    def say(self, text: str) -> None:
        """Speak and wait. Cancelling the task cuts it short."""
        task = tasks.current()
        if task:
            task.check()
        self.speaker.begin()
        forget = task.on_cancel(self.speaker.stop) if task else lambda: None
        try:
            for part in re.split(r"(?<=[.!?])\s+", text):
                self.speaker.queue(part)
        except Interrupted:
            pass
        self.speaker.wait()
        forget()
        if task:
            task.check()

    def listen_for(self, seconds: float) -> np.ndarray | None:
        """Used by a task to hear the next thing said."""
        task = tasks.current()
        self.collector = q = self.collector or queue.Queue()
        HUD.state("listening")
        end = time.monotonic() + seconds
        try:
            while time.monotonic() < end or self.mic.segment.active:
                try:
                    return q.get(timeout=0.1)
                except queue.Empty:
                    if task:
                        task.check()
            return None
        finally:
            self.collector = None

    def confirm(self, question: str) -> bool:
        """Ask the user. Only a clear yes in the owner's voice, or a click, counts."""
        task = tasks.current()
        if task and task.background:
            return self.confirm_by_ringing(question, task)
        if task and getattr(task, "on_phone", False):
            return self.confirm_by_phone(question, task)
        if task and self.line.may_ring and mac.away_for() > 180:
            return self.confirm_by_ringing(question, task)  # nobody is at the Mac
        if task:
            task.waiting(True)
        heard = False
        self.collector = queue.Queue()  # an early answer, over the question, counts too
        HUD.send(cmd="ask", text=question)
        try:
            self.say(question)
            # A typed request may have been left running: give a click longer.
            end = time.monotonic() + (60 if self.speaker.silent else 15)
            while time.monotonic() < end:
                audio = self.listen_for(end - time.monotonic())
                if isinstance(audio, bool):
                    return audio
                if audio is None:
                    break
                answer = self.ears.transcribe(audio)
                plain = addressed(answer) or answer
                if CANCEL.match(plain) or STOP.match(plain):
                    if task:
                        threading.Thread(target=self.cancel, args=(plain,), daemon=True).start()
                        task.sleep(3)
                    return False
                mine = self.voice.who(audio) == "owner" or self.voice.accept(0.08)
                heard = heard or mine
                if not mine:
                    continue
                if re.search(r"\b(?:say that again|repeat that|pardon|what did you say)\b", plain, re.I):
                    self.say(question)
                    end = time.monotonic() + 15
                    continue
                if len(re.findall(r"\w+", plain)) < 2 and not YES.search(plain) and not NO.search(plain):
                    self.say("Was that a yes?")  # one unclear word
                    end = time.monotonic() + 12
                    continue
                return verdict(plain)
            # No answer at the Mac. If nobody has touched it lately, try their phone.
            if task and not heard and self.line.may_ring and mac.away_for() > 45:
                self.collector = None
                return self.confirm_by_ringing(question, task)
            raise ToolError(NO_ANSWER)
        finally:
            self.collector = None
            HUD.send(cmd="ask", text="")
            if task:
                task.waiting(False)
                if not task.cancelled:
                    HUD.state("control" if task.control else "thinking")

    def confirm_by_ringing(self, question: str, task: tasks.Task) -> bool:
        """The user isn't here to ask, so call them. Anything but a clear yes is a no."""
        answer = self.line.ask(question, task.title[:60] if task.background else "")
        if answer is None:
            raise ToolError(NO_ANSWER)
        return verdict(answer)

    def confirm_by_phone(self, question: str, task: tasks.Task) -> bool:
        say = self.phone_say
        if not say:
            return False
        self.asking = queue.Queue()
        try:
            say(question)
            end = time.monotonic() + 20
            while time.monotonic() < end:
                task.check()
                try:
                    answer = self.ears.transcribe(self.asking.get(timeout=0.2))
                except queue.Empty:
                    continue
                if re.search(r"\w", answer):
                    return verdict(answer)
            raise ToolError(NO_ANSWER)
        finally:
            self.asking = None

    # ------------------------------------------------------------ doing things

    def start(self, title: str, work, hidden: bool = False) -> None:
        if hidden:  # a phone call: get ready, but leave the Mac's screen alone
            self.ears.engine.start()
            self.speaker.engine.start()
            threading.Thread(target=self.brain.prepare, daemon=True).start()
        else:
            self.wake()
        self.speaker.stop()

        def wrapped(task):
            try:
                work(task)
            finally:
                self.active_at = time.monotonic()
                # He has asked something, so the answer doesn't need his name.
                # After any other reply he keeps listening for a while too, as people do.
                answer = (getattr(task, "answer", "") or "").strip()
                wait = max(MEM.follow_up, 12 if answer.endswith("?") else 0)
                self.open_until = self.active_at + wait if wait and answer and not hidden and not task.cancelled else 0.0

        try:
            self.tasks.start(title, wrapped)
        except RuntimeError:
            note("the previous task would not stop")
            HUD.caption("info", "Still stopping the last job. Try again in a moment.")

    def request(self, text: str, typed: bool = False, named: bool = True) -> None:
        """The user wants something."""
        self.typed = typed
        self.hush_check()
        HUD.caption("you", text)
        log(f"You: {text}")
        if QUIT.match(text):
            return self.start("Closing Jarvis", self.close_down)
        if DICTATE.match(text):
            return self.start("Dictation", self.dictate)
        self.start(text[:90], lambda task: self.work(text, task, named))

    def work(self, text: str, task: tasks.Task, named: bool = True) -> None:
        HUD.state("thinking")
        self.speaker.begin()
        task.on_cancel(self.speaker.stop)
        out = Sentences(self.speaker.queue)
        failure = ""
        done = threading.Event()
        threading.Thread(target=self.acknowledge, args=(text, task, out, done), daemon=True).start()
        try:
            self.respond(text if named else UNNAMED + text, text, task, out)
            out.close()
        except Interrupted:
            raise Cancelled
        except Cancelled:
            raise
        except Exception as exc:
            if task.cancelled:
                raise Cancelled
            failure = str(exc) or type(exc).__name__
            note(f"request failed: {type(exc).__name__}: {failure[:120]}")
            words = f"I couldn't finish that: {failure[:140].rstrip('.')}."
            self.speaker.queue(words)
            out.said.append(words)
        finally:
            done.set()
            task.answer = " ".join(out.said)
            self.remember(text, out.said, task)
        self.speaker.wait()
        task.check()
        if failure:
            raise RuntimeError(failure)

    def acknowledge(self, text: str, task: tasks.Task, out, done: threading.Event) -> None:
        """If there is real work to do, say so within a second or so, once."""
        hard = bool(HARD.search(text))
        end = time.monotonic() + 6
        if done.wait(0.9 if hard else 2.0):
            return
        while time.monotonic() < end and not done.is_set() and not out.said and not task.cancelled:
            if (task.steps or hard) and not self.speaker.busy and self.collector is None:
                try:
                    self.speaker.queue(random.choice(ACKS))
                except Interrupted:
                    pass
                return
            time.sleep(0.05)

    def respond(self, text: str, plain: str, task: tasks.Task, out) -> None:
        """Answer a request: at once if it is a known command, otherwise by thinking."""
        fast = tools.instant(plain)
        if not fast:
            task.thought = True
            if text.startswith(UNNAMED):
                if not self.for_me(text, task, out):
                    return
            else:
                self.brain.answer(text, task, out.feed)
            if not out.said and not out.pending.strip():
                out.feed("Done.\n" if task.completed_steps() else "I didn't get an answer to that. Say it again?\n")
            return
        name, args, reply = fast
        if not name:
            return out.feed(reply + "\n")
        ok, result, _ = tools.call(name, args)
        if not ok and ("said no" in result or result == NO_ANSWER):
            return out.feed("Very well. I've left it alone.\n")
        if not ok:  # the shortcut didn't work out: look at it properly
            task.thought = True
            return self.brain.answer(f"{text}\n(I tried {name} and it failed: {result})", task, out.feed)
        if name == "run_routine" and result != "all done":
            task.thought = True
            return self.brain.answer(f"Run my routine '{args['name']}'. {result}", task, out.feed)
        if reply == "{battery}":
            reply = re.search(r'"battery": "([^"]*)"', result)[1].replace(",", " and") + "."
        elif not reply and name in ("calendar", "ask_selection", "weather", "briefing"):
            task.thought = True
            return self.brain.answer(f"{text}\n(Already fetched: {result})", task, out.feed)
        out.feed((reply or "") + "\n")

    def for_me(self, text: str, task: tasks.Task, out) -> bool:
        """Answer, unless the words turn out to have been for someone else: then say nothing."""
        mark, start, open_ = "NOT_FOR_ME", "", False

        def feed(piece: str) -> None:
            nonlocal start, open_
            if open_:
                return out.feed(piece)
            start += piece
            if not mark.startswith(start.strip()[: len(mark)]):
                open_ = True
                out.feed(start)

        self.brain.answer(text, task, feed)
        if not open_ and start.strip() and not start.strip().startswith(mark):
            out.feed(start)  # a very short answer that merely begins like the mark
            open_ = True
        if not open_ and start.strip():
            note("not meant for him, so he kept quiet")
            return False
        return True

    def remember(self, text: str, said: list[str], task: tasks.Task) -> None:
        """Keep an honest record, including what was cut short."""
        did = [s["text"] + {"done": "", "failed": f" (failed: {s.get('result', '')[:80]})"}.get(s["state"], " (stopped)") for s in task.steps]
        line = " ".join(said) or "(said nothing)"
        if did:
            line += f" [actions: {'; '.join(did[-12:])}]"
        if task.cancelled:
            line += " [the user stopped this before it finished]" if task._final is State.CANCELLED else " [interrupted by the user's next request]"
        known = getattr(task, "thought", False) and not task.cancelled
        self.brain.record("User", text, known)
        self.brain.record("Jarvis", line, known)

    # ---------------------------------------------------------------- stopping

    def cancel(self, words: str) -> None:
        """Stop, and say truthfully what was stopped."""
        talking = self.speaker.audible
        task = self.tasks.active
        HUD.send(cmd="stopacting")
        self.speaker.stop()
        if task:
            steps = [x for x in task.completed_steps() if not x.startswith(("Looking", "Searching", "Checking", "Reading"))]
            self.tasks.cancel()
            note(f"cancel: task {task.id} is {task.state.value} after {len(steps)} steps")
            if task.state is State.CANCELLING:
                return self.report("I've told it to stop, but it hasn't finished stopping yet.")
            if steps and not talking:
                undo = " Say undo to reverse it." if task.undos else ""
                return self.report(f"Stopped. The last thing I finished was {steps[-1][0].lower() + steps[-1][1:]}.{undo}")
            if not talking:
                return self.report("Stopped.")
            return self.settle()
        if talking or not CANCEL.match(words):
            return self.settle()
        last = self.tasks.last
        recent = last and time.monotonic() - last.ended < 60
        if recent and last.undos:

            def undo(t):
                try:
                    result = "; ".join(last.undo())
                    self.say(f"{result[0].upper() + result[1:]}.")
                except ToolError as exc:
                    self.say(f"I couldn't undo that: {exc}.")

            self.brain.record("Jarvis", f"[cancelled and reversed: {last.title}]")
            return self.start("Undoing", undo)
        if self.jobs.running():
            n = self.jobs.stop()
            return self.report(f"Background work {n}.")
        if re.search(r"cancel|abort|halt", words, re.I):
            if skills.TIMERS:
                labels = [label for _, label, _ in skills.TIMERS.values()]
                return self.report(f"Nothing is running, but your {labels[-1]} is. Say, Jarvis, cancel the timer, to stop it.")
            return self.report("Nothing is running.")
        self.settle()

    def report(self, text: str) -> None:
        self.brain.record("Jarvis", text)
        self.start("Reporting", lambda task: self.say(text))

    def settle(self) -> None:
        """Quietly go back to waiting."""
        self.open_until = 0.0
        self.active_at = time.monotonic()

    def status(self) -> None:
        t = self.tasks.active
        if t and not self.speaker.busy:
            step = next((s["text"] for s in reversed(t.steps) if s["state"] == "running"), "") or "Thinking it through"
            self.speaker.queue(f"{step}.")

    # --------------------------------------------------------------- listening

    def wake(self) -> None:
        """Get ready while the user is still talking."""
        self.active_at = time.monotonic()
        self.ears.engine.start()
        self.speaker.engine.start()
        if not self.awake:
            self.awake = True
            threading.Thread(target=self.learn_words, daemon=True).start()
            self.speaker.open(True)
            HUD.state("listening")
        threading.Thread(target=self.brain.prepare, daemon=True).start()

    def learn_words(self) -> None:
        """Tell the speech model which names are likely right now, and have the
        acknowledgements ready to say without delay."""
        try:
            self.hush_check()
            self.ears.expect([MEM.name, *mac.open_apps(), *(r.title() for r in MEM.routines)])
            if not self.speaker.silent:
                for words in (*ACKS, "Stopped.", "Done."):
                    self.speaker.synth(words)
        except (ToolError, OSError):
            pass

    def rest(self) -> None:
        """Nothing is happening: show that, and give resources back."""
        now = time.monotonic()
        if self.tasks.active or self.speaker.busy or self.collector or self.mic.segment.active or now < self.open_until or self.line.one.locked():
            if now < self.open_until and not self.tasks.active and not self.speaker.busy and not self.collector:
                HUD.state("listening")  # so that it's plain he is waiting for an answer
            return
        if self.awake and now - self.active_at > 1.2:
            self.awake = self.typed = False
            self.speaker.open(False)
            HUD.caption("info", "")
            HUD.state("idle")
        if not self.awake:
            quiet = now - self.active_at
            if quiet > COOL and self.speaker.engine.up and now - self.speaker.engine.used > 20:  # not while it is still loading
                self.speaker.engine.stop()
                gc.collect()
            self.brain.tidy()
            if self.ears.engine.up and now - self.ears.engine.used > 20 and quiet > COOL:
                self.ears.engine.stop()

    def run(self) -> None:
        """The listening loop."""
        mic, seg = self.mic, self.mic.segment
        looks, named, handled, beat, dipped = 0, False, False, 0, False
        invited = ""  # how this sentence began: in the time he listens after a reply, or over him
        was_active, stopped_at = False, 0
        peek: tuple[int, str, str] | None = None  # how much speech, its words, and who
        while not self.quitting.is_set():
            if self.paused.is_set():
                self.pause()
            if self.summoned.is_set():
                self.summoned.clear()
                self.summon()
            if not self.tasks.active and not tools.ANNOUNCE.empty():
                words = tools.ANNOUNCE.get()
                self.start("Timer", lambda task, w=words: (self.speaker.chime(), self.say(w)))
            try:
                block, score = mic.q.get(timeout=0.25)
            except queue.Empty:
                if seg.active and time.monotonic() - mic.last_sound > 1:
                    seg.reset()
                self.rest()
                continue
            if self.line.on_call.is_set():
                seg.reset()  # he's on the phone; what is said in the room is not for him
                continue
            busy = self.speaker.audible or self.tasks.active is not None
            if self.speaker.audible and seg.seconds < 0.9:
                seg.patience = 0.42
            elif not peek or peek[0] != seg.voiced:
                seg.patience = 0.8
            ended = seg.feed(block, score)
            if not seg.active:
                beat += 1
                if self.awake or beat % 16 == 0:
                    self.rest()
                continue
            if not was_active:  # what counts is when they began to speak, not when they finished
                invited = "after" if time.monotonic() < max(self.open_until, self.cut_in) else "over" if self.speaker.audible and MEM.follow_up else ""
            was_active = not ended
            expecting = named or self.collector is not None or invited == "after" or time.monotonic() < self.open_until
            if HUD.shown == "listening" and len(seg.blocks) % 2 == 0 and not self.speaker.busy:
                HUD.send(cmd="level", v=min(1.0, float(np.sqrt(np.mean(block**2))) * 9))
            try:
                if self.speaker.audible and not dipped and seg.seconds > 0.12:
                    # Lower his voice for a moment, to hear whether it's "stop"; only
                    # briefly and a little if people have just been talking anyway.
                    dipped = True
                    chatter = time.monotonic() < self.undisturbed
                    self.speaker.hold(0.6 if chatter else 1.3, 0.4 if chatter else 0.25)
                if seg.quiet == 6 and not ended and not self.speaker.audible and self.ears.engine.ready and (expecting or self.voice.accept(0.15)):
                    # A pause: work out the words now. A finished thought is answered
                    # at once; "remind me to..." is given time to go on.
                    sound = seg.audio()
                    hearing = self.ears.begin(sound)
                    self.brain.glance()
                    who = self.voice.who(sound)  # while the words are worked out
                    peek = (seg.voiced, self.ears.finish(hearing, sound), who)
                    seg.patience = pause_after(peek[1])
                    if not named and who == "owner" and addressed(peek[1]) is not None:
                        named = True
                        self.notice()
                elif not expecting and not ended and looks < 4 and seg.seconds >= ((0.28, 0.7, 1.4, 2.4) if busy else (0.5, 1.0, 1.8, 3.0))[looks]:
                    looks += 1
                    what = self.glance(seg.audio(), busy, invited == "over")
                    if what == "stop":
                        handled, stopped_at = True, seg.voiced
                    elif what == "name":
                        named, looks = True, 4
                        self.notice()
                    elif looks >= 2 and not self.voice.accept(0.25):
                        looks = 4  # someone else: leave them be for the rest of this
                if ended:
                    audio, voiced = seg.audio(), seg.voiced
                    seg.reset()
                    known = peek[1:] if peek and peek[0] == voiced else (None, None)
                    skip = handled or (not expecting and not busy and looks == 4 and not self.voice.accept(0.25))
                    if dipped and not handled and not named and voiced > 32:
                        # Just people talking: stop reacting to them for a while.
                        self.undisturbed = time.monotonic() + 8
                        self.speaker.hold(0.0)
                    more = handled and voiced - stopped_at > 14  # "wait, who was that?"
                    looks, named, handled, peek, dipped = 0, False, False, None, False
                    if more and not self.collector:
                        self.after_stop(audio)
                    elif self.collector:
                        self.collector.put(audio)
                    elif not skip:
                        self.heard(audio, *known, invited=invited)
            except Exception as exc:  # never stop listening
                note(f"listening: {type(exc).__name__}: {exc}")
                seg.reset()
                looks, named, handled, peek, dipped = 0, False, False, None, False

    def glance(self, audio: np.ndarray, busy: bool, over: bool = False) -> str:
        """Partway through a sentence: is this the owner, calling him or stopping him?"""
        if self.voice.who(audio) == "nobody":
            return ""
        # "Stop" is too short to know a voice by, and harmless: while he is talking,
        # a word that brief is checked whoever said it.
        brief = self.speaker.audible and self.voice.seconds < BRIEF and self.ears.engine.ready
        if not self.voice.accept(0.15) and not brief:
            return ""
        self.ears.engine.start()
        if self.voice.accept():
            self.speaker.engine.start()  # likely to be needed in a moment
        if not self.ears.engine.ready:
            return ""
        text = self.ears.transcribe(audio)
        if busy and self.stopping(text):
            self.halt(text)
            return "stop"
        if over and self.speaker.audible and self.voice.accept() and self.talking_back(text):
            return "name"  # the owner is answering him: that needs no name
        return "name" if self.voice.accept() and addressed(text) is not None else ""

    def stopping(self, text: str) -> bool:
        """"Stop" or "cancel", and not merely his own voice coming back."""
        plain = addressed(text) or text
        if self.speaker.audible and SOUNDS_LIKE_STOP.match(plain):
            return True
        if not (STOP.match(plain) or CANCEL.match(plain)):
            return False
        own = set(re.findall(r"[\w']+", " ".join(self.speaker.spoken).lower()))
        return not (self.speaker.audible and set(re.findall(r"[\w']+", plain.lower())) <= own)

    def talking_back(self, text: str) -> bool:
        """A few words over his own, which aren't just his coming back from the speakers."""
        said = re.findall(r"[\w']+", text.lower())
        own = set(re.findall(r"[\w']+", " ".join(self.speaker.spoken).lower()))
        return len(said) >= 3 and sum(w not in own for w in said) >= max(2, len(said) / 3)

    def garbled(self, text: str) -> bool:
        """Nothing understood, or a scrap that isn't simply his own words."""
        said = set(re.findall(r"[\w']+", text.lower()))
        own = set(re.findall(r"[\w']+", " ".join(self.speaker.spoken).lower()))
        return len(said) <= 3 and not (said and said <= own)

    def after_stop(self, audio: np.ndarray) -> None:
        """"Wait" stopped him, but the sentence went on: the rest may be a request."""
        text = self.ears.transcribe(audio)
        plain = addressed(text) or text
        if len(re.findall(r"[\w']+", plain)) >= 4 and not STOP.match(plain) and not CANCEL.match(plain):
            self.heard(audio, text, invited="after")

    def halt(self, text: str) -> None:
        note("asked to stop")
        self.cut_in = time.monotonic() + 2.5
        threading.Thread(target=self.cancel, args=(addressed(text) or text,), daemon=True).start()

    def notice(self) -> None:
        """He has heard his name, in the right voice: show it at once, and hush."""
        if self.speaker.audible:
            self.speaker.stop()
        self.wake()
        HUD.state("listening")

    def heard(self, audio: np.ndarray, text: str | None = None, who: str | None = None, invited: str = "") -> None:
        """Someone finished a sentence."""
        busy = self.tasks.active is not None or self.speaker.busy
        who = who or self.voice.who(audio)
        brief = self.speaker.audible and self.voice.seconds < BRIEF
        if who == "nobody" or not (self.voice.accept(0.12) or brief):
            if who != "nobody":
                self.voice.explain("not the owner's voice, ignored")
            return  # the TV, or someone else: not even transcribed
        text = self.ears.transcribe(audio) if text is None else text
        if busy and self.stopping(text):
            return self.halt(text)
        if brief and self.voice.accept(0.15) and self.garbled(text):
            return self.halt("stop")  # a short word lost under his own voice: anyone polite stops
        request = addressed(text)
        named = request is not None
        # He was just called or has just replied, and is listening for the rest; or the
        # owner is talking back over him.
        after = invited == "after" or time.monotonic() < self.open_until
        if not named and re.search(r"\w", text) and (after or invited == "over" and self.talking_back(text)):
            request = text
        if request is None:
            self.voice.explain("no name in it, ignored")
            return  # not for him: dropped, not shown, not stored
        # Short answers say little about a voice, so in the middle of a conversation the
        # bar is a little lower, though still above everyone else's.
        if not self.voice.accept() and not (after and self.voice.score >= 0.32 and self.voice.accept(0.08)):
            self.voice.explain("heard his name, but not in a voice I'm sure of")
            if named and self.voice.accept(0.03) and not busy:  # silence would look broken
                self.notice()
                HUD.caption("info", "Was that you? Say it once more.")
                self.active_at = time.monotonic() + 1.5
            return
        if named:
            self.voice.adapt()
        self.voice.explain("request" if named else "talking back")
        self.open_until = 0.0
        if CANCEL.match(request) or STOP.match(request):
            return self.halt(request)
        if BYE.match(request):
            self.speaker.stop()
            return self.settle()
        if not re.search(r"\w", request):  # only his name: he's listening
            self.notice()
            self.speaker.chime()
            self.active_at = time.monotonic()
            self.open_until = self.active_at + ENGAGED
            return
        if self.tasks.active and STATUS.match(request):
            return self.status()
        self.request(request, named=named)

    def summon(self) -> None:
        """The keyboard shortcut: hush, and listen without the name."""
        self.tasks.cancel(State.INTERRUPTED)
        self.speaker.stop()
        self.wake()
        HUD.state("listening")
        self.open_until = time.monotonic() + 10

    def pause(self) -> None:
        HUD.send(cmd="mic", on=False)  # really off, orange dot included
        self.tasks.cancel()
        self.awake = False
        self.speaker.open(False)
        HUD.caption("info", "")
        HUD.state("paused")
        for part in (self.ears.engine, self.speaker.engine):
            part.stop()
        while self.paused.is_set() and not self.quitting.is_set():
            time.sleep(0.2)
        self.mic.flush()
        HUD.send(cmd="mic", on=True)
        HUD.state("idle")

    # -------------------------------------------------------- longer exchanges

    def close_down(self, task) -> None:
        try:
            if self.confirm("Shall I close myself down?"):
                self.quitting.set()
        except ToolError:
            pass  # no clear yes: stay

    def dictate(self, task) -> None:
        self.speaker.chime()
        while True:
            HUD.caption("info", "Dictating. Say “stop dictation” to finish.")
            audio = self.listen_for(60)
            if audio is None:
                break
            if self.voice.who(audio) != "owner":
                continue
            text = self.ears.transcribe(audio)
            end = re.search(r"\W*\b(?:stop|end|finish) (?:dictation|dictating)\b.*", text, re.I)
            if end:
                text = text[: end.start()] + ("." if end.start() else "")
            if text:
                computer.act("type", text=text + " ")
            if end:
                break
        self.speaker.chime()

    def enroll(self, task) -> None:
        """Learn the owner's voice, silently, from lines shown on screen."""
        HUD.send(cmd="enroll", line="", step=0, of=len(PHRASES))
        while True:
            samples: list[np.ndarray] = []  # kept only until the voiceprint is made
            while len(samples) < len(PHRASES):
                line = PHRASES[len(samples)]
                HUD.send(cmd="enroll", line=line, step=len(samples) + 1, of=len(PHRASES))
                audio = self.listen_for(60)
                if audio is None:
                    HUD.send(cmd="enroll", line="", step=-1, of=len(PHRASES))
                    raise Cancelled  # they walked away
                want = set(re.findall(r"[a-z]+", line.lower()))
                got = set(re.findall(r"[a-z]+", self.ears.transcribe(audio).lower()))
                speech = self.voice.speech(audio)
                # Make sure it's someone reading the line, not the TV.
                if speech is not None and len(speech) > 0.35 * RATE and len(want & got) >= 0.6 * len(want):
                    samples.append(audio)
            try:
                self.voice.learn(samples)
                break
            except ValueError:
                HUD.caption("info", "Those didn't all sound like one person. Once more, please.")
        HUD.send(cmd="enroll", line="", step=len(PHRASES) + 1, of=len(PHRASES))

    def welcome(self) -> None:
        """Say nothing: just make sure he knows whose voice to listen for."""
        HUD.send(cmd="settings", **MEM.settings())
        HUD.send(cmd="voiceknown", on=self.voice.known)
        self.line._save()
        if self.voice.known:
            HUD.state("idle")
