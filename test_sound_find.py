import json
import tempfile
import time
import unittest
from pathlib import Path

import sound_find as sf


def cue(i, film, number, title, tracks):
    return {"id": i, "project_id": film, "cue_number": number, "title": title, "tracks": tracks}


PAD = {"t": "Synth Pads", "iv": [[0, 10], [12, 20], [60, 65]]}
DATA = {
    "projects": [{"id": "h", "title": "Holiguards", "cubase_folder_name": "HG"},
                 {"id": "d", "title": "33 Days", "cubase_folder_name": None},
                 {"id": "l", "title": "Лёд", "cubase_folder_name": None}],
    "cues": [
        cue("d10", "d", "10m01", "Late", {"Propheeet": PAD}),
        cue("d9", "d", "9m60", "Early", {"Propheeet": PAD, "Propheeet Pad Mid 2": PAD}),
        cue("d1", "d", "1m13", "Meditating", {"PRIM Vln Sus": {"t": "Strings", "iv": [[0, 5]]},
                                              "Cello 1": {"t": "Cello Solo", "a": 1, "l": 1, "iv": []}}),
        cue("d2", "d", "1m14", "No Export", None),
        cue("h1", "h", "1m13", "Chase", {"Propheeet": PAD}),
        cue("l1", "l", "2m01", "Вода", {"Хор": {"t": "Choir", "iv": [[0, 5]]}}),
    ]}


def flat(found):
    return [(f["title"], t["track"], [r["cue"]["cue_number"] for r in t["rows"]])
            for f in found["films"] for t in f["tracks"]]


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.s = sf.Sounds(DATA)

    def test_open_film_first_closest_name_first_cues_in_order(self):
        found = self.s.search("PROPHEEET", "h")
        self.assertEqual(flat(found), [("Holiguards", "Propheeet", ["1m13"]),
                                       ("33 Days", "Propheeet", ["9m60", "10m01"]),
                                       ("33 Days", "Propheeet Pad Mid 2", ["9m60"])])
        self.assertEqual((found["tracks"], found["cues"], found["more"]), (3, 3, 0))
        self.assertEqual(self.s.search("propheeet", "d")["films"][0]["title"], "33 Days")

    def test_words_in_any_order_over_track_instrument_cue_and_film(self):
        self.assertEqual(flat(self.s.search("sus vln")), [("33 Days", "PRIM Vln Sus", ["1m13"])])
        self.assertEqual(flat(self.s.search("1m13 pads")), [("Holiguards", "Propheeet", ["1m13"])])
        self.assertEqual(flat(self.s.search("лед хор")), [("Лёд", "Хор", ["2m01"])])
        self.assertEqual(self.s.search("zither")["films"], [])
        self.assertEqual(self.s.search("  ")["films"], [])

    def test_a_long_list_is_cut_and_says_so(self):
        many = {"projects": DATA["projects"], "cues": [cue("x", "d", "1m01", "", {f"Pad {i}": PAD for i in range(100)})]}
        found = sf.Sounds(many).search("pad")
        self.assertEqual((len(flat(found)), found["tracks"], found["more"]), (80, 100, 20))

    def test_play_time_bridges_short_rests_and_audio_has_none(self):
        self.assertEqual(sf.play_secs(PAD["iv"]), 25)
        self.assertEqual(sf.clock(65.4), "1:05")
        self.assertTrue(self.s.search("cello")["films"][0]["tracks"][0]["rows"][0]["audio"])

    def test_which_film_and_cue_cubase_has_open(self):
        f = self.s.open_cue
        self.assertEqual(f("1m13 Chase", Path("/u/PROJECTS/HG/1m13 Chase/1m13 Chase.cpr")), ("h", "h1"))
        self.assertEqual(f("1m13 Meditating V2", Path("/u/PROJECTS/33 Days/1m13/x.cpr")), ("d", "d1"))
        self.assertEqual(f("1m13 Meditating V2"), ("d", "d1"))       # not saved yet: by its title
        self.assertEqual(f("1m13"), (None, None))                     # two films have a 1m13
        self.assertEqual(f("Sketch", Path("/u/PROJECTS/33 Days/Sketch.cpr")), ("d", None))
        self.assertEqual(f(None), (None, None))

    def test_the_selected_track_loses_its_copy_marks_only_when_nothing_has_them(self):
        q = self.s.query_for
        self.assertEqual(q("Propheeet Pad Mid 2"), "Propheeet Pad Mid 2")
        self.assertEqual(q("PRIM Vln Sus 7"), "PRIM Vln Sus")
        self.assertEqual(q("Cello 1 (D) (R)"), "Cello 1")
        self.assertEqual(q("Zither 2"), "Zither 2")                   # nowhere: its own name
        self.assertEqual(q("(D)"), "(D)")

    def test_coverage(self):
        self.assertEqual(self.s.coverage("d"), "33 Days: 3 of 4 cues searched")
        self.assertEqual(self.s.coverage(), "All films: 5 of 6 cues searched")

    def test_link(self):
        r = {"track": "Vln & Vla #1", "cue": DATA["cues"][2]}
        self.assertEqual(sf.link(r), "https://scoring.dmitryselipanov.com/#sounds?"
                                     "q=1m13%20Vln%20%26%20Vla%20%231&project=d")


class StoreTests(unittest.TestCase):
    def test_keeps_a_copy_and_uses_it_when_offline(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "sounds.json"
            a = sf.Store(get=lambda: DATA, cache=path)
            self.assertIsNone(a.load())
            self.assertTrue(a.stale())
            self.assertTrue(a.refresh())
            self.assertFalse(a.stale())

            def offline():
                raise OSError("no network")
            b = sf.Store(get=offline, cache=path)
            self.assertEqual(len(b.load().cues), 6)
            self.assertLess(time.time() - b.at, 5)
            self.assertFalse(b.refresh())
            self.assertEqual((b.error, len(b.sounds.cues), b.stale()), ("no network", 6, True))

    def test_an_error_answer_never_replaces_the_copy(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sounds.json"
            path.write_text(json.dumps({"at": 1, "data": DATA}))
            s = sf.Store(get=lambda: {"error": "boom"}, cache=path)
            s.load()
            self.assertFalse(s.refresh())
            self.assertEqual((s.error, len(s.sounds.cues)), ("boom", 6))
            self.assertEqual(json.loads(path.read_text())["at"], 1)

    def test_needs_the_secret(self):
        s = sf.Store(cache=Path("/nonexistent/x"), secret="")
        self.assertFalse(s.refresh())
        self.assertIn("DS_MONITOR_SECRET", s.error)


if __name__ == "__main__":
    unittest.main()
