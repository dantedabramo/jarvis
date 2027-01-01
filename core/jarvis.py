"""Jarvis's mind and voice. Started by Jarvis.app, which draws the interface, runs the
microphone and speakers, and moves the cursor; the two talk over stdin and stdout.

Audio is held in memory only. Listening, speech and simple commands stay on this Mac;
requests that need thinking go to Claude.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from link import HUD, note  # noqa: E402
from store import DATA, MODELS, WINDOWS  # noqa: E402


def main() -> None:
    lock = open(DATA / ".lock", "w")
    try:
        if WINDOWS:
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Jarvis is already running.")
    HUD.connect()
    early: list[dict] = []  # what the app says before he's ready, such as the phone password
    HUD.on_event = early.append
    HUD.listen()
    import fetch

    fetch.ensure(MODELS, lambda text, done: HUD.send(cmd="setup", text=text, done=done))
    from session import Session

    s = Session()
    for m in early:
        s.event(m)
    HUD.send(cmd="mic", on=True)
    s.welcome()
    note("listening")
    try:
        s.run()
    finally:
        s.ears.engine.stop()
        s.speaker.engine.stop()
        s.brain.release()


if __name__ == "__main__":
    main()
