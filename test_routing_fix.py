import unittest

from routing_fix import section_groups, suggest

GROUPS = ["12m_SYNTH PADS HIGH DRY", "12m_SYNTH PADS HIGH HALL", "12m_SYNTH PADS HIGH RVB",
          "12m_SYNTH PADS HIGH SUM", "12_SYNTH ALL", "13a_KIT DRY", "13c_GTR EL DRY", "13_BAND ALL",
          "06a_PIANO DRY", "06_PIANO ALL", "12a_SUB BOOMS", "00_2MIX"]
TEMPLATE = {"Gtr Dist Far": ["13c_GTR EL DRY"], "Piano Main": ["06a_PIANO DRY"],
            "Zebra": ["12m_SYNTH PADS HIGH DRY", "12k_SYNTH BASS DRY"]}


class SuggestTests(unittest.TestCase):
    def test_section_groups_only(self):
        self.assertEqual(section_groups(GROUPS), ["06a_PIANO DRY", "12a_SUB BOOMS", "12m_SYNTH PADS HIGH DRY",
                                                  "13a_KIT DRY", "13c_GTR EL DRY"])

    def test_into_a_sum_or_fx_goes_to_the_sections_dry(self):
        for g in ("12m_SYNTH PADS HIGH SUM", "12m_SYNTH PADS HIGH RVB", "12m_SYNTH PADS HIGH HALL"):
            s = suggest({"track": "Mid Atmo", "kind": "bus", "groups": [g]}, TEMPLATE, GROUPS)
            self.assertEqual((s["target"], s["now"]), ("12m_SYNTH PADS HIGH DRY", g))

    def test_stereo_out_follows_the_template(self):
        s = suggest({"track": "Piano Main", "kind": "none", "groups": [], "also": []}, TEMPLATE, GROUPS)
        self.assertEqual((s["now"], s["target"]), ("Stereo Out", "06a_PIANO DRY"))

    def test_stereo_out_unknown_name_is_a_pick(self):
        s = suggest({"track": "Vox demo", "kind": "none", "groups": [], "also": []}, TEMPLATE, GROUPS)
        self.assertIsNone(s["target"])
        self.assertIn("13a_KIT DRY", s["choices"])

    def test_family_bus_by_template_else_pick_within_the_family(self):
        s = suggest({"track": "Gtr Dist Far", "kind": "family", "groups": ["13_BAND ALL"]}, TEMPLATE, GROUPS)
        self.assertEqual(s["target"], "13c_GTR EL DRY")
        s = suggest({"track": "Rhodes", "kind": "family", "groups": ["13_BAND ALL"]}, TEMPLATE, GROUPS)
        self.assertEqual((s["target"], s["choices"]), (None, ["13a_KIT DRY", "13c_GTR EL DRY"]))

    def test_same_name_different_groups(self):
        s = suggest({"track": "Ride", "kind": "same", "groups": ["13_BAND ALL", "13a_KIT DRY"]}, TEMPLATE, GROUPS)
        self.assertEqual(s["target"], "13a_KIT DRY")
        s = suggest({"track": "Pad", "kind": "same", "groups": ["13a_KIT DRY", "06a_PIANO DRY"]}, TEMPLATE, GROUPS)
        self.assertEqual((s["target"], s["choices"]), (None, ["13a_KIT DRY", "06a_PIANO DRY"]))


GROUPS2 = GROUPS + ["12l_SYNTH PADS LOW DRY", "12l_SYNTH PADS LOW SUM", "12p_SYNTH ARPS LOW DRY",
                   "12q_SYNTH ARPS HIGH DRY", "12s_SYNTH FX DRY", "12k_SYNTH BASS DRY"]


