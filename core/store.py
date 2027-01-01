"""What Jarvis keeps: settings, memories and planned calls, in private files."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

CORE = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"
QUIET = {"creationflags": 0x08000000} if WINDOWS else {}  # no console window flashing up for a helper program
DATA = Path(os.environ.get("JARVIS_HOME") or (Path(os.environ["LOCALAPPDATA"]) / "Jarvis" if WINDOWS else Path.home() / "Library/Application Support/Jarvis"))
DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
MODELS = Path(os.environ.get("JARVIS_MODELS") or DATA / "models")


def when(t, form: str) -> str:
    """strftime, with %-I and the like also working on Windows."""
    return t.strftime(form.replace("%-", "%#") if WINDOWS else form)


def write_private(path: Path, value) -> None:
    """Replace a JSON file in one step, readable only by this user."""
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, indent=1)
    tmp.replace(path)


def read(path: Path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except ValueError:  # keep a damaged file for rescue, start fresh
        path.replace(path.with_suffix(".damaged"))
        return default


class Memory:
    DEFAULTS = {
        "name": "",
        "facts": [],
        "city": "",
        "routines": {},
        "voice": "bm_george",
        "speed": 1.05,
        "owner_only": True,
        "follow_up": 10,  # seconds after a reply when his name isn't needed; 0 = always needed
        "quiet": "auto",  # answer on screen without sound: on, off, or auto (see mac.py)
        "phone": {},  # jarvis and me: the two calling addresses; answer: may I call him
    }

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DATA / "memory.json"
        self.lock = threading.Lock()
        saved = read(self.path, {})
        for key, default in self.DEFAULTS.items():
            value = saved.get(key)
            good = isinstance(value, (int, float) if isinstance(default, float) else type(default))
            setattr(self, key, value if good else type(default)(default))

    def save(self) -> None:
        with self.lock:
            write_private(self.path, {k: getattr(self, k) for k in self.DEFAULTS})

    def settings(self) -> dict:
        return {k: getattr(self, k) for k in ("name", "voice", "speed", "owner_only", "follow_up", "quiet", "facts", "phone")}

    def about(self) -> str:
        out = f"\nThe user's name is {self.name}." if self.name else ""
        if self.city:
            out += f"\nThey live in {self.city}."
        if self.facts:
            out += "\nThings they asked you to remember:\n- " + "\n- ".join(self.facts)
        if self.routines:
            out += "\nTheir saved routines: " + ", ".join(self.routines)
        return out


MEM = Memory()
