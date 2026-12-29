"""Global keyboard shortcuts for DS Monitor's actions, which Dmitry can change.

Shortcuts are stored as text like "ctrl+shift+s" under "shortcuts" in
~/.ds-monitor-config.json (an empty string turns one off). They are registered with macOS's
hot-key service (Carbon RegisterEventHotKey, through ctypes), so a shortcut DS Monitor uses
doesn't also reach Cubase.

clashes() checks a shortcut against Cubase's key commands and Keyboard Maestro's hot keys
(both read only) so the settings window can warn before one is taken.
"""

import ctypes
import json
import plistlib
import re
from pathlib import Path

CONFIG = Path.home() / ".ds-monitor-config.json"
CUBASE_KEYS = Path.home() / "Library/Preferences/Cubase 15/Key Commands.xml"
KM_MACROS = Path.home() / "Library/Application Support/Keyboard Maestro/Keyboard Maestro Macros.plist"

ACTIONS = {                      # action → (menu title, default shortcut)
    "sort": ("Sort into folders", "ctrl+alt+shift+s"),
    "data": ("Tracks with data", "ctrl+alt+shift+t"),
    "sound": ("Find a sound", "ctrl+alt+shift+f"),
    "routing": ("Check routing", "ctrl+alt+shift+k"),
    "fix": ("Fix outputs", ""),    # off: MetaGrid runs it through Keyboard Maestro (/fix)
    "export": ("Show last export", "ctrl+alt+shift+e"),
    "qc": ("Check last export in QC", ""),    # off: Dmitry wants buttons for it
    "palette": ("Show or hide the palette", "ctrl+alt+shift+p"),
}

# Carbon modifier bits (also what Keyboard Maestro stores)
CMD, SHIFT, OPTION, CONTROL = 0x100, 0x200, 0x800, 0x1000
MODS = {"cmd": CMD, "shift": SHIFT, "alt": OPTION, "ctrl": CONTROL}
ORDER = ["ctrl", "alt", "shift", "cmd"]
SYMBOL = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘"}
CUBASE_MOD = {"Control": "ctrl", "Option": "alt", "Shift": "shift", "Command": "cmd"}

# US-layout virtual key codes
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11,
    "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21,
    "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31,
    "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
    ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50, "space": 49,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
    "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
}
NAMES = {v: k for k, v in KEYCODES.items()}


def parse(text: str) -> tuple[int, int] | None:
    """"ctrl+shift+s" → (key code, Carbon modifiers), or None if it isn't a shortcut."""
    parts = [p.strip().lower() for p in (text or "").split("+") if p.strip()]
    if not parts:
        return None
    *mods, key = parts
    if key not in KEYCODES or any(m not in MODS for m in mods):
        return None
    if not mods and not key.startswith("f"):
        return None                 # a bare letter would stop that letter from typing
    bits = 0
    for m in mods:
        bits |= MODS[m]
    return KEYCODES[key], bits


def text(code: int, bits: int) -> str:
    mods = [m for m in ORDER if bits & MODS[m]]
    return "+".join(mods + [NAMES.get(code, str(code))])


def label(shortcut: str) -> str:
    """"ctrl+shift+s" → "⌃⇧S" for showing."""
    p = parse(shortcut)
    if not p:
        return ""
    code, bits = p
    key = NAMES.get(code, "?")
    return "".join(SYMBOL[m] for m in ORDER if bits & MODS[m]) + (key.upper() if len(key) == 1 or
                                                                   key.startswith("f") else key.title())


def load() -> dict[str, str]:
    """{action: shortcut} with the defaults for actions not set."""
    out = {a: d for a, (_, d) in ACTIONS.items()}
    try:
        out.update({k: v for k, v in json.loads(CONFIG.read_text()).get("shortcuts", {}).items()
                    if k in ACTIONS})
    except Exception:
        pass
    return out


def save(action: str, shortcut: str, config: Path = CONFIG):
    try:
        data = json.loads(config.read_text())
    except Exception:
        data = {}
    data.setdefault("shortcuts", {})[action] = shortcut
    tmp = config.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(config)


