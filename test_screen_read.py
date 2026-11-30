import tempfile
import unittest
from pathlib import Path

import AppKit

from import_select import find_dialog, lines, match_key, read_image, to_pixels

NAMES = ["Flute 1 Legato", "D2 Cassa-BDrum", "SSS Vlns I Sus CS-Ord"]


def picture(path: Path):
    """A dark list of track names, roughly as a DAW dialog would draw it."""
    rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, 600, 200, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
    ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    AppKit.NSGraphicsContext.saveGraphicsState()
    AppKit.NSGraphicsContext.setCurrentContext_(ctx)
    AppKit.NSColor.colorWithWhite_alpha_(0.15, 1).set()
    AppKit.NSRectFill(AppKit.NSMakeRect(0, 0, 600, 200))
    attrs = {AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_(22),
             AppKit.NSForegroundColorAttributeName: AppKit.NSColor.colorWithWhite_alpha_(0.9, 1)}
    for i, name in enumerate(NAMES):
        AppKit.NSString.stringWithString_(name).drawAtPoint_withAttributes_((30, 140 - i * 50), attrs)
    AppKit.NSGraphicsContext.restoreGraphicsState()
    rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(
        str(path), True)


class OcrTests(unittest.TestCase):
    def test_finds_only_cubases_import_dialog(self):
        other = {"kCGWindowOwnerName": "Finder", "kCGWindowName": "Import Options"}
        main = {"kCGWindowOwnerName": "Cubase 15", "kCGWindowName": "3m37"}
        dialog = {"kCGWindowOwnerName": "Cubase 15", "kCGWindowName": "Import Options"}
        self.assertIs(find_dialog([other, main, dialog]), dialog)
        self.assertIsNone(find_dialog([other, main]))

    def test_boxes_turn_upside_down_into_pixels(self):
        self.assertEqual(to_pixels((0.1, 0.8, 0.5, 0.1), 1000, 500), (100, 50, 500, 50))

    def test_rows_top_to_bottom_left_to_right(self):
        found = [("b", 1, (300, 12, 10, 20)), ("c", 1, (0, 50, 10, 20)), ("a", 1, (0, 10, 10, 20))]
        self.assertEqual([[f[0] for f in r] for r in lines(found)], [["a", "b"], ["c"]])

    def test_reads_track_names_from_a_picture(self):
        with tempfile.TemporaryDirectory() as d:
            png = Path(d) / "list.png"
            picture(png)
            found, width, height = read_image(png)
        self.assertEqual((width, height), (600, 200))
        # exact characters aren't guaranteed ("Vlns" has been read as "VIns")
        self.assertEqual([match_key(r[0][0]) for r in lines(found)], [match_key(n) for n in NAMES])


if __name__ == "__main__":
    unittest.main()
