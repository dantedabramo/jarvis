"""Knowing the owner's voice. A filter, not a lock: a good recording or a very
similar voice could pass. The voiceprint never leaves this Mac.

Two different models score each voice and are averaged, since they make different
mistakes. The voiceprint is made from the setup recordings both as they are and
with room noise added, because nobody speaks to Jarvis in a silent studio.
"""

from __future__ import annotations

import numpy as np

from hearing import RATE
from link import note
from store import DATA, MEM, MODELS, read, write_private

PROFILE = DATA / "voiceprint.json"
VERSION = 2


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x)


class VoiceID:
    def __init__(self) -> None:
        import sherpa_onnx as so

        self.models = [
            so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(MODELS / name), num_threads=2))
            for name in ("speaker.onnx", "speaker2.onnx")
        ]
        self.prints: list[np.ndarray] | None = None
        self.ease = 0.0  # lowers the bar for a voice that varies more than most
        self.score = self.seconds = 0.0
        self.last: list[np.ndarray] | None = None
        p = read(PROFILE, {})
        if p.get("version") == VERSION:
            self.prints, self.ease = [np.array(x) for x in p["voice"]], p["ease"]

    @property
    def known(self) -> bool:
        return self.prints is not None

    def speech(self, audio: np.ndarray) -> np.ndarray | None:
        """Only the parts where someone is talking."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        spans = get_speech_timestamps(audio, VadOptions(min_speech_duration_ms=150))
        return np.concatenate([audio[s["start"] : s["end"]] for s in spans]) if spans else None

    def embed(self, speech: np.ndarray) -> list[np.ndarray] | None:
        out = []
        for model in self.models:
            st = model.create_stream()
            st.accept_waveform(RATE, speech.astype("float32"))
            st.input_finished()
            if not model.is_ready(st):
                return None
            out.append(unit(np.array(model.compute(st))))
        return out

    def who(self, audio: np.ndarray) -> str:
        """One of owner, other, or nobody (no speech)."""
        self.last, self.score, self.seconds = None, 0.0, 0.0
        speech = self.speech(audio[: 5 * RATE])  # plenty to know a voice by
        v = self.embed(speech) if speech is not None else None
        if v is None:
            return "nobody"
        self.last, self.seconds = v, len(speech) / RATE
        if self.prints is None:
            return "other"
        self.score = float(np.mean([a @ b for a, b in zip(v, self.prints)]))
        return "owner" if self.accept() else "other"

    @property
    def limit(self) -> float:
        """Short phrases carry less of a voice, so everyone scores lower on them. Real
        use sets these: the owner lands between 0.45 and 0.7 from across a room, and
        others mostly under 0.3. His name has to be said as well."""
        return float(np.interp(self.seconds, [0.5, 1.2, 2.5], [0.36, 0.40, 0.43])) - self.ease

    def accept(self, slack: float = 0.0) -> bool:
        return self.score >= self.limit - slack or not MEM.owner_only

    def adapt(self) -> None:
        """After a very sure match, lean slightly towards how the user sounds now."""
        if self.last and self.prints and self.score >= self.limit + 0.12 and self.seconds >= 1.0:
            self.prints = [unit(0.96 * a + 0.04 * b) for a, b in zip(self.prints, self.last)]
            self.write()

    def learn(self, samples: list[np.ndarray]) -> None:
        """Make a voiceprint from several recordings of one person."""
        rng = np.random.default_rng(0)
        voices = []
        for audio in samples:
            speech = self.speech(audio)
            if speech is None:
                continue
            for x in (speech, speech + rng.normal(0, 0.03, len(speech)), speech + rng.normal(0, 0.012, len(speech))):
                if v := self.embed(x):
                    voices.append(v)
        if len(voices) < 9:
            raise ValueError("not enough speech")
        each = [np.array([v[m] for v in voices]) for m in range(len(self.models))]
        # How each recording compares with all the others
        fit = np.mean([[x @ unit(e.sum(0) - x) for x in e] for e in each], 0)
        if np.sort(fit)[len(fit) // 6] < 0.4:
            raise ValueError("samples don't sound like one person")
        self.prints = [unit(e.mean(0)) for e in each]
        self.ease = float(np.clip((0.72 - np.mean(fit)) * 0.5, 0.0, 0.07))
        self.write()

    def write(self) -> None:
        write_private(PROFILE, {"version": VERSION, "voice": [p.tolist() for p in self.prints], "ease": self.ease})

    def explain(self, verdict: str) -> None:
        # Scores only, never words: enough to see why someone was ignored.
        note(f"heard {self.seconds:.1f}s of speech, match {self.score:.2f} (needs {self.limit:.2f}): {verdict}")
