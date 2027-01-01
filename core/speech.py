"""Speaking and understanding speech.

The models take about a gigabyte, so each lives in its own process, started when it
is needed and ended soon after: that is the only sure way to give memory back.
"""

from __future__ import annotations

import base64
import itertools
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections import OrderedDict, deque
from concurrent.futures import Future
from multiprocessing.connection import Connection, Pipe

import numpy as np

from hearing import RATE
from link import HUD, log, note
from store import CORE, MEM, MODELS, QUIET, WINDOWS

# --------------------------------------------------------------- the big models


def serve(kind: str, conn: Connection) -> None:
    """Runs in the separate process: kind is hear or speak."""

    def load_stt():
        from faster_whisper import WhisperModel

        for device, kind in (("mps", "float16"), ("cpu", "int8")):
            try:
                model = WhisperModel(str(MODELS / "whisper"), device=device, compute_type=kind)
                list(model.transcribe(np.zeros(RATE, "float32"), language="en")[0])
                break
            except (RuntimeError, ValueError):
                if device == "cpu":
                    raise
        return lambda audio, hints: words(model, audio, hints, 3 if device == "mps" else 1)  # quicker without a GPU

    def load_tts():
        import onnxruntime as ort
        from kokoro_onnx import Kokoro

        o = ort.SessionOptions()
        o.intra_op_num_threads = 4  # leave cores free for playback
        session = ort.InferenceSession(str(MODELS / "kokoro-v1.0.int8.onnx"), o, providers=["CPUExecutionProvider"])
        tts = Kokoro.from_session(session, str(MODELS / "voices-v1.0.bin"))
        tts.create("Hello.", voice="bm_george", lang="en-gb")
        return lambda text, voice, speed: np.asarray(
            tts.create(text, voice=voice, speed=speed, lang="en-gb" if voice[0] == "b" else "en-us")[0], "float32"
        )

    try:
        do = {"hear": load_stt, "speak": load_tts}[kind]()
    except Exception as exc:
        return conn.send(("dead", str(exc)))
    conn.send(("ready", None))
    while True:
        try:
            key, args = conn.recv()
        except (EOFError, OSError):
            return  # Jarvis has gone
        try:
            result = do(*args)
        except Exception as exc:
            result = RuntimeError(str(exc))
        try:
            conn.send((key, result))
        except OSError:
            return


def words(model, audio: np.ndarray, hints: str, beam: int) -> str:
    def hear(hint):
        # One attempt. By default unclear sound is tried again up to five times with
        # looser settings, which takes seconds and only ever yields nonsense.
        segments, _ = model.transcribe(
            audio, beam_size=beam, language="en", condition_on_previous_text=False, hotwords=hint,
            temperature=0.0, max_new_tokens=90, without_timestamps=True,
        )  # fmt: skip
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.7).strip()

    text = hear(hints)
    return hear("Jarvis") if parroted(text, hints) else text


def parroted(text: str, hints: str) -> bool:
    """On very short sounds the model may recite the hints, or stutter, instead of
    listening. Nobody says three of them in a row, in order."""
    said = re.findall(r"[a-z']+", text.lower())
    given = re.findall(r"[a-z']+", hints.lower())
    runs = {tuple(given[i : i + 3]) for i in range(len(given) - 2)}
    return any(t in runs or len(set(t)) == 1 for t in zip(said, said[1:], said[2:]))


