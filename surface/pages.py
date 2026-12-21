"""Page files, and which page fits what's in front.

A page is a JSON file:

    {
      "name": "Finder",
      "match": {"app": "Finder"},            app name or bundle id; "*" fits every app
      "columns": 6,                          grid columns (default 6)
      "items": [ … ]
    }

"match" can also hold "title": a regular expression searched in the front window's title
(case-insensitive), e.g. {"app": "Eclectic", "title": "Pro-Q"} for a plug-in window;
"editor": the Eclectic editor with focus ("timeline", "midi", "score", "modular"); and
"selection": what is selected in Eclectic ("notes", "audio").
"manual": true keeps a page out of the automatic choice: it shows only when picked on the iPad.

Items (every control takes "label", optional "color", "span" (columns), "rows" (height) and
"at": [column, row] to place it; items without "at" fill the gaps in order):

    {"section": "Navigate"}                                         a heading across the grid
    {"block": "eclectic.track"}                                     live Eclectic content (takes
                                                                    "span", "rows", "at" too)
    {"label": "Projects", "action": A}                              button (type "button")
    {"type": "toggle", "label": "Mute", "on": A, "off": A, "bind": "eclectic.mute"}
    {"type": "multi", "label": "View", "options": [{"label": "1", "action": A}, …], "bind": …}
    {"type": "fader", "label": "Vol", "min": -60, "max": 6, "value": V, "bind": "eclectic.volume_db"}
    {"type": "knob", …same as fader…}
    {"type": "xy", "label": "Pan/Vol", "x": {"min", "max", "value": V}, "y": {…}}
    {"type": "pad", "label": "Nav", "tap": A, "up": A, "down": A, "left": A, "right": A}
        also "double", "hold", and two/three fingers: "tap2", "left2" … "tap3", "right3"
    {"type": "menu", "label": "Sort", "options": [{"label": "Name", "action": A}, …]}
        up to 10 options; "mode": "tap" opens the menu, "hold" runs the first option on a tap
        and opens the menu on a hold
    {"type": "snapshots", "label": "Snapshots", "slots": 4}
        A–D: tap an empty slot to keep the page's values (faders, knobs, XY, toggles, multis,
        Eclectic CC lanes), tap a kept one to bring them back, hold for save/clear
Faders, knobs and XY axes can send MIDI controllers into Eclectic's selected track instead of
a value action: "cc": 1, or "cc": [1, 11] for several at once (range 0–127 unless min/max say
otherwise). An XY with "spring": true returns to its default when let go.

A is an action (see ACTION_FIELDS). V is a value action: an "eclectic" or "applescript" action
in which "$value" stands for the control's number (and "$track" for the selected Eclectic track
in eclectic args). "bind" names live state the control shows (BINDS); a toggle with "bind"
shows that state instead of its own.

Pages come from the repository's surface/pages/ and the user's folder
(~/Library/Application Support/ds-monitor/surface/pages/); a user page with the same file name
replaces the built-in one. Only actions written in page files run: the iPad sends a control's
id and a number, never the action itself.
"""

import json
import re
from pathlib import Path

BUILTIN_DIR = Path(__file__).parent / "pages"
USER_DIR = Path.home() / "Library" / "Application Support" / "ds-monitor" / "surface" / "pages"

ACTION_FIELDS = {
    "keys": {"keys": str},
    "text": {"text": str},
    "km": {"macro": str},
    "shortcut": {"name": str},
    "menu": {"path": list},
    "applescript": {"script": str},
    "open": {"target": str},
    "dsmonitor": {"action": str},
    "eclectic": {"call": str},
    "eclectic_command": {"name": str},
    "pause": {"seconds": (int, float)},
    "sequence": {"steps": list},
}
VALUE_TYPES = ("eclectic", "applescript")

BLOCKS = ("eclectic.track", "eclectic.articulations", "eclectic.inserts", "eclectic.transport",
          "eclectic.plugin", "eclectic.cc", "eclectic.groups", "eclectic.presets", "eclectic.scoring",
          "eclectic.notes")
EDITORS = ("timeline", "midi", "score", "modular")
SELECTIONS = ("notes", "audio")
BINDS = ("eclectic.mute", "eclectic.solo", "eclectic.volume_db", "eclectic.pan",
         "eclectic.playing", "eclectic.recording", "eclectic.cycle", "eclectic.articulation")
