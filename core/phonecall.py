"""Jarvis on the phone: he can ring the user, and answer when they ring him.

Calls go between two free internet calling accounts (sip.py), so the user's phone
rings like any other call, wherever they are. On the line he is the same Jarvis, with
the same tools; only the user's own account can reach him.
"""

from __future__ import annotations

import datetime as dt
import queue
import re
import threading
import time

import numpy as np

import tasks
from hearing import BLOCK, Segmenter, SpeechDetector
from link import HUD, ToolError, note
from sip import CallError, Phone
from store import DATA, MEM, read, when as clock, write_private

PLANS = DATA / "calls.json"
BYE = re.compile(r"\b(?:bye|goodbye|good night|hang up|that's all|that'll be all|talk (?:to you )?later|gotta go|i have to go)\b\W*(?:jarvis|sir|for now|thanks|thank you)?\W*$", re.I)


def resample(x: np.ndarray, up: int, down: int) -> np.ndarray:
    """Change the sample rate by up/down with a low-pass filter."""
    wide = np.zeros(len(x) * up, "float32")
    wide[::up] = x * up
    n = np.arange(-24, 25)
    cut = 0.92 / max(up, down)
    return np.convolve(wide, cut * np.sinc(cut * n) * np.hamming(49), "same")[::down].astype("float32")


