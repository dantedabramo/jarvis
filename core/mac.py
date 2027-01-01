"""Actions on the Mac. Each one checks its own result and says what is really true."""

from __future__ import annotations

import datetime as dt
import difflib
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

import tasks
from link import HUD, ToolError
from store import MEM, QUIET, WINDOWS


def run(args: list[str], timeout: int = 20) -> str:
    """Run a helper program; cancelling the task kills it."""
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **QUIET)
    task = tasks.current()
    forget = task.on_cancel(p.kill) if task else lambda: None
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise ToolError("it timed out, possibly waiting for a macOS permission prompt")
    finally:
        forget()
    if task:
        task.check()
    if p.returncode:
        err = err.strip()
        if "not allowed" in err or "-1743" in err or "1002" in err:
            raise ToolError("macOS blocked it; allow Jarvis under Accessibility and Automation in Privacy and Security")
        raise ToolError(err[-200:] or "the command failed")
    return out.strip()


def until(ready, seconds: float) -> bool:
    """Wait for something to become true."""
    end = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > end:
            return False
        task = tasks.current()
        task.sleep(0.1) if task else time.sleep(0.1)
    return True


def undoable(undo) -> None:
    if task := tasks.current():
        task.undos.append(undo)


def running(app: str) -> bool:
    return f'"{app}"' in run(["lsappinfo", "list"])


def away_for() -> float:
    """Seconds since anyone touched the keyboard, mouse or trackpad."""
    try:
        m = re.search(r'"HIDIdleTime" = (\d+)', run(["ioreg", "-c", "IOHIDSystem", "-d", "4"]))
        return int(m[1]) / 1e9 if m else 0.0
    except (ToolError, OSError):
        return 0.0


def open_apps() -> list[str]:
    """Apps with windows, by name."""
    names = re.findall(r'-"([^"]*)":', run(["lsappinfo", "visibleProcessList"]))
    return [n.replace("_", " ") for n in names]


# While any of these is open, a voice out of the speakers would ruin something.
SOUND_APPS = re.compile(
    r"serato|rekordbox|djay|traktor|virtual ?dj|engine dj|mixxx|ableton|^live$|logic pro|garageband|pro tools|fl studio|bitwig|cubase|"
    r"reaper|audacity|audio hijack|^obs|zoom|facetime|webex|google meet|screenflow|quicktime player", re.I)  # fmt: skip


def sound_app() -> str:
    """The open app that calls for silence, if there is one."""
    try:
        return next((n for n in open_apps() if SOUND_APPS.search(n)), "")
    except (ToolError, OSError):
        return ""


def quiet_mode(on: bool) -> str:
    MEM.quiet = "on" if on else "off"
    MEM.save()
    HUD.send(cmd="settings", **MEM.settings())
    return f"quiet mode is {'on' if on else 'off'}"


def front_app() -> str:
    info = run(["lsappinfo", "info", "-only", "name", run(["lsappinfo", "front"])])
    return (re.findall(r'^\s*"([^"]*)"', info) or [""])[0]


def open_app(name: str) -> str:
    app = find_app(name)
    was_running = running(app)
    run(["open", "-a", app])
    if not until(lambda: running(app), 10):
        raise ToolError(f"{app} didn't start")
    if not was_running:
        undoable(lambda: quit_app(app))
    return f"{app} is {'in front' if until(lambda: front_app() == app, 3) else 'open'}"


def quit_app(name: str) -> str:
    app = find_app(name)
    if not running(app):
        return f"{app} wasn't running"
    osa("on run a\ntell application (item 1 of a) to quit\nend run", app)
    if not until(lambda: not running(app), 5):
        raise ToolError(f"{app} is still open; it may be asking whether to save something")
    undoable(lambda: open_app(app))
    return f"{app} has quit"


def muted() -> bool:
    return osa("output muted of (get volume settings)") == "true"


def set_volume(level: int) -> str:
    before, level = get_volume(), max(0, min(100, int(level)))
    osa("on run a\nset volume output volume ((item 1 of a) as integer)\nset volume output muted false\nend run", str(level))
    now = get_volume()
    if now < 0:
        raise ToolError("this audio output has no volume control")
    if before >= 0:
        undoable(lambda: set_volume(before))
    return f"volume is {now} percent"


def change_volume(direction: str) -> str:
    before = get_volume()
    if before < 0:
        raise ToolError("this audio output has no volume control")
    return set_volume(before + (15 if direction == "up" else -15))


def mute(muted: bool) -> str:
    osa(f"set volume output muted {'true' if muted else 'false'}")
    if globals()["muted"]() != muted:
        raise ToolError("the sound setting didn't change")
    undoable(lambda: mute(not muted))
    return "muted" if muted else "unmuted"


def set_dark_mode(on: bool) -> str:
    tell = 'tell application "System Events" to tell appearance preferences to '
    osa(tell + f"set dark mode to {'true' if on else 'false'}")
    if (osa(tell + "get dark mode") == "true") != on:
        raise ToolError("the appearance didn't change")
    undoable(lambda: set_dark_mode(not on))
    return f"dark mode is {'on' if on else 'off'}"


