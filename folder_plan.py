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


def read(b: bytes) -> dict:
    """{"folders": [{"path", "at"}], "tracks": [{"name", "path", "at", "group", "hidden"}]}, both
    in track-list order. path = folder names outermost first; group = the numbered group the
    track's output ends in, or None."""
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
        prev = tracks[-1] if tracks else None
        # another version of the track just read: same name, nothing of a channel in between
        if prev and prev["name"] == name and between(marks, prev["last"], s) is None:
            prev["last"] = s
            continue
        tracks.append({"name": name, "path": path(s), "at": s, "last": s,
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


def section_folders(project: dict) -> dict[str, tuple]:
    """{section code ("12m"): the folder holding most of its group channels}."""
    home: dict[str, Counter] = {}
    for t in project["tracks"]:
        m = SECTION.match(t["name"])
        if m and t["path"]:
            home.setdefault(m.group(1) + m.group(2), Counter())[t["path"]] += 1
    return {k: c.most_common(1)[0][0] for k, c in home.items()}


def data_folders(project: dict, rows: list[dict]) -> set[tuple]:
    """Folders holding tracks with data (tracks_with_data rows: name, group). A name found in
    several folders (Zebra) counts only in the one its output section points to."""
    section = section_folders(project)
    out = set()
    for r in rows:
        paths = {t["path"] for t in project["tracks"]
                 if t["name"] == r["name"] and t["path"] and not t["hidden"]}
        if len(paths) > 1:
            m = SECTION.match(r.get("group") or "")
            home = section.get(m.group(1) + m.group(2)) if m else None
            paths = {p for p in paths if home and p[:len(home)] == home}
        if len(paths) == 1:
            out |= paths
    return out


def plan(project: dict, template: dict | None = None, where: dict | None = None) -> list[dict]:
    """The loose tracks below the folders, in list order, each with "dest" (a folder path, or
    None to leave it) and "why", "src" None. With `template` (cpr_routing.template_records:
    {name: its outputs in the template}): also the tracks inside a folder whose output now
    points to a group another folder holds (re-routed while working: a percussion track sent
    to the piano group), with "src" = the folder they're in. Only tracks whose output differs
    from the template's track of that name, or that the template hasn't got, so the
    template's own routing (audited, some of it across folders on purpose) is left alone.
    where (template_where: {name: the folders the template keeps it in}): a track in a folder
    where the template keeps one of that name counts only if the template's routing of it is
    known and differs (disabled template tracks have no output records); any other track counts
    whenever its output belongs to another folder (new tracks made inside a folder)."""
    folders, tracks = project["folders"], project["tracks"]
    if not folders:
        return []
    # imported tracks come after the last folder (Cue, Video, Dx … sit earlier in the file,
    # though they're shown at the top)
    after = max(f["end"] for f in folders)
    section = section_folders(project)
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
        if t["path"] and template is not None:
            m = _misfiled(t, section, family, template, where)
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
                    "src": None})
    return out


def _misfiled(t, section, family, template, where=None) -> dict | None:
    """A track inside a folder whose output is a group held by another folder, not as the
    template has it: its move, else None."""
    name, g, src = t["name"], t["group"], t["path"]
    if (t.get("hidden") or not g or SECTION.match(name) or NOT_MUSIC.match(name)
            or cr.UTILITY_TRACK.match(name.strip())):
        return None
    routes = set(x for x in template.get(name, []) if x)
    at_home = where is not None and list(src) in where.get(name, [])
    if g in routes:
        return None                      # routed as in the template, wherever it sits
    if at_home and not routes:
        return None                      # the template's track where the template keeps it
    m = SECTION.match(g)
    if not m:
        return None
    # within its family it stays: library folders (PERC › ETHNIC PERC › DMG 2) send to the
    # family's section groups (03a … in PERC › ORCHESTRAL) on purpose. Only a track sent to
    # another family's group (a piano track in a percussion folder) is in the wrong folder.
    dest = section.get(m.group(1) + m.group(2)) if m.group(2) else family.get(m.group(1))
    if not dest or src[:len(dest)] == dest:
        return None                      # no folder for it, or already in it
    if src[0] == dest[0]:
        return None                      # same top folder (family): where you keep it
    move = {"name": name, "at": t["at"], "group": g, "dest": dest, "src": src,
            "why": f"{g}, now in {' › '.join(src)}"}
    if at_home:                          # the template's track, re-routed: a slip or meant?
        move.update(ask=True, why=f"{g}; the template sends it to {', '.join(sorted(routes))}: "
                                  "ticked, it moves; or fix its output (Routing tab)")
    return move


_ready: dict = {}        # (path, mtime) → plan, worked out ahead (DS Monitor does it on save)
template_file = None     # () → the template's path (monitor.py sets it: routing_template)
WHERE_CACHE = cr.TEMPLATE_CACHE.with_name("template-folders.json")


def template_where(template: Path) -> dict[str, list[list[str]]]:
    """{track name: the folders (paths) the template keeps a track of that name in}, cached
    until the template changes. The template is only read."""
    import json
    st = template.stat()
    key = [1, str(template), st.st_size, st.st_mtime_ns]
    try:
        cached = json.loads(WHERE_CACHE.read_text())
        if cached.get("key") == key:
            return cached["where"]
    except Exception:
        pass
    out: dict[str, list] = {}
    for t in read(template.read_bytes())["tracks"]:
        if t["path"] and list(t["path"]) not in out.setdefault(t["name"], []):
            out[t["name"]].append(list(t["path"]))
    try:
        WHERE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        WHERE_CACHE.write_text(json.dumps({"key": key, "where": out}))
    except Exception:
        pass
    return out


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
    """(template routing, template folders), or (None, None) without the template."""
    try:
        t = template_file() if template_file else default_template()
        if not t.exists():
            return None, None
        return cr.template_records(t), template_where(t)
    except Exception as e:
        print(f"[sort] template: {e}")
        return None, None                # no template: loose tracks only


def summary(moves: list[dict]) -> str:
    """"5 loose, 2 in the wrong folder" (only tracks with somewhere to go)."""
    loose = sum(1 for m in moves if m["dest"] and not m.get("src"))
    wrong = sum(1 for m in moves if m["dest"] and m.get("src"))
    return f"{loose} loose, {wrong} in the wrong folder"


def plan_for(cpr: Path) -> list[dict]:
    """The plan for a saved project; instant if prepare() already did it for this save."""
    cpr = Path(cpr)
    tmpl, where = _template()
    key = (str(cpr), cpr.stat().st_mtime_ns, tmpl is not None)
    if key not in _ready:
        moves = plan(read(cpr.read_bytes()), tmpl, where)
        if tmpl is None:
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
                     f"   ({m['why']})" for m in moves) + f"\n{summary(moves)}"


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
        routes, where = _template()
        print(f"\ntemplate: {t} ({'found' if t.exists() else 'NOT FOUND'})")
        print(f"template routing: {len(routes or {})} tracks · template folders: {len(where or {})} names")
        for m in moves:
            if m.get("src"):
                print(f"\n{m['name']}\n  here:  {' › '.join(m['src'])} → {m['group']}"
                      f"\n  template routing: {(routes or {}).get(m['name'])}"
                      f"\n  template folders: {(where or {}).get(m['name'])}")
