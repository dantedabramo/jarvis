"""Jarvis's ears: echo cancellation and speech detection.

The app captures the microphone (Audio.swift). What Jarvis itself is saying is subtracted
from it (WebRTC echo cancellation, as in video calls), so the user can talk over
him. A small neural network, not loudness, decides what is speech. Audio is only
ever held in memory.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque

import numpy as np

RATE = 16000
BLOCK = 512  # 32 ms, what the speech detector expects
FRAME = 160  # 10 ms, what the echo canceller expects
END_SILENCE = 0.7  # seconds of quiet that end a sentence
MAX_UTTERANCE = 15.0


class SpeechDetector:
    """Silero VAD, one block at a time."""

    def __init__(self) -> None:
        from faster_whisper.vad import get_vad_model

        self.session = get_vad_model().session
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), "float32")
        self.c = np.zeros((1, 1, 128), "float32")
        self.tail = np.zeros(64, "float32")
        self.peak = 0.05
        self.still = 0

    def __call__(self, block: np.ndarray) -> float:
        # Lift quiet voices to a normal level; never amplify an empty room much.
        self.peak = max(float(np.abs(block).max()), self.peak * 0.995, 0.02)
        x = (block * min(8.0, 0.4 / self.peak)).astype("float32")
        out, self.h, self.c = self.session.run(
            None, {"input": np.concatenate([self.tail, x])[None], "h": self.h, "c": self.c}
        )
        self.tail = x[-64:]
        score = float(np.ravel(out)[0])
        # Its memory goes numb after a long quiet stretch and then misses short
        # words, so clear it after every three seconds without speech.
        self.still = self.still + 1 if score < 0.1 else 0
        if self.still >= 94:
            self.still = 0
            self.h, self.c = np.zeros_like(self.h), np.zeros_like(self.c)
        return score


class Segmenter:
    """Turns blocks and speech scores into utterances."""

    def __init__(self) -> None:
        self.before: deque[np.ndarray] = deque(maxlen=18)  # ~0.6 s of lead-in
        self.recent: deque[bool] = deque(maxlen=5)
        self.patience = END_SILENCE  # shorter when listening out for "stop"
        self.reset()

    def reset(self) -> None:
        self.blocks: list[np.ndarray] = []
        self.active = False
        self.voiced = self.quiet = 0
        self.recent.clear()

    def feed(self, block: np.ndarray, score: float) -> bool:
        """True when an utterance has just finished; it is then in audio()."""
        if not self.active:
            self.before.append(block)
            self.recent.append(score > 0.45)
            if sum(self.recent) >= 3:
                self.active = True
                self.blocks = list(self.before)
                self.voiced, self.quiet = 3, 0
                self.before.clear()
            return False
        self.blocks.append(block)
        speech = score > 0.3
        self.voiced += speech
        self.quiet = 0 if speech else self.quiet + 1
        return (
            self.quiet * BLOCK / RATE >= self.patience
            or len(self.blocks) * BLOCK / RATE >= MAX_UTTERANCE
        )

    @property
    def seconds(self) -> float:
        return self.voiced * BLOCK / RATE

    def audio(self) -> np.ndarray:
        return normal(np.concatenate(self.blocks))


def normal(audio: np.ndarray) -> np.ndarray:
    """Bring speech to a steady level, so a quiet voice is understood as well."""
    loud = float(np.percentile(np.abs(audio), 99.5))
    return np.clip(audio * min(20.0, 0.4 / max(loud, 1e-4)), -1, 1).astype("float32")


class Mic:
    """Sound from the app, cleaned and scored, ready for the listening loop.

    Each block arrives with what Jarvis was playing at the same instant, so his own
    voice can be subtracted however the speakers and microphone are set up.
    """

    def __init__(self) -> None:
        from livekit import rtc

        self.rtc = rtc
        self.apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=True, high_pass_filter=True)
        self.detect = SpeechDetector()
        self.raw: queue.Queue[tuple[np.ndarray, np.ndarray | None]] = queue.Queue()
        self.q: queue.Queue[tuple[np.ndarray, float]] = queue.Queue()
        self.segment = Segmenter()
        self.echoing = 0
        self.last_sound = time.monotonic()
        threading.Thread(target=self._process, daemon=True).start()

    def feed(self, pcm: bytes, ref: bytes | None) -> None:
        """Called by the link to the app with 16-bit samples at 16 kHz."""
        self.last_sound = time.monotonic()
        if self.q.qsize() > 400:  # 13 seconds behind: start afresh rather than lag
            self.flush()
        self.raw.put((np.frombuffer(pcm, "int16"), np.frombuffer(ref, "int16") if ref else None))

    def _process(self) -> None:
        held = np.zeros(0, "int16")
        held_ref = np.zeros(0, "int16")
        ready = np.zeros(0, "float32")
        while True:
            pcm, ref = self.raw.get()
            held = np.concatenate([held, pcm])
            held_ref = np.concatenate([held_ref, ref if ref is not None else np.zeros(len(pcm), "int16")])
            # With nothing playing there is no echo to model: only the noise suppressor
            # runs, which makes idle listening several times cheaper.
            self.echoing = 200 if ref is not None else max(0, self.echoing - len(pcm) // FRAME)
            clean = []
            while len(held) >= FRAME:
                if self.echoing:
                    self.apm.process_reverse_stream(self.frame(held_ref[:FRAME]))
                    self.apm.set_stream_delay_ms(20)
                f = self.frame(held[:FRAME])
                self.apm.process_stream(f)
                clean.append(np.frombuffer(f.data, "int16").astype("float32") / 32768)
                held, held_ref = held[FRAME:], held_ref[FRAME:]
            ready = np.concatenate([ready, *clean])
            while len(ready) >= BLOCK:
                block, ready = ready[:BLOCK], ready[BLOCK:]
                self.q.put((block, self.detect(block)))

    def frame(self, x: np.ndarray):
        return self.rtc.AudioFrame(x.tobytes(), RATE, 1, FRAME)

    def flush(self) -> None:
        while not self.q.empty():
            self.q.get_nowait()
        self.segment.reset()
        self.segment.before.clear()
