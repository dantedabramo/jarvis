"""Everything mac.py does, done the Windows way. mac.py takes these over at its end, so
the rest of Jarvis needn't know which computer he is on."""

from __future__ import annotations

import ctypes
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import zipfile
from pathlib import Path

from link import HUD, ToolError
from mac import run, undoable, until
from store import QUIET

__all__ = ["ALIASES", "account_name", "away_for", "draft", "find_app", "front_app", "get_volume", "installed_apps", "mac_status", "media", "mute", "muted", "notify",
           "open_app", "open_apps", "open_url", "osa", "picture", "quit_app", "running", "search_files", "set_dark_mode", "set_volume", "shell", "show_file",
           "sleep_display", "stay_awake", "take_screenshot", "text_of", "trash"]  # fmt: skip

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
HOME = Path.home()


def osa(*_) -> str:
    raise ToolError("there is no AppleScript on Windows")


def reword(text: str) -> str:
    """Instructions written for the Mac, for a PC."""
    for a, b in (("then run_applescript, then run_command,", "then run_command (PowerShell),"), ("look in Contacts, files,", "look in files,"),
                 ("macOS needs a permission", "Windows needs a permission"), ("the calendar, the screen", "the screen"), ("Screen Time, parental controls", "Family Safety, parental controls"),
                 ("mail, calendars and selections", "mail and selections"), ("this Mac", "this PC"), ("the user's Mac", "the user's PC"), ("their Mac", "their Windows PC"),
                 ("touch the Mac", "touch the PC"), ("cmd+", "ctrl+")):  # fmt: skip
        text = text.replace(a, b)
    return text


def adapt(tools: dict) -> None:
    """Leave out what has no Windows counterpart, and describe the rest properly."""
    for name in ("calendar", "add_event", "add_reminder", "add_note", "run_applescript", "find_person", "send_message"):
        tools.pop(name, None)

    def describe(tool: str, text: str, /, **params) -> None:
        fn, _, old, question = tools[tool]
        tools[tool] = (fn, text, {k: {**v, "description": params.get(k, v["description"])} for k, v in old.items()}, question)

    describe("open_app", "Open or switch to an app. Reports whether it really came up.", name="App name, e.g. Notepad")
    describe("media", "Control whatever is playing music or video. Play and pause are the same switch.")
    describe("show_file", "Find a file by name and show it in File Explorer.")
    describe("trash_files", "Move files to the Recycle Bin, after confirming.")
    describe("draft_email", "Write an email and open it in the user's mail app for them to send.")
    describe("act", tools["act"][1].replace("cmd+t", "ctrl+t"))
    describe("run_command", "Run a PowerShell command. Simple Get- commands that only read run at once; anything else is confirmed with the user by Jarvis itself.",
             command="One PowerShell command")  # fmt: skip


# ----------------------------------------------------------- windows and programs

PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
user32.GetForegroundWindow.restype = ctypes.c_void_p
for f in ("IsWindowVisible", "GetWindowTextLengthW", "GetWindowTextW", "GetWindowThreadProcessId", "PostMessageW", "SetForegroundWindow", "ShowWindow", "IsIconic"):
    getattr(user32, f).argtypes = {"GetWindowTextW": [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int], "PostMessageW": [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t],
                                   "GetWindowThreadProcessId": [ctypes.c_void_p, ctypes.c_void_p], "ShowWindow": [ctypes.c_void_p, ctypes.c_int]}.get(f, [ctypes.c_void_p])  # fmt: skip
NAMES: dict[str, str] = {}


def friendly(exe: str) -> str:
    """"msedge.exe" -> "Microsoft Edge", from the program's own description."""
    if exe not in NAMES:
        name = ""
        try:
            import win32api

            lang, page = win32api.GetFileVersionInfo(exe, r"\VarFileInfo\Translation")[0]
            name = win32api.GetFileVersionInfo(exe, rf"\StringFileInfo\{lang:04x}{page:04x}\FileDescription") or ""
        except Exception:
            pass
        NAMES[exe] = re.sub(r"\.exe$", "", name.strip(), flags=re.I) or Path(exe).stem
    return NAMES[exe]


