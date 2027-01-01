"""Jarvis's own cursor: look at the screen, act on it, then check what changed.

The app reads the interface through the system's accessibility service, so targets are real
buttons and fields rather than guessed coordinates. A screenshot backs that up
where an app exposes nothing. After every action the interface is read again and
the difference is reported, so a click that did nothing is never called a success.
"""

from __future__ import annotations

import base64
import re
import tempfile
import time
from pathlib import Path

import mac
import tasks
from link import HUD, ToolError

WIDTH = 1400  # screenshots, and every coordinate the model sees, use this width
MAX_LINES = 170
RISKY = re.compile(
    r"\b(buy|pay|purchase|(place|submit|complete) (my |your )?order|checkout|check out|subscribe|send|post|publish|"
    r"submit|share|tweet|reply|delete|remove|erase|discard|don.t save|trash|empty|reset|sign out|log out|transfer|agree|"
    r"accept|allow|install|unsubscribe|restart|shut down|call|facetime|donate|bid|book now|confirm)\b",
    re.I,
)
RISKY_KEYS = re.compile(r"(cmd|command)\+(.*\+)?(delete|backspace|q)\b|(cmd|command|ctrl|control)\+(shift\+)?(return|enter|d)\b|alt\+f4|shift\+delete", re.I)
CHAT = re.compile(r"mail|messag|slack|discord|whatsapp|telegram|teams|signal|messenger|outlook", re.I)
TERMINAL = re.compile(r"terminal|iterm|warp|ghostty|kitty|alacritty|wezterm|hyper|powershell|command prompt|^cmd", re.I)
SECRETS = re.compile(r"1password|bitwarden|lastpass|dashlane|keychain|passwords|keepass|credential manager", re.I)

confirm = lambda question: False  # noqa: E731 - replaced by the session
snap: dict = {}


def snapshot() -> dict:
    global snap
    m = HUD.request("snapshot", timeout=12)
    m["scale"] = WIDTH / m["width"]
    if SECRETS.search(m["app"]):
        raise ToolError(f"I stay out of password managers, and {m['app']} is in front")
    snap = m
    return m


def describe(m: dict, most: int = MAX_LINES) -> str:
    k = m["scale"]
    lines = [f"App in front: {m['app']}. Window: {m['window'] or '(none)'}. Coordinates are in a {WIDTH} by {round(m['height'] * k)} space."]
    shown = 0
    for i, e in enumerate(m["elements"]):
        if not e["name"] and not e["value"] and e["role"] in ("image", "cell", "row", "text"):
            continue
        if (shown := shown + 1) > most:
            lines.append("(more not shown: scroll, or take a screenshot)")
            break
        extra = "".join(f", {w}" for w, on in (("focused", e["focused"]), ("disabled", not e["enabled"]), ("selected", e["on"])) if on)
        value = f' containing "{e["value"]}"' if e["value"] else ""
        lines.append(f'[{i}] {e["role"]} "{e["name"]}"{value} at {round(e["x"] * k)},{round(e["y"] * k)}{extra}')
    return "\n".join(lines)


def photo() -> str:
    """The main screen as base64 JPEG, without Jarvis's own overlay."""
    with tempfile.TemporaryDirectory() as d:
        shot = Path(d) / "s.jpg"
        HUD.send(cmd="veil", on=True)
        time.sleep(0.12)
        try:
            mac.picture(shot, WIDTH)
        finally:
            HUD.send(cmd="veil", on=False)
        return base64.b64encode(shot.read_bytes()).decode()


def see_screen(screenshot: bool = True) -> tuple[str, list[str]]:
    text = describe(snapshot())
    return text, [photo()] if screenshot else []


def signature(m: dict) -> set:
    return {(e["role"], e["name"], e["value"], e["focused"], e["on"], e["enabled"]) for e in m["elements"]}


def settle(before: dict) -> dict:
    """Wait for the interface to react and then stop moving."""
    task, last, end = tasks.current(), None, time.monotonic() + 3.0
    while True:
        task.sleep(0.15) if task else time.sleep(0.15)
        m = snapshot()
        now = (m["app"], m["window"], frozenset(signature(m)))
        changed = now != (before["app"], before["window"], frozenset(signature(before)))
        if (now == last and (changed or time.monotonic() > end - 2)) or time.monotonic() > end:
            return m
        last = now


