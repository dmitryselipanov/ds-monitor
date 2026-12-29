"""Tracks and groups in the wrong stem (stem_check.py), and the list on opening a cue."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cpr_routing as cr
import routing_check as rc
import routing_fix
import stem_check as sc
from test_check_project import cubase, monitor
from test_cpr_routing import bus, channel
from test_routing_check import row

STR, PERC, PAD, ARP = "07h_STR CHAMBER HIGH LONGS DRY", "12g_SYNTH PERC HIGH DLY", "12l_SYNTH PADS LOW DRY", "12q_SYNTH ARPS HIGH DRY"


def track(name, group, path=(), **kw):
    return {"name": name, "group": group, "path": path, "at": 0, "data": True, "disabled": False, "hidden": False, **kw}


def slips(*tracks, template=None, history=None, folders=()):
    p = {"tracks": [track(g, None, (f,)) for g, f in folders] + list(tracks), "folders": []}
    return {i["track"]: i for i in sc.track_issues(p, template or {}, history)}


class TrackTests(unittest.TestCase):
    def test_2m20s_strings_in_synth_percussion(self):
        found = slips(track("PRIM Vln Sus", PERC), track("VII Str Ens Wh Sustains Low", "12h_SYNTH METALS LOW DLY"),
                      track("PRIM Vla Sus", STR), track("Mid Pad", PAD), track("Unused Vln", PERC, disabled=True),
                      template={"PRIM Vln Sus": [STR]})
        self.assertEqual({n: i.get("unsure") for n, i in found.items()},
                         {"PRIM Vln Sus": None, "VII Str Ens Wh Sustains Low": None})
        self.assertEqual(found["PRIM Vln Sus"]["like"], [STR])

    def test_acoustic_in_pads_or_arps_is_only_asked_about(self):
        found = slips(track("PRIM Flute", PAD), track("PRIM Cello Arp", ARP), track("PRIM Sax Pad", PAD),
                      template={"PRIM Cello Arp": [STR]})
        self.assertEqual(set(found), {"PRIM Flute", "PRIM Cello Arp", "PRIM Sax Pad"})
        self.assertTrue(all(i["unsure"] for i in found.values()))

    def test_the_template_outranks_the_name_and_a_silent_name_uses_other_cues(self):
        self.assertEqual(slips(track("Str Machine 2", PAD), template={"Str Machine": [PAD]}), {})
        found = slips(track("Shudders", STR), track("Once", STR),
                      history={"Shudders": {PAD: 3}, "Once": {PAD: 1}})
        self.assertEqual(list(found), ["Shudders"])
        self.assertIn("other cues", found["Shudders"]["unsure"])

    def test_no_false_alarms_from_the_real_cues(self):
        """Seen on 33 Days, 2026-12-29: right as they are, or no more than a question."""
        found = slips(track("Kick&Snare Fills", "13_BAND ALL"), track("Snare Shaker", "12f_SYNTH PERC MID DRY"),
                      track("ABL PRINT", "15a_SAMPLING DRY"), track("Audio Click", PERC),
                      track("Sketch Piano I", "00_2MIX"), track("Sub Boom Menu", "12a_SUB BOOMS"),
                      track("Piano Pluck (R)", "12k_SYNTH BASS DRY"), track("Gtr Strum", "06a_PIANO DRY"),
                      template={"Sub Boom Menu": ["07o_STR HI FX SUM"]})
        self.assertEqual({n: bool(i.get("unsure")) for n, i in found.items()},
                         {"Piano Pluck (R)": True, "Gtr Strum": True})

    def test_the_folder_speaks_last(self):
        found = slips(track("Audio 03", PERC, ("PIANO",)), folders=[("06a_PIANO DRY", "PIANO")])
        self.assertEqual(found["Audio 03"]["unsure"], "Maybe on purpose: its folder says piano")

    def test_names(self):
        for name, want in {"English Horn Solo": {"01"}, "Basses Str": {"07"}, "Noise Beat": set(), "Strange": set(),
                           "SF AS Vlns I Legato": {"07"}, "Maya Voc Dry": set(), "PRIM Sax": {"01"}}.items():
            self.assertEqual(sc.named_families(name), want, name)

    def test_fix_goes_to_its_own_family_not_the_wrong_ones_dry_group(self):
        groups = [STR, "07b_STR HIGH LONGS DRY", PERC, "12g_SYNTH PERC HIGH DRY"]
        found = slips(track("PRIM Vln Sus", PERC), track("New Vln", PERC), template={"PRIM Vln Sus": [STR]})
        a, b = routing_fix.fixes_for(list(found.values()), {}, groups)
        self.assertEqual((a["target"], a["now"], a["fixable"]), (STR, PERC, True))
        self.assertIsNone(b["target"])
        self.assertEqual(set(b["choices"]), {STR, "07b_STR HIGH LONGS DRY"})


class GroupTests(unittest.TestCase):
    def test_a_string_group_that_lost_the_mix(self):
        p = {"tracks": [track("Vln", STR)], "folders": []}
        tmpl = {STR: ["07_STR ALL"], "07_STR ALL": ["09_ORCH DRY"], "02_BRS ALL": ["09_ORCH DRY"],
                "07h_STR CHAMBER HIGH LONGS RVB": ["07_STR ALL"], "07b_STR RVB": ["07_STR ALL"]}
        now = {STR: ["07_STR ALL"], "07_STR ALL": [None], "02_BRS ALL": [None],
               "07h_STR CHAMBER HIGH LONGS RVB": [""], "07b_STR RVB": [""]}
        found = {i["track"]: i for i in sc.group_issues(p, now, tmpl)}
        self.assertEqual(set(found), {"07_STR ALL", "07h_STR CHAMBER HIGH LONGS RVB"})
        self.assertEqual((found["07_STR ALL"]["lost"], found["07_STR ALL"].get("unsure")), ("Stereo Out", None))
        self.assertIn("reverb", found["07h_STR CHAMBER HIGH LONGS RVB"]["unsure"])
        self.assertIn("09_ORCH DRY", cr.describe(found["07_STR ALL"]))

    def test_read_from_the_file(self):
        b = bus(1, 14, "07_STR ALL") + bus(2, 14, "09_ORCH DRY") + bus(300, 18, "Stereo Out") \
            + channel("07_STR ALL", 300) + channel("09_ORCH DRY", 0) + channel("Vln", 1)
        self.assertEqual(sc.group_outputs(b), {"07_STR ALL": [None], "09_ORCH DRY": [""]})


class ListTests(unittest.TestCase):
    def warns(self, *issues):
        with mock.patch.object(rc, "ACCEPTED", Path("/none")):
            return [i["track"] for i in rc.warns({"cpr": "/f/2m20/2m20.cpr", "issues": list(issues)})]

    def test_only_the_wrong_stem_or_none_brings_up_the_window(self):
        i = lambda t, k, *g, **kw: {"track": t, "kind": k, "groups": list(g), **kw}
        self.assertEqual(self.warns(i("Piano", "family", "06_PIANO ALL"), i("Sax", "none"), i("Demo", "none", unsure="x"),
                                    i("Vlns II", "bus", "07b_STR HIGH LONGS HALL"), i("Beat", "bus", "12f_SYNTH PERC MID SUM"),
                                    i("Vln", "family", "00_2MIX"), i("Vla", "family", "09_ORCH DRY")),
                         ["Sax", "Vlns II"])
        [mix, own] = rc.mark_unsure([i("Dima Voc Filtered", "family", "00_2MIX"), i("Piano", "family", "06_PIANO ALL")], [])
        self.assertIn("exported on its own", mix["unsure"])
        self.assertNotIn("unsure", own)

    def test_no_band_sections_no_complaint(self):
        i = {"track": "Kick", "kind": "family", "groups": ["13_BAND ALL"]}
        self.assertFalse(rc.matters(i, ["13_BAND ALL", STR]))
        self.assertTrue(rc.matters(i, ["13_BAND ALL", "13a_KIT DRY"]))

    def test_a_lost_track_is_offered_its_own_family(self):
        [f] = routing_fix.fixes_for([{"track": "Euphonium theme Take 1", "kind": "none", "groups": []}], {},
                                    [STR, "01a_WW DRY", "02c_BRS MID LONGS DRY"])
        self.assertEqual((f["target"], f["choices"]), (None, ["02c_BRS MID LONGS DRY"]))

    def test_an_old_channel_name_is_not_the_track(self):
        import folder_plan
        tracks = [track("PRIM Vln Sus", STR), track("PRIM Vln Sus (D)", PERC, disabled=True), track("Sax", PAD)]
        self.assertEqual(folder_plan.used_records(tracks, {"PRIM Vln Sus": [STR, PERC], "Sax": [PAD], "Sax ": [PAD]}),
                         {"PRIM Vln Sus": [STR], "Sax": [PAD]})
        self.assertEqual(folder_plan.used_records([track("PRIM Clarinet", None, disabled=True)], {"Prim Clarinet": [PERC]}), {})
        self.assertTrue(slips(track("PRIM Vln Sus", "15a_SAMPLING DRY"))["PRIM Vln Sus"]["unsure"])


class OpenTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        for obj, name, value in ((cr, "TEMPLATE_CACHE", self.root / "cache.json"), (rc, "ACCEPTED", self.root / "ok.json")):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        groups = bus(10, 14, STR) + bus(11, 14, PERC) + bus(300, 18, "Stereo Out")
        self.template = self.root / "t.cpr"
        self.template.write_bytes(groups + row("PRIM Vln Sus") + channel("PRIM Vln Sus", 10))
        self.bad = self.make("2m20 Our Own Church", groups + row("PRIM Vln Sus") + channel("PRIM Vln Sus", 11))
        self.good = self.make("2m21 Caring", groups + row("PRIM Vln Sus") + channel("PRIM Vln Sus", 10))

    def make(self, name, data):
        f = self.root / "33 Days" / name / f"{name}.cpr"
        f.parent.mkdir(parents=True)
        f.write_bytes(data)
        return f

    def test_the_whole_check(self):
        r = rc.run(self.bad, self.template)
        self.assertEqual([(i["track"], i["kind"]) for i in r["issues"]], [("PRIM Vln Sus", "stem")])
        self.assertEqual(r["fixes"][0]["target"], STR)
        self.assertEqual(rc.run(self.good, self.template)["issues"], [])
        json.dumps(r)

    def open(self, cpr):
        import folder_plan
        q = rc.QuietRouting(lambda s: None, lambda: self.template, runner=lambda c, t, b: rc.run(c, t),
                            store=self.root / "store")
        shown = []
        with cubase(cpr.stem, cpr), mock.patch.object(monitor, "quiet_routing", q), \
                mock.patch.object(folder_plan, "prepare"):
            self.assertTrue(monitor.cue_opened(cpr.stem, lambda c, r: shown.append((c, r))))
        return shown

    def test_only_a_cue_with_mistakes_shows_its_list(self):
        self.assertEqual(self.open(self.good), [])
        [(cpr, r)] = self.open(self.bad)
        self.assertEqual(cpr, self.bad)
        rc.accept(cpr, r["issues"])                  # Don't Warn Again
        self.assertEqual(self.open(self.bad), [])
        self.assertEqual(len(rc.run(self.bad, self.template)["issues"]), 1)

    def test_each_opening_is_seen_once(self):
        now, seen, answer = [set()], [], [True]
        w = rc.OpenCues(lambda s: None, lambda: now[0], lambda n: seen.append(n) or answer[0])
        for names in ({"a"}, {"a"}, {"a", "b"}, {"b"}, {"a", "b"}):
            now[0] = names
            w.tick()
        self.assertEqual(seen, ["a", "b", "a"])
        answer[0] = False                            # being saved: asked again, not for ever
        now[0] = {"c"}
        for _ in range(rc.OpenCues.TRIES + 5):
            w.tick()
        self.assertEqual(seen.count("c"), rc.OpenCues.TRIES)


if __name__ == "__main__":
    unittest.main()
