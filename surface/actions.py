"""What a surface button does on the Mac.

Actions run one after another on a single worker thread, in the order the taps arrive, so a
sequence ("hide all", pause, "show folder") can't interleave with the next tap and a slow
Shortcut never holds up the web server.

Every action is written in a page file (pages.py checks them); the iPad only sends a button id.
"""

import queue
import shlex
import subprocess
import threading
import time
from pathlib import Path

import shortcuts as _keys   # DS Monitor's key-code table

EXTRA_KEYS = {
    "return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "backspace": 51,
    "forwarddelete": 117, "escape": 53, "esc": 53, "left": 123, "right": 124, "down": 125,
    "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
}
KEYCODES = {**_keys.KEYCODES, **EXTRA_KEYS}
ARROWS, NAV = (123, 124, 125, 126), (115, 116, 117, 119, 121)
FN, KEYPAD = 1 << 23, 1 << 21
# CGEvent flag bits
FLAGS = {"cmd": 1 << 20, "shift": 1 << 17, "alt": 1 << 19, "opt": 1 << 19, "ctrl": 1 << 18}


def parse_keys(text: str) -> tuple[int, int]:
    """"cmd+shift+n" → (key code, CGEvent flags). A bare key is fine here (it's a tap, not a
    global shortcut). Raises ValueError for anything unknown."""
    parts = [p.strip().lower() for p in (text or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("no key")
    *mods, key = parts
    if key not in KEYCODES:
        raise ValueError(f"unknown key {key!r}")
    flags = 0
    for m in mods:
        if m not in FLAGS:
            raise ValueError(f"unknown modifier {m!r}")
        flags |= FLAGS[m]
    code = KEYCODES[key]
    # a real keyboard sends arrows with the fn and keypad bits and the navigation keys with fn;
    # some apps ignore them without
    if code in ARROWS:
        flags |= FN | KEYPAD
    elif code in NAV:
        flags |= FN
    return code, flags


def as_string(s: str) -> str:
    """An AppleScript string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def km_script(macro: str) -> str:
    return f'tell application "Keyboard Maestro Engine" to do script {as_string(macro)}'


def menu_script(path: list[str], app: str | None = None) -> str:
    """Click a menu item by its path, e.g. ["Window", "Move & Resize", "Top Left"], in the front
    app (or the named one)."""
    if len(path) < 2:
        raise ValueError("a menu path has at least a menu and an item")
    ref = f"menu bar item {as_string(path[0])} of menu bar 1"
    for title in path[1:-1]:
        ref = f"menu item {as_string(title)} of menu 1 of {ref}"
    ref = f"menu item {as_string(path[-1])} of menu 1 of {ref}"
    proc = (f"process {as_string(app)}" if app else
            "first application process whose frontmost is true")
    return f'tell application "System Events" to tell {proc} to click {ref}'


def text_script(text: str) -> str:
    return f'tell application "System Events" to keystroke {as_string(text)}'


def shortcut_command(name: str) -> list[str]:
    return ["/usr/bin/shortcuts", "run", name]


def open_command(target: str) -> list[str]:
    t = target if "://" in target else str(Path(target).expanduser())
    return ["/usr/bin/open", t]


def osascript(source: str):
    subprocess.run(["/usr/bin/osascript", "-e", source], capture_output=True, timeout=30)


def post_keys(code: int, flags: int):
    import Quartz
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(src, code, down)
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


class Runner:
    """Runs actions. The Mac-specific parts are attributes so tests (and DS Monitor) can swap
    them: applescript(source), keys(code, flags), spawn(argv), dsmonitor(name), eclectic."""

    def __init__(self, eclectic=None, dsmonitor=None, log=lambda m: None):
        self.eclectic = eclectic
        self.dsmonitor = dsmonitor
        self.log = log
        self.applescript = osascript
        self.keys = post_keys
        self.spawn = lambda argv: subprocess.Popen(argv, stdout=subprocess.DEVNULL,
                                                   stderr=subprocess.DEVNULL)
        self.sleep = time.sleep
        self._q = queue.Queue()
        self._thread = None

    # queueing ---------------------------------------------------------------------------------
    def submit(self, action: dict, label: str = ""):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, name="surface-actions", daemon=True)
            self._thread.start()
        self._q.put((action, label))

    def _work(self):
        while True:
            action, label = self._q.get()
            try:
                self.run(action)
            except Exception as e:
                self.log(f"[surface] {label or action.get('type')} failed: {e}")

    # running ----------------------------------------------------------------------------------
    def run(self, action: dict):
        kind = action["type"]
        if kind == "sequence":
            for step in action["steps"]:
                self.run(step)
        elif kind == "pause":
            self.sleep(max(0.0, min(float(action["seconds"]), 10.0)))
        elif kind == "keys":
            self.keys(*parse_keys(action["keys"]))
        elif kind == "text":
            self.applescript(text_script(action["text"]))
        elif kind == "km":
            self.applescript(km_script(action["macro"]))
        elif kind == "shortcut":
            self.spawn(shortcut_command(action["name"]))
        elif kind == "menu":
            self.applescript(menu_script(action["path"], action.get("app")))
        elif kind == "applescript":
            self.applescript(action["script"])
        elif kind == "open":
            self.spawn(open_command(action["target"]))
        elif kind == "dsmonitor":
            if not self.dsmonitor:
                raise RuntimeError("DS Monitor actions aren't available here")
            self.dsmonitor(action["action"])
        elif kind == "eclectic":
            self._need_eclectic().call(action["call"], action.get("args") or {})
        elif kind == "eclectic_command":
            self._need_eclectic().call("run_command", {"name": action["name"]})
        else:
            raise ValueError(f"unknown action {kind!r}")

    def _need_eclectic(self):
        if self.eclectic is None:
            raise RuntimeError("Eclectic isn't connected")
        return self.eclectic


def fill(action: dict, value=None, track=None) -> dict:
    """A value action with its placeholders filled in: in eclectic args a string that is exactly
    "$value" or "$track" becomes the number; in AppleScript "$value" becomes the number's text.
    The value has already been checked as a finite number by the server."""
    def num(v):
        return int(v) if float(v).is_integer() else round(float(v), 6)

    def sub(obj):
        if obj == "$value":
            if value is None:
                raise ValueError("no value")
            return num(value)
        if obj == "$track":
            if track is None:
                raise RuntimeError("no track selected in Eclectic")
            return track
        if isinstance(obj, dict):
            return {k: sub(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [sub(v) for v in obj]
        return obj

    out = dict(action)
    if action["type"] == "sequence":
        out["steps"] = [fill(step, value, track) for step in action["steps"]]
    elif action["type"] == "eclectic":
        out["args"] = sub(action.get("args") or {})
    elif action["type"] == "applescript" and value is not None:
        out["script"] = action["script"].replace("$value", repr(num(value)))
    return out


def describe(action: dict) -> str:
    """One line for the log."""
    kind = action.get("type")
    detail = {"keys": "keys", "km": "macro", "shortcut": "name", "applescript": None,
              "open": "target", "dsmonitor": "action", "eclectic": "call",
              "eclectic_command": "name", "text": None}.get(kind)
    if kind == "menu":
        return "menu " + " › ".join(action.get("path", []))
    if kind == "sequence":
        return f"sequence of {len(action.get('steps', []))}"
    return f"{kind} {shlex.quote(str(action.get(detail, '')))}" if detail else str(kind)