def title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def owner(hwnd) -> str:
    """The name of the app a window belongs to."""
    import psutil

    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        exe = psutil.Process(pid.value).exe()
    except (psutil.Error, OSError):
        return ""
    if Path(exe).name.lower() == "applicationframehost.exe":  # Store apps live inside this one
        return title(hwnd).split(" - ")[-1]
    return "File Explorer" if Path(exe).name.lower() == "explorer.exe" else friendly(exe)


def windows_open() -> list[tuple[int, str, str]]:
    """(window, its app, its title) for everything the user could switch to."""
    found = []

    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            cloaked = ctypes.c_int()
            ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(cloaked), 4)
            if not cloaked.value and title(hwnd) != "Program Manager":
                found.append((hwnd, owner(hwnd), title(hwnd)))
        return True

    user32.EnumWindows(PROC(each), 0)
    return found


def words(s: str) -> set[str]:
    return set(re.findall(r"\w+", s.lower())) - {"microsoft", "google", "the", "app", "windows"}


def belongs(app: str, name: str, window: str) -> bool:
    want = words(app) or {app.lower()}
    return want <= words(name) or bool(words(name)) and words(name) <= want or want <= words(window.split(" - ")[-1])


def theirs(app: str) -> list[int]:
    return [h for h, name, t in windows_open() if belongs(app, name, t)]


def running(app: str) -> bool:
    return bool(theirs(app))


def open_apps() -> list[str]:
    return [n for n in dict.fromkeys(name for _, name, _ in windows_open()) if n]


def front_app() -> str:
    return owner(user32.GetForegroundWindow())


APPS: dict[str, tuple[str, str]] = {}  # name in lower case -> name, id
SEEN = 0.0


def installed_apps() -> dict[str, str]:
    global APPS, SEEN
    if not APPS or time.monotonic() - SEEN > 600:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"], capture_output=True, text=True, **QUIET).stdout  # fmt: skip
        try:
            found = json.loads(out or "[]")
        except ValueError:
            found = []
        found = [found] if isinstance(found, dict) else found
        APPS = {a["Name"].lower(): (a["Name"], a["AppID"]) for a in found if not re.search(r"uninstall|readme|help$|^https?:", a["Name"], re.I)}
        APPS.setdefault("file explorer", ("File Explorer", "Microsoft.Windows.Explorer"))
        SEEN = time.monotonic()
    return {k: v[0] for k, v in APPS.items()}


ALIASES = {"chrome": "google chrome", "edge": "microsoft edge", "vs code": "visual studio code", "vscode": "visual studio code", "explorer": "file explorer",
           "finder": "file explorer", "files": "file explorer", "system settings": "settings", "teams": "microsoft teams", "command prompt": "command prompt"}  # fmt: skip


def find_app(name: str) -> str:
    apps = installed_apps()
    key = re.sub(r"\.exe$", "", name.strip().lower())
    key = ALIASES.get(key, key)
    if key in apps:
        return apps[key]
    hits = [v for k, v in apps.items() if key and (key in k or k in key)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise ToolError("several apps match: " + ", ".join(sorted(hits)[:5]))
    raise ToolError(f"no app called {name} is installed")


def open_app(name: str) -> str:
    app = find_app(name)
    there = theirs(app)
    if there:
        if user32.IsIconic(there[0]):
            user32.ShowWindow(there[0], 9)
        user32.SetForegroundWindow(there[0])
    else:
        before = {h for h, _, _ in windows_open()}
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + APPS[app.lower()][1]], **QUIET)
        # Some apps call themselves something else, so any new window will do.
        if not until(lambda: theirs(app) or {h for h, _, _ in windows_open()} - before, 15):
            raise ToolError(f"{app} didn't open a window")
        undoable(lambda: quit_app(app))
    front = until(lambda: belongs(app, front_app(), title(user32.GetForegroundWindow())), 3)
    return f"{app} is {'in front' if front else 'open'}"


