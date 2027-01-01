"""Downloads the speech models, once, and checks that each arrived intact."""

from __future__ import annotations

import hashlib
import sys
import time
import urllib.request
from pathlib import Path

W = "https://huggingface.co/Systran/faster-whisper-small.en/resolve/main/"
K = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
S = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
# name, address, size in MB, sha256
FILES = [
    ("whisper/model.bin", W + "model.bin", 484, "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"),
    ("whisper/config.json", W + "config.json", 1, "666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae"),
    ("whisper/tokenizer.json", W + "tokenizer.json", 2, "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df"),
    ("whisper/vocabulary.txt", W + "vocabulary.txt", 1, "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf"),
    ("kokoro-v1.0.int8.onnx", K + "kokoro-v1.0.int8.onnx", 92, "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
    ("voices-v1.0.bin", K + "voices-v1.0.bin", 28, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
    ("speaker.onnx", S + "wespeaker_en_voxceleb_resnet34_LM.onnx", 27, "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b"),
    ("speaker2.onnx", S + "nemo_en_titanet_small.onnx", 40, "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e"),
]


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def missing(folder: Path, check: bool = False) -> list[tuple]:
    return [f for f in FILES if not (folder / f[0]).is_file() or check and digest(folder / f[0]) != f[3]]


def fetch(folder: Path, progress=lambda done, total: None, check: bool = False) -> None:
    """Get whatever is missing. Raises OSError if the network lets us down."""
    todo = missing(folder, check)
    total, done = sum(f[2] for f in todo) * 1e6, 0
    for name, url, _, want in todo:
        end = folder / name
        end.parent.mkdir(parents=True, exist_ok=True)
        part = end.with_name(end.name + ".part")
        with urllib.request.urlopen(url, timeout=30, context=context()) as r, part.open("wb") as f:
            while block := r.read(1 << 18):
                f.write(block)
                done += len(block)
                progress(done, total)
        if digest(part) != want:
            part.unlink()
            raise OSError(f"{name} was damaged on the way")
        part.replace(end)


def context():
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def ensure(folder: Path, tell) -> None:
    """At launch: wait, and keep trying, until everything is here. tell(text, share done)."""
    last = 0.0

    def progress(done, total):
        nonlocal last
        if time.monotonic() - last > 0.3:
            last = time.monotonic()
            tell(f"Downloading his voice and hearing, once: {done / 1e6:.0f} of {total / 1e6:.0f} MB", min(1.0, done / total))

    while missing(folder):
        tell("Downloading his voice and hearing, once", 0.0)
        try:
            fetch(folder, progress)
        except OSError as exc:
            print(f"download: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            tell("The download stopped. Check the internet connection; trying again shortly.", 0.0)
            time.sleep(15)
    tell("", 1.0)


if __name__ == "__main__":
    fetch(Path(sys.argv[1]), lambda d, t: print(f"\r  {d / 1e6:.0f} of {t / 1e6:.0f} MB", end="", flush=True), check=True)
    print()