class HistoryAndNameTests(unittest.TestCase):
    """4m42: Detuned Mid Pad, Mid Pad, Piano Distorted Randomness, Piano H910, Propheeet Pad
    Mid 2, SF Mandolin Grain all on Stereo Out, none of them template names."""

    def none(self, name):
        return {"track": name, "kind": "none", "groups": [], "also": []}

    def test_other_cues_decide_first(self):
        from collections import Counter
        history = {"Piano H910": Counter({"12s_SYNTH FX DRY": 3, "06a_PIANO DRY": 1}),
                   "Propheeet Pad Mid": Counter({"12m_SYNTH PADS HIGH DRY": 2})}
        s = suggest(self.none("Piano H910"), {}, GROUPS2, history)
        self.assertEqual((s["target"], s["why"]), ("12s_SYNTH FX DRY", "as in 3 other cues"))
        s = suggest(self.none("Propheeet Pad Mid 2"), {}, GROUPS2, history)     # numbered copy
        self.assertEqual(s["target"], "12m_SYNTH PADS HIGH DRY")

    def test_then_a_guess_from_the_name(self):
        s = suggest(self.none("Mid Pad"), {}, GROUPS2, {})
        self.assertEqual((s["target"], s["choices"]), ("12l_SYNTH PADS LOW DRY", ["12m_SYNTH PADS HIGH DRY"]))
        self.assertIn("guess", s["why"])
        self.assertEqual(suggest(self.none("High Pad"), {}, GROUPS2, {})["target"], "12m_SYNTH PADS HIGH DRY")
        self.assertEqual(suggest(self.none("Piano Distorted Randomness"), {}, GROUPS2, {})["target"], "06a_PIANO DRY")
        self.assertEqual(suggest(self.none("Serum Pulse"), {}, GROUPS2, {})["target"], "12p_SYNTH ARPS LOW DRY")
        self.assertIsNone(suggest(self.none("SF Mandolin Grain"), {}, GROUPS2, {})["target"])

    def test_history_from_exports(self):
        import json, tempfile
        from pathlib import Path
        from routing_fix import cue_history
        with tempfile.TemporaryDirectory() as d:
            film = Path(d)
            for cue, tracks in (("4m40 A", [("Mid Pad", "12l_SYNTH PADS LOW DRY")]),
                                ("4m41 B", [("Mid Pad", "12l_SYNTH PADS LOW DRY"), ("Kick", "12d_SYNTH KICKS SUM")]),
                                ("4m42 Sweet Sound", [("Mid Pad", "06a_PIANO DRY")])):
                (film / cue).mkdir()
                payload = json.dumps([{"name": n, "g": g, "parts": []} for n, g in tracks])
                (film / cue / f"{cue}.xml").write_text(
                    '<tracklist2 ds_slim="1"><ds_tracks><![CDATA[' + payload + ']]></ds_tracks></tracklist2>')
            h = cue_history(film / "4m42 Sweet Sound" / "4m42 Sweet Sound.cpr")
            self.assertEqual(dict(h["Mid Pad"]), {"12l_SYNTH PADS LOW DRY": 2})     # its own cue left out
            self.assertNotIn("Kick", h)                                            # a SUM isn't a destination


class FixesForTests(unittest.TestCase):
    def test_now_and_fixable(self):
        from routing_fix import fixes_for
        issues = [{"track": "Mid Atmo", "kind": "bus", "groups": ["12m_SYNTH PADS HIGH SUM"]},
                  {"track": "Piano Main", "kind": "none", "groups": [], "also": []},
                  {"track": "Ride", "kind": "same", "groups": ["13_BAND ALL", "13a_KIT DRY"]},
                  {"track": "Rhodes", "kind": "family", "groups": ["13_BAND ALL"]}]
        f = fixes_for(issues, TEMPLATE, GROUPS)
        self.assertEqual([(x["fixable"], x["now"], x["target"]) for x in f],
                         [(True, "12m_SYNTH PADS HIGH SUM", "12m_SYNTH PADS HIGH DRY"),
                          (True, ("Stereo Out", "No Bus"), "06a_PIANO DRY"),
                          (False, None, "13a_KIT DRY"),
                          (True, "13_BAND ALL", None)])
        self.assertEqual(f[3]["choices"], ["13a_KIT DRY", "13c_GTR EL DRY"])
        self.assertEqual(f[0]["menu"][0], "12m_SYNTH PADS HIGH DRY")          # the suggestion first
        self.assertEqual(sorted(f[0]["menu"]), sorted(set(f[0]["menu"])))



class AwayFixTests(unittest.TestCase):
    def test_suggests_the_template_group_back(self):
        from routing_fix import fixes_for
        issue = {"track": "CP Celeste", "kind": "away", "groups": ["01d_WW SHORTS DRY"],
                 "was": ["03h_LOW TUNED ORCH PERC DRY"]}
        f = fixes_for([issue], {"CP Celeste": ["03h_LOW TUNED ORCH PERC DRY"]},
                      ["01d_WW SHORTS DRY", "03h_LOW TUNED ORCH PERC DRY"])[0]
        self.assertEqual((f["target"], f["now"], f["fixable"]),
                         ("03h_LOW TUNED ORCH PERC DRY", "01d_WW SHORTS DRY", True))


if __name__ == "__main__":
    unittest.main()