# ── what else uses a shortcut ──
def cubase_keys(path: Path = CUBASE_KEYS) -> dict[tuple[int, int], str]:
    """{(key code, modifiers): command name} from Cubase's Key Commands file."""
    out = {}
    try:
        s = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for name, key in re.findall(r'<string name="Name" value="([^"]*)"/>\s*<string name="Key" '
                                r'value="([^"]*)"', s):
        *mods, k = key.split("+") if key != "+" else ["+"]
        if k.lower() not in KEYCODES or any(m not in CUBASE_MOD for m in mods):
            continue
        bits = 0
        for m in mods:
            bits |= MODS[CUBASE_MOD[m]]
        out[(KEYCODES[k.lower()], bits)] = name
    return out


def km_keys(path: Path = KM_MACROS) -> dict[tuple[int, int], str]:
    """{(key code, modifiers): macro name} for Keyboard Maestro hot-key triggers."""
    out = {}
    try:
        data = plistlib.loads(path.read_bytes())
    except Exception:
        return out

    def walk(o, name=""):
        if isinstance(o, dict):
            name = o.get("Name", name) if "Triggers" in o or "Actions" in o else name
            if o.get("MacroTriggerType") == "HotKey" and "KeyCode" in o:
                out[(int(o["KeyCode"]), int(o.get("Modifiers", 0)) & 0x1B00)] = name
            for v in o.values():
                walk(v, name)
        elif isinstance(o, list):
            for v in o:
                walk(v, name)

    walk(data)
    return out


def clashes(shortcut: str, others: dict[str, str] | None = None) -> list[str]:
    """What else uses this shortcut: Cubase commands, Keyboard Maestro macros, and other
    DS Monitor actions (others: {action: shortcut})."""
    p = parse(shortcut)
    if not p:
        return []
    out = []
    if p in cubase_keys():
        out.append(f"Cubase: {cubase_keys()[p]}")
    if p in km_keys():
        out.append(f"Keyboard Maestro: {km_keys()[p]}")
    for a, s in (others or {}).items():
        if parse(s) == p:
            out.append(f"DS Monitor: {ACTIONS[a][0]}")
    return out


# ── registering with macOS ──
class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


def _fourcc(s):
    return int.from_bytes(s.encode(), "big")


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class HotKeys:
    """Registers the shortcuts; on_press(action) runs on the main thread. Call from the main
    thread (after the app has started)."""

    def __init__(self, on_press):
        self.on_press = on_press
        self.carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        c = self.carbon
        c.GetApplicationEventTarget.restype = ctypes.c_void_p
        c.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _HotKeyID,
                                          ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.POINTER(ctypes.c_void_p)]
        c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        c.InstallEventHandler.argtypes = [ctypes.c_void_p, _HANDLER, ctypes.c_uint32,
                                          ctypes.POINTER(_EventTypeSpec), ctypes.c_void_p,
                                          ctypes.POINTER(ctypes.c_void_p)]
        c.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                        ctypes.c_void_p]
        self.ids: dict[int, str] = {}
        self.refs: list[ctypes.c_void_p] = []
        self._cb = _HANDLER(self._pressed)          # kept: ctypes must not free it
        spec = _EventTypeSpec(_fourcc("keyb"), 5)   # kEventHotKeyPressed
        handler = ctypes.c_void_p()
        c.InstallEventHandler(c.GetApplicationEventTarget(), self._cb, 1, ctypes.byref(spec),
                              None, ctypes.byref(handler))

    def _pressed(self, _call, event, _data):
        hk = _HotKeyID()
        self.carbon.GetEventParameter(event, _fourcc("----"), _fourcc("hkid"), None,
                                      ctypes.sizeof(hk), None, ctypes.byref(hk))
        action = self.ids.get(hk.id)
        if action:
            try:
                self.on_press(action)
            except Exception:
                pass
        return 0

    def register(self, mapping: dict[str, str]) -> dict[str, str]:
        """Replace the registered shortcuts. Returns {action: why} for any that failed."""
        for ref in self.refs:
            self.carbon.UnregisterEventHotKey(ref)
        self.refs, self.ids, failed = [], {}, {}
        for i, (action, shortcut) in enumerate(mapping.items(), start=1):
            p = parse(shortcut)
            if not p:
                continue
            ref = ctypes.c_void_p()
            err = self.carbon.RegisterEventHotKey(p[0], p[1], _HotKeyID(_fourcc("DSMn"), i),
                                                  self.carbon.GetApplicationEventTarget(), 0,
                                                  ctypes.byref(ref))
            if err:
                failed[action] = "another app already has it" if err == -9878 else f"error {err}"
                continue
            self.refs.append(ref)
            self.ids[i] = action
        return failed
