"""Turn MetaGrid Pro grids into surface pages.

    python3 -m surface.import_metagrid BACKUP.mbackup --list
    python3 -m surface.import_metagrid BACKUP.mbackup --profile Finder --profile "Keyboard Maestro"
        [--out DIR] [--dry-run]

Each grid of a chosen profile becomes one page in the user's pages folder, laid out as in
MetaGrid. A profile's first grid follows its app; its other grids are "manual" (picked on the
iPad). The Desktop profile (MetaGrid's page for any app) matches "*".

Converted: key presses, typed text, pauses, Keyboard Maestro macros, Apple Shortcuts, menu
commands (MetaServer's menu scan and window tiling), AppleScript; buttons, on/off switches and
labels. Left out (MIDI, which the surface doesn't use): Cubase and Logic commands, LE macros,
faders, XY pads and pads sending MIDI, and mouse actions. Each left-out button is counted in the
report, by reason.

Nothing leaves the Mac: the backup is read and the pages are written locally.
"""

import argparse
import base64
import collections
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from . import pages as P

try:  # key names by code, from DS Monitor's own table
    from .actions import KEYCODES
except Exception:  # pragma: no cover
    KEYCODES = {}

CARBON = (("cmd", 256), ("shift", 512), ("opt", 2048), ("ctrl", 4096))
_PREFERRED = {"backspace": "delete", "esc": "escape"}
KEY_NAMES = {}
for _name, _code in KEYCODES.items():
    KEY_NAMES.setdefault(_code, _PREFERRED.get(_name, _name))
for _name, _code in KEYCODES.items():  # readable names win over aliases
    if _name in ("delete", "escape", "return", "space", "tab"):
        KEY_NAMES[_code] = _name

APP_OF_PROFILE = {"Desktop": "*"}


class Skip(Exception):
    """An action that can't run without MIDI (or that isn't understood)."""


def keys_of(el) -> str:
    code = int(el.get("symbolValue", "-1"))
    mods = int(el.get("functionKeyValue", "0") or 0)
    if code not in KEY_NAMES:
        raise Skip(f"key code {code}")
    return "+".join([m for m, bit in CARBON if mods & bit] + [KEY_NAMES[code]])


def _cmd_json(name: str):
    if not name.startswith("§cmd."):
        return None
    try:
        return json.loads(name[5:])
    except json.JSONDecodeError:
        return None


def convert_action(el) -> dict:
    tag = el.tag
    if tag == "actionshortcut":
        return {"type": "keys", "keys": keys_of(el)}
    if tag == "actiontext":
        text = (el.text or "").strip()
        if not text:
            raise Skip("empty text")
        return {"type": "text", "text": text}
    if tag == "actiondelay":
        return {"type": "pause", "seconds": round(min(10.0, float(el.get("delay", "0") or 0)), 3)}
    if tag == "actionmouse":
        raise Skip("mouse action")
    if tag != "actionMidi":
        raise Skip(tag)
    target, name = el.get("target"), el.get("commandName") or ""
    cmd = _cmd_json(name)
    if target == "8" and cmd:                       # Keyboard Maestro
        return {"type": "km", "macro": cmd["id"], "note": cmd.get("name", "")}
    if target == "9" and cmd:                       # Apple Shortcuts
        return {"type": "shortcut", "name": cmd["id"]}
    if target == "10":                              # MetaServer's menu scan
        try:
            m = json.loads(name)
        except json.JSONDecodeError:
            raise Skip("menu command") from None
        path = list(reversed(m.get("Path") or [])) + [m.get("Name")]
        out = {"type": "menu", "path": [p for p in path if p]}
        if m.get("ParentMenuApplicationName"):
            out["app"] = m["ParentMenuApplicationName"]
        return out
    if target == "0" and cmd:                       # macOS: menu path or AppleScript
        try:
            inner = json.loads(cmd["id"])
        except (json.JSONDecodeError, TypeError):
            raise Skip("macOS command") from None
        if inner.get("executionType") == "menu":
            return {"type": "menu", "path": inner.get("menuPath") or []}
        if inner.get("executionType") == "appleScript" and inner.get("menuPath"):
            return {"type": "applescript", "script": inner["menuPath"][0]}
        raise Skip("macOS command")
    raise Skip({"1": "Cubase command (MIDI)", "7": "LE macro (MIDI)", "4": "Logic command",
                "0": "DAW command (MIDI)"}.get(target, f"MIDI target {target}"))


def convert_macros(side, skipped) -> dict | None:
    """All the actions under one switch side, as one action (a sequence when there are several).
    None when nothing could be converted."""
    steps, lost = [], False
    for macro in side.findall("macro"):
        for action in macro.findall("action"):
            for el in action:
                try:
                    steps.append(convert_action(el))
                except Skip as e:
                    lost = True
                    skipped[str(e)] += 1
    steps = [s for s in steps if not (s["type"] == "pause" and s["seconds"] == 0)]
    if not steps or all(s["type"] == "pause" for s in steps):
        return None
    if lost:
        skipped["button kept, some of its steps left out"] += 1
    while steps and steps[-1]["type"] == "pause":
        steps.pop()
    return steps[0] if len(steps) == 1 else {"type": "sequence", "steps": steps}


