"""Jarvis's hands on Windows: reads the interface through UI Automation, and acts.

All of it runs on one thread of its own, so a slow app never freezes his window.
"""

from __future__ import annotations

import ctypes
import queue
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetForegroundWindow.restype = ctypes.c_void_p
KINDS = {50000: "button", 50002: "checkbox", 50003: "combo box", 50004: "field", 50005: "link", 50006: "image", 50007: "row", 50011: "menu item",
         50013: "radio button", 50015: "slider", 50016: "stepper", 50019: "tab", 50020: "text", 50024: "row", 50029: "row", 50030: "text area",
         50031: "button", 50035: "cell"}  # fmt: skip
TERMINALS = ("terminal", "powershell", "command prompt", "cmd", "console", "warp", "alacritty", "wezterm")
KEYS = {"return": 13, "enter": 13, "tab": 9, "space": 32, "backspace": 8, "delete": 46, "forwarddelete": 46, "escape": 27, "esc": 27, "left": 37, "up": 38,
        "right": 39, "down": 40, "home": 36, "end": 35, "pageup": 33, "pagedown": 34, "-": 0xBD, "=": 0xBB, ",": 0xBC, ".": 0xBE, "/": 0xBF, ";": 0xBA,
        "[": 0xDB, "]": 0xDD, "\\": 0xDC, "'": 0xDE, "`": 0xC0, **{f"f{i}": 111 + i for i in range(1, 13)}}  # fmt: skip
MODS = {"ctrl": 17, "control": 17, "cmd": 17, "command": 17, "shift": 16, "alt": 18, "option": 18, "win": 91, "windows": 91}
EXTENDED = {33, 34, 35, 36, 37, 38, 39, 40, 46, 91}


class Failed(Exception):
    """Why something couldn't be done."""


