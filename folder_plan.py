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
SHARED = 4               # a folder with channels of this many families (01, 02 …) is shared storage
NOT_MUSIC = re.compile(r"^(stereo|mono) (out|in)\b", re.I)


def _objects(b: bytes, ref: bytes, names_end: dict | None = None) -> list[tuple[int, int, str]]:
    """(start, end, name) of every archive object of one class. names_end: filled with
    start → where the name ends (the track's attributes follow)."""
    out = []
    for m in re.finditer(re.escape(ref) + rb"(....)\x00\x00\x00([\x02-\x80])", b, re.S):
        n, s = m.group(2)[0], m.end()
        name = b[s:s + n]
        if len(name) == n and name.endswith(cr.NAME_END):
            end = m.start() + 8 + struct.unpack(">I", m.group(1))[0]
            out.append((m.start(), end, name[:-4].decode("utf-8", "replace")))
            if names_end is not None:
                names_end[m.start()] = s + n
    return out


HIDDEN = b"dihT"     # "Thid" stored backwards, = 1 when the track is hidden (vault Tools/cprhidden.py)


def _hidden(b: bytes, at: int, limit: int) -> bool:
    k = b.find(HIDDEN, at, min(limit, at + 300))
    return k >= 0 and int.from_bytes(b[k + 6:k + 14], "big") == 1


def _concealed(b: bytes, at: int, limit: int) -> bool:
    """Whether the track is hidden, wherever the flag sits before its mixer channel (`limit`):
    _hidden looks only right after the name, which misses most hidden tracks."""
    k = b.find(HIDDEN, at, limit)
    while k >= 0:
        if int.from_bytes(b[k + 6:k + 14], "big") == 1:
            return True
        k = b.find(HIDDEN, k + 1, limit)
    return False


DISABLED = b"noit\x00\x01"     # a track attribute, = 1 when the track is disabled, 0 or absent when not


def _disabled(b: bytes, at: int, limit: int) -> bool:
    """`at`: where the track's last version ends (its attributes follow); limit: the next track."""
    k = b.find(DISABLED, at, limit)
    return k >= 0 and int.from_bytes(b[k + 6:k + 14], "big") == 1


def _after_object(b: bytes, at: int) -> int:
    """Where the archive object (or 4-byte pointer to one) at `at` ends. An object is written in
    full once (a class seen before: its ref, its size; a new class: its name, after its parents')
    and as a plain position afterwards."""
    u32 = lambda i: int.from_bytes(b[i:i + 4], "big")
    tag = u32(at)
    if not tag & 0x80000000:
        return at + 4
    if tag < 0xfffffffe:
        return at + 8 + u32(at + 4)
    while tag == 0xfffffffe:                      # a parent class: name and version, no contents
        at += 8 + u32(at + 4) + 2
        tag = u32(at)
    at += 8 + u32(at + 4) + 2 if tag == 0xffffffff else 4
    return at + 4 + u32(at)


def _events(b: bytes, at: int, end: int) -> int | None:
    """How many MIDI parts and audio regions a track (version) holds: the count its event list
    starts with. `at`: where the track's name ends. Before the count sit the time base (0 musical
    + tempo track + signature track, 1 linear + a scale). None if it
    doesn't read like that."""
    base = int.from_bytes(b[at:at + 4], "big")
    if base == 0:
        at = _after_object(b, _after_object(b, at + 4))
    elif base == 1:
        at += 12
    else:
        return None
    n = int.from_bytes(b[at:at + 4], "big")
    return n if at + 4 <= end and n * 4 <= end - at else None      # an event takes 4 bytes or more


