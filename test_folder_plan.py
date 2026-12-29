import unittest

import struct

from folder_plan import DISABLED, _events, plan, read, summary, section_folders, to_sort, used_folders, used_records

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

    def test_loose_tracks_above_the_last_folder_count(self):
        """1m09: Input/Output is the last folder, below the loose tracks (Ziggy Anger Manager)."""
        p = project([("Ziggy Anger Manager", "12k_SYNTH BASS DRY")])
        for i, f in enumerate(p["folders"]):
            f["at"] = 0.5
        p["folders"][-1].update(at=90, end=99)
        self.assertEqual(dests(plan(p)), [("Ziggy Anger Manager", "SYNTHETICS & DESIGN › SYNTH BASS")])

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


U = lambda *n: struct.pack(f">{len(n)}I", *n)
SCALE = struct.pack(">d", 1.0)


def event_list(count, head):
    return head + U(count) + b"\x80\x00\x41\x01" * count      # the events themselves: 4 bytes or more


class DataTests(unittest.TestCase):
    """The count of parts and regions after a track's name, as Cubase 15 wrote it in 33 Days."""
    MUSICAL = U(0, 0x238, 0x737)                                   # pointers to the shared tempo, signature
    LINEAR = U(1) + SCALE
    OWN_TEMPO = U(0, 0x8000021D, 6) + b"tempo!" + U(0x80000301, 3) + b"sig"
    NEW_CLASS = (U(0, 0xFFFFFFFE, 7) + b"Parent\0" + b"\0\1" + U(0xFFFFFFFF, 6) + b"Tempo\0" + b"\0\3"
                 + U(5) + b"tempo" + U(0x737))                      # the file's first track

    def test_counts_after_every_kind_of_head(self):
        for head in (self.MUSICAL, self.LINEAR, self.OWN_TEMPO, self.NEW_CLASS):
            for n in (0, 1, 33):
                b = b"name" + event_list(n, head)
                self.assertEqual(_events(b, 4, len(b)), n, head)

    def test_unknown_layout_is_not_called_empty(self):
        self.assertIsNone(_events(U(7, 0, 0, 0), 0, 16))
        self.assertIsNone(_events(self.LINEAR + U(99999), 0, 16))   # more events than the track has room for

    def test_read_joins_the_versions_of_a_track(self):
        def row(name, body):
            n = name.encode() + b"\0\xef\xbb\xbf"
            rest = U(len(n)) + n + body
            return b"\x80\x00\x00\xbf" + U(len(rest)) + rest
        empty, full = event_list(0, self.MUSICAL), event_list(2, self.LINEAR)
        off = DISABLED + b"\0" * 7 + b"\1"
        on = DISABLED + b"\0" * 8
        out = b"OutputBusValue\0\0\2\0\6\0\0\0\1\0\0\0\6Value\0\0\1" + b"\0" * 8
        b = b"head" + row("Pad", empty) + out + row("Cello", empty) + row("Cello", full) + out \
            + row("Pad", full) + off + out + row("Bass", full) + on + out
        self.assertEqual([(t["name"], t["data"], t["disabled"]) for t in read(b)["tracks"]],
                         [("Pad", False, False), ("Cello", True, False), ("Pad", True, True),
                          ("Bass", True, False)])

    def test_plan_carries_it_and_to_sort_leaves_the_empty_ones_out(self):
        p = project([("Used", "12l_SYNTH PADS LOW DRY"), ("Unused", "12l_SYNTH PADS LOW DRY"),
                     ("Nowhere", None)])
        for t in p["tracks"]:
            t["data"] = t["name"] != "Unused"
        moves = plan(p)
        self.assertEqual([m["name"] for m in to_sort(moves)], ["Used"])
        self.assertEqual([m["name"] for m in to_sort(moves, everything=True)], ["Used", "Unused"])
        self.assertEqual(summary(moves), "2 loose, 0 in the wrong folder, 1 of them not in use")

    def test_disabled_tracks_are_not_in_use(self):
        p = project([("Used", "12l_SYNTH PADS LOW DRY"), ("Used (D)", "12l_SYNTH PADS LOW DRY")])
        p["tracks"][-1]["disabled"] = True
        self.assertEqual([m["name"] for m in to_sort(plan(p))], ["Used"])

    def test_channels_kept_in_one_shared_folder(self):
        """2m16: every section's channels in GROUPS/FX/STEMS › Group › FX Channels, so Sort
        planned every track there. The template says where the sections are instead."""
        top, shared = ("SYNTHETICS/DESIGN",), ("GROUPS/FX/STEMS", "Group", "FX Channels")
        pad, strings, brass = top + ("SYNTH PAD -- LEAD",), ("STRINGS",), ("BRASS",)
        t = lambda n, path, group=None, at=5: {"name": n, "path": path, "at": at, "group": group,
                                               "hidden": False}
        p = {"folders": [{"path": f, "at": 1} for f in
                         (top, pad, strings, brass, shared[:1], shared[:2], shared)],
             "tracks": [t(n, shared) for n in ("02a_BR DRY", "03a_PERC DRY", "07j_STR DRY", "12m_PADS DRY",
                                               "12s_SYNTH FX DRY")] + [
                 t("Cello Legno 1", strings, "07j_STR DRY"), t("Gtr Amb 1", strings, "12m_PADS DRY", 6),
                 t("Euphonium cello", strings, "02a_BR DRY", 7), t("Mid Pad 2", (), "12m_PADS DRY", 8),
                 t("Noise Burst", (), "12s_SYNTH FX DRY", 9)]}
        self.assertEqual(section_folders(p), {})
        template = {"02a": brass, "07j": strings, "12m": ("SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"),
                    "12s": ("SYNTHETICS & DESIGN", "SYNTH FX")}          # SYNTH FX isn't in this cue
        self.assertEqual({m["name"]: m["dest"] for m in plan(p, {}, template)}, {
            "Gtr Amb 1": pad, "Euphonium cello": brass, "Mid Pad 2": pad, "Noise Burst": None})
        self.assertEqual([m["dest"] for m in plan(p, {})], [None, None])     # no template: nothing moves

    def test_folders_in_use_leave_out_the_tracks_moving_away(self):
        p = project([])
        for t in p["tracks"]:
            t.update(data=t["name"] in ("Sine Bass", "SSS Vlns I Legato"), hidden=False)
        bass, sss = ("SYNTHETICS & DESIGN", "SYNTH BASS"), ("STRINGS", "SSS")
        self.assertEqual(used_folders(p), {bass, sss})
        at = next(t["at"] for t in p["tracks"] if t["name"] == "Sine Bass")
        self.assertEqual(used_folders(p, [{"at": at, "dest": sss}]), {sss})
        self.assertEqual(used_folders(p, [{"at": at, "dest": None}]), {bass, sss})      # stays

    def test_routing_of_the_tracks_in_use(self):
        t = lambda name, group, data=True, disabled=False: {
            "name": name, "group": group, "data": data, "disabled": disabled, "stereo": group is None}
        tracks = [t("Cello (D)", "07j"), t("Cello (D)", "07g", disabled=True), t("Pad", None, data=False),
                  t("Saw", None), t("Two", "12a"), t("Two", "12b")]
        records = {"Cello (D)": ["07j", "07g"], "Pad": [None], "Saw": [None], "Two": ["12a", "12b"],
                   "Not a row": ["12c"]}
        self.assertEqual(used_records(tracks, records), {
            "Cello (D)": ["07j"], "Saw": [None], "Two": ["12a", "12b"], "Not a row": ["12c"]})


if __name__ == "__main__":
    unittest.main()