class Engine:
    """One model in its own process, started and stopped as needed."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.used = 0.0
        self.p: subprocess.Popen | None = None
        self.conn: Connection | None = None
        self.waiting: dict[int, Future] = {}
        self.lock = threading.RLock()
        self.count = 0
        self.ready = False

    @property
    def up(self) -> bool:
        return self.p is not None and self.p.poll() is None

    def start(self) -> None:
        with self.lock:
            if self.up:
                return
            self.used = time.monotonic()
            self.conn, theirs = Pipe()
            pipe = theirs.fileno()
            if WINDOWS:
                os.set_handle_inheritable(pipe, True)
                only = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [pipe]})
                share = {"startupinfo": only, "close_fds": False, **QUIET}
            else:
                share = {"pass_fds": [pipe]}
            self.p = subprocess.Popen(
                [sys.executable, str(CORE / "speech.py"), self.kind, str(pipe)], **share,
                stdin=subprocess.DEVNULL, stdout=2, env={**os.environ, "HF_HUB_OFFLINE": "1"},  # never wait on the network
            )
            theirs.close()
            threading.Thread(target=self._read, args=(self.conn,), daemon=True).start()

    def _read(self, conn: Connection) -> None:
        while True:
            try:
                key, value = conn.recv()
            except (EOFError, OSError):
                break
            if key == "ready":
                self.ready = True
            elif key == "dead":
                note(f"speech engine ({self.kind}): {value}")
                break
            elif f := self.waiting.pop(key, None):
                f.set_exception(value) if isinstance(value, Exception) else f.set_result(value)
        with self.lock:
            if conn is self.conn:
                self.ready = False
                lost, self.waiting = self.waiting, {}
                for f in lost.values():
                    f.set_exception(RuntimeError("the speech process stopped"))

    def ask(self, *args) -> Future:
        f: Future = Future()
        with self.lock:
            self.start()
            self.used = time.monotonic()
            self.count += 1
            self.waiting[self.count] = f
            try:
                self.conn.send((self.count, args))
            except OSError as exc:
                self.waiting.pop(self.count, None)
                f.set_exception(exc)
        return f

    def stop(self) -> None:
        with self.lock:
            if self.p:
                self.p.kill()
                self.p.wait()
                self.p = None
                self.ready = False


# ----------------------------------------------------------------------- hearing


class Ears:
    # Expecting these halves the mistakes with short commands in a noisy room.
    COMMON = "Jarvis, open, close, quit, cancel, undo, mute it, Safari, Chrome, Terminal, Spotify"

    def __init__(self) -> None:
        self.engine = Engine("hear")
        self.hints = self.COMMON

    def expect(self, names: list[str]) -> None:
        extra = [n for n in dict.fromkeys(names) if n and n not in self.COMMON][:12]
        self.hints = ", ".join([self.COMMON, *extra])

    def begin(self, audio: np.ndarray) -> Future:
        return self.engine.ask(audio, self.hints)

    def finish(self, job: Future, audio: np.ndarray) -> str:
        try:
            return job.result(timeout=3)
        except Exception as exc:
            note(f"speech recognition stalled: {type(exc).__name__}")
            self.engine.stop()
            return self.transcribe(audio)

    def transcribe(self, audio: np.ndarray) -> str:
        for attempt in (1, 2):
            try:
                return self.engine.ask(audio, self.hints).result(timeout=6 if attempt == 1 else 12)
            except Exception as exc:
                note(f"speech recognition failed: {type(exc).__name__} {exc}")
                self.engine.stop()
        return ""


# ---------------------------------------------------------------------- speaking


class Interrupted(Exception):
    """Told to be quiet."""


class Speaker:
    """Turns sentences into sound, in order. The app plays them (Audio.swift), so
    nothing that happens here can make the voice stutter."""

    OUT = 24000

    def __init__(self) -> None:
        self.engine = Engine("speak")
        self.kept: OrderedDict[tuple, np.ndarray] = OrderedDict()  # short phrases, ready at once
        self.jobs: queue.Queue = queue.Queue()
        self.cancelled = threading.Event()
        self.lock = threading.RLock()
        self.waiting: dict[int, tuple[str, float]] = {}  # sent or queued: text, seconds long
        self.ids = itertools.count(1)
        self.audible = False
        self.idle = threading.Event()
        self.idle.set()
        self.spoken: deque[str] = deque(maxlen=4)
        self.silent = False  # show the words instead of saying them
        self.due = 0.0  # when everything sent should have finished playing
        threading.Thread(target=self._send, daemon=True).start()

    @property
    def busy(self) -> bool:
        return not self.idle.is_set()

    def begin(self) -> None:
        self.cancelled.clear()

    def stop(self) -> None:
        """Silence, within a few milliseconds, and forget what was still to say."""
        with self.lock:
            self.cancelled.set()
            self.waiting.clear()
            self.audible = False
            self.idle.set()
            HUD.send(cmd="hush")

    def hold(self, seconds: float, level: float = 0.0) -> None:
        HUD.send(cmd="hold", seconds=seconds, level=level)

    def open(self, on: bool) -> None:
        HUD.send(cmd="speaker", on=on and not self.silent)

    def chime(self) -> None:
        if not self.silent:
            HUD.send(cmd="chime")

    def synth(self, text: str) -> Future:
        key = (text, MEM.voice, MEM.speed)
        if key in self.kept:
            self.kept.move_to_end(key)
            f: Future = Future()
            f.set_result(self.kept[key])
            return f
        f = self.engine.ask(*key)
        if len(text) < 40:

            def keep(done: Future) -> None:
                if not done.exception():
                    self.kept[key] = done.result()
                    while len(self.kept) > 40:
                        self.kept.popitem(last=False)

            f.add_done_callback(keep)
        return f

    def queue(self, text: str) -> None:
        with self.lock:
            if self.cancelled.is_set():
                raise Interrupted
            log(f"Jarvis: {text}")
            n = next(self.ids)
            self.waiting[n] = (text, 0.0)
            self.idle.clear()
        self.jobs.put((n, text, None if self.silent else self.synth(text)))

    def _send(self) -> None:
        while True:
            n, text, job = self.jobs.get()
            if job is None:
                self._show(n, text)
                continue
            try:
                audio = soften(job.result(timeout=30), 0.08 if text[-1:] in ".!?" else 0.02)
            except Exception as exc:
                note(f"couldn't say a sentence: {exc}")
                self.played(n)
                continue
            with self.lock:
                if n not in self.waiting:
                    continue  # stopped meanwhile
                length = len(audio) / self.OUT
                self.waiting[n] = (text, length)
                self.due = max(self.due, time.monotonic()) + length
                pcm = (np.clip(audio, -1, 1) * 32767).astype("int16").tobytes()
                HUD.send(cmd="play", id=n, text=text, pcm=base64.b64encode(pcm).decode())
            if not HUD.active:
                self._aloud(n, pcm)

    def _show(self, n: int, text: str) -> None:
        """Quiet mode: on screen, for about as long as it takes to read."""
        if n not in self.waiting:
            return
        self.playing(n)
        self.audible = False  # there is nothing to hear, or to talk over
        HUD.shown = ""
        HUD.state("speaking")
        HUD.caption("jarvis", text)
        self.cancelled.wait(max(1.2, 0.5 + 0.24 * len(text.split())))
        self.played(n)

    def _aloud(self, n: int, pcm: bytes) -> None:
        """For the command line, where there is no app to play sound."""
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            with wave.open(f.name, "wb") as w:
                w.setparams((1, 2, self.OUT, 0, "NONE", ""))
                w.writeframes(pcm)
            None if WINDOWS else subprocess.run(["afplay", f.name])
        self.played(n)

    # What the app reports back

    def playing(self, n: int) -> None:
        with self.lock:
            if n in self.waiting:
                self.spoken.append(self.waiting[n][0])
                self.audible = True
                HUD.shown = "speaking"

    def played(self, n: int) -> None:
        with self.lock:
            self.waiting.pop(n, None)
            if not self.waiting:
                self.audible = False
                self.idle.set()

    def wait(self) -> None:
        """Until everything is said. Never for ever, whatever goes wrong."""
        while not self.idle.wait(0.5):
            with self.lock:
                all_sent = all(length for _, length in self.waiting.values())
                if all_sent and time.monotonic() > self.due + 20:
                    note("playback never finished; moving on")
                    self.stop()


def soften(audio: np.ndarray, breath: float) -> np.ndarray:
    """Cap the level, fade both ends so nothing clicks, and leave a breath after."""
    audio = np.asarray(audio, "float32") * min(1.0, 0.8 / max(float(np.abs(audio).max()), 1e-6))
    n = min(len(audio) // 2, Speaker.OUT // 100)
    ramp = np.linspace(0, 1, n, dtype="float32")
    audio[:n] *= ramp
    audio[-n:] *= ramp[::-1]
    return np.concatenate([audio, np.zeros(int(Speaker.OUT * breath), "float32")])


if __name__ == "__main__":
    if WINDOWS:
        from multiprocessing.connection import PipeConnection as Connection
    serve(sys.argv[1], Connection(int(sys.argv[2])))