def account_name() -> str:
    return subprocess.run(["id", "-F"], capture_output=True, text=True).stdout


def clean_name(heard: str) -> str:
    """"My name is sam." -> "Sam", using the Mac account's spelling if close."""
    t = re.sub(r"[^\w\s'-]", " ", heard).strip()
    t = re.sub(
        r"^(?:(?:hey|hi|hello|jarvis|uh|um|well|yes|sir)\s+)*"
        r"(?:(?:my name is|my name's|my name|you can call me|just call me|call me|"
        r"i am|i'm|it is|it's|this is)\s+)?", "", t, flags=re.I,
    )  # fmt: skip
    words = t.split()[:2]
    if not words:
        return ""
    full = account_name().split()
    if full and difflib.SequenceMatcher(None, words[0].lower(), full[0].lower()).ratio() > 0.6:
        return full[0]
    return " ".join(w[:1].upper() + w[1:] for w in words)


def osa(script: str, *argv: str) -> str:
    # Values go in as argv, never pasted into the script text.
    return run(["osascript", "-e", script, *argv])


def installed_apps() -> dict[str, str]:
    apps: dict[str, str] = {"finder": "Finder"}
    for root in (
        "/Applications",
        "/Applications/Utilities",
        "/System/Applications",
        "/System/Applications/Utilities",
        "/System/Cryptexes/App/System/Applications",
        str(Path.home() / "Applications"),
    ):
        for p in Path(root).glob("*.app"):
            apps.setdefault(p.stem.lower(), p.stem)
    return apps


ALIASES = {
    "chrome": "google chrome",
    "settings": "system settings",
    "system preferences": "system settings",
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "word": "microsoft word",
    "excel": "microsoft excel",
    "teams": "microsoft teams",
}


def find_app(name: str) -> str:
    apps = installed_apps()
    key = re.sub(r"\.app$", "", name.strip().lower())
    key = ALIASES.get(key, key)
    if key in apps:
        return apps[key]
    hits = [v for k, v in apps.items() if key and (key in k or k in key)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise ToolError("several apps match: " + ", ".join(sorted(hits)[:5]))
    raise ToolError(f"no app called {name} is installed")


def open_url(url: str) -> None:
    run(["open", url])


def open_website(url: str) -> str:
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    parts = urllib.parse.urlparse(url)
    if parts.scheme not in ("http", "https") or "." not in parts.netloc:
        raise ToolError("that is not a web address")
    open_url(url)
    return f"opened {parts.netloc}"


def search_web(query: str) -> str:
    open_url("https://duckduckgo.com/?q=" + urllib.parse.quote_plus(query))
    return f"opened a web search for {query}"


def get_volume() -> int:
    out = osa("output volume of (get volume settings)")
    return int(out) if out.isdigit() else -1


def media(action: str) -> str:
    verb = {
        "play": "play",
        "pause": "pause",
        "next": "next track",
        "previous": "previous track",
    }.get(action)
    if not verb:
        raise ToolError("unknown media action")
    running = subprocess.run(["pgrep", "-x", "Spotify"], capture_output=True)
    app = "Spotify" if running.returncode == 0 else "Music"
    osa(f'tell application "{app}" to {verb}')
    return f"{action} sent to {app}"


def take_screenshot() -> str:
    path = Path.home() / "Desktop" / f"Jarvis {dt.datetime.now():%Y-%m-%d %H.%M.%S}.png"
    run(["screencapture", "-x", str(path)])
    if not path.exists():
        raise ToolError("macOS did not allow the screenshot")
    return "saved a screenshot to the Desktop"


def sleep_display() -> str:
    run(["pmset", "displaysleepnow"])
    return "display is going to sleep"


def mac_status() -> str:
    battery = re.search(r"(\d+)%;\s*([\w ]+)", run(["pmset", "-g", "batt"]))
    disk = os.statvfs(Path.home())
    return json.dumps(
        {
            "battery": f"{battery[1]} percent, {battery[2]}" if battery else "none",
            "volume": get_volume(),
            "free_disk_gb": round(disk.f_bavail * disk.f_frsize / 1e9),
        }
    )


def show_file(name: str) -> str:
    out = run(["mdfind", "-onlyin", str(Path.home()), "-name", name])
    hits = [p for p in out.splitlines() if "/Library/" not in p and "/." not in p]
    if not hits:
        raise ToolError(f"no file named {name} found")
    best = max(hits, key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0)
    run(["open", "-R", best])  # reveal only; never opens or runs the file
    return f"showing {Path(best).name} in Finder; {len(hits)} matches"


SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy"}


def sky(code: int) -> str:
    if code in SKY:
        return SKY[code]
    for top, word in ((57, "drizzle"), (67, "rain"), (77, "snow"), (82, "rain showers"),
                      (86, "snow showers"), (99, "thunderstorms")):  # fmt: skip
        if code <= top:
            return word
    return "unknown"


def fetch_json(url: str, **query) -> dict:
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(query), timeout=8) as r:
        return json.load(r)