CONTROLS = ("button", "toggle", "multi", "menu", "fader", "knob", "xy", "pad", "snapshots")
# gesture pad: one finger taps, double-taps, holds and swipes; two and three fingers tap and swipe
PAD_DIRS = ("tap", "double", "hold", "up", "down", "left", "right",
            "tap2", "up2", "down2", "left2", "right2",
            "tap3", "up3", "down3", "left3", "right3")
MENU_MODES = ("tap", "hold")
MAX_MENU = 10
MAX_CC = 16


class PageError(ValueError):
    pass


def check_action(action, where="action"):
    if not isinstance(action, dict):
        raise PageError(f"{where}: an action is an object with a type")
    kind = action.get("type")
    if kind not in ACTION_FIELDS:
        raise PageError(f"{where}: unknown action type {kind!r} (one of {', '.join(ACTION_FIELDS)})")
    for field, typ in ACTION_FIELDS[kind].items():
        if not isinstance(action.get(field), typ):
            raise PageError(f"{where}: {kind} needs {field!r}")
    if kind == "menu" and not (len(action["path"]) >= 2 and all(isinstance(p, str) for p in action["path"])):
        raise PageError(f"{where}: menu path is a list of menu titles, menu first (File › Save)")
    if kind == "eclectic" and not isinstance(action.get("args", {}), dict):
        raise PageError(f"{where}: eclectic args is an object")
    if kind == "sequence":
        for i, step in enumerate(action["steps"]):
            if isinstance(step, dict) and step.get("type") == "sequence":
                raise PageError(f"{where}: a sequence can't hold another sequence")
            check_action(step, f"{where} step {i + 1}")


def _has_value(obj) -> bool:
    if isinstance(obj, str):
        return "$value" in obj
    if isinstance(obj, dict):
        return any(_has_value(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_value(v) for v in obj)
    return False


def check_value_action(action, where):
    check_action(action, where)
    if action["type"] not in VALUE_TYPES:
        raise PageError(f"{where}: a value action is {' or '.join(VALUE_TYPES)}")
    if not _has_value(action.get("args") if action["type"] == "eclectic" else action["script"]):
        raise PageError(f"{where}: a value action needs $value where the number goes")


def _num(n) -> bool:
    return isinstance(n, (int, float)) and not isinstance(n, bool)


def _ccs(cc, where) -> list:
    ccs = cc if isinstance(cc, list) else [cc]
    if (not ccs or len(ccs) > MAX_CC
            or not all(isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 127 for n in ccs)):
        raise PageError(f"{where}: cc is a controller number 0–127, or a list of up to {MAX_CC}")
    return ccs


def _axis(spec, where):
    """A value range and what it sends: a value action ("value") or MIDI controllers played
    into Eclectic's selected track ("cc": 1 or [1, 11]); with cc the range defaults to 0–127."""
    if not isinstance(spec, dict):
        raise PageError(f"{where}: needs min, max and value (or cc)")
    has_cc = "cc" in spec
    lo, hi = spec.get("min", 0), spec.get("max", 127 if has_cc else 1)
    if not (_num(lo) and _num(hi)) or lo >= hi:
        raise PageError(f"{where}: min must be a number below max")
    out = {"min": lo, "max": hi}
    if has_cc:
        out["cc"] = _ccs(spec["cc"], where)
    else:
        check_value_action(spec.get("value"), f"{where} value")
        out["value"] = spec["value"]
    if _num(spec.get("default")):
        out["default"] = min(hi, max(lo, spec["default"]))
    return out


def _at(at, where):
    if (not isinstance(at, list) or len(at) != 2
            or not all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 200 for n in at)):
        raise PageError(f"{where}: at is [column, row], counted from 1")
    return at


