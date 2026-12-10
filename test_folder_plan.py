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



class WrongFolderTests(unittest.TestCase):
    """4m42 Sweet Sound, with the template's folder layout only."""

    def setUp(self):
        cp, orch, dmg = ("PERC", "ORCHESTRAL", "CINEPERC"), ("PERC", "ORCHESTRAL"), ("PERC", "ETHNIC PERC", "DMG 2")
        pn, sd = ("HARP & PIANO", "PIANO"), ("SYNTHETICS & DESIGN", "SYNTH DRUMS & PERC")
        self.pn = pn
        tracks = [{"name": n, "path": p, "at": i, "group": g} for i, (n, p, g) in enumerate([
            ("CP Celeste", cp, "01d_WW SHORTS DRY"),           # template track, re-routed by mistake
            ("Bowed Glock", cp, "03h_LOW TUNED ORCH PERC DRY"), # new, its own family
            ("Piano Plucky", cp, "06a_PIANO DRY"),              # new, piano group: moves
            ("Piano Gongs", cp, "06a_PIANO DRY"),
            ("D2 Cassa-BDrum", dmg, "03a_BASS DRUMS DRY"),      # library folder, same family
            ("D2 Snares", sd, "03d_SNARES DRY"),                # template keeps it in synth drums
            ("Hidden Piano", cp, "06a_PIANO DRY"),
            ("01d_WW SHORTS DRY", ("WW",), None), ("03a_BASS DRUMS DRY", orch, None),
            ("03d_SNARES DRY", orch, None), ("03h_LOW TUNED ORCH PERC DRY", cp, None),
            ("06a_PIANO DRY", pn, None)])]
        tracks[6]["hidden"] = True
        folders = [{"path": p, "at": 0, "end": 99} for p in
                   [("WW",), ("PERC",), orch, cp, ("PERC", "ETHNIC PERC"), dmg, ("HARP & PIANO",), pn,
                    ("SYNTHETICS & DESIGN",), sd]]
        self.project = {"folders": folders, "tracks": tracks}
        self.where = {"CP Celeste": [list(cp)], "D2 Snares": [list(sd)]}

    def test_only_new_tracks_sent_to_another_family_move(self):
        moves = plan(self.project, self.where)
        self.assertEqual([(m["name"], m["dest"]) for m in moves],
                         [("Piano Plucky", self.pn), ("Piano Gongs", self.pn)])
        self.assertEqual(moves[0]["src"], ("PERC", "ORCHESTRAL", "CINEPERC"))

    def test_without_the_template_only_loose_tracks(self):
        self.assertEqual(plan(self.project), [])


if __name__ == "__main__":
    unittest.main()
