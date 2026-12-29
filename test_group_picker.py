"""The Routing tab's group picker: its search, and (Mac only) the list and the rows. Nothing is
shown on screen. DS_SHOT=/some/folder saves pictures."""
import os
import unittest
from unittest import mock

from group_search import matches, offered, shorten

PADS_LOW, PADS_HIGH, HALL = "12l_SYNTH PADS LOW DRY", "12m_SYNTH PADS HIGH DRY", "07b_STR HIGH LONGS HALL"
STR = "07b_STR HIGH LONGS DRY"
MENU = [STR, PADS_LOW, PADS_HIGH]
CHANNELS = ["Gtr Ac", HALL, "09_ORCH DRY"] + MENU


class SearchTests(unittest.TestCase):
    def test_words_in_any_order_and_place(self):
        names = offered(MENU, CHANNELS)
        for query, want in {"pads low": [PADS_LOW], "low pad": [PADS_LOW], "12M": [PADS_HIGH], "str hall": [HALL],
                            "07b_str": [STR, HALL], "tr ac": ["Gtr Ac"], "nothing": []}.items():
            self.assertEqual(matches(names, query), want, query)
        self.assertEqual(matches(names, "  "), names)

    def test_word_starts_come_first(self):
        self.assertEqual(matches(["02_BASSTRO", "07_STR ALL"], "str"), ["07_STR ALL", "02_BASSTRO"])

    def test_the_likely_ones_then_every_other_channel(self):
        self.assertEqual(offered(MENU, CHANNELS), MENU + [HALL, "09_ORCH DRY", "Gtr Ac"])

    def test_long_names_keep_their_ending(self):
        self.assertEqual(shorten("07_STR ALL", 20, len), "07_STR ALL")
        cut = {shorten(f"07h_STR CHAMBER HIGH LONGS {e}", 20, len) for e in ("DRY", "HALL", "ROOM")}
        self.assertEqual(len(cut), 3)
        self.assertTrue(all(len(c) <= 20 and c.startswith("07h_STR") for c in cut), cut)


try:
    import AppKit
    import group_picker as gp
    import organise_window as ow
    import routing_window as rw
except ImportError:
    AppKit = None


def shot(view, name):
    if os.environ.get("DS_SHOT"):
        rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
        view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)
        rep.representationUsingType_properties_(4, {}).writeToFile_atomically_(
            os.path.join(os.environ["DS_SHOT"], name), True)


@unittest.skipIf(AppKit is None, "needs AppKit")
class PickerTests(unittest.TestCase):
    def setUp(self):
        AppKit.NSApplication.sharedApplication()
        for p in (mock.patch.object(ow, "front"), mock.patch.object(ow, "FRAME_NAME", "")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(ow.close)
        issues = [{"track": t, "kind": "none", "groups": []} for t in ("Vln", "Thing")]
        fixes = [{"track": "Vln", "kind": "none", "target": STR, "choices": [], "menu": MENU, "why": "", "now": None, "fixable": True},
                 {"track": "Thing", "kind": "none", "target": None, "choices": MENU, "menu": MENU, "why": "", "now": None, "fixable": True}]
        rw.show("2m20 Our Own Church", issues, fixes=fixes, channels=CHANNELS)
        self.ctl = rw._open[0][1]

    def type(self, c, text):
        c.search.setStringValue_(text)
        c.controlTextDidChange_(None)

    def test_opens_at_the_suggestion_and_return_keeps_it(self):
        c = self.ctl.items[0]["menu"].controller()
        self.assertEqual((c.shown[c.at], c.shown), (STR, MENU + [HALL, "09_ORCH DRY", "Gtr Ac"]))
        shot(c.root, "picker.png")
        self.assertTrue(c.control_textView_doCommandBySelector_(None, None, "insertNewline:"))
        self.assertEqual(self.ctl.chosen(), [{"track": "Vln", "target": STR, "now": None}])

    def test_typing_moving_and_choosing_ticks_the_row(self):
        c = self.ctl.items[1]["menu"].controller()
        self.type(c, "pads")
        shot(c.root, "picker-pads.png")
        self.assertEqual(c.shown, [PADS_LOW, PADS_HIGH])
        c.control_textView_doCommandBySelector_(None, None, "moveDown:")
        c.control_textView_doCommandBySelector_(None, None, "insertNewline:")
        self.assertEqual([f["target"] for f in self.ctl.chosen()], [STR, PADS_HIGH])
        shot(ow._state["bg"], "rows.png")
        self.assertEqual(str(self.ctl.button.title()), "Fix 2 Outputs")

    def test_the_boxs_late_action_keeps_the_place(self):
        c = self.ctl.items[1]["menu"].controller()
        self.type(c, "pads")
        c.move(1)
        c.searched_(None)                              # sent about 0.2 s after the last letter
        self.assertEqual(c.shown[c.at], PADS_HIGH)
        c.search.setStringValue_("")                   # the × button
        c.searched_(None)
        self.assertEqual(len(c.shown), 6)

    def test_the_tooltip_has_the_whole_name(self):
        b = self.ctl.items[1]["menu"]
        b.chose(HALL)
        self.assertIn(HALL, str(b.toolTip()))
        b.chose("07h_STR CHAMBER HIGH LONGS HALL")
        shot(ow._state["bg"], "long-name.png")
        self.assertTrue(str(b.cell().menuItem().title()).endswith("LONGS HALL"))
        self.assertEqual(str(b.titleOfSelectedItem()), "07h_STR CHAMBER HIGH LONGS HALL")

    def test_a_click_chooses_an_fx_channel_not_in_the_menu(self):
        c = self.ctl.items[0]["menu"].controller()
        self.type(c, "hall")
        c.click(5)
        self.assertEqual(self.ctl.chosen()[0]["target"], HALL)

    def test_nothing_found_and_esc_change_nothing(self):
        c = self.ctl.items[0]["menu"].controller()
        self.type(c, "zzz")
        shot(c.root, "picker-none.png")
        c.control_textView_doCommandBySelector_(None, None, "insertNewline:")
        c.control_textView_doCommandBySelector_(None, None, "cancelOperation:")
        self.assertEqual(self.ctl.chosen()[0]["target"], STR)

    def test_one_group_for_the_ticked_rows(self):
        self.ctl.picker.on = [True, True]
        self.ctl.set_ticked(HALL)
        self.assertEqual([f["target"] for f in self.ctl.chosen()], [HALL, HALL])


if __name__ == "__main__":
    unittest.main()
