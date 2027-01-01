"""Jarvis's sound on Windows: the microphone and the speaker.

Each block from the microphone goes out with what was playing at the same moment, so
that his own voice can be taken out of it (core/hearing.py).
"""

from __future__ import annotations

import base64
import threading
import time

import numpy as np

HEAR, SPEAK, BLOCK = 16000, 24000, 960


class Tape:
    """The last few seconds played, findable by time."""

    def __init__(self, seconds: float = 4.0) -> None:
        self.data = np.zeros(int(seconds * SPEAK), "float32")
        self.end, self.anchor = 0, (0.0, 0)
        self.lock = threading.Lock()

    def write(self, x: np.ndarray, at: float) -> None:
        with self.lock:
            self.anchor = (at, self.end)
            self.data[(self.end + np.arange(len(x))) % len(self.data)] = x
            self.end += len(x)

    def read(self, at: float, n: int) -> np.ndarray | None:
        """n samples at 16 kHz from a moment on; None if nothing was playing then."""
        with self.lock:
            first = self.anchor[1] + (at - self.anchor[0]) * SPEAK
            where = first + np.arange(n) * SPEAK / HEAR
            if first >= self.end or where[-1] < self.end - len(self.data) + 2:
                return None
            low = np.floor(where).astype(int)
            share = (where - low).astype("float32")
            ok = (low >= 0) & (low + 1 < self.end)
            a, b = self.data[low % len(self.data)], self.data[(low + 1) % len(self.data)]
            return np.where(ok, a * (1 - share) + b * share, 0).astype("float32")


def pack(x: np.ndarray) -> str:
    return base64.b64encode((np.clip(x, -1, 1) * 32767).astype("int16").tobytes()).decode()