def weather(city: str, card: bool = True) -> str:
    found = fetch_json(
        "https://geocoding-api.open-meteo.com/v1/search", name=city.split(",")[0], count=1
    ).get("results")
    if not found:
        raise ToolError(f"no place called {city} found")
    p = found[0]
    us = p.get("country_code") == "US"
    w = fetch_json(
        "https://api.open-meteo.com/v1/forecast",
        latitude=p["latitude"], longitude=p["longitude"], timezone="auto", forecast_days=2,
        temperature_unit="fahrenheit" if us else "celsius",
        current="temperature_2m,weather_code",
        daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    )  # fmt: skip
    d = w["daily"]

    def day(i: int) -> str:
        return (
            f"{sky(d['weather_code'][i])}, high {d['temperature_2m_max'][i]:.0f}, low "
            f"{d['temperature_2m_min'][i]:.0f}, {d['precipitation_probability_max'][i]} percent "
            "chance of rain or snow"
        )

    now = w["current"]
    if card:
        HUD.card(f"Weather in {p['name']}", [
            ["Now", f"{now['temperature_2m']:.0f}°, {sky(now['weather_code'])}"],
            *([name, f"{d['temperature_2m_max'][i]:.0f}° / {d['temperature_2m_min'][i]:.0f}°, {sky(d['weather_code'][i])}, "
                     f"{d['precipitation_probability_max'][i]}% rain"] for i, name in enumerate(("Today", "Tomorrow"))),
        ])  # fmt: skip
    return (
        f"{p['name']}, {p.get('admin1') or p.get('country', '')}, degrees "
        f"{'Fahrenheit' if us else 'Celsius'}. Now {now['temperature_2m']:.0f} and "
        f"{sky(now['weather_code'])}. Today: {day(0)}. Tomorrow: {day(1)}."
    )


def remember(fact: str) -> str:
    fact = " ".join(fact.split())[:200]
    if m := re.search(r"\blives? in ([\w\s.'-]{2,40})", fact):
        MEM.city = m[1].strip(" .")
    if fact not in MEM.facts:
        MEM.facts = (MEM.facts + [fact])[-50:]
        MEM.save()
    return "remembered"


def forget(about: str) -> str:
    want = set(re.findall(r"\w{3,}", about.lower()))
    gone = [f for f in MEM.facts if want & set(re.findall(r"\w{3,}", f.lower()))]
    if not gone:
        raise ToolError("nothing like that is remembered")
    if len(gone) > 1:
        raise ToolError("several memories match, ask which one: " + "; ".join(gone[:5]))
    MEM.facts.remove(gone[0])
    MEM.save()
    return f"forgot: {gone[0]}"


def set_name(name: str) -> str:
    MEM.name = clean_name(name)
    MEM.save()
    return f"the user's name is now {MEM.name}"


# ------------------------------------------- what the other parts need from the system


def picture(path: Path, width: int) -> None:
    """The main screen as a JPEG."""
    run(["screencapture", "-x", "-m", "-t", "jpg", str(path)])
    if not path.exists():
        raise ToolError("macOS needs permission: allow Jarvis under Screen Recording in Privacy and Security, then reopen it")
    run(["sips", "--resampleWidth", str(width), "-s", "formatOptions", "70", str(path)])


def shell(command: str) -> str:
    return run(["/bin/zsh", "-f", "-c", command], timeout=120)


def search_files(folder: Path, query: str) -> list[str]:
    """By words inside, then by name."""
    return run(["mdfind", "-onlyin", str(folder), query]).splitlines() + run(["mdfind", "-onlyin", str(folder), "-name", query]).splitlines()


def text_of(path: Path) -> str | None:
    """The words in a document; None if it isn't a kind that needs converting."""
    if path.suffix.lower() in (".docx", ".doc", ".rtf", ".odt", ".html", ".webarchive"):
        return run(["textutil", "-convert", "txt", "-stdout", str(path)])
    if path.suffix.lower() == ".pdf":
        return run(["mdls", "-raw", "-name", "kMDItemTextContent", str(path)])
    return None


def trash(path: Path) -> None:
    osa("on run a\ntell application \"Finder\" to delete (POSIX file (item 1 of a) as alias)\nend run", str(path))


def draft(subject: str, body: str, to: str) -> str:
    osa(
        """on run a
tell application "Mail"
set m to make new outgoing message with properties {subject:(item 1 of a), content:(item 2 of a), visible:true}
if (item 3 of a) is not "" then tell m to make new to recipient with properties {address:(item 3 of a)}
activate
end tell
end run""", subject, body, to,
    )  # fmt: skip
    return "Mail"


def notify(title: str, text: str) -> None:
    osa('on run a\ndisplay notification (item 2 of a) with title "Jarvis" subtitle (item 1 of a)\nend run', title, text)


def stay_awake():
    """Keeps the computer from dozing off; call the result to let it again."""
    p = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    return lambda: (p.kill(), p.wait())


if WINDOWS:  # the same things, done the Windows way
    from windows import *  # noqa: F403
