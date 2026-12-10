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


if __name__ == "__main__":
    unittest.main()
