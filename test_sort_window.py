import unittest

from sort_window import chosen_moves, groups, subtitle, without

PAD, FX = ("SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"), ("SYNTHETICS & DESIGN", "SYNTH FX")
MOVES = [{"name": "Mid Pad", "dest": PAD, "why": "12l"}, {"name": "Noise", "dest": FX, "why": "12s"},
         {"name": "Gtr", "dest": None, "why": "no group output"},
         {"name": "Propheeet", "dest": PAD, "why": "12m"}, {"name": "Propheeet", "dest": PAD, "why": "12l"}]


class PanelModelTests(unittest.TestCase):
    def test_folders_in_order_and_the_rest_last(self):
        self.assertEqual(groups(MOVES), [(PAD, [0, 3, 4]), (FX, [1]), (None, [2])])

    def test_unticked_tracks_stay_in_the_plan_but_go_nowhere(self):
        out = chosen_moves(MOVES, {0, 4})
        self.assertEqual([m["name"] for m in out], [m["name"] for m in MOVES])  # still lines up
        self.assertEqual([m["dest"] for m in out], [PAD, None, None, None, PAD])
        self.assertEqual(out[3]["why"], "unticked")
        self.assertEqual(MOVES[3]["dest"], PAD)                                  # plan untouched

    def test_empty_tracks_only_under_everything(self):
        moves = [dict(m, data=i not in (1, 2, 3)) for i, m in enumerate(MOVES)]
        self.assertEqual(groups(moves, everything=False), [(PAD, [0, 4])])
        self.assertEqual(groups(moves, everything=True), groups(MOVES))
        self.assertEqual(chosen_moves(moves, {0, 4})[3]["dest"], None)     # empty: stays, still in line

    def test_subtitle_says_when_only_empty_tracks_are_left(self):
        empty = [dict(m, data=False) for m in MOVES]
        self.assertIn("4 unused under Everything", subtitle(empty, False))
        self.assertIn("untick", subtitle(empty, True))
        self.assertIn("no loose tracks", subtitle([], False))

    def test_subtitle_after_a_sort(self):
        self.assertEqual(subtitle([], False, done=6), "everything is sorted")
        self.assertIn("no more tracks in use", subtitle([dict(MOVES[0], data=False)], False, done=6))

    def test_moved_tracks_leave_the_list(self):
        left, off = without(MOVES, off={3}, moved={0, 1})
        self.assertEqual([m["name"] for m in left], ["Gtr", "Propheeet", "Propheeet"])
        self.assertEqual(off, {1})


if __name__ == "__main__":
    unittest.main()
