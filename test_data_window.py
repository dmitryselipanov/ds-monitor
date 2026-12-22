"""The Tracks with Data panel's search box, on the real AppKit views (Mac only). The panel is
built hidden. DS_SHOT=/some/folder saves pictures of it."""
import os
import unittest
from pathlib import Path
from unittest import mock

try:
    import AppKit
    import data_window as dw
except ImportError:
    AppKit = None

ROWS = [("PRIM Flute", "Woodwinds"), ("PRIM Sax", "Woodwinds"), ("Piano Gongs", "Harp & Piano"),
        ("PRIM Vln Trem", "Strings"), ("PRIM Vln Sus", "Strings"), ("Padness", "Synthetics & Design")]


def row(name, family, muted=False):
    return {"name": name, "group": "", "family": family, "audio": 0, "midi": 1, "notes": 4,
            "muted": muted, "nth": 0, "of": 1, "same_name": 1}


@unittest.skipIf(AppKit is None, "needs AppKit")
class SearchBoxTests(unittest.TestCase):
    def setUp(self):
        AppKit.NSApplication.sharedApplication()
        rep = {"project": "4m42 Sweet Sound", "export": Path("x.xml"), "total": 9, "stale": True,
               "note": "Saved after this export: export again for an up-to-date list.",
               "rows": [row(*r) for r in ROWS], "muted": [row("Vln Old", "Strings", True)]}
        # the saved window position is the user's: don't touch it
        with mock.patch.object(dw, "_warm_up"), mock.patch.object(dw, "FRAME_NAME", ""):
            self.panel = dw.show(Path("x.cpr"), activate=False, rep=rep, visible=False)
        self.ctl = dw._open[-1][1]

    def tearDown(self):
        self.panel.close()

    def type(self, text):
        self.ctl.search.setStringValue_(text)
        self.ctl.controlTextDidChange_(None)

    def shown(self):
        return [str(l.stringValue()) for l in self.ctl.labels if not l.isHidden()]

    def status(self):
        return str(self.ctl.status.stringValue())

    def shot(self, name):
        if os.environ.get("DS_SHOT"):
            v = self.panel.contentView()
            rep = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
            v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), rep)
            rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}) \
                .writeToFile_atomically_(os.path.join(os.environ["DS_SHOT"], name + ".png"), True)

    def test_typing_shows_only_the_matches_and_clearing_shows_all(self):
        everything, height = self.shown(), self.ctl.view.frame().size.height
        self.shot("all")
        self.type("vln")
        self.assertEqual(self.shown(), ["PRIM Vln Trem", "PRIM Vln Sus", "Vln Old"])
        self.assertEqual(len(self.ctl.heads), 2)                    # Strings and Muted
        self.assertEqual(self.status(), "3 of 7 tracks")
        self.assertLess(self.ctl.view.frame().size.height, height)
        self.shot("vln")
        self.type("")
        self.assertEqual((self.shown(), self.ctl.view.frame().size.height), (everything, height))
        self.assertEqual(self.status(), "6 tracks playing  ·  1 muted")

    def test_a_click_ticks_the_track_under_it_and_hidden_ticks_stay(self):
        self.ctl.mouse_down(self.ctl.tops[0] + 5, False)            # PRIM Flute
        self.type("sus vln")
        self.ctl.mouse_down(self.ctl.tops[0] + 5, False)
        self.assertEqual(self.ctl.chosen(), ["PRIM Flute", "PRIM Vln Sus"])
        self.assertEqual(self.status(), "1 of 7 tracks · 1 ticked hidden")
        self.assertEqual(str(self.ctl.button.title()), "Select 2 in Cubase")
        self.shot("ticked")

    def test_tick_selects_a_named_track_and_one_the_list_lacks(self):
        self.type("flute")
        with mock.patch.object(self.ctl, "select_names") as go:
            self.ctl.tick(["PRIM Flute", "Not Listed"])
        self.assertEqual(self.ctl.chosen(), ["PRIM Flute"])
        go.assert_called_once_with(["PRIM Flute", "Not Listed"])

    def test_down_or_return_goes_to_the_first_match(self):
        self.type("pad")
        self.assertTrue(self.ctl.control_textView_doCommandBySelector_(None, None, "insertNewline:"))
        self.assertEqual(self.panel.firstResponder(), self.ctl.view)
        self.ctl.key_down(dw.KEY_SPACE, False, False, 5)
        self.assertEqual(self.ctl.chosen(), ["Padness"])

    def test_nothing_found(self):
        self.type("zither")
        self.assertEqual((self.shown(), self.status()), ([], "No track with that name"))
        self.ctl.mouse_down(10, False)
        self.assertEqual(self.ctl.chosen(), [])

    def test_command_keys_in_the_box(self):
        def key(code):
            return AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                AppKit.NSEventTypeKeyDown, (0, 0), 1 << 20, 0, self.panel.windowNumber(), None,
                "", "", False, code)
        self.assertTrue(self.panel.performKeyEquivalent_(key(dw.KEY_F)))
        editor = self.ctl.search.currentEditor()
        self.assertIsNotNone(editor)
        editor.insertText_("vln")                                   # as typed: the delegate hears it
        self.assertEqual(len(self.shown()), 3)
        self.assertTrue(self.panel.performKeyEquivalent_(key(dw.KEY_A)))
        self.assertEqual(editor.selectedRange().length, 3)
        self.assertEqual(self.ctl.chosen(), [])                     # ⌘A was the box's, not the list's

    def test_a_track_not_found_in_cubase_comes_back_into_view(self):
        self.ctl.mouse_down(self.ctl.tops[0] + 5, False)
        self.type("vln")
        import front
        with mock.patch.object(front, "end_run"):
            self.ctl.finished({"done": [], "skipped": [("PRIM Flute", "not found")], "stopped": ""})
        self.assertIn("PRIM Flute", self.shown())
        self.assertEqual(self.status(), "0 selected · 1 not (orange)")


if __name__ == "__main__":
    unittest.main()