def difference(a: dict, b: dict) -> str:
    out = []
    if a["app"] != b["app"]:
        out.append(f"{b['app']} is now in front")
    if a["window"] != b["window"]:
        out.append(f'the window is now "{b["window"]}"')

    def label(s):
        role, name, value, focused, on, enabled = s
        state = " (focused)" * focused + " (selected)" * on + " (disabled)" * (not enabled)
        return f'{role} "{name or value}"' + (f' containing "{value}"' if name and value else "") + state

    new = [label(s) for s in signature(b) - signature(a) if s[1] or s[2]]
    gone = [label(s) for s in signature(a) - signature(b) if s[1] or s[2]]
    if new:
        out.append("now showing " + "; ".join(sorted(new)[:14]) + (f" and {len(new) - 14} more" if len(new) > 14 else ""))
    if gone and len(gone) < 15:
        out.append("no longer showing " + "; ".join(sorted(gone)[:8]))
    return ". ".join(out)


def find(label: str) -> int:
    """Best element for some words the user said."""
    drop = {"the", "button", "link", "tab", "menu", "field", "icon", "a", "on", "box"}
    want = [w for w in re.findall(r"\w+", label.lower())]
    want = [w for w in want if w not in drop] or want
    best, top = -1, 0.0
    for i, e in enumerate(snap["elements"]):
        have = re.findall(r"\w+", (e["name"] or e["value"]).lower())
        if not have or not all(w in have for w in want):
            continue
        score = 100 - min(60, 6 * (len(have) - len(want))) - 25 * (e["role"] in ("text", "image", "cell", "row")) - 50 * (not e["enabled"])
        if score > top:
            best, top = i, score
    if best < 0:
        raise ToolError(f"I can't find {label} in {snap['app']}")
    return best


ACTIONS = ("click", "double_click", "right_click", "type", "press", "scroll", "drag", "wait")


def act(action: str, element: int | None = None, x: float | None = None, y: float | None = None, text: str = "",
        to_x: float | None = None, to_y: float | None = None, label: str = "", then_press: str = "") -> str:  # fmt: skip
    if action not in ACTIONS:
        raise ToolError("the actions are " + ", ".join(ACTIONS))
    before = snap if snap and time.monotonic() - snap.get("at", 0) < 1 else snapshot()
    if label:
        element = find(label)
    k = before["scale"]
    where: dict = {}
    name = ""
    if element is not None:
        if not 0 <= int(element) < len(before["elements"]):
            raise ToolError("there's no such element now; look again")
        e = before["elements"][int(element)]
        name = e["name"] or e["value"]
        where = {"index": int(element), "snap": before["snap"]}
    elif x is not None and y is not None:
        where = {"x": x / k, "y": y / k}
        name = HUD.request("whatsat", **where)["text"]
    elif action in ("click", "double_click", "right_click", "drag"):
        raise ToolError("say which element, or give x and y")

    if action in ("type", "press") and TERMINAL.search(before["app"]):
        raise ToolError("I don't type into terminal windows, since that could run commands")
    question = ""
    if action in ("click", "double_click") and RISKY.search(name):
        question = f"Shall I click {name[:60]}?"
    elif action == "press":
        if RISKY_KEYS.search(text):
            question = f"Shall I press {text.replace('+', ' ')}?"
        elif re.fullmatch(r"(return|enter)", text, re.I) and CHAT.search(before["app"]):
            question = f"Shall I send it in {before['app']}?"
    if question and not confirm(question):
        raise ToolError("the user said no, so this was not done; don't try another way round it")

    if action == "wait":
        task = tasks.current()
        task.sleep(1.5) if task else time.sleep(1.5)
        note = ""
    else:
        extra = {"text": text} if action in ("type", "press", "scroll") else {}
        if action == "drag":
            if to_x is None or to_y is None:
                raise ToolError("a drag needs to_x and to_y")
            extra = {"tx": to_x / k, "ty": to_y / k}
        reply = HUD.request("act", timeout=25, kind=action, **where, **extra)
        note = " The user was also using the Mac meanwhile, so part of the change may be theirs." if reply.get("user") else ""
    after = settle(before)
    changed = difference(before, after)
    done = f"{action.replace('_', ' ')}{' on ' + repr(name[:60]) if name else ''} was performed."
    if then_press:
        return f"{done} " + act("press", text=then_press)
    if changed:
        # The screen as it is now, with fresh ids, so that there is no need to look again.
        return f"{done} Result: {changed}.{note}\n{describe(after, 110)}"
    return f"{done} But nothing visible changed, so it may not have worked: take a screenshot before assuming it did.{note}"
