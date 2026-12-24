"""The Find a Sound window on the real AppKit views (Mac only), built hidden.
DS_SHOT=/some/folder saves pictures of it."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sound_find
from test_sound_find import DATA

try:
    import AppKit
    import sound_window as sw
except ImportError:
    AppKit = None


@unittest.skipIf(AppKit is None, "needs AppKit")
class SoundWindowTests(unittest.TestCase):
    def setUp(self):
        AppKit.NSApplication.sharedApplication()
        self.dir = tempfile.TemporaryDirectory()
        self.store = sound_find.Store(get=lambda: DATA, cache=Path(self.dir.name) / "s.json")
        self.store.refresh()
        sw._state.update(panel=None, ctl=None)
        for p in (mock.patch.object(sw, "store", self.store), mock.patch.object(sw, "FRAME_NAME", "")):
            p.start()
            self.addCleanup(p.stop)
        self.ctl = sw.show("1m13 Chase", Path("/x/HG/1m13 Chase.cpr"), visible=False)

    def tearDown(self):
        self.ctl.panel.close()
        self.dir.cleanup()

    def type(self, text):
        self.ctl.search.setStringValue_(text)
        self.ctl.controlTextDidChange_(None)

    def key(self, selector):
        return self.ctl.control_textView_doCommandBySelector_(None, None, selector)

    def shot(self, name):
        v = self.ctl.panel.contentView()
        rep = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
        v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), rep)       # also runs drawRect_
        if os.environ.get("DS_SHOT"):
            rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}) \
                .writeToFile_atomically_(os.path.join(os.environ["DS_SHOT"], name + ".png"), True)

    def test_typing_lists_tracks_with_their_cues_open_film_first(self):
        self.assertEqual(self.ctl.items, [])
        self.shot("empty")
        self.type("propheeet")
        self.assertEqual([k for k, _ in self.ctl.items],
                         ["film", "track", "cue", "film", "track", "cue", "cue", "track", "cue"])
        self.assertEqual(self.ctl.items[0][1]["title"], "Holiguards")
        self.assertEqual(str(self.ctl.status.stringValue()), "3 tracks in 3 cues")
        self.assertEqual(str(self.ctl.foot.stringValue()), "Holiguards: 1 of 1 cues searched")
        self.shot("found")
        self.type("zither")
        self.assertEqual(str(self.ctl.status.stringValue()), "Not in any cue searched")
        self.shot("none")

    def test_import_takes_the_chosen_cue_but_not_the_open_one(self):
        self.assertTrue(self.ctl.importer.isHidden())
        self.type("propheeet")
        with mock.patch.object(sw, "on_import") as go:
            self.assertFalse(self.ctl.importer.isEnabled())           # 1m13 is open now
            self.ctl.import_chosen()
            go.assert_not_called()
            self.key("moveDown:")
            self.assertTrue(self.ctl.importer.isEnabled())
            self.shot("import")
            event = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                AppKit.NSEventTypeKeyDown, (0, 0), 1 << 20, 0, self.ctl.panel.windowNumber(), None, "\r", "\r", False, 36)
            self.assertTrue(self.ctl.search.performKeyEquivalent_(event))
        row = go.call_args[0][0]
        self.assertEqual((row["track"], row["cue"]["id"]), ("Propheeet", "d9"))

    def test_keys_choose_a_cue_and_return_opens_it(self):
        self.type("propheeet")
        self.assertEqual(self.ctl.row()["cue"]["id"], "h1")
        self.key("moveDown:")
        self.key("moveDown:")
        self.assertEqual(self.ctl.row()["cue"]["id"], "d10")          # skips headings
        self.key("pageDown:")
        self.assertEqual(self.ctl.row()["track"], "Propheeet Pad Mid 2")
        self.key("moveUp:")
        with mock.patch.object(sw, "NSWorkspace") as ws:
            self.assertTrue(self.key("insertNewline:"))
        url = ws.sharedWorkspace().openURL_.call_args[0][0]
        self.assertEqual(str(url.absoluteString()),
                         "https://scoring.dmitryselipanov.com/#sounds?q=10m01%20Propheeet&project=d")
        self.assertFalse(self.key("moveLeft:"))                       # the box's own

    def test_clicks(self):
        self.type("propheeet")
        self.ctl.click(self.ctl.tops[5] + 3, False)
        self.assertEqual(self.ctl.row()["cue"]["id"], "d9")
        self.ctl.click(self.ctl.tops[3] + 3, False)                   # a heading: nothing
        self.assertEqual(self.ctl.row()["cue"]["id"], "d9")

    def test_new_data_keeps_the_chosen_cue_and_errors_show(self):
        self.type("propheeet")
        self.key("moveDown:")
        self.store.error = "no network"
        self.ctl.update(True)
        self.assertEqual(self.ctl.row()["cue"]["id"], "d9")
        self.assertIn("couldn't refresh: no network", str(self.ctl.foot.stringValue()))
        self.shot("offline")

    def test_opens_with_the_track_selected_in_cubase(self):
        text = lambda: str(self.ctl.search.stringValue())
        sw.show(track="PRIM Vln Sus 7", visible=False)
        self.assertEqual(text(), "PRIM Vln Sus")
        self.assertEqual(self.ctl.row()["cue"]["id"], "d1")
        self.type("cello")
        sw.show(track="PRIM Vln Sus 7", visible=False)                # same selection: last search
        self.assertEqual(text(), "cello")
        sw.show(track="Propheeet", visible=False)
        self.assertEqual(text(), "Propheeet")
        sw.show(visible=False)
        self.assertEqual(text(), "Propheeet")

    def test_a_click_outside_closes_it(self):
        with mock.patch.object(sw, "NSEvent") as ev:
            self.ctl.watch_clicks()
            self.ctl.watch_clicks()                                   # opened again: one watcher
            add = ev.addGlobalMonitorForEventsMatchingMask_handler_
            self.assertEqual(add.call_count, 1)
            self.ctl.panel.orderFrontRegardless()
            add.call_args[0][1](None)
            self.assertFalse(self.ctl.panel.isVisible())
            ev.removeMonitor_.assert_called_once()
            self.assertIsNone(self.ctl.outside)

    def test_nothing_loaded_yet(self):
        self.store.sounds, self.store.error = None, "timed out"
        self.ctl.update()
        self.assertEqual(str(self.ctl.status.stringValue()), "Couldn't load the sounds")
        self.key("moveDown:")
        self.key("insertNewline:")


if __name__ == "__main__":
    unittest.main()