def read(b: bytes) -> dict:
    """{"folders": [{"path", "at"}], "tracks": [{"name", "path", "at", "group", "hidden", "data",
    "disabled", "concealed"}]},
    both in track-list order. path = folder names outermost first; group = the numbered group the
    track's output ends in, or None; data = it holds MIDI parts or audio regions, in any of its
    versions (muted ones count; also True when the file can't be read there); concealed = hidden,
    read more thoroughly than "hidden", which Sort goes by."""
    folders = sorted(_objects(b, FOLDER_REF))
    name_end: dict[int, int] = {}
    rows = sorted(_objects(b, ROW_REF, name_end))
    starts = [r[0] for r in rows] + [len(b)]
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
        data = _events(b, name_end[s], e) != 0
        prev = tracks[-1] if tracks else None
        # another version of the track just read: same name, nothing of a channel in between
        if prev and prev["name"] == name and between(marks, prev["last"], s) is None:
            prev["last"], prev["end"] = s, e
            prev["data"] = prev["data"] or data
            continue
        tracks.append({"name": name, "path": path(s), "at": s, "last": s, "end": e, "data": data,
                       "hidden": _hidden(b, name_end[s], starts[k + 1])})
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
        t["disabled"] = _disabled(b, t["end"], nxt)
        t["concealed"] = _concealed(b, name_end[t["at"]], between(marks, t["last"], nxt) or nxt)
        del t["last"], t["end"]
    return {"folders": [{"path": path(s) + (n,), "at": s, "end": e} for s, e, n in folders],
            "tracks": tracks}


def _common(paths):
    out = []
    for parts in zip(*paths):
        if len(set(parts)) != 1:
            break
        out.append(parts[0])
    return tuple(out)


def section_folders(project: dict) -> dict[str, tuple]:
    """{section code ("12m"): the folder holding most of its group channels}. A folder that
    keeps the channels of many families together says nothing about where tracks go, so it is
    never one (2m16, 2m17: all 289 in GROUPS/FX/STEMS › Group › FX Channels)."""
    home: dict[str, Counter] = {}
    families: dict[tuple, set] = {}
    for t in project["tracks"]:
        m = SECTION.match(t["name"])
        if m and t["path"]:
            home.setdefault(m.group(1) + m.group(2), Counter())[t["path"]] += 1
            families.setdefault(t["path"], set()).add(m.group(1))
    shared = {p for p, f in families.items() if len(f) >= SHARED}
    out = {}
    for k, c in home.items():
        own = [p for p, _ in c.most_common() if p not in shared]
        if own:
            out[k] = own[0]
    return out


def _folder_key(path) -> tuple:
    """A folder path without the punctuation the templates differ in (SYNTH PAD & LEAD, SYNTH
    PAD -- LEAD)."""
    return tuple(" ".join(re.findall(r"\w+", part.lower())) for part in path)


def with_template(section: dict, template: dict, folders: list[dict]) -> dict[str, tuple]:
    """`section` with the codes it lacks taken from the template's, where this project has
    that folder."""
    here = {_folder_key(f["path"]): f["path"] for f in folders}
    borrowed = {k: here[_folder_key(p)] for k, p in template.items() if _folder_key(p) in here}
    return {**borrowed, **section}


def used_folders(project: dict, moves: list[dict] = ()) -> set[tuple]:
    """Folders holding tracks in use, without the tracks `moves` takes out of them."""
    leaving = {m["at"] for m in moves if m["dest"]}
    return {t["path"] for t in project["tracks"]
            if t["path"] and in_use(t) and not t["hidden"] and t["at"] not in leaving
            and not SECTION.match(t["name"])}


def plan(project: dict, where: dict | None = None, sections: dict | None = None) -> list[dict]:
    """The loose tracks below the folders, in list order, each with "dest" (a folder path, or
    None to leave it), "why", "src" None, "data" (it holds MIDI or audio) and "disabled". With `where` (template_where: {name: the folders
    the template keeps it in}): also tracks inside a folder whose output belongs to another
    top folder (a new piano track made in PERC, sent to 06a_PIANO DRY), "src" = their folder.
    A track where the template keeps one of that name is never one of them. sections: the
    template's section_folders, for a project whose channels don't sit in the section folders."""
    folders, tracks = project["folders"], project["tracks"]
    if not folders:
        return []
    # every track outside the folders, wherever it sits: 1m09 keeps its Input/Output folder at
    # the very end, below the loose tracks. (Cue, Video, Dx … are left out by name.)
    after = min(f["at"] for f in folders)
    section = with_template(section_folders(project), sections or {}, folders)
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
        if t["path"] and where is not None:
            m = _misfiled(t, section, family, where)
            if m:
                out.append(m)
            continue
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
        out.append({"name": t["name"], "at": t["at"], "group": g, "dest": dest, "why": why,
                    "src": None, "data": t.get("data", True), "disabled": t.get("disabled", False)})
    return out