class Mouse(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class Either(ctypes.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Event(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("u", Either)]


class LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


mine = [0]  # when Jarvis last made an event, on the same clock as the user's


def send(*events: Event) -> None:
    if user32.SendInput(len(events), (Event * len(events))(*events), ctypes.sizeof(Event)) != len(events):
        raise Failed("Windows blocked it; that window may be running as administrator")
    mine[0] = ctypes.windll.kernel32.GetTickCount()


def key(vk: int = 0, up: bool = False, char: int = 0) -> Event:
    return Event(1, Either(key=Key(0 if char else vk, char, (4 if char else 0) | (2 if up else 0) | (1 if vk in EXTENDED else 0), 0, 0)))


def mouse(flags: int, data: int = 0) -> Event:
    return Event(0, Either(mouse=Mouse(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def press(combo: str) -> None:
    held, main = [], None
    for part in (p.strip() for p in combo.lower().replace("++", "+=").split("+")):
        if part in MODS:
            held.append(MODS[part])
        elif main is None and (part in KEYS or len(part) == 1 and part.isalnum()):
            main = KEYS.get(part) or ord(part.upper())
        else:
            raise Failed(f"I don't know the key {combo}")
    if main is None:
        raise Failed(f"I don't know the key {combo}")
    send(*[key(k) for k in held], key(main), key(main, True), *[key(k, True) for k in reversed(held)])


def typed(text: str) -> None:
    raw = text.encode("utf-16-le")
    units = [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]
    send(*[key(char=u, up=up) for u in units for up in (False, True)])


def user_idle() -> float:
    """Seconds since the user, not Jarvis, touched the mouse or keyboard."""
    last = LastInput(ctypes.sizeof(LastInput), 0)
    user32.GetLastInputInfo(ctypes.byref(last))
    if (last.time - mine[0]) & 0xFFFFFFFF < 80 or (mine[0] - last.time) & 0xFFFFFFFF < 60_000 and mine[0]:
        return 99.0
    return ((ctypes.windll.kernel32.GetTickCount() - last.time) & 0xFFFFFFFF) / 1000


class Hands:
    def __init__(self, fly, app_name) -> None:
        self.fly = fly  # (x, y) -> seconds the cursor takes to get there
        self.app_name = app_name
        self.todo: queue.Queue = queue.Queue()
        self.run = 0  # goes up when everything has to stop
        self.snap, self.elements = 0, []
        threading.Thread(target=self._work, daemon=True).start()

    def do(self, m: dict, reply) -> None:
        self.todo.put((m, reply, self.run))

    def stop(self) -> None:
        self.run += 1

    def _work(self) -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        self.api = comtypes.client.GetModule("UIAutomationCore.dll")
        self.uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=self.api.IUIAutomation)
        while True:
            m, reply, run = self.todo.get()
            try:
                out = getattr(self, "_" + m["cmd"])(m, run)
                reply(True, out if isinstance(out, str) else "", out if isinstance(out, dict) else {})
            except Failed as exc:
                reply(False, str(exc), {})
            except Exception as exc:
                reply(False, f"Windows wouldn't do that ({type(exc).__name__})", {})

    def _check(self, run: int) -> None:
        if run != self.run:
            raise Failed("it was stopped")

    def _rest(self, seconds: float, run: int) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._check(run)
            time.sleep(0.01)

    # ------------------------------------------------------------------- looking

    PROPS = (30001, 30003, 30005, 30008, 30010, 30019, 30022, 30045, 30079, 30086)

    def _read(self, hwnd) -> list[dict]:
        cache = self.uia.CreateCacheRequest()
        for p in self.PROPS:
            cache.AddProperty(p)
        root = self.uia.ElementFromHandle(ctypes.c_void_p(hwnd))
        found = root.FindAllBuildCache(4, self.uia.ControlViewCondition, cache)  # everything below it, in one go
        w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        out = []
        for i in range(min(found.Length, 4000)):
            e = found.GetElement(i)
            kind = KINDS.get(e.CachedControlType)
            r = e.CachedBoundingRectangle
            x, y = (r.left + r.right) / 2, (r.top + r.bottom) / 2
            if not kind or e.GetCachedPropertyValue(30022) or r.right - r.left < 4 or r.bottom - r.top < 4 or not (0 <= x < w and 0 <= y < h):
                continue
            secret = bool(e.GetCachedPropertyValue(30019))
            value = e.GetCachedPropertyValue(30045) if kind in ("field", "text area", "combo box", "slider") and not secret else ""
            out.append({"ref": e, "role": "password field" if secret else kind, "name": " ".join((e.CachedName or "").split())[:90],
                        "value": " ".join(str(value or "").split())[:120], "x": x, "y": y, "enabled": bool(e.GetCachedPropertyValue(30010)),
                        "focused": bool(e.GetCachedPropertyValue(30008)),
                        "on": e.GetCachedPropertyValue(30086) == 1 if kind == "checkbox" else e.GetCachedPropertyValue(30079) is True})  # fmt: skip
        return sorted(out, key=lambda e: (round(e["y"] / 12), e["x"]))

    def _snapshot(self, m: dict, run: int) -> dict:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            raise Failed("no app is in front")
        found = self._read(hwnd)
        if len(found) < 4:
            self._rest(0.6, run)  # browsers build the list on first request
            found = self._read(hwnd)
        self.snap += 1
        self.elements = found
        name, title = self.app_name(hwnd)
        return {"app": name, "window": title, "snap": self.snap, "width": user32.GetSystemMetrics(0), "height": user32.GetSystemMetrics(1),
                "elements": [{k: v for k, v in e.items() if k != "ref"} for e in found]}  # fmt: skip

    def _whatsat(self, m: dict, run: int) -> str:
        e = self.uia.ElementFromPoint(wintypes.POINT(int(m["x"]), int(m["y"])))
        names, walker = [], self.uia.ControlViewWalker
        for _ in range(3):
            if not e:
                break
            if e.CurrentName:
                names.append(" ".join(e.CurrentName.split())[:80])
            e = walker.GetParentElement(e)
        return " / ".join(names)

    # -------------------------------------------------------------------- acting

    def _act(self, m: dict, run: int) -> dict:
        began, kind, text, e = ctypes.windll.kernel32.GetTickCount(), m["kind"], m.get("text", ""), None
        x, y = m.get("x"), m.get("y")
        if "index" in m:
            if m.get("snap") != self.snap or not 0 <= m["index"] < len(self.elements):
                raise Failed("the screen has changed; look again")
            e = self.elements[m["index"]]
            r = e["ref"].CurrentBoundingRectangle
            x, y = (r.left + r.right) / 2, (r.top + r.bottom) / 2
            if abs(x - e["x"]) > 6 or abs(y - e["y"]) > 6:
                raise Failed(f"{e['name']} has moved; look again")
            if not e["enabled"] and kind != "scroll":
                raise Failed(f"{e['name']} is disabled")
        if x is not None:
            self._rest(self.fly(x, y), run)
        # Never fight the user for the keyboard and mouse: wait for a pause.
        end = time.monotonic() + 10
        while user_idle() < 0.8:
            if time.monotonic() > end:
                raise Failed("the user is busy with the mouse or keyboard")
            self._rest(0.1, run)
        self._check(run)
        getattr(self, "_do_" + kind)(e, x, y, text, m, run)
        last = LastInput(ctypes.sizeof(LastInput), 0)
        user32.GetLastInputInfo(ctypes.byref(last))
        return {"user": last.time > began and user_idle() < 5}

    def _pattern(self, ref, number: int, name: str):
        p = ref.GetCurrentPattern(number)
        return p.QueryInterface(getattr(self.api, name)) if p else None

    def _do_click(self, e, x, y, text, m, run) -> None:
        if e:
            if e["role"] in ("field", "text area", "password field"):
                e["ref"].SetFocus()
                return self._rest(0.05, run)
            for number, name, verb in ((10000, "IUIAutomationInvokePattern", "Invoke"), (10015, "IUIAutomationTogglePattern", "Toggle"),
                                       (10010, "IUIAutomationSelectionItemPattern", "Select")):  # fmt: skip
                if e["role"] not in ("text", "image", "cell") and (p := self._pattern(e["ref"], number, name)):
                    getattr(p, verb)()
                    return self._rest(0.05, run)
        self._real(x, y, 2, 4)

    def _real(self, x, y, down: int, up: int, times: int = 1) -> None:
        old = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(old))
        user32.SetCursorPos(int(x), int(y))
        for _ in range(times):
            send(mouse(down), mouse(up))
        time.sleep(0.08)
        user32.SetCursorPos(old.x, old.y)  # the user's pointer goes back where it was

    def _do_double_click(self, e, x, y, *_) -> None:
        self._real(x, y, 2, 4, 2)

    def _do_right_click(self, e, x, y, *_) -> None:
        self._real(x, y, 8, 16)

    def _do_type(self, e, x, y, text, m, run) -> None:
        if e:
            e["ref"].SetFocus()
        self._rest(0.12, run)
        focus = self.uia.GetFocusedElement()
        if focus and focus.CurrentIsPassword:
            raise Failed("that's a password field; I don't type passwords")
        lines = text.replace("\r\n", "\n").split("\n")
        for i, line in enumerate(lines):
            if i:
                press("shift+return")  # a line break that can't submit a form or send a message
            for j in range(0, len(line), 8):
                self._check(run)
                typed(line[j : j + 8])
                time.sleep(0.02)

    def _do_press(self, e, x, y, text, m, run) -> None:
        press(text)
        self._rest(0.05, run)

    def _do_scroll(self, e, x, y, text, m, run) -> None:
        old = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(old))
        if x is None:
            x, y = user32.GetSystemMetrics(0) / 2, user32.GetSystemMetrics(1) / 2
        user32.SetCursorPos(int(x), int(y))
        for _ in range(5):
            self._check(run)
            send(mouse(0x0800, 120 if text.startswith("up") else -120))
            time.sleep(0.04)
        self._rest(0.15, run)
        user32.SetCursorPos(old.x, old.y)

    def _do_drag(self, e, x, y, text, m, run) -> None:
        old = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(old))
        user32.SetCursorPos(int(x), int(y))
        send(mouse(2))
        try:
            self.fly(m["tx"], m["ty"])
            for i in range(1, 21):
                self._check(run)
                t = i / 20
                t = t * t * (3 - 2 * t)
                user32.SetCursorPos(int(x + (m["tx"] - x) * t), int(y + (m["ty"] - y) * t))
                send(mouse(1))
                time.sleep(0.03)
        finally:
            send(mouse(4))
            user32.SetCursorPos(old.x, old.y)

    # ---------------------------------------------------------- windows and text

    def _window(self, m: dict, run: int) -> str:
        hwnd, action = ctypes.c_void_p(user32.GetForegroundWindow()), m["action"]
        if not hwnd:
            raise Failed("there is no window in front")
        if action in ("minimize", "maximize"):
            user32.ShowWindow(hwnd, 6 if action == "minimize" else 3)
            return f"{action}d"
        user32.ShowWindow(hwnd, 9)
        area, r = wintypes.RECT(), wintypes.RECT()
        user32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0)
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = area.right - area.left, area.bottom - area.top
        if action == "center":
            ww, hh = min(r.right - r.left, w), min(r.bottom - r.top, h)
            to = (area.left + (w - ww) // 2, area.top + (h - hh) // 2, ww, hh)
        elif action in ("left", "right"):
            to = (area.left + (w // 2 if action == "right" else 0), area.top, w // 2, h)
        else:
            raise Failed("unknown position")
        user32.SetWindowPos(hwnd, None, *to, 0x0014)
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        if abs(r.left - to[0]) > 40 or abs(r.top - to[1]) > 40:
            raise Failed("that window wouldn't move there")
        return f"the {self.app_name(hwnd.value)[0]} window is now: {action}"

    def _selection(self, m: dict, run: int) -> str:
        try:
            if p := self._pattern(self.uia.GetFocusedElement(), 10014, "IUIAutomationTextPattern"):
                ranges = p.GetSelection()
                text = "\n".join(ranges.GetElement(i).GetText(20000) for i in range(ranges.Length))
                if text.strip():
                    return text
        except Exception:
            pass  # not every app offers it; ask for a copy instead
        if any(t in self.app_name(user32.GetForegroundWindow())[0].lower() for t in TERMINALS):
            return ""  # there, Ctrl C would stop whatever is running
        old, before = self._clipboard(), user32.GetClipboardSequenceNumber()
        press("ctrl+c")
        self._rest(0.35, run)
        if user32.GetClipboardSequenceNumber() == before:
            return ""
        text = self._clipboard().get(13, "")
        self._set_clipboard(old)
        return text

    def _replace(self, m: dict, run: int) -> str:
        if any(t in self.app_name(user32.GetForegroundWindow())[0].lower() for t in TERMINALS):
            raise Failed("I don't paste into terminal windows")
        old = self._clipboard()
        self._set_clipboard({13: m["text"]})
        press("ctrl+v")
        time.sleep(0.7)
        self._set_clipboard(old)
        return "replaced"

    @staticmethod
    def _open_clipboard():
        import win32clipboard as c

        for _ in range(20):
            try:
                c.OpenClipboard()
                return c
            except Exception:
                time.sleep(0.03)
        raise Failed("another app is holding the clipboard")

    def _clipboard(self) -> dict:
        """Everything on it that can be kept, so it can be put back afterwards."""
        c, out, kind = self._open_clipboard(), {}, 0
        try:
            while kind := c.EnumClipboardFormats(kind):
                try:
                    data = c.GetClipboardData(kind)
                    if isinstance(data, (bytes, str)):
                        out[kind] = data
                except Exception:
                    pass
        finally:
            c.CloseClipboard()
        return out

    def _set_clipboard(self, items: dict) -> None:
        c = self._open_clipboard()
        try:
            c.EmptyClipboard()
            for kind, data in items.items():
                c.SetClipboardData(kind, data)
        finally:
            c.CloseClipboard()
