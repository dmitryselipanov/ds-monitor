import unittest

from sort_window import chosen_moves, groups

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


if __name__ == "__main__":
    unittest.main()
