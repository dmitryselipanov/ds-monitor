"""The export notice on the real AppKit views (Mac only), built hidden.
DS_SHOT=/some/folder saves a picture of it."""
import os
import unittest

try:
    import AppKit
    import export_notice as en
except ImportError:
    AppKit = None


@unittest.skipIf(AppKit is None, "needs AppKit")
class ExportNoticeTests(unittest.TestCase):
    def setUp(self):
        AppKit.NSApplication.sharedApplication()
        self.opened = []

    def show(self, name):
        return en.show(name, "Export finished: 20 stems and the mix", lambda: self.opened.append(name), visible=False)

    def test_nothing_opens_until_the_button_is_pressed(self):
        ctl = self.show("2m20 Our Own Church")
        self.assertEqual(str(ctl.title.stringValue()), "2m20 Our Own Church")
        self.assertEqual(self.opened, [])
        self.assertFalse(en._state["panel"].isVisible())
        ctl.button.performClick_(None)
        self.assertEqual(self.opened, ["2m20 Our Own Church"])
        self.assertIsNone(en._state["panel"])

    def test_dismiss_and_a_newer_export(self):
        self.show("2m20 Our Own Church")
        ctl = self.show("2m21 Caring")
        ctl.later.performClick_(None)
        self.assertEqual((self.opened, en._state["panel"]), ([], None))

    def test_text_fits(self):
        ctl = self.show("2m17 Welcome To The Cadillac")
        for v in (ctl.title, ctl.sub, ctl.button, ctl.later):
            self.assertLessEqual(v.cell().cellSize().width, v.frame().size.width + 1, str(v))
        v = en._state["panel"].contentView()
        rep = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
        v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), rep)
        if os.environ.get("DS_SHOT"):
            rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}) \
                .writeToFile_atomically_(os.path.join(os.environ["DS_SHOT"], "export-notice.png"), True)


if __name__ == "__main__":
    unittest.main()
