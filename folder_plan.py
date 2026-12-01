"""Where each loose track of a saved Cubase project belongs, by its output (read-only).

Imported tracks land below the template's folders. Every group channel of the template sits
inside the folder its instruments live in (12k_SYNTH BASS ... in SYNTH BASS, 07a_STR ... in
STRINGS), so a track's output group names its folder:
  - a section group (12m_SYNTH PADS HIGH DRY)  → the folder holding the 12m channels
  - a family bus (13_BAND ALL)                 → the folder holding all of that family's sections
  - a template track with the same name, alone in one folder inside that one → that subfolder
  - Stereo Out, nothing, or a family with no folder (14_ETHNIC ALL) → stays where it is

The folder tree is in the file: folder objects carry a size spanning their children
(Obsidian: Cubase Orchestral Template/Tools/cprfolders.py). A track's row objects (one per
track version, same name, back to back) are followed by its mixer channel and its output.

    python3 folder_plan.py "/path/cue.cpr"      → prints the plan
"""

import bisect
import re
import struct
import sys
from collections import Counter
from pathlib import Path

import cpr_routing as cr

FOLDER_REF = b"\x80\x00\x00\xe7"     # folder track header (Cubase 15 files)
ROW_REF = b"\x80\x00\x00\xbf"        # track header: one per track version, carries the name
SECTION = re.compile(r"^(\d\d)([a-z]?)_")
NOT_MUSIC = re.compile(r"^(stereo|mono) (out|in)\b", re.I)


def _objects(b: bytes, ref: bytes) -> list[tuple[int, int, str]]:
    """(start, end, name) of every archive object of one class."""
    out = []
    for m in re.finditer(re.escape(ref) + rb"(....)\x00\x00\x00([\x02-\x80])", b, re.S):
        n, s = m.group(2)[0], m.end()
        name = b[s:s + n]
        if len(name) == n and name.endswith(cr.NAME_END):
            end = m.start() + 8 + struct.unpack(">I", m.group(1))[0]
            out.append((m.start(), end, name[:-4].decode("utf-8", "replace")))
    return out


def read(b: bytes) -> dict:
    """{"folders": [{"path", "at"}], "tracks": [{"name", "path", "at", "group"}]}, both in
    track-list order. path = folder names outermost first; group = the numbered group the
    track's output ends in, or None."""
    folders = sorted(_objects(b, FOLDER_REF))
    rows = sorted(_objects(b, ROW_REF))
    marks = sorted(cr._positions(b, cr.CHANNEL) + cr._positions(b, cr.TRACK_OUT))
    outs = cr._positions(b, cr.TRACK_OUT)
    groups = cr.group_names(b)
    routes = cr.track_routes(b)
    stereo = {uid for uid, typ, _ in cr.buses(b) if typ == cr.STEREO_OUT_TYPE}

    def path(pos):
        return tuple(f[2] for f in folders if f[0] < pos < f[1])

    def between(lst, a, z):
        i = bisect.bisect_right(lst, a)
        return lst[i] if i < len(lst) and lst[i] < z else None

    tracks = []
    for k, (s, e, name) in enumerate(rows):
        prev = tracks[-1] if tracks else None
        # another version of the track just read: same name, nothing of a channel in between
        if prev and prev["name"] == name and between(marks, prev["last"], s) is None:
            prev["last"] = s
            continue
        tracks.append({"name": name, "path": path(s), "at": s, "last": s})
    for i, t in enumerate(tracks):
        nxt = tracks[i + 1]["at"] if i + 1 < len(tracks) else len(b)
        o = between(outs, t["last"], nxt)
        g = None
        if o is not None:
            uid = int.from_bytes(b[o + len(cr.TRACK_OUT):o + len(cr.TRACK_OUT) + 8], "big")
            g = cr.resolve_group(groups.get(uid), routes)
            if not g and uid in stereo and uid not in groups:
                t["stereo"] = True
        t["group"] = g
        del t["last"]
    return {"folders": [{"path": path(s) + (n,), "at": s, "end": e} for s, e, n in folders],
            "tracks": tracks}


def _common(paths):
    out = []
    for parts in zip(*paths):
        if len(set(parts)) != 1:
            break
        out.append(parts[0])
    return tuple(out)


def plan(project: dict) -> list[dict]:
    """The loose tracks below the folders, in list order, each with "dest" (a folder path, or
    None to leave it) and "why"."""
    folders, tracks = project["folders"], project["tracks"]
    if not folders:
        return []
    # imported tracks come after the last folder (Cue, Video, Dx … sit earlier in the file,
    # though they're shown at the top)
    after = max(f["end"] for f in folders)
    home: dict[str, Counter] = {}
    for t in tracks:
        m = SECTION.match(t["name"])
        if m and t["path"]:
            home.setdefault(m.group(1) + m.group(2), Counter())[t["path"]] += 1
    section = {k: c.most_common(1)[0][0] for k, c in home.items()}
    family = {}
    for nn in {k[:2] for k in section}:
        paths = [p for k, p in section.items() if k[:2] == nn and len(k) == 3]
        if paths and _common(paths):
            family[nn] = _common(paths)
    named: dict[str, set] = {}
    for t in tracks:
        if t["path"] and not SECTION.match(t["name"]):
            named.setdefault(t["name"], set()).add(t["path"])

    out = []
    for t in tracks:
        if (t["path"] or t["at"] < after or SECTION.match(t["name"])
                or NOT_MUSIC.match(t["name"]) or cr.UTILITY_TRACK.match(t["name"].strip())):
            continue
        g = t["group"]
        m = SECTION.match(g or "")
        dest, why = None, ""
        if not g:
            why = "Stereo Out" if t.get("stereo") else "no group output"
        elif m and m.group(2):
            dest = section.get(m.group(1) + m.group(2))
            why = g if dest else f"{g}: no folder holds it"
        elif m:
            dest = family.get(m.group(1))
            why = g if dest else f"{g}: no folder holds that family"
        same = named.get(t["name"], set())
        if dest and len(same) == 1:
            p = next(iter(same))
            if p[:len(dest)] == dest and len(p) > len(dest):
                dest, why = p, f"{g}, like the template's {t['name']}"
        out.append({"name": t["name"], "at": t["at"], "group": g, "dest": dest, "why": why})
    return out


_ready: dict = {}        # (path, mtime) → plan, worked out ahead (DS Monitor does it on save)


def plan_for(cpr: Path) -> list[dict]:
    """The plan for a saved project; instant if prepare() already did it for this save."""
    cpr = Path(cpr)
    key = (str(cpr), cpr.stat().st_mtime_ns)
    if key not in _ready:
        moves = plan(read(cpr.read_bytes()))
        _ready.clear()                   # keep only the latest
        _ready[key] = moves
    return [dict(m) for m in _ready[key]]


def prepare(cpr: Path):
    """Work the plan out now (in the background) so Sort into Folders opens straight away."""
    try:
        plan_for(cpr)
    except Exception:
        pass


def describe(moves: list[dict]) -> str:
    w = max((len(m["name"]) for m in moves), default=0)
    return "\n".join(f"{m['name']:<{w}}  → {' › '.join(m['dest']) if m['dest'] else 'stays'}"
                     f"   ({m['why']})" for m in moves)


if __name__ == "__main__":
    print(describe(plan_for(Path(sys.argv[1]))))