def _control(item, cid, where) -> dict:
    kind = item.get("type") or "button"
    if kind not in CONTROLS:
        raise PageError(f"{where}: unknown control {kind!r} (one of {', '.join(CONTROLS)})")
    entry = {"kind": kind, "id": cid, "label": str(item.get("label", ""))}
    if "bind" in item:
        if item["bind"] not in BINDS:
            raise PageError(f"{where}: unknown bind {item['bind']!r} (one of {', '.join(BINDS)})")
        entry["bind"] = item["bind"]
    for opt in ("color", "icon"):
        if isinstance(item.get(opt), str):
            entry[opt] = item[opt]
    if "at" in item:
        entry["at"] = _at(item["at"], where)
    for opt in ("span", "rows"):
        if opt in item:
            if not isinstance(item[opt], int) or isinstance(item[opt], bool) or not 1 <= item[opt] <= 12:
                raise PageError(f"{where}: {opt} is a whole number 1–12")
            entry[opt] = item[opt]
    if kind == "button":
        check_action(item.get("action"), where)
        entry["action"] = item["action"]
    elif kind == "toggle":
        for side in ("on", "off"):
            check_action(item.get(side), f"{where} {side}")
            entry[side] = item[side]
    elif kind in ("multi", "menu"):
        opts = item.get("options")
        if not isinstance(opts, list) or not opts:
            raise PageError(f"{where}: {kind} needs options")
        if kind == "menu":
            if len(opts) > MAX_MENU:
                raise PageError(f"{where}: a menu holds up to {MAX_MENU} options")
            mode = item.get("mode", "tap")
            if mode not in MENU_MODES:
                raise PageError(f"{where}: menu mode is tap (opens the menu) or hold (tap runs the first option)")
            entry["mode"] = mode
        entry["options"] = []
        for j, o in enumerate(opts):
            if not isinstance(o, dict):
                raise PageError(f"{where} option {j + 1}: an option is an object")
            check_action(o.get("action"), f"{where} option {j + 1}")
            entry["options"].append({"label": str(o.get("label", j + 1)), "action": o["action"]})
    elif kind in ("fader", "knob"):
        entry.update(_axis(item, where))
    elif kind == "xy":
        entry["x"] = _axis(item.get("x"), f"{where} x")
        entry["y"] = _axis(item.get("y"), f"{where} y")
        if item.get("spring"):
            entry["spring"] = True
    elif kind == "snapshots":
        slots = item.get("slots", 4)
        if not isinstance(slots, int) or isinstance(slots, bool) or not 2 <= slots <= 8:
            raise PageError(f"{where}: slots is a whole number 2–8")
        entry["slots"] = slots
    elif kind == "pad":
        got = False
        for d in PAD_DIRS:
            if d in item:
                check_action(item[d], f"{where} {d}")
                entry[d] = item[d]
                got = True
        if not got:
            raise PageError(f"{where}: pad needs at least one of {', '.join(PAD_DIRS)}")
    return entry


def parse_page(page, pid: str) -> dict:
    if not isinstance(page, dict):
        raise PageError(f"{pid}: a page is a JSON object")
    match = page.get("match")
    if not isinstance(match, dict) or not isinstance(match.get("app"), str):
        raise PageError(f"{pid}: needs \"match\": {{\"app\": …}}")
    if "editor" in match and match["editor"] not in EDITORS:
        raise PageError(f"{pid}: match.editor is one of {', '.join(EDITORS)}")
    if "selection" in match and match["selection"] not in SELECTIONS:
        raise PageError(f"{pid}: match.selection is one of {', '.join(SELECTIONS)}")
    if "title" in match:
        try:
            re.compile(match["title"])
        except (re.error, TypeError) as e:
            raise PageError(f"{pid}: match.title isn't a valid pattern: {e}") from None
    items = page.get("items")
    if not isinstance(items, list):
        raise PageError(f"{pid}: needs \"items\": [ … ]")
    out = []
    for i, item in enumerate(items):
        where = f"{pid} item {i + 1}"
        if not isinstance(item, dict):
            raise PageError(f"{where}: an item is an object")
        if "section" in item:
            sec = {"kind": "section", "label": str(item["section"])}
            if "at" in item:
                sec["at"] = _at(item["at"], where)
                if isinstance(item.get("span"), int):
                    sec["span"] = item["span"]
            out.append(sec)
        elif "block" in item:
            if item["block"] not in BLOCKS:
                raise PageError(f"{where}: unknown block {item['block']!r} (one of {', '.join(BLOCKS)})")
            blk = {"kind": "block", "block": item["block"]}
            if "at" in item:
                blk["at"] = _at(item["at"], where)
            for opt in ("span", "rows"):
                if opt in item:
                    if not isinstance(item[opt], int) or isinstance(item[opt], bool) or not 1 <= item[opt] <= 12:
                        raise PageError(f"{where}: {opt} is a whole number 1–12")
                    blk[opt] = item[opt]
            out.append(blk)
        else:
            out.append(_control(item, f"{pid}:{i}", where))
    cols = page.get("columns", 6)
    if not isinstance(cols, int) or isinstance(cols, bool) or not 1 <= cols <= 16:
        raise PageError(f"{pid}: columns is a whole number 1–16")
    return {"id": pid, "name": str(page.get("name", pid)), "match": match,
            "columns": cols, "manual": bool(page.get("manual")), "items": out}


