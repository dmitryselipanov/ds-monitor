"""Tracks and group channels that end up in the wrong stem (read-only, from the saved .cpr).

2m20 (2026-12-29): PRIM Vln Sus went to 12g_SYNTH PERC HIGH DLY, so the violins would have been
printed with the synth percussion. 3m39: 07_STR ALL went to Stereo Out, so every string missed the
mix. cpr_routing.project_issues doesn't see the first as a wrong family, nor the second at all.

What a track is (its families) is told, in this order, by
  template  where the template keeps a track of that name (numbered copies count with their base name)
  the name  "Vln Sus" is strings, "Mid Pad" a synth pad; a name can say two things (PRIM Sax Pad)
  history   where tracks of that name go in most of the film's other cues
  folder    the section folder it sits in
issue kinds:
  stem   the track goes to another family. "unsure" is set where it may well be on purpose:
         an acoustic instrument in the synth pads, arps, leads or FX, a processed piano, a guitar,
         or when only its folder says so. Drums count as at home in every drum and impact section
  group  a group channel that sections in use run through lost its way: Stereo Out, nothing, or
         another family, where the template has it going elsewhere
  send   an active send of the track goes to another family's reverb or delay (2m27: VP Cello Solo
         into 01a_WW MELODY DLY). To another section of its own family is only asked about
"""

import re

import cpr_routing as cr
from folder_plan import SECTION, in_use, section_folders

# families that are one and the same for this check
SAME = {"04": "03", "14": "03"}
PLAIN = {"01": "woodwinds", "02": "brass", "03": "percussion", "05": "harp", "06": "piano",
         "07": "strings", "08": "choir", "12": "synths", "13": "band"}
CLICK = re.compile(r"^(audio )?click( track)?( \d+)?$", re.I)      # meant for Stereo Out or anywhere
FX = re.compile(r" (DRY|SUM|RVB|HALL|SUPERHALL|ROOM|PLATE|DLY)$")
DRUMS = tuple("abcdefghij")            # synth sections where any percussion is at home
# synth sections an acoustic instrument is often sent to on purpose
SOFT_SYNTH = tuple("lmnpqs")

_w = lambda words: re.compile(r"(?<![a-z])(" + words + r")(?![a-z])", re.I)
NAMES = [
    ("07", _w(r"vlns?|violins?|vlas?|violas?|vcs?|cellos?|celli|vlc|contrabass(es)?|double bass(es)?|str|strs|strings?|ssq")),
    ("01", _w(r"flutes?|fl|oboes?|clarinets?|clar|bassoons?|piccolo|cor anglais|english horn|sax(es)?|saxophones?|ww")),
    ("02", _w(r"horns?|hns?|trumpets?|tpts?|trombones?|tbns?|tubas?|euphoniums?|euph|cimbassos?|flugelhorns?|brs|brass")),
    ("03", _w(r"timpani|taikos?|snares?|cymbals?|gongs?|marimba|vibraphone|xylophone|glockenspiel|perc|percussion")),
    ("05", _w(r"harps?")),
    ("06", _w(r"pianos?|pno")),
    ("08", _w(r"choirs?|chorus|sopranos?|altos?|tenors?")),
]
SYNTH = _w(r"synths?|pads?|padness|arps?|leads?|drones?|pulses?|risers?|whoosh(es)?|booms?|impacts?|808|sub")
BAND = _w(r"kit|guitars?|gtrs?|e-?bass")
ENGLISH_HORN = re.compile(r"english horn", re.I)


def template_stems(template) -> dict:
    """{"tracks": {name: groups its tracks go to}, "groups": group_outputs}, cached until the
    template changes (it's ~200 MB and only read)."""
    import json
    from folder_plan import read
    cache = cr.TEMPLATE_CACHE.with_name("template-stems.json")
    st = template.stat()
    key = [1, str(template), st.st_size, st.st_mtime_ns]
    try:
        kept = json.loads(cache.read_text())
        if kept.get("key") == key:
            return kept
    except (OSError, ValueError, AttributeError):
        pass
    b = template.read_bytes()
    tracks: dict[str, list] = {}
    for t in read(b)["tracks"]:
        name = t["name"].strip()
        if t["group"] and not SECTION.match(name) and t["group"] not in tracks.setdefault(name, []):
            tracks[name].append(t["group"])
    out = {"key": key, "tracks": tracks, "groups": group_outputs(b)}
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out, ensure_ascii=False))
    except OSError:
        pass
    return out