def quit_app(name: str) -> str:
    app = find_app(name)
    mine = theirs(app)
    if not mine:
        return f"{app} wasn't running"
    for h in mine:
        user32.PostMessageW(h, 0x0010, 0, 0)  # asks politely, as the close button does
    if not until(lambda: not theirs(app), 5):
        raise ToolError(f"{app} is still open; it may be asking whether to save something")
    undoable(lambda: open_app(app))
    return f"{app} has quit"


def open_url(url: str) -> None:
    if not re.match(r"https?://", url):
        raise ToolError("that is not a web address")
    os.startfile(url)


# ------------------------------------------------------------------------- sound


def sound():
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        device = AudioUtilities.GetSpeakers()
        return device.EndpointVolume
    except Exception:
        raise ToolError("there is no speaker with a volume control")


def get_volume() -> int:
    try:
        return round(sound().GetMasterVolumeLevelScalar() * 100)
    except ToolError:
        return -1


def set_volume(level: int) -> str:
    before, level = get_volume(), max(0, min(100, int(level)))
    v = sound()
    v.SetMasterVolumeLevelScalar(level / 100, None)
    v.SetMute(0, None)
    if before >= 0:
        undoable(lambda: set_volume(before))
    return f"volume is {get_volume()} percent"


def muted() -> bool:
    return bool(sound().GetMute())


def mute(on: bool = True, **kw) -> str:
    on = kw.get("muted", on)
    sound().SetMute(int(on), None)
    if globals()["muted"]() != on:
        raise ToolError("the sound setting didn't change")
    undoable(lambda: mute(not on))
    return "muted" if on else "unmuted"


def media(action: str) -> str:
    key = {"play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1}.get(action)
    if not key:
        raise ToolError("unknown media action")
    user32.keybd_event(key, 0, 1, 0)
    user32.keybd_event(key, 0, 3, 0)
    return f"sent the {action} key to whatever is playing"


# ------------------------------------------------------------------- the computer


class LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]


def away_for() -> float:
    last = LastInput(ctypes.sizeof(LastInput), 0)
    user32.GetLastInputInfo(ctypes.byref(last))
    return ((kernel32.GetTickCount() - last.time) & 0xFFFFFFFF) / 1000


def set_dark_mode(on: bool) -> str:
    import winreg

    path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(not on))
    done = ctypes.c_size_t()
    user32.SendMessageTimeoutW(ctypes.c_void_p(0xFFFF), 0x1A, 0, ctypes.c_wchar_p("ImmersiveColorSet"), 2, 500, ctypes.byref(done))
    undoable(lambda: set_dark_mode(not on))
    return f"dark mode is {'on' if on else 'off'}"


def known_folder(p: Path) -> Path:
    """Desktop, Documents and Pictures often really live in OneDrive."""
    try:
        first, *rest = p.relative_to(HOME).parts
    except ValueError:
        return p
    moved = HOME / "OneDrive" / first
    return moved.joinpath(*rest) if first in ("Desktop", "Documents", "Pictures") and not (HOME / first).exists() and moved.exists() else p


def grab():
    from PIL import ImageGrab

    try:
        return ImageGrab.grab()
    except OSError:
        raise ToolError("Windows did not allow a picture of the screen")


def take_screenshot() -> str:
    grab().save(known_folder(HOME / "Desktop") / f"Jarvis {dt.datetime.now():%Y-%m-%d %H.%M.%S}.png")
    return "saved a screenshot to the Desktop"


def picture(path: Path, width: int) -> None:
    im = grab()
    im.convert("RGB").resize((width, round(im.height * width / im.width))).save(path, quality=70)


def sleep_display() -> str:
    user32.SendNotifyMessageW(ctypes.c_void_p(0xFFFF), 0x0112, 0xF170, 2)
    return "display is going to sleep"


