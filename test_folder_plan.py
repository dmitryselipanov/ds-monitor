import unittest
from folder_plan import plan

FOLDERS = [("SYNTHETICS & DESIGN",), ("SYNTHETICS & DESIGN", "SYNTH BASS"),
           ("SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"), ("STRINGS",), ("STRINGS", "SSS"),
           ("BAND",), ("Input-Output",)]


def project(loose):
    """A template-like project: folders with their buses and tracks, then loose tracks."""
    tracks, at = [], 0

    def add(name, path=(), group=None):
        nonlocal at
        at += 1
        tracks.append({"name": name, "path": path, "at": at, "group": group})

    add("Cue")
    s = ("SYNTHETICS & DESIGN",)
    add("Sine Bass", s + ("SYNTH BASS",), "12k_SYNTH BASS DRY")
    add("12k_SYNTH BASS DRY", s + ("SYNTH BASS",))
    add("Zebra", s + ("SYNTH BASS",)); add("Zebra", s + ("SYNTH PAD & LEAD",))
    add("12l_SYNTH PADS LOW DRY", s + ("SYNTH PAD & LEAD",))
    add("12m_SYNTH PADS HIGH DRY", s + ("SYNTH PAD & LEAD",))
    add("SSS Vlns I Legato", ("STRINGS", "SSS"))
    add("07a_STR HIGH DRY", ("STRINGS",)); add("07b_STR LOW DRY", ("STRINGS",))
    add("13a_KIT DRY", ("BAND",)); add("13e_KEYS DRY", ("BAND",))
    add("Stereo Out", ("Input-Output",))
    add("14_ETHNIC ALL")
    folders = [{"path": p, "at": 0, "end": at + 0.5} for p in FOLDERS]
    for name, group in loose:
        add(name, (), group)
    return {"folders": folders, "tracks": tracks}


def dests(moves):
    return [(m["name"], " › ".join(m["dest"]) if m["dest"] else None) for m in moves]


class PlanTests(unittest.TestCase):
    def test_section_groups_name_the_folder(self):
        moves = plan(project([("Mid Pad", "12l_SYNTH PADS LOW DRY"),
                              ("Organ", "12m_SYNTH PADS HIGH DRY"),
                              ("Cello 1", "07b_STR LOW DRY")]))
        self.assertEqual(dests(moves), [("Mid Pad", "SYNTHETICS & DESIGN › SYNTH PAD & LEAD"),
                                        ("Organ", "SYNTHETICS & DESIGN › SYNTH PAD & LEAD"),
                                        ("Cello 1", "STRINGS")])

    def test_a_family_bus_goes_to_the_family_folder(self):
        moves = plan(project([("Rhodes Delay", "13_BAND ALL"), ("Taiko", "14_ETHNIC ALL")]))
        self.assertEqual(dests(moves), [("Rhodes Delay", "BAND"), ("Taiko", None)])
        self.assertIn("no folder", moves[1]["why"])

    def test_no_group_stays(self):
        self.assertEqual(dests(plan(project([("Propheeet (D)", None)]))),
                         [("Propheeet (D)", None)])

    def test_a_template_name_in_one_subfolder_goes_there(self):
        moves = plan(project([("SSS Vlns I Legato", "07a_STR HIGH DRY"),
                              ("Zebra", "12l_SYNTH PADS LOW DRY")]))   # Zebra is in two folders
        self.assertEqual(dests(moves), [("SSS Vlns I Legato", "STRINGS › SSS"),
                                        ("Zebra", "SYNTHETICS & DESIGN › SYNTH PAD & LEAD")])

    def test_only_tracks_after_the_folders_count(self):
        names = [m["name"] for m in plan(project([("Pad", "12l_SYNTH PADS LOW DRY")]))]
        self.assertEqual(names, ["Pad"])



class RoutedElsewhereTests(unittest.TestCase):
    """Tracks inside a folder, re-routed to a group another folder holds (with the template)."""

    def setUp(self):
        self.p = project([])
        # in the template: Sine Bass → 12k (SYNTH BASS), Kit Room → 13a (BAND)
        self.tmpl = {"Sine Bass": ["12k_SYNTH BASS DRY"], "Kit Room": ["13a_KIT DRY"],
                     "Odd Pad": ["12l_SYNTH PADS LOW DRY"]}
        self.p["tracks"] += [
            {"name": "Kit Room", "path": ("BAND",), "at": 50, "group": "12l_SYNTH PADS LOW DRY"},
            {"name": "Odd Pad", "path": ("BAND",), "at": 51, "group": "12l_SYNTH PADS LOW DRY"},
            {"name": "New Thing", "path": ("BAND",), "at": 52, "group": "07a_STR HIGH DRY"},
            {"name": "Hidden One", "path": ("BAND",), "at": 53, "group": "07a_STR HIGH DRY", "hidden": True},
        ]

    def test_re_routed_tracks_move_to_their_groups_folder(self):
        moves = plan(self.p, self.tmpl)
        got = {m["name"]: (m["dest"], m["src"]) for m in moves}
        self.assertEqual(got["Kit Room"], (("SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"), ("BAND",)))
        self.assertEqual(got["New Thing"], (("STRINGS",), ("BAND",)))     # not in the template
        self.assertIn("now in BAND", next(m for m in moves if m["name"] == "Kit Room")["why"])

    def test_template_routing_and_tracks_in_place_are_left(self):
        names = {m["name"] for m in plan(self.p, self.tmpl)}
        self.assertNotIn("Odd Pad", names)          # routed as in the template, across folders
        self.assertNotIn("Sine Bass", names)        # in its group's folder
        self.assertNotIn("Hidden One", names)
        self.assertNotIn("12k_SYNTH BASS DRY", names)

    def test_without_the_template_only_loose_tracks(self):
        self.assertEqual(plan(self.p), [])