class Line:
    def __init__(self, session) -> None:
        self.session = session
        self.phone: Phone | None = None
        self.password = ""
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.plans: list[dict] = read(PLANS, [])
        self.on_call = threading.Event()  # the Mac stays dark and ignores the room meanwhile
        self.one = threading.Lock()  # one call at a time
        threading.Thread(target=self._clock, daemon=True).start()

    @property
    def ready(self) -> bool:
        return bool(MEM.phone.get("jarvis") and MEM.phone.get("me") and self.password)

    def configure(self, password: str | None = None) -> None:
        """After the settings change."""
        if password is not None:
            self.password = password
        if self.phone:
            self.phone.close()
            self.phone = None
        self.wake.set()

    def open(self) -> Phone:
        with self.lock:
            if not self.ready:
                HUD.send(cmd="openphone")
                raise ToolError("calling isn't set up yet; the Phone page is open to finish it, which takes two free accounts")
            if not self.phone:
                extra = {"server": MEM.phone["server"], "port": int(MEM.phone.get("port", 5061)), "tls": MEM.phone.get("tls", True)} if MEM.phone.get("server") else {}
                self.phone = Phone(MEM.phone["jarvis"], self.password, **extra)
                self.phone.on_incoming = self.incoming
            if not self.phone.registered or not self.phone.sock:
                self.phone.register()
            return self.phone

    def test(self) -> str:
        """Sign in and say whether it worked."""
        try:
            self.open()
            return "ok"
        except (CallError, ToolError) as exc:
            return str(exc)

    # ---------------------------------------------------------------- planning

    def plan(self, message: str, at: str = "", date: str = "") -> str:
        if not self.ready:
            self.open()
        if not at and not date:
            self.plans.append({"at": time.time() + 1.5, "message": message, "tries": 0})
            when = "now"
        else:
            try:
                t = dt.datetime.fromisoformat(f"{date or dt.date.today()}T{at or '09:00'}")
            except ValueError:
                raise ToolError("the date must be YYYY-MM-DD and the time HH:MM")
            if t <= dt.datetime.now():
                if date:
                    raise ToolError("that time has already passed")
                t += dt.timedelta(days=1)
            entry = {"at": t.timestamp(), "message": message, "tries": 0}
            self.plans.append(entry)
            when = clock(t, '%A at %-I:%M %p')
            if task := tasks.current():
                task.undos.append(lambda: (self.plans.remove(entry) if entry in self.plans else None, self._save(), f"the call {when} is off")[2])
        self._save()
        self.wake.set()
        return f"the call is set for {when}" + ("" if when == "now" else "; the Mac has to be awake and online then")

    def _save(self) -> None:
        write_private(PLANS, self.plans)
        HUD.send(cmd="calls", calls=[{"at": p["at"], "message": p["message"][:120]} for p in sorted(self.plans, key=lambda p: p["at"])])

    def _clock(self) -> None:
        """Waits for planned calls, and keeps the line open if the user may ring in."""
        pause = 5.0
        while True:
            now = time.time()
            due = [p for p in self.plans if p["at"] <= now]
            for p in due:
                self.plans.remove(p)
                self._save()
                if now - p["at"] > 1800:
                    note("a planned call was missed while the Mac was off")
                    self.session.brain.record("Jarvis", f"[a call planned for {dt.datetime.fromtimestamp(p['at']):%H:%M} was missed because the Mac was asleep or off: {p['message']}]")
                else:
                    self._place(p)
            if self.ready and MEM.phone.get("answer"):
                try:
                    if not self.phone or not self.phone.sock or time.monotonic() > getattr(self, "renew", 0):
                        if self.phone:
                            self.phone.registered = False
                        self.open()
                        self.renew, pause = time.monotonic() + 400, 5.0
                except (CallError, ToolError, OSError):
                    pause = min(300.0, pause * 2)
            soon = min((p["at"] - time.time() for p in self.plans), default=3600)
            self.wake.wait(max(0.2, min(soon, 30 if self.ready and MEM.phone.get("answer") and pause <= 5 else pause if MEM.phone.get("answer") else 3600)))
            self.wake.clear()

    def _place(self, p: dict) -> None:
        def work(task):
            with self.one:
                ring(task)

        def ring(task):
            step = task.step("Ringing your phone")
            try:
                phone = self.open()
                call = phone.dial(MEM.phone["me"], stop=lambda: task.cancelled)
            except (CallError, ToolError) as exc:
                task.end_step(step, False, str(exc))
                task.check()
                if "picked up" in str(exc) and p["tries"] < 1:
                    self.plans.append({"at": time.time() + 180, "message": p["message"], "tries": p["tries"] + 1})
                    self._save()
                raise RuntimeError(str(exc))
            task.end_step(step, True)
            self.talk(task, phone, call, p["message"])

        self.session.start("Calling you", work, hidden=True)

    def incoming(self, call) -> None:
        me = re.sub(r"^sips?:", "", MEM.phone.get("me", "").strip().lower())
        me += "" if "@" in me else "@" + self.phone.domain  # the short form is fine too
        if call.peer != me or not MEM.phone.get("answer"):
            note("turned away a call from someone else")
            return self.phone.decline(call)

        def work(task):
            self.phone.answer(call)
            self.talk(task, self.phone, call, "Yes, sir?")

        self.session.start("On the phone with you", work, hidden=True)

    def off_the_mac(self, on: bool) -> None:
        """During a call he hears the user through the phone and nowhere else: the
        Mac's microphone is really off, and comes back when the call ends."""
        if on:
            self.on_call.set()
            HUD.send(cmd="mic", on=False)
        elif self.on_call.is_set():
            self.session.mic.flush()
            self.on_call.clear()
            if not self.session.paused.is_set():
                HUD.send(cmd="mic", on=True)

    # --------------------------------------------------------- needing an answer

    @property
    def may_ring(self) -> bool:
        return self.ready and bool(MEM.phone.get("ring", True))

    def ask(self, question: str, about: str = "") -> str | None:
        """Ring the user with one question and bring back what they say. None if they
        can't be reached. Runs beside whatever else is going on."""
        if not self.may_ring or not self.one.acquire(timeout=300):
            return None
        task, s, call, hints = tasks.current(), self.session, None, ""
        step = task.step("Ringing you with a question") if task else {}
        answer = None
        try:
            s.ears.engine.start()
            s.speaker.engine.start()
            phone = self.open()
            call = phone.dial(MEM.phone["me"], stop=lambda: bool(task and task.cancelled))
            self.off_the_mac(True)
            sound: queue.Queue = queue.Queue()
            phone.on_audio = sound.put
            time.sleep(0.4)
            lead = f"It's Jarvis, about this job: {about}. " if about else "It's Jarvis. "
            # The answer will probably use the question's own words.
            hints, s.ears.hints = s.ears.hints, ", ".join(["Jarvis", *dict.fromkeys(re.findall(r"[A-Za-z']{4,}", question))][:16])
            self.speak(call, lead + question)
            detect, seg, held = SpeechDetector(), Segmenter(), np.zeros(0, "float32")
            seg.patience = 0.9
            end, again = time.monotonic() + 60, False
            while answer is None and not call.ended.is_set() and time.monotonic() < end:
                if task:
                    task.check()
                try:
                    held = np.concatenate([held, resample(sound.get(timeout=0.1), 2, 1)])
                except queue.Empty:
                    continue
                while len(held) >= BLOCK and answer is None:
                    block, held = held[:BLOCK], held[BLOCK:]
                    done = seg.feed(block, detect(block))
                    if seg.active and seg.seconds > 0.35:
                        call.media.hush()
                    if not done:
                        continue
                    text = s.ears.transcribe(seg.audio())
                    seg.reset()
                    if re.search(r"\b(?:say that again|repeat|what was that|pardon)\b|^\W*(?:what|hello|hi|hey|yes\?|jarvis)\W*$", text, re.I) and not again:
                        again = True  # a greeting over his opening, or they didn't catch it
                        self.speak(call, question)
                    elif re.search(r"\w", text):
                        answer = text
            if answer and not call.ended.is_set():
                self.speak(call, "Thank you, sir. I'll carry on.")
                stop = time.monotonic() + 4
                while call.media.playing and time.monotonic() < stop:
                    time.sleep(0.05)
                time.sleep(0.25)
            s.brain.record("Jarvis (by phone)", question)
            s.brain.record("User (by phone)", answer or "(no answer)")
            return answer
        except (CallError, ToolError) as exc:
            note(f"couldn't ring with a question: {exc}")
            return None
        finally:
            if call:
                self.phone.hang_up(call)
                self.phone.on_audio = lambda audio: None
            s.ears.hints = hints or s.ears.hints
            self.off_the_mac(False)
            s.active_at = time.monotonic()
            self.one.release()
            if task:
                task.end_step(step, answer is not None)

    def speak(self, call, text: str) -> None:
        """Say something down the line."""
        audio = self.session.speaker.synth(text).result(timeout=20)
        loud = audio * min(4.0, 0.7 / max(float(np.abs(audio).max()), 1e-3))
        call.media.play(np.concatenate([resample(loud, 1, 3), np.zeros(900, "float32")]))

    # ------------------------------------------------------------ conversation

    def talk(self, task, phone: Phone, call, opening: str) -> None:
        """One phone conversation, until either side hangs up."""
        s = self.session
        self.off_the_mac(True)
        s.ears.engine.start()
        s.brain.prepare()
        step = task.step("On the phone")
        sound: queue.Queue = queue.Queue()
        phone.on_audio = sound.put
        forget = task.on_cancel(lambda: phone.hang_up(call))
        detect, seg, held = SpeechDetector(), Segmenter(), np.zeros(0, "float32")
        turns = 0
        part: tasks.Task | None = None  # what he is working on or saying

        def say(text: str) -> None:
            self.speak(call, text)

        def reply(text: str) -> tasks.Task:
            """Answer in the background, so he can be interrupted."""
            t = tasks.Task(text[:70], lambda t: None)
            t.on_phone = True

            def run() -> None:
                from session import Sentences

                with tasks.working_for(t):
                    out = Sentences(lambda line: (t.check(), say(line)))
                    try:
                        s.respond(f"[on the phone with the user, who can't see the screen] {text}" , text, t, out)
                        out.close()
                        t.finish(tasks.State.COMPLETED)
                    except tasks.Cancelled:
                        t.finish(tasks.State.CANCELLED)
                    except Exception as exc:
                        if not t.cancelled:
                            say(f"I'm sorry, {exc}." if isinstance(exc, RuntimeError) else "I'm sorry, something went wrong with that.")
                        t.finish(tasks.State.FAILED, str(exc))
                s.brain.record("User (by phone)", text)
                s.brain.record("Jarvis (by phone)", " ".join(out.said) or "(nothing)")

            threading.Thread(target=run, daemon=True).start()
            return t

        try:
            time.sleep(0.4)
            say(opening)
            s.brain.record("Jarvis (by phone)", opening)
            quiet_since, asked, began, warned = time.monotonic(), False, time.monotonic(), False
            while not call.ended.is_set():
                task.check()
                try:
                    held = np.concatenate([held, resample(sound.get(timeout=0.1), 2, 1)])
                except queue.Empty:
                    pass
                while len(held) >= BLOCK:
                    block, held = held[:BLOCK], held[BLOCK:]
                    seg.patience = 0.5
                    done = seg.feed(block, detect(block))
                    if seg.active and seg.seconds > 0.35 and (call.media.playing or part and part.active):
                        call.media.hush()  # they are talking: stop and listen
                        if part and part.active and not s.asking:
                            part.request_cancel()
                    if not done:
                        continue
                    audio = seg.audio()
                    seg.reset()
                    if s.asking:
                        s.asking.put(audio)
                        continue
                    text = s.ears.transcribe(audio)
                    turns += 1
                    note(f"on the phone: heard {len(audio) / 16000:.1f}s, {len(text.split())} words")
                    quiet_since, asked = time.monotonic(), False
                    if not re.search(r"\w", text):
                        continue
                    if BYE.search(text):
                        say("Goodbye, sir.")
                        end = time.monotonic() + 4
                        while call.media.playing and time.monotonic() < end:
                            time.sleep(0.05)
                        time.sleep(0.25)
                        return
                    if part and part.active:
                        part.request_cancel()
                        part.done.wait(3)
                    s.phone_say = say
                    part = reply(text)
                if not warned and not call.media.received and time.monotonic() - began > 6:
                    warned = True
                    note(f"no sound is arriving from the phone ({call.media.refused} packets couldn't be read)")
                    say("I can't hear you, sir. Nothing is reaching me from your phone.")
                if call.media.playing or seg.active or (part and part.active):
                    quiet_since = time.monotonic()
                elif time.monotonic() - quiet_since > (12 if asked else 25):
                    if asked:
                        say("I'll let you go. Goodbye, sir.")
                        time.sleep(2.6)
                        return
                    asked, quiet_since = True, time.monotonic()
                    say("Are you still there, sir?")
                if time.monotonic() - call.media.last_packet > 20:
                    note("the phone went silent; ending the call")
                    return
        finally:
            forget()
            note(f"call over: {call.media.received * 0.02:.0f}s of sound came in, {call.media.refused} packets unreadable, {turns} things said")
            self.off_the_mac(False)
            s.phone_say = None
            if part and part.active:
                part.request_cancel()
            phone.hang_up(call)
            phone.on_audio = lambda audio: None
            task.end_step(step, True)