def _misfiled(t, section, family, where) -> dict | None:
    """A track inside a folder whose output belongs to another top folder (family), and that
    the template doesn't keep in this folder: its move, else None. Only the template's folder
    layout is used (its routing as read from the file pairs some names with wrong groups)."""
    name, g, src = t["name"], t["group"], t["path"]
    if (t.get("hidden") or not g or SECTION.match(name) or NOT_MUSIC.match(name)
            or cr.UTILITY_TRACK.match(name.strip())):
        return None
    if list(src) in where.get(name, []):
        return None                      # where the template keeps it: its routing isn't Sort's job
    m = SECTION.match(g)
    if not m:
        return None
    dest = section.get(m.group(1) + m.group(2)) if m.group(2) else family.get(m.group(1))
    if not dest or src[:len(dest)] == dest:
        return None                      # no folder for it, or already in it
    if src[0] == dest[0]:
        return None                      # same top folder (family): a library folder of it
    return {"name": name, "at": t["at"], "group": g, "dest": dest, "src": src,
            "data": t.get("data", True), "disabled": t.get("disabled", False), "why": f"{g}, now in {' › '.join(src)}"}


_ready: dict = {}        # (path, mtime) → plan, worked out ahead (DS Monitor does it on save)
template_file = None     # () → the template's path (monitor.py sets it: routing_template)
WHERE_CACHE = cr.TEMPLATE_CACHE.with_name("template-folders.json")


def template_where(template: Path) -> tuple[dict[str, list[list[str]]], dict[str, tuple]]:
    """({track name: the folders (paths) the template keeps a track of that name in}, its
    section_folders), cached until the template changes. The template is only read."""
    import json
    st = template.stat()
    key = [2, str(template), st.st_size, st.st_mtime_ns]
    try:
        cached = json.loads(WHERE_CACHE.read_text())
        if cached.get("key") == key:
            return cached["where"], {k: tuple(p) for k, p in cached["sections"].items()}
    except Exception:
        pass
    out: dict[str, list] = {}
    project = read(template.read_bytes())
    sections = section_folders(project)
    for t in project["tracks"]:
        if t["path"] and list(t["path"]) not in out.setdefault(t["name"], []):
            out[t["name"]].append(list(t["path"]))
    try:
        WHERE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        WHERE_CACHE.write_text(json.dumps({"key": key, "where": out, "sections": sections}))
    except Exception:
        pass
    return out, sections


def default_template() -> Path:
    """The template Check Routing compares with: "routing_template" in ~/.ds-monitor-config.json,
    else cpr_routing's default."""
    try:
        import json
        cfg = Path.home() / ".ds-monitor-config.json"
        t = json.loads(cfg.read_text()).get("routing_template") if cfg.exists() else None
        if t:
            return Path(t).expanduser()
    except Exception:
        pass
    return cr.TEMPLATE_DEFAULT


def _template():
    """The template's folder layout (template_where), or (None, {}) without the template."""
    try:
        t = template_file() if template_file else default_template()
        return template_where(t) if t.exists() else (None, {})
    except Exception as e:
        print(f"[sort] template: {e}")
        return None, {}                  # no template: loose tracks only


def in_use(t: dict) -> bool:
    """A track (or its move) that is enabled and holds MIDI or audio."""
    return t.get("data", True) and not t.get("disabled")