def load_page(path: Path) -> dict:
    path = Path(path)
    try:
        page = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise PageError(f"{path.name}: {e}") from None
    return parse_page(page, path.stem)


def load_all(dirs=(BUILTIN_DIR, USER_DIR), log=lambda m: None) -> dict[str, dict]:
    """Every valid page by id; later folders replace earlier ones with the same file name.
    A broken page is logged and left out, the others still load."""
    pages = {}
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                pages[f.stem] = load_page(f)
            except PageError as e:
                log(f"[surface] page left out: {e}")
    return pages


def _app_fits(want: str, app: str, bundle: str) -> bool:
    w = want.strip().lower()
    return w == "*" or w == (app or "").lower() or w == (bundle or "").lower()


def pick(pages: dict[str, dict], app: str, bundle: str = "", title: str = "",
         ctx: dict | None = None) -> dict | None:
    """The page that fits best. A page only fits when everything in its match holds; then the
    more it asks for, the better: selection (4), window title (3), editor (2), the app itself
    (2) or "*" (1). Ties go to the first by file name. ctx is Eclectic's context:
    {"editor": "midi"…, "selection": "notes"…}."""
    ctx = ctx or {}
    best, best_score = None, 0
    for pid in sorted(pages):
        page = pages[pid]
        if page.get("manual"):
            continue
        m = page["match"]
        if not _app_fits(m["app"], app, bundle):
            continue
        score = 1 if m["app"].strip() == "*" else 2
        if "title" in m:
            if not re.search(m["title"], title or "", re.IGNORECASE):
                continue
            score += 3
        if "editor" in m:
            if ctx.get("editor") != m["editor"]:
                continue
            score += 2
        if "selection" in m:
            if ctx.get("selection") != m["selection"]:
                continue
            score += 4
        if score > best_score:
            best, best_score = page, score
    return best


def find_control(pages: dict[str, dict], cid: str) -> dict | None:
    pid, _, _ = (cid or "").partition(":")
    page = pages.get(pid)
    if not page:
        return None
    for item in page["items"]:
        if item.get("id") == cid:
            return item
    return None


_HIDDEN = {"action", "on", "off", "value", "options", "x", "y"} | set(PAD_DIRS)


def public(page: dict | None) -> dict | None:
    """What the iPad gets: labels and layout, without the actions themselves."""
    if page is None:
        return None
    items = []
    for it in page["items"]:
        pub = {k: v for k, v in it.items() if k not in _HIDDEN}
        if "options" in it:
            pub["options"] = [o["label"] for o in it["options"]]
        for ax in ("x", "y"):
            if ax in it:
                pub[ax] = {k: v for k, v in it[ax].items() if k != "value"}
        if it["kind"] == "pad":
            pub["dirs"] = [d for d in PAD_DIRS if d in it]
        items.append(pub)
    return {"id": page["id"], "name": page["name"], "columns": page["columns"], "items": items}


def source(page_id: str, dirs=(BUILTIN_DIR, USER_DIR)) -> dict | None:
    """The page file as written, for the editor (the user's copy when there is one)."""
    for d in reversed(tuple(dirs)):
        f = Path(d) / f"{page_id}.json"
        if f.is_file():
            try:
                return json.loads(f.read_text())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                return None
    return None


SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")


def save(page_id: str, page: dict, user_dir=USER_DIR) -> Path:
    """Check a page from the editor and write it to the user's folder (never the built-in one).
    The previous version is kept as <name>.json.bak."""
    if not SAFE_ID.match(page_id or ""):
        raise PageError("page name: letters, digits, space, - and _ (max 64)")
    parse_page(page, page_id)
    user_dir = Path(user_dir)
    user_dir.mkdir(parents=True, exist_ok=True)
    dest = user_dir / f"{page_id}.json"
    if dest.exists():
        dest.replace(user_dir / f"{page_id}.json.bak")
    tmp = user_dir / f".{page_id}.json.tmp"
    tmp.write_text(json.dumps(page, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(dest)
    return dest
