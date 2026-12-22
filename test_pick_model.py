import unittest

from pick_model import Picker, SearchPicker, matches


def ticks(p):
    return "".join("x" if on else "." for on in p.on)


class PickerTests(unittest.TestCase):
    def test_click_flips_one_row_and_keeps_the_others(self):
        p = Picker(5)
        p.press(1)
        p.press(3)
        self.assertEqual(ticks(p), ".x.x.")
        p.press(1)
        self.assertEqual(ticks(p), "...x.")

    def test_drag_ticks_and_dragging_back_restores(self):
        p = Picker(6)
        p.press(5)
        p.press(1)
        p.drag(4)
        self.assertEqual(ticks(p), ".xxxxx")
        p.drag(2)
        self.assertEqual(ticks(p), ".xx..x")
        p.drag(0)
        self.assertEqual(ticks(p), "xx...x")

    def test_drag_from_a_ticked_row_unticks(self):
        p = Picker(5)
        p.set_all(True)
        p.press(1)
        p.drag(3)
        self.assertEqual(ticks(p), "x...x")

    def test_shift_click_extends_from_the_last_flip(self):
        p = Picker(6)
        p.press(1)
        p.press(4, shift=True)
        self.assertEqual(ticks(p), ".xxxx.")
        p.press(2, shift=True)
        self.assertEqual(ticks(p), ".xx...")

    def test_arrows_space_and_shift_arrows(self):
        p = Picker(6)
        p.move(1)                       # first key: the top row
        p.move(1)
        self.assertEqual((p.cursor, ticks(p)), (1, "......"))
        p.move(1, shift=True)
        p.move(1, shift=True)
        self.assertEqual(ticks(p), ".xxx..")
        p.move(-1, shift=True)
        self.assertEqual(ticks(p), ".xx...")
        p.move(100)
        p.toggle()
        self.assertEqual(ticks(p), ".xx..x")
        p.toggle()
        self.assertEqual(ticks(p), ".xx...")

    def test_shift_arrows_after_unticking_keep_unticking(self):
        p = Picker(4)
        p.set_all(True)
        p.press(0)
        p.move(1, shift=True)
        self.assertEqual(ticks(p), "..xx")

    def test_section_and_empty_list(self):
        p = Picker(4)
        p.section(1, 3)
        self.assertEqual(ticks(p), ".xx.")
        p.section(1, 3)
        self.assertEqual(ticks(p), "....")
        empty = Picker(0)
        empty.move(1)
        empty.toggle()
        self.assertEqual(empty.on, [])


class SearchTests(unittest.TestCase):
    NAMES = ["PRIM Flute", "PRIM Vln Trem", "PRIM Vln Sus", "Piano Gongs", "VII Str Sustains"]

    def test_every_word_in_any_order_without_capitals(self):
        self.assertTrue(matches("PRIM Vln Sus", "sus vln"))
        self.assertTrue(matches("PRIM Vln Sus", "  "))
        self.assertTrue(matches("Огненный Pad", "огн"))
        self.assertFalse(matches("PRIM Vln Sus", "vln trem"))

    def test_hidden_rows_keep_their_ticks(self):
        p = SearchPicker(self.NAMES)
        p.press(0)
        p.search("vln")
        self.assertEqual((p.shown, p.on), ([1, 2], [False, False]))
        p.press(1)
        self.assertEqual(p.ticks(), [True, False, True, False, False])
        self.assertEqual(p.hidden_ticks(), 1)
        p.search("")
        self.assertEqual(ticks(p), "x.x..")
        self.assertEqual(p.hidden_ticks(), 0)

    def test_select_all_and_ranges_only_reach_the_rows_shown(self):
        p = SearchPicker(self.NAMES)
        p.search("sus")
        p.set_all(True)
        self.assertEqual(p.ticks(), [False, False, True, False, True])
        p.set_all(False)
        p.press(0)
        p.drag(1)
        self.assertEqual(p.ticks(), [False, False, True, False, True])

    def test_nothing_found(self):
        p = SearchPicker(self.NAMES)
        p.press(3)
        p.search("zither")
        p.move(1)
        p.toggle()
        self.assertEqual((p.shown, p.hidden_ticks()), ([], 1))
        p.search("")
        self.assertEqual(ticks(p), "...x.")


if __name__ == "__main__":
    unittest.main()