def unused(t: dict) -> str:
    """Why a track isn't in use ("disabled", "empty"), or ""."""
    return "disabled" if t.get("disabled") else "" if t.get("data", True) else "empty"


def to_sort(moves: list[dict], everything=False) -> list[dict]:
    """The tracks with a folder to go to: those in use, or everything."""
    return [m for m in moves if m["dest"] and (everything or in_use(m))]


def used_records(tracks: list[dict], records: dict[str, list]) -> dict[str, list]:
    """The project's routing (cpr_routing.routing_records) with only the tracks in use: names
    with none are left out, and the outputs are the used tracks' own, read at their rows: a mixer
    channel can carry another track's old name (1m10: PRIM Vln Sus was also the channel of the
    disabled PRIM Vln Sus (D)), or its own in other capitals (2m25: Prim Clarinet). records' outputs only stand in where a row's can't be read."""
    copies: dict[str, list] = {}
    for t in tracks:
        copies.setdefault(t["name"].strip().lower(), []).append(t)
    out = {}
    for name, outs in records.items():
        every = copies.get(name.strip().lower(), [])
        used = [t for t in every if in_use(t)]
        if every and not used:
            continue
        if name != name.strip() and name.strip() in records:
            continue                       # "Sax " and "Sax": one track
        mine = [t["group"] for t in used if t["group"] or t.get("stereo")]
        if mine and (len(mine) == len(used) or len(used) < len(every)):
            outs = list(dict.fromkeys(mine))
        out[name] = outs
    return out


def summary(moves: list[dict]) -> str:
    """"5 loose, 2 in the wrong folder, 3 of them not in use" (only tracks with somewhere to go)."""
    loose = sum(1 for m in moves if m["dest"] and not m.get("src"))
    wrong = sum(1 for m in moves if m["dest"] and m.get("src"))
    idle = loose + wrong - len(to_sort(moves))
    return f"{loose} loose, {wrong} in the wrong folder" + (f", {idle} of them not in use" if idle else "")


def plan_for(cpr: Path) -> list[dict]:
    """The plan for a saved project; instant if prepare() already did it for this save."""
    cpr = Path(cpr)
    where, sections = _template()
    key = (str(cpr), cpr.stat().st_mtime_ns, where is not None)
    if key not in _ready:
        moves = plan(read(cpr.read_bytes()), where, sections)
        if where is None:
            print(f"[sort] {cpr.name}: template not found, tracks in the wrong folder not looked for")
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
                     f"   ({m['why']}{', ' + unused(m) if unused(m) else ''})" for m in moves) + f"\n{summary(moves)}"


def _open_cpr() -> Path | None:
    """The saved .cpr of the project open in Cubase (as Sort into Folders finds it)."""
    try:
        import folder_sort
        name = folder_sort.open_project_name()
        return folder_sort.find_cpr(name) if name else None
    except Exception as e:
        print(f"Couldn't ask Cubase which project is open: {e}")
        return None


if __name__ == "__main__":
    # python3 folder_plan.py [cue.cpr]: without a path, the project open in Cubase
    paths = [a for a in sys.argv[1:] if not a.startswith("--")]
    cpr = Path(paths[0]).expanduser() if paths else _open_cpr()
    if cpr is None:
        sys.exit("No project open in Cubase (or not saved yet). Give the .cpr's path instead.")
    if not cpr.exists():
        sys.exit(f"No such file: {cpr}")
    print(f"{cpr}\n")
    moves = plan_for(cpr)
    print(describe(moves))
    if "--why" in sys.argv:              # what the template says about each listed track
        t = template_file() if template_file else default_template()
        where, _ = _template()
        print(f"\ntemplate: {t} ({'found' if t.exists() else 'NOT FOUND'}), {len(where or {})} names")
        for m in moves:
            if m.get("src"):
                print(f"\n{m['name']}\n  here:  {' › '.join(m['src'])} → {m['group']}"
                      f"\n  template keeps it in: {(where or {}).get(m['name'])}")