def mac_status() -> str:
    import psutil

    b = psutil.sensors_battery()
    return json.dumps({"battery": f"{b.percent:.0f} percent, {'charging' if b.power_plugged else 'on battery'}" if b else "none",
                       "volume": get_volume(), "free_disk_gb": round(shutil.disk_usage(HOME).free / 1e9)})  # fmt: skip


def account_name() -> str:
    buf, n = ctypes.create_unicode_buffer(256), ctypes.c_ulong(256)
    ok = ctypes.WinDLL("secur32").GetUserNameExW(3, buf, ctypes.byref(n))
    return buf.value if ok else ""


def notify(heading: str, text: str) -> None:
    HUD.send(cmd="notify", title=heading, text=text)


def stay_awake():
    import threading

    over = threading.Event()

    def hold() -> None:  # the request lasts as long as the thread that made it
        kernel32.SetThreadExecutionState(0x80000001)
        over.wait()
        kernel32.SetThreadExecutionState(0x80000000)

    threading.Thread(target=hold, daemon=True).start()
    return over.set


# ------------------------------------------------------------------ files and text


def search_files(folder: Path, query: str) -> list[str]:
    """By name, in the user's own folders, for at most a few seconds."""
    want, found, end = query.lower().split(), [], time.monotonic() + 8
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith((".", "$")) and d not in ("AppData", "node_modules", "__pycache__")]
        found += [os.path.join(root, n) for n in [*files, *dirs] if all(w in n.lower() for w in want)]
        if time.monotonic() > end or len(found) > 400:
            break
    return found


def show_file(name: str) -> str:
    hits = search_files(HOME, name)
    if not hits:
        raise ToolError(f"no file named {name} found")
    best = max(hits, key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0)
    subprocess.Popen(f'explorer.exe /select,"{best}"')  # reveal only; never opens or runs the file
    return f"showing {Path(best).name} in File Explorer; {len(hits)} matches"


def text_of(path: Path) -> str | None:
    kind = path.suffix.lower()
    if kind == ".pdf":
        from pypdf import PdfReader

        return "\n".join(p.extract_text() for p in PdfReader(path).pages[:60])
    if kind in (".docx", ".odt"):
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml" if kind == ".docx" else "content.xml").decode(errors="replace")
        text = re.sub(r"<[^>]+>", "", re.sub(r"</(?:w:p|text:p|text:h)>", "\n", xml))
        return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    if kind in (".doc", ".rtf"):
        raise ToolError("I can't read that kind of document on Windows; open it and I can read the screen")
    return None


def trash(path: Path) -> None:
    from send2trash import send2trash

    send2trash(str(path))


def draft(subject: str, body: str, to: str) -> str:
    os.startfile(f"mailto:{urllib.parse.quote(to, safe='@')}?subject={urllib.parse.quote(subject)}&body={urllib.parse.quote(body[:1800])}")
    return "the mail app" + (" with the end cut off, as it was too long" if len(body) > 1800 else "")


def shell(command: str) -> str:
    return run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command], timeout=120)


READS = {"get-childitem", "get-content", "get-date", "get-process", "get-service", "get-volume", "get-item", "get-computerinfo", "get-netipaddress", "get-hotfix",
         "get-netadapter", "get-printer", "get-location", "get-filehash", "get-timezone", "get-uptime", "select-object", "sort-object", "measure-object",
         "select-string", "format-table", "format-list", "group-object", "out-string", "test-path", "hostname", "whoami", "systeminfo", "tasklist"}  # fmt: skip


def harmless(command: str) -> bool:
    """Only reads: known commands in a plain pipe. Anything that could hide another
    command (brackets, braces, variables, redirection), or reach the network, is asked about."""
    if re.search(r"[;&<>`\n\r(){}$@%]|\\\\|//|::", command):
        return False
    parts = [p.split() for p in command.split("|")]
    return bool(command.strip()) and all(p and p[0].lower() in READS for p in parts)
