"""Cubase's project-window track list, read from a picture of the window.

Cubase draws its track list itself (macOS Accessibility sees nothing in it), so rows are read
with Apple's Vision framework, as import_select.py does for the Import Options dialog.

What a row looks like in Cubase 15 (pictures of 3m39 Hunger Strike, 2026-11-30, at 2 pixels
per point): the track number at the far left (folders have none, and reading often glues a
"|" or "1" from the level bars to it), M / S buttons, then the name. Names step right by about
11 points per folder level. Track rows are about 23 points apart at the smallest height.
"""

import difflib
import re

from import_select import lines, match_key, read_cgimage, without_icon

LEVEL_STEP = 11.5          # points a name moves right per folder level
NUMBER = re.compile(r"(\d{1,4})$")
GLUED = re.compile(r"^(?:[MS][| ]+)+(?=\S{2})")
BUTTONS = {"M", "S", "R", "W", "L", "T+", "7+", "...", "di"}


BAND = 900                 # pixels of picture read at a time: Vision shrinks big pictures


def read_bands(image, area) -> list[tuple]:
    """Text in area (x, y, w, h), read in horizontal bands that overlap, without doubles."""
    x, y, w, h = (int(v) for v in area)
    found = []
    for top in range(y, y + h, BAND):
        for item in read_cgimage(image, (x, top, w, min(BAND + 60, y + h - top))):
            if not any(t == item[0] and abs(b[1] - item[2][1]) < 12 for t, _, b in found):
                found.append(item)
    return found


def name_column(found, scale: float, known) -> float | None:
    """x of level-0 names: the leftmost of the cluster of known names that most often have an
    M (mute) button just to their left. The Inspector and the Visibility tab list names too,
    without M buttons."""
    keys = {match_key(n) for n in known}
    mutes = [b for t, _, b in found if t.strip() == "M"]

    def muted(b):
        return any(abs((m[1] + m[3] / 2) - (b[1] + b[3] / 2)) < b[3]
                   and b[0] - 70 * scale < m[0] < b[0] for m in mutes)

    hits = sorted(b[0] for t, _, b in found
                  if match_key(without_icon(t)) in keys and muted(b))
    if not hits:
        return None
    reach = LEVEL_STEP * scale * 6
    return max(hits, key=lambda x: sum(1 for o in hits if x <= o <= x + reach))


def rows(found, scale: float, folder_names, known_names, x0=None) -> list[dict]:
    """The track list's rows, top to bottom: {"name", "y", "x", "level", "number", "folder"}.
    found: (text, conf, (x, y, w, h)) in picture pixels; x0: where level-0 names start (found
    from the known names if not given). Rows without a name in the column are left out."""
    folders = set(folder_names)
    known = {match_key(n) for n in folders} | {match_key(n) for n in known_names}
    x0 = x0 if x0 is not None else name_column(found, scale, set(folder_names) | set(known_names))
    if x0 is None:
        return []
    step = LEVEL_STEP * scale
    found = [f for f in found if f[2][0] >= x0 - step * 12 and f[2][0] < x0 + step * 60]
    out = []
    for line in lines(found):
        cands = [it for it in line if it[2][0] >= x0 - step * 0.4 and it[0].strip() not in BUTTONS]
        # two overlapping bands may read the same row differently: take a known name if any
        name = next((it for it in cands if match_key(_unglue(it)[0]) in known), None) \
            or (cands[0] if cands else None)
        if name is not None:
            name = _unglue(name)
        if name is None:
            # reading sometimes glues the M / S buttons to the name ("S STRINGS")
            name = next((it for it in line if GLUED.match(it[0].strip())
                         and it[2][0] + it[2][2] > x0 + step * 2), None)
            if name is None:
                continue
            t = name[0].strip()
            rest = GLUED.sub("", t)
            x, y, w, h = name[2]
            cut = w * (len(t) - len(rest)) / len(t)      # where the name itself starts
            name = (rest, name[1], (x + cut, y, w - cut, h))
        text = without_icon(name[0]).strip()
        before = [it for it in line if it[2][0] < name[2][0] - step * 2]
        number = None
        for it in before:
            m = NUMBER.search(it[0].strip())
            if m and it[0].strip() not in BUTTONS:
                number = int(m.group(1))
                break
        if sum(c.isalpha() for c in text) < 2:
            continue                      # the track counter, a timecode, a stray icon
        x, y, w, h = name[2]
        level = max(0, round((x - x0) / step))
        folder = None
        if number is None:
            folder = _closest(text, folders)
        out.append({"name": folder or text, "x": x, "y": y + h / 2, "level": level,
                    "number": number, "folder": folder is not None})
    return out


def _unglue(item):
    """("S Mid Atmo", …) → ("Mid Atmo", …) with x moved to where the name starts."""
    t = item[0].strip()
    rest = GLUED.sub("", t)
    if rest == t:
        return item
    x, y, w, h = item[2]
    cut = w * (len(t) - len(rest)) / len(t)
    return (rest, item[1], (x + cut, y, w - cut, h))


def _closest(text: str, names) -> str | None:
    """The folder name a misread row is (S+A PRIM read as "S+A DRIM"), or None."""
    k = match_key(text)
    best, score = None, 0.0
    for n in names:
        r = difflib.SequenceMatcher(None, k, match_key(n)).ratio()
        if r > score:
            best, score = n, r
    return best if score >= 0.8 else None


def loose(rs: list[dict]) -> list[dict]:
    """Track rows outside every folder, below the first folder (the top rows Cue, Video, Dx …
    sit above the folders)."""
    first = next((i for i, r in enumerate(rs) if r["folder"] and r["level"] == 0), None)
    if first is None:
        return []
    return [r for r in rs[first:] if r["level"] == 0 and not r["folder"]]


def pair(rs: list[dict], moves: list[dict]) -> list[tuple[dict, dict]]:
    """Each loose row on screen with its entry in the plan, matched by name in order. Rows that
    don't match (added since the save) and entries no longer on screen (deleted, hidden) drop
    out; the order of what's left must agree."""
    def same(a, b):
        a, b = match_key(a), match_key(b)
        return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8

    out, j = [], 0
    for r in rs:
        for jj in range(j, len(moves)):
            if same(r["name"], moves[jj]["name"]):
                out.append((r, moves[jj]))
                j = jj + 1
                break
    return out