def fam(group: str | None) -> str | None:
    m = SECTION.match(group or "")
    return SAME.get(m.group(1), m.group(1)) if m else None


def base(name: str) -> str:
    return re.sub(r"\s+\d+$", "", name.strip())


def named_families(name: str) -> set[str]:
    """Families the words of a name stand for; empty when it says nothing."""
    out = {f for f, rx in NAMES if rx.search(name)}
    if ENGLISH_HORN.search(name):
        out.discard("02")
    if SYNTH.search(name):
        out.add("12")
    if BAND.search(name):
        out.add("13")
    return out


def _from_template(name: str, template: dict) -> list[str]:
    for n in (name, base(name)):
        gs = [g for g in template.get(n, []) if fam(g)]
        if gs:
            return gs
    return []


def _from_history(name: str, history: dict | None) -> list[str]:
    """Its groups in the film's other cues, when at least two cues say so and most agree on a family."""
    count: dict[str, int] = {}
    for n in {name, base(name)}:
        for g, k in ((history or {}).get(n) or {}).items():
            count[g] = count.get(g, 0) + k
    by: dict[str, int] = {}
    for g, k in count.items():
        by[fam(g)] = by.get(fam(g), 0) + k
    top = max(by, key=by.get, default=None)
    if top is None or by[top] < 2 or by[top] * 3 < sum(by.values()) * 2:
        return []
    return [g for g in sorted(count, key=lambda g: -count[g]) if fam(g) == top]


def track_issues(project: dict, template: dict, history: dict | None = None, everything=False) -> list[dict]:
    """"stem" issues: {"track", "kind", "groups": [where it goes], "belongs": families,
    "like": groups of its own family to suggest first, "says": what told so}."""
    homes = section_folders(project)
    out, seen = [], set()
    for t in project["tracks"]:
        name, g = t["name"].strip(), t["group"]
        here = fam(g)
        if (here not in PLAIN and here != "15" or cr.STEREO_BY_DESIGN.match(name) or CLICK.match(name) or SECTION.match(name) or cr.UTILITY_TRACK.match(name)
                or not (everything or in_use(t)) or (name, g) in seen):
            continue
        like, says = _from_template(name, template), "template"
        belongs = {fam(x) for x in like}
        if not belongs:
            words = named_families(name)
            if words:
                belongs, says = words, "name"
                like = [x for x in _from_history(name, history) if fam(x) in words]
        if not belongs:
            like, says = _from_history(name, history), "other cues"
            belongs = {fam(x) for x in like}
        if not belongs and t["path"]:
            belongs = {SAME.get(c[:2], c[:2]) for c, p in homes.items()
                       if t["path"][:1] == p[:1]}
            says, like = "folder", []
        words = named_families(name)
        code = SECTION.match(g).group(2)
        played = words & {"01", "02", "05", "07", "08"}       # an instrument somebody plays
        if says == "name" and here == "12" and "12" in words and played:
            belongs = played                 # PRIM Cello Arp among the synth arps: ask
        if here == "15" and not played:
            continue                         # 15a_SAMPLING takes any sound; an instrument there is odd
        if not belongs or here in belongs or words == {here}:
            continue
        if "03" in belongs | words and (here == "13" or here == "12" and code and code in DRUMS):
            continue
        seen.add((name, g))
        issue = {"track": name, "kind": "stem", "groups": [g], "belongs": sorted(belongs),
                 "like": list(dict.fromkeys(like)), "says": says,
                 "copies": len({x["group"] for x in project["tracks"]
                                if x["name"].strip() == name and (everything or in_use(x))})}
        if here == "12" and (code in SOFT_SYNTH if code else True) and cr._group_rank(g) == 0:
            issue["unsure"] = f"Maybe on purpose: {_plain(belongs)} going to {g}"
        elif here == "15" or here in words or says in ("folder", "other cues") or "12" in belongs \
                or says == "name" and (belongs == {"13"} or here == "12" and (
                    not played or code in ("a", "b", "k"))):
            # a sound made for one family is often reused in another: ask, don't accuse
            who = {"folder": "its folder says", "other cues": "in other cues it's",
                   "template": "the template says", "name": "its name says"}[says]
            issue["unsure"] = f"Maybe on purpose: {who} {_plain(belongs)}"
        out.append(issue)
    return out