class CinePercTests(unittest.TestCase):
    """4m-something: Bowed Glock, Piano Plucky and Piano Gongs, new audio tracks made in
    PERC › ORCHESTRAL › CINEPERC; the two pianos now go to 06a_PIANO DRY."""

    def test_the_pianos_go_to_the_piano_folder(self):
        cp, pn = ("PERC", "ORCHESTRAL", "CINEPERC"), ("HARP & PIANO", "PIANO")
        tracks = [{"name": n, "path": p, "at": i, "group": g} for i, (n, p, g) in enumerate([
            ("CP Vibes", cp, "03c_PERC TUNED DRY"), ("03c_PERC TUNED DRY", ("PERC",), None),
            ("Bowed Glock", cp, "03c_PERC TUNED DRY"), ("Piano Plucky", cp, "06a_PIANO DRY"),
            ("Piano Gongs", cp, "06a_PIANO DRY"), ("Sketch Piano I", pn, "06a_PIANO DRY"),
            ("06a_PIANO DRY", pn, None), ("06_PIANO ALL", pn, None)])]
        folders = [{"path": p, "at": 0, "end": 99} for p in
                   [("PERC",), ("PERC", "ORCHESTRAL"), cp, ("HARP & PIANO",), pn]]
        tmpl = {"CP Vibes": ["03c_PERC TUNED DRY"], "Sketch Piano I": ["06a_PIANO DRY"]}
        moves = plan({"folders": folders, "tracks": tracks}, tmpl)
        self.assertEqual([(m["name"], m["dest"], m["src"]) for m in moves],
                         [("Piano Plucky", pn, cp), ("Piano Gongs", pn, cp)])


class TemplateFolderTests(unittest.TestCase):
    """4m42: CP Celeste (disabled, no output record in the template) and the D2 kit, kept by
    the template in DMG 2 though routed to ORCHESTRAL's groups, stay; the new pianos move."""

    def test_template_tracks_where_the_template_keeps_them_stay(self):
        cp, pn, dmg = ("PERC", "ORCHESTRAL", "CINEPERC"), ("HARP & PIANO", "PIANO"), ("PERC", "ETHNIC PERC", "DMG 2")
        tracks = [{"name": n, "path": p, "at": i, "group": g} for i, (n, p, g) in enumerate([
            ("CP Celeste", cp, "01d_WW SHORTS DRY"), ("Piano Plucky", cp, "06a_PIANO DRY"),
            ("D2 Cassa-BDrum", dmg, "03a_BASS DRUMS DRY"), ("CP Vibes", cp, "06a_PIANO DRY"),
            ("01d_WW SHORTS DRY", ("WW",), None), ("03a_BASS DRUMS DRY", ("PERC", "ORCHESTRAL"), None),
            ("06a_PIANO DRY", pn, None)])]
        folders = [{"path": p, "at": 0, "end": 99} for p in
                   [("WW",), ("PERC",), ("PERC", "ORCHESTRAL"), cp, ("PERC", "ETHNIC PERC"), dmg,
                    ("HARP & PIANO",), pn]]
        routes = {"D2 Cassa-BDrum": ["03a_BASS DRUMS DRY"], "CP Vibes": ["03c_PERC TUNED DRY"]}
        where = {"CP Celeste": [list(cp)], "D2 Cassa-BDrum": [list(dmg)], "CP Vibes": [list(cp)]}
        moves = plan({"folders": folders, "tracks": tracks}, routes, where)
        self.assertEqual([m["name"] for m in moves], ["Piano Plucky", "CP Vibes"])   # Vibes re-routed


class SameFamilyTests(unittest.TestCase):
    """4m42 --why: the D2 kit (not in the template) in PERC › ETHNIC PERC › DMG 2 sends to
    ORCHESTRAL's groups: same family, stays. CP Celeste re-routed to WW SHORTS and the new
    pianos to 06a: another family, they move."""

    def test_only_tracks_sent_to_another_family_move(self):
        orch, cp, dmg = ("PERC", "ORCHESTRAL"), ("PERC", "ORCHESTRAL", "CINEPERC"), ("PERC", "ETHNIC PERC", "DMG 2")
        pn = ("HARP & PIANO", "PIANO")
        tracks = [{"name": n, "path": p, "at": i, "group": g} for i, (n, p, g) in enumerate([
            ("D2 Cassa-BDrum", dmg, "03a_BASS DRUMS DRY"), ("D2 Trash Can-Lid", dmg, "03e_METALS LOW DRY"),
            ("CP Celeste", cp, "01d_WW SHORTS DRY"), ("Piano Plucky", cp, "06a_PIANO DRY"),
            ("03a_BASS DRUMS DRY", orch, None), ("03e_METALS LOW DRY", orch, None),
            ("03h_LOW TUNED ORCH PERC DRY", cp, None),
            ("01d_WW SHORTS DRY", ("WW",), None), ("06a_PIANO DRY", pn, None)])]
        folders = [{"path": p, "at": 0, "end": 99} for p in
                   [("WW",), ("PERC",), orch, cp, ("PERC", "ETHNIC PERC"), dmg, ("HARP & PIANO",), pn]]
        routes = {"CP Celeste": ["03h_LOW TUNED ORCH PERC DRY"]}
        where = {"CP Celeste": [list(cp)]}
        moves = plan({"folders": folders, "tracks": tracks}, routes, where)
        self.assertEqual([(m["name"], m["dest"]) for m in moves],
                         [("CP Celeste", ("WW",)), ("Piano Plucky", pn)])
        self.assertEqual([bool(m.get("ask")) for m in moves], [True, False])   # Celeste: slip or meant?


if __name__ == "__main__":
    unittest.main()
