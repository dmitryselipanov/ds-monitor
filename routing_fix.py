"""What each Check Routing issue's output should become (outputs only; sends are left alone).

Suggestions, from the issue and the template:
  bus     into a SUM / RVB / FX channel   → that section's DRY group (12m_… SUM → 12m_… DRY)
  none    Stereo Out or nothing           → the template track of that name's group, else the
                                            group another record of the name goes to
  family  straight into a family bus      → the template track of that name's group if it's in
                                            that family; otherwise Dmitry picks one of its sections
  stem    another family's stem            → where the template (or the film's other cues) has that
                                            name; otherwise Dmitry picks a section of its own family
  same    one name, several groups        → the one the template's track of that name uses, else
                                            the only section group among them; otherwise a pick
"target" is None where nobody but Dmitry can tell: "choices" lists what to pick from.

Where the template has no track of that name (Dmitry's own names: "Mid Pad", "Piano H910"),
two more sources, in this order:
  history  where tracks of that name go in the film's other cues: their XML exports next to
           each .cpr carry every track's output group (cue_history); numbered copies
           ("Propheeet Pad Mid 2") count with their base name
  the name a word in it: pad → 12l/12m, arp/pulse → 12p/12q, lead → 12n, bass → 12k,
           riser/whoosh/fx → 12s, impact/hit/boom → 12a/12b, piano → 06a, harp → 05a
           (marked as a guess in "why")
"""

import re
from collections import Counter
from pathlib import Path

from cpr_routing import _group_rank

FX_SUFFIX = re.compile(r" (SUM|RVB|HALL|SUPERHALL|ROOM|PLATE|DLY|SEND \d)$")
SECTION = re.compile(r"^(\d\d)([a-z]?)_")


def section_groups(groups) -> list[str]:
    """A section's own groups (12k_SYNTH BASS DRY, 12a_SUB BOOMS), sorted: what a track should
    output to."""
    return sorted({g for g in groups if g and SECTION.match(g) and _group_rank(g) == 0})


def _family(g: str) -> str:
    m = SECTION.match(g or "")
    return m.group(1) if m else ""


def _template_group(name: str, template: dict) -> str | None:
    gs = [g for g in template.get(name, []) if g and _group_rank(g) == 0]
    return gs[0] if len(set(gs)) == 1 else None


# words in a track's name → section codes, the likelier first (checked in this order)
NAME_GUESS = [
    (re.compile(r"\bpads?\b|padness", re.I), ("12l", "12m")),
    (re.compile(r"\barps?\b|\bpulses?\b|\bseq", re.I), ("12p", "12q")),
    (re.compile(r"\bleads?\b", re.I), ("12n",)),
    (re.compile(r"\bbass|\bsub\b|\b808\b", re.I), ("12k",)),
    (re.compile(r"riser|whoosh|reverse|sweep|\bsfx\b|\bfx\b", re.I), ("12s",)),
    (re.compile(r"impact|\bhits?\b|\bboom|braam", re.I), ("12a", "12b")),
    (re.compile(r"piano|\bkeys\b", re.I), ("06a",)),
    (re.compile(r"\bharp", re.I), ("05a",)),
]
HIGH = re.compile(r"\b(high|hi|top)\b", re.I)


def base_name(name: str) -> str:
    """"Propheeet Pad Mid 2" → "Propheeet Pad Mid" (Cubase numbers copies)."""
    return re.sub(r"\s+\d+$", "", name.strip())


def guess(name: str, sections: list[str]) -> list[str]:
    """Section groups the name points to, the likeliest first (none: nothing in the name)."""
    for rx, codes in NAME_GUESS:
        if rx.search(name):
            if len(codes) == 2 and HIGH.search(name):
                codes = codes[::-1]
            out = []
            for c in codes:
                mine = [g for g in sections if g.startswith(c + "_")]
                out += sorted(mine, key=lambda g: (not g.endswith(" DRY"), g))[:1]
            if out:
                return out
    return []


_history_cache: dict[str, tuple] = {}


def cue_history(project_cpr, exports=None) -> dict[str, Counter]:
    """{track name: Counter of output groups} over the film's other cues, from the XML exports
    next to their .cpr files (the film's folder holds one folder per cue). exports: the XML
    files to read instead (tests)."""
    from xml_slim import is_slim
    from tracks_with_data import read_tracks
    project_cpr = Path(project_cpr)
    if exports is None:
        film = project_cpr.parent.parent
        exports = [x for x in film.glob("*/*.xml") if x.parent != project_cpr.parent]
    out: dict[str, Counter] = {}
    for x in exports:
        try:
            st = x.stat()
            hit = _history_cache.get(str(x))
            if hit and hit[0] == (st.st_size, st.st_mtime_ns):
                pairs = hit[1]
            else:
                pairs = [(t.get("name"), t.get("g")) for t in read_tracks(x)] if is_slim(x) else []
                _history_cache[str(x)] = ((st.st_size, st.st_mtime_ns), pairs)
        except Exception:
            continue
        for n, g in pairs:
            if n and g and SECTION.match(g) and _group_rank(g) == 0:
                out.setdefault(n, Counter())[g] += 1
    return out


def _from_history(name: str, history: dict | None, allowed: list[str]) -> tuple[str, int] | None:
    """The group tracks of this name (or its base name) go to most in other cues."""
    if not history:
        return None
    c = Counter()
    for n in {name, base_name(name)}:
        c.update(history.get(n) or {})
    best = [(g, k) for g, k in c.most_common() if g in allowed]
    return best[0] if best else None


