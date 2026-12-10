"""What each Check Routing issue's output should become (outputs only; sends are left alone).

Suggestions, from the issue and the template:
  bus     into a SUM / RVB / FX channel   → that section's DRY group (12m_… SUM → 12m_… DRY)
  none    Stereo Out or nothing           → the template track of that name's group, else the
                                            group another record of the name goes to
  family  straight into a family bus      → the template track of that name's group if it's in
                                            that family; otherwise Dmitry picks one of its sections
  same    one name, several groups        → the one the template's track of that name uses, else
                                            the only section group among them; otherwise a pick
"target" is None where nobody but Dmitry can tell: "choices" lists what to pick from.
"""

import re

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


def suggest(issue: dict, template: dict, groups) -> dict:
    """{"track", "kind", "now", "target" (group or None), "choices", "why"}.
    template: cpr_routing.template_records; groups: every group name in the project."""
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
        if tmpl in sections:
            out.update(target=tmpl, why="as the template's track of that name")
        elif len(set(also)) == 1:
            out.update(target=also[0], why="as the other track of that name")
        else:
            out.update(choices=sections, why="pick a section")
    elif kind == "family":
        fam = _family(now[0]) if now else ""
        mine = [g for g in sections if _family(g) == fam]
        if tmpl in mine:
            out.update(target=tmpl, why="as the template's track of that name")
        elif len(mine) == 1:
            out.update(target=mine[0], why="the family's only section")
        else:
            out.update(choices=mine or sections, why="pick the section")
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


def fixes_for(issues: list[dict], template: dict, groups) -> list[dict]:
    """suggest() for each Check Routing issue, plus "now" as routing_apply wants it and
    "fixable": False (with "why") where it can't be done by name. "same" (one name, several
    groups) can't: selecting by name picks every track of that name."""
    out = []
    for i in issues:
        s = suggest(i, template, groups)
        if i["kind"] == "same":
            s.update(fixable=False, now=None,
                     why="several tracks share this name: fix the wrong one by hand, or rename it")
        else:
            s["fixable"] = bool(s["target"] or s["choices"])
            s["now"] = NO_GROUP if i["kind"] == "none" else (i.get("groups") or [None])[0]
        out.append(s)
    return out