def send_issues(tracks: list[dict], sends: list[list], stems: list[dict], everything=False) -> list[dict]:
    """"send" issues, one per send: {"track", "kind", "groups": [where it goes], "slot", "db",
    "like": the same effect in the track's own section}. sends: track_sends.read_sends(); stems:
    track_issues(). A track whose output is wrong too is measured by its own family, not by that
    output. Sends that are off, and those into 00_2MIX, 10_ORCH RVB, 15b_ABLETON or an effect of
    Dmitry's own without a number, are left alone."""
    wrong = {(i["track"], i["groups"][0]): set(i["belongs"]) for i in stems}
    out, seen = [], set()
    for t, slots in zip(tracks, sends):
        name, g = t["name"].strip(), t["group"]
        if (cr.STEREO_BY_DESIGN.match(name) or CLICK.match(name) or SECTION.match(name)
                or cr.UTILITY_TRACK.match(name) or not (everything or in_use(t))):
            continue
        words = named_families(name)
        home = {fam(g)} if fam(g) in PLAIN else words
        home = home | wrong.get((name, g), set())
        for s in slots:
            to = s["to"]
            if not s["on"] or not home or fam(to) not in PLAIN or (name, to) in seen:
                continue
            issue = {"track": name, "kind": "send", "groups": [to], "slot": s["slot"], "db": s["db"]}
            here, there = SECTION.match(g or ""), SECTION.match(to)
            if fam(to) not in home:
                if fam(to) in words:
                    issue["unsure"] = f"Maybe on purpose: its name says {_plain({fam(to)})}"
            elif here and here.group(2) and there.group(2) and here.group(1) == there.group(1) \
                    and here.group(2) != there.group(2):
                issue["unsure"] = f"Its send goes to another section than its output ({g})"
            else:
                continue
            seen.add((name, to))
            fx = FX.search(to)
            if here and here.group(2) and fx and (name, g) not in wrong:
                issue["like"] = FX.sub("", g) + fx.group(0)
            out.append(issue)
    return out


def _plain(families) -> str:
    return " or ".join(PLAIN.get(f, f) for f in sorted(families))


def group_outputs(b: bytes) -> dict[str, list]:
    """{group/FX channel: its outputs}: a channel's name, cr.STEREO (None) for Stereo Out,
    "" for nothing."""
    groups = cr.group_names(b)
    stereo = {uid for uid, typ, _ in cr.buses(b) if typ == cr.STEREO_OUT_TYPE}
    names = set(groups.values())
    out: dict[str, list] = {}
    for name, o in cr.channel_outputs(b):
        if name not in names or not cr.BUS_NAME.match(name + "_" if name[:2].isdigit() else name):
            continue
        to = groups[o] if o in groups else cr.STEREO if o in stereo else ""
        if to not in out.setdefault(name, []):
            out[name].append(to)
    return out


def group_issues(project: dict, outputs: dict[str, list], template: dict[str, list]) -> list[dict]:
    """"group" issues, only for channels with something playing through them. outputs, template:
    group_outputs() of the project and the template."""
    playing = {t["group"] for t in project["tracks"] if in_use(t) and t["group"]}
    # what the playing groups run into, all the way down
    todo = list(playing)
    while todo:
        for nxt in outputs.get(todo.pop(), []):
            if nxt and nxt not in playing:
                playing.add(nxt)
                todo.append(nxt)
    sections = {SECTION.match(g).group(0) for g in playing if SECTION.match(g)}
    out = []
    for name, outs in outputs.items():
        m = SECTION.match(name)
        was = [g for g in template.get(name, []) if g]
        if not m or not was or len(outs) != 1 or outs[0] in template[name]:
            continue
        if name not in playing and m.group(0) not in sections:
            continue
        to = outs[0]
        if to and fam(to) in {fam(g) for g in was} | {fam(name)}:
            continue                         # another way through its own family
        issue = {"track": name, "kind": "group", "groups": [to] if to else [], "belongs": was,
                 "lost": "nothing" if to == "" else "Stereo Out" if to is None else to}
        if name not in playing:              # its section plays; whether it feeds this one isn't known
            issue["unsure"] = "Only matters if this section's reverb or delay is used"
        out.append(issue)
    return out


def merge(issues: list[dict], found: list[dict]) -> list[dict]:
    """cr.project_issues plus these: a wrong family says more about a track than "not a DRY
    group" does, so it takes that one's place. One track, several groups stays as it is."""
    same = {i["track"] for i in issues if i["kind"] == "same"}
    found = [i for i in found if i["track"] not in same]
    taken = {i["track"] for i in found if i["kind"] == "stem"}
    return sorted([i for i in issues if i["track"].strip() not in taken] + found,
                  key=lambda i: i["track"].lower())