class Sound:
    def __init__(self, event, began, level, trouble) -> None:
        self.event, self.began, self.level, self.trouble = event, began, level, trouble
        self.lock = threading.RLock()
        self.clips: list[list] = []  # id, text, samples, place
        self.gain, self.hold_until, self.hold_gain, self.loud = 1.0, 0.0, 1.0, 0.0
        self.tape = Tape()
        self.out = self.mic = None
        self.stay = self.wanted = False
        self.quiet_since = self.heard_at = time.monotonic()
        self.news: list[tuple[str, int, str]] = []
        threading.Thread(target=self._watch, daemon=True).start()

    # ------------------------------------------------------------------ speaking

    def play(self, n: int, text: str, pcm: np.ndarray) -> None:
        with self.lock:
            self.clips.append([n, text, pcm, 0])

    def chime(self) -> None:
        t = np.arange(int(0.16 * SPEAK)) / SPEAK
        notes = [0.08 * np.sin(2 * np.pi * f * t) * np.exp(-t * 22) * np.minimum(1, t * 400) for f in (880.0, 1318.5)]
        self.play(0, "", np.concatenate(notes).astype("float32"))

    def hold(self, seconds: float, level: float) -> None:
        self.hold_until, self.hold_gain = time.monotonic() + seconds, level

    def hush(self) -> None:
        """Silence now, with a few milliseconds of fade so it doesn't click."""
        with self.lock:
            tail = self.clips[0][2][self.clips[0][3] :][:240] if self.clips and self.clips[0][3] else np.zeros(0, "float32")
            self.clips = [[-1, "", tail * np.linspace(1, 0, len(tail), dtype="float32"), 0]] if len(tail) else []
            self.hold_until = 0.0

    def _fill(self, out, frames, when, status) -> None:
        goal = self.hold_gain if time.monotonic() < self.hold_until else 1.0
        # About 35 ms from one level to the other
        k = 1 - (1 - 0.0012) ** np.arange(1, frames + 1)
        gains = self.gain + (goal - self.gain) * k
        x = np.zeros(frames, "float32")
        with self.lock:
            paused = goal == 0 and self.gain < 0.02
            i = 0
            while i < frames and self.clips and not paused:
                c = self.clips[0]
                if c[3] == 0:
                    self.news.append(("playing", c[0], c[1]))
                take = min(frames - i, len(c[2]) - c[3])
                x[i : i + take] = c[2][c[3] : c[3] + take]
                c[3] += take
                i += take
                if c[3] >= len(c[2]):
                    self.news.append(("played", c[0], ""))
                    self.clips.pop(0)
        self.gain = float(gains[-1])
        x *= gains.astype("float32")
        out[:, 0] = x
        self.loud = max(float(np.abs(x).max()), self.loud * 0.85)
        self.tape.write(x, when.outputBufferDacTime)

    # ------------------------------------------------------------------- hearing

    def listen(self, on: bool) -> None:
        self.wanted = on
        self.heard_at = time.monotonic()

    def _hear(self, data, frames, when, status) -> None:
        self.heard_at = time.monotonic()
        x = data[:, 0].copy()
        m = {"event": "mic", "pcm": pack(x)}
        # The canceller wants the original a little before its echo.
        if self.out and (ref := self.tape.read(when.inputBufferAdcTime + 0.02, frames)) is not None:
            m["ref"] = pack(ref)
        self.event(m)

    # -------------------------------------------------------------- staying alive

    def _open(self, kind: str):
        import sounddevice as sd

        side = "input" if kind == "mic" else "output"
        extra = None
        try:  # the modern sound system, letting Windows convert the rate
            api = next(i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
            device = sd.query_hostapis(api)[f"default_{side}_device"]
            extra = sd.WasapiSettings(auto_convert=True) if device >= 0 else None
        except (StopIteration, TypeError):
            device = None
        args = {"channels": 1, "dtype": "float32", "device": device if extra else None, "extra_settings": extra}
        s = (sd.InputStream(samplerate=HEAR, blocksize=BLOCK, callback=self._hear, **args) if kind == "mic"
             else sd.OutputStream(samplerate=SPEAK, callback=self._fill, latency="high", **args))  # fmt: skip
        s.start()
        return s

    @staticmethod
    def _shut(s) -> None:
        try:
            s.abort()
            s.close()
        except Exception:
            pass

    def _rescan(self) -> None:
        """Notice headphones and microphones that have come or gone."""
        import sounddevice as sd

        if not self.out and not self.mic:
            sd._terminate()
            sd._initialize()

    def _watch(self) -> None:
        """Opens and closes devices as needed, and passes on what the sound thread saw."""
        again, tries = 0.0, 0
        while True:
            time.sleep(1 / 30)
            now = time.monotonic()
            with self.lock:
                news, self.news, busy = self.news, [], bool(self.clips)
            for what, n, text in news:
                if what == "playing" and n > 0:
                    self.began(text)
                    self.event({"event": what, "id": n})
                elif what == "played" and n >= 0:
                    self.event({"event": what, "id": n})
            if busy:
                self.quiet_since = now
            if self.out and busy:
                self.level(min(1.0, self.loud * 2.2))
            if self.out and (not self.out.active or not busy and not self.stay and now - self.quiet_since > 1.5):
                self._shut(self.out)
                self.out = None
            if self.mic and (not self.wanted or not self.mic.active or now - self.heard_at > 2.5):
                if self.wanted:
                    self.event({"event": "note", "text": "microphone restarted"})
                self._shut(self.mic)
                self.mic = None
            if now < again:
                continue
            try:
                if (self.stay or busy) and not self.out:
                    self.out = self._open("speaker")
                if self.wanted and not self.mic:
                    self.heard_at = now + 2
                    self.mic = self._open("mic")
                if tries:
                    self.trouble("")
                tries = 0
            except Exception as exc:
                tries += 1
                again = now + min(20, 2**tries)
                self.event({"event": "note", "text": f"sound: {type(exc).__name__}: {str(exc)[:100]}"})
                if tries >= 3:
                    self.trouble("I can't use the microphone or speakers. Check that they're connected, and allowed under Windows Settings, Privacy, Microphone.")
                self._shut_all()
                self._rescan()

    def _shut_all(self) -> None:
        for name in ("out", "mic"):
            if s := getattr(self, name):
                self._shut(s)
                setattr(self, name, None)