def suggest(issue: dict, template: dict, groups, history: dict | None = None) -> dict:
    """{"track", "kind", "now", "target" (group or None), "choices", "why"}.
    template: cpr_routing.template_records; groups: every group name in the project;
    history: cue_history() of the film's other cues."""
    sections = section_groups(groups)
    name, kind, now = issue["track"], issue["kind"], list(issue.get("groups") or [])
    out = {"track": name, "kind": kind, "now": now[0] if len(now) == 1 else (now or ["Stereo Out"])[0],
           "target": None, "choices": [], "why": ""}
    tmpl = _template_group(name, template)
    if kind == "bus":
        dry = FX_SUFFIX.sub(" DRY", now[0]) if now else ""
        same = [g for g in sections if SECTION.match(g) and now and
                SECTION.match(g).group(0) == SECTION.match(now[0]).group(0)]
        if dry in sections:
            out.update(target=dry, why="that section's DRY group")
        elif len(same) == 1:
            out.update(target=same[0], why="that section's group")
        else:
            out.update(choices=same or sections, why="pick the section's group")
    elif kind == "none":
        also = [g for g in issue.get("also") or [] if g in sections]
        seen = _from_history(name, history, sections)
        named = guess(name, sections)
        if tmpl in sections:
            out.update(target=tmpl, why="as the template's track of that name")
        elif len(set(also)) == 1:
            out.update(target=also[0], why="as the other track of that name")
        elif seen:
            out.update(target=seen[0], why=f"as in {seen[1]} other cue{'s' if seen[1] != 1 else ''}")
        elif named:
            out.update(target=named[0], choices=named[1:],
                       why="a guess from the name" + (f" (or {named[1]})" if len(named) > 1 else ""))
        else:
            from stem_check import fam, named_families
            own = named_families(name)            # Euphonium theme: the brass sections
            out.update(choices=[g for g in sections if fam(g) in own] or sections, why="pick a section")
    elif kind == "family":
        fam = _family(now[0]) if now else ""
        mine = [g for g in sections if _family(g) == fam]
        seen = _from_history(name, history, mine)
        named = [g for g in guess(name, sections) if g in mine]
        if tmpl in mine:
            out.update(target=tmpl, why="as the template's track of that name")
        elif len(mine) == 1:
            out.update(target=mine[0], why="the family's only section")
        elif seen:
            out.update(target=seen[0], why=f"as in {seen[1]} other cue{'s' if seen[1] != 1 else ''}")
        elif named:
            out.update(target=named[0], why="a guess from the name")
        else:
            out.update(choices=mine or sections, why="pick the section")
    elif kind == "stem":
        from stem_check import fam
        dry = [FX_SUFFIX.sub(" DRY", g) for g in issue.get("like") or []]
        good = [g for g in dry if g in sections]
        mine = [g for g in sections if fam(g) in issue["belongs"]]
        if len(set(good)) == 1 or (good and issue["says"] != "template"):
            out.update(target=good[0], why="as the template's track of that name"
                       if issue["says"] == "template" else "as in the film's other cues")
        else:
            out.update(choices=list(dict.fromkeys(good + mine)) or sections, why="pick its section")
    elif kind == "send":
        like = issue.get("like") if issue.get("like") in groups else None
        out.update(why=f"set send {issue['slot']} by hand" + (f" to {like}" if like else ""),
                   hand=f"send {issue['slot']}: " + (like or "fix by hand"))
    elif kind == "group":
        out.update(why=f"a group channel: set its output to {issue['belongs'][0]} by hand")
    elif kind == "same":
        own = [g for g in now if g in sections]
        if tmpl in now:
            out.update(target=tmpl, why="as the template's track of that name")
        elif len(own) == 1:
            out.update(target=own[0], why="the only section group among them")
        else:
            out.update(choices=own or now, why="pick the right one")
    return out


# what the output field shows for each kind of issue (routing_apply checks it before changing
# anything, so a same-named track routed elsewhere is left alone)
NO_GROUP = ("Stereo Out", "No Bus")


def fixes_for(issues: list[dict], template: dict, groups, history: dict | None = None) -> list[dict]:
    """suggest() for each Check Routing issue, plus "now" as routing_apply wants it,
    "fixable": False (with "why") where it can't be done by name ("same": one name, several
    groups; selecting by name picks every track of that name), and "menu": every group the
    row's menu offers (the suggestion and likely ones first, then every section)."""
    sections = section_groups(groups)
    out = []
    for i in issues:
        s = suggest(i, template, groups, history)
        first = ([s["target"]] if s["target"] else []) + list(s["choices"])
        s["menu"] = list(dict.fromkeys(first + sections))
        if i["kind"] == "same":
            s.update(fixable=False, now=None,
                     why="several tracks share this name: fix the wrong one by hand, or rename it")
        elif i["kind"] in ("group", "send"):
            s.update(fixable=False, now=None)
        elif i.get("copies", 1) > 1:
            s.update(fixable=False, now=None, why="several tracks share this name: fix the wrong one by hand")
        else:
            s["fixable"] = bool(s["target"] or s["choices"])
            s["now"] = NO_GROUP if i["kind"] == "none" else (i.get("groups") or [None])[0]
        out.append(s)
    return out