def command_name(side) -> str:
    """The name MetaGrid shows for a side's first command (for buttons with only an icon)."""
    if side is None:
        return ""
    for el in side.iter("actionMidi"):
        cmd = _cmd_json(el.get("commandName") or "")
        if cmd and cmd.get("name"):
            return str(cmd["name"])
    return ""


def _frame(slot):
    try:
        d = json.loads(base64.b64decode(slot.find("data").text or ""))
        (x, y), (w, h) = d["frame"]
        return int(x), int(y), max(1, int(w)), max(1, int(h))
    except Exception:
        return None


def convert_grid(grid, unit=None):
    """→ (columns, items, skipped counter)."""
    skipped = collections.Counter()
    slots = []
    for slot in grid.findall("slot"):
        og = slot.find("ogrid")
        fr = _frame(slot)
        if og is None or fr is None:
            continue
        slots.append((fr, og))
    if not slots:
        return 1, [], skipped
    if unit is None:
        unit = collections.Counter(min(fr[2], fr[3]) for fr, _ in slots).most_common(1)[0][0] or 1
    cols = max(1, min(16, math.ceil(max(fr[0] + fr[2] for fr, _ in slots) / unit)))
    items = []
    for (x, y, w, h), og in sorted(slots, key=lambda s: (s[0][1], s[0][0])):
        at = [x // unit + 1, y // unit + 1]
        span, rows = max(1, round(w / unit)), max(1, round(h / unit))
        place = {"at": at}
        if span > 1:
            place["span"] = min(span, 12)
        if rows > 1:
            place["rows"] = min(rows, 12)
        sw, label = og.find("switch"), og.find("label")
        if label is not None:
            text = label.get("text", "").strip()
            if re.fullmatch(r"(\S )+\S", text):      # "V I E W" → "VIEW"
                text = text.replace(" ", "")
            if text:
                items.append(dict({"section": text}, **{k: v for k, v in place.items() if k != "rows"}))
            continue
        if sw is None:
            kind = next((c.tag for c in og if c.tag != "targetapp"), "object")
            skipped[f"{kind} (MIDI)"] += 1
            continue
        off, on = sw.find("offswitch"), sw.find("onswitch")
        text = ((off.get("text") if off is not None else "") or command_name(off) or
                command_name(on) or (on.get("text") if on is not None else "") or "").strip()
        off_act = convert_macros(off, skipped) if off is not None else None
        on_act = convert_macros(on, skipped) if on is not None and on.find("macro") is not None else None
        if on_act and off_act:
            items.append(dict({"type": "toggle", "label": text, "on": on_act, "off": off_act}, **place))
        elif off_act or on_act:
            items.append(dict({"label": text, "action": off_act or on_act}, **place))
        elif (off is not None and off.find("macro") is not None) or (on is not None and on.find("macro") is not None):
            skipped["button with nothing that converts"] += 1
    return cols, items, skipped


def slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9 _-]+", "", text).strip()
    return (s or "page")[:60]


def convert(backup: Path, profiles: list[str]):
    """→ list of (page_id, page, skipped counter) for the chosen profiles."""
    root = ET.parse(backup).getroot()
    out = []
    want = {p.lower() for p in profiles}
    for prof in root.iter("profile"):
        pname = prof.get("name") or ""
        if pname.lower() not in want:
            continue
        app = APP_OF_PROFILE.get(pname, pname)
        for n, grid in enumerate(prof.iter("grid")):
            gname = grid.get("name") or f"Grid {n + 1}"
            cols, items, skipped = convert_grid(grid)
            page = {"name": gname if gname.lower() != pname.lower() else pname,
                    "match": {"app": app}, "columns": cols, "items": items,
                    "from": f"MetaGrid: {pname} › {gname}"}
            if not any("section" not in i for i in items):
                continue                      # nothing in it runs without MIDI
            if out and out[-1][1]["match"]["app"] == app:
                page["manual"] = True
            pid = slug(f"mg {pname} {gname}" if gname.lower() != pname.lower() else f"mg {pname}")
            out.append((pid, page, skipped))
    return out


def list_profiles(backup: Path):
    root = ET.parse(backup).getroot()
    for prof in root.iter("profile"):
        grids = list(prof.iter("grid"))
        n = sum(1 for g in grids for _ in g.iter("ogrid"))
        print(f"{prof.get('name')!r}: {len(grids)} grids, {n} objects"
              f" — {', '.join(g.get('name') or '?' for g in grids[:8])}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="MetaGrid Pro backup → DS Surface pages")
    ap.add_argument("backup", type=Path)
    ap.add_argument("--profile", action="append", default=[], help="profile name (repeat)")
    ap.add_argument("--list", action="store_true", help="list the backup's profiles")
    ap.add_argument("--out", type=Path, default=P.USER_DIR)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.list or not a.profile:
        list_profiles(a.backup)
        if not a.profile:
            print("\nChoose with --profile NAME")
        return 0
    results = convert(a.backup, a.profile)
    if not results:
        print("No profile by that name (see --list)")
        return 1
    for pid, page, skipped in results:
        P.parse_page(page, pid)       # same check as the editor
        n = sum(1 for i in page["items"] if "section" not in i)
        dest = a.out / f"{pid}.json"
        if not a.dry_run:
            P.save(pid, page, a.out)
        print(f"{page['from']}: {n} controls → {dest if not a.dry_run else pid}")
        for why, count in skipped.most_common():
            print(f"    left out {count}× {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
