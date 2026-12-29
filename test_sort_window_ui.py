"""The Sort tab's In use | Everything switch, on the real AppKit views (Mac only). The panel
is never shown. DS_SHOT=/some/folder saves pictures of it."""
import os
import unittest
from pathlib import Path
from unittest import mock

try:
    import AppKit
    import organise_window as ow
    import sort_window as sw
except ImportError:
    AppKit = None

PAD, STR = ("SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"), ("STRINGS",)


def move(name, dest, group, data=True, src=None):
    return {"name": name, "dest": dest, "group": group, "why": group or "Stereo Out", "src": src, "data": data}


MOVES = [move("Propheeet Pad Low", PAD, "12l_SYNTH PADS LOW DRY"),
         move("Low Pad", PAD, "12l_SYNTH PADS LOW DRY", data=False),
         move("Cello", STR, "07b_STR LOW DRY"),
         move("Shimmer", PAD, "12m_SYNTH PADS HIGH DRY", data=False),
         move("Gtr", None, None)]
for i, m in enumerate(MOVES):
    m["at"] = i


@unittest.skipIf(AppKit is None, "needs AppKit")
class SwitchTests(unittest.TestCase):
    def setUp(self):
        AppKit.NSApplication.sharedApplication()
        for p in (mock.patch.object(ow, "front"), mock.patch.object(ow, "FRAME_NAME", ""),
                  mock.patch.object(sw, "callAfter", lambda f, *a: f(*a))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(ow.close)
        self.addCleanup(sw._done.clear)
        sw.show(Path("4m43 Rescue V1.1.cpr"), MOVES)

    @property
    def ctl(self):
        return sw._open[0][1]

    def names(self):
        return [str(l.stringValue()) for l in self.ctl.labels]

    def switch(self, side):
        self.ctl.show.setSelectedSegment_(side)
        self.ctl.switchTracks_(self.ctl.show)

    def shot(self, name):
        if os.environ.get("DS_SHOT"):
            v = ow._state["bg"]
            rep = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
            v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), rep)
            rep.representationUsingType_properties_(4, {}).writeToFile_atomically_(
                os.path.join(os.environ["DS_SHOT"], name), True)

    def test_opens_on_tracks_in_use(self):
        self.shot("in-use.png")
        self.assertEqual(self.names(), ["Propheeet Pad Low", "Cello"])
        self.assertEqual(str(self.ctl.button.title()), "Sort 2")
        self.assertEqual(str(ow._state["seg"].labelForSegment_(1)), "Sort  2")

    def test_everything_and_back_keeps_the_ticks(self):
        self.ctl.picker.press(1)                       # Cello stays
        self.switch(1)
        self.shot("everything.png")
        self.assertEqual(self.names(), ["Propheeet Pad Low", "Low Pad", "Shimmer", "Cello"])
        self.assertEqual(self.ctl.picker.on, [True, True, True, False])
        self.switch(0)
        self.assertEqual(self.ctl.picker.on, [True, False])

    def test_sorted_tracks_leave_the_list_until_the_next_save(self):
        self.ctl.finished({"moved": ["Propheeet Pad Low"], "left": [("Cello", "still outside")],
                           "stopped": "", "secs": 35})
        self.shot("sorted-one-left.png")
        self.assertEqual(self.names(), ["Cello"])
        self.assertIn("Moved 1 in 35 s", str(self.ctl.status.stringValue()))
        self.ctl.finished({"moved": ["Cello"], "left": [], "stopped": "", "secs": 5})
        self.shot("sorted.png")
        self.assertEqual(self.names(), [])
        self.assertFalse(self.ctl.button.isEnabled())
        self.assertIn(sw.UNSAVED, str(self.ctl.status.stringValue()))
        with mock.patch("folder_plan.plan_for", return_value=MOVES), \
                mock.patch("folder_sort.open_project_name", return_value=None):
            self.ctl._rescan()                         # the same save read again: not offered twice
        self.assertEqual(self.names(), [])
        self.assertIn("2 sorted since the last save", str(self.ctl.status.stringValue()))
        with mock.patch.object(Path, "stat", return_value=mock.Mock(st_mtime_ns=5, st_mtime=0)):
            sw.show(Path("4m43 Rescue V1.1.cpr"), MOVES)      # saved since: what the file says
        self.assertEqual(self.names(), ["Propheeet Pad Low", "Cello"])

    def test_rescan_follows_the_project_open_in_cubase(self):
        other = Path("2m20 Our Own Church.cpr")
        with mock.patch("folder_sort.open_project_name", return_value=other.stem), \
                mock.patch("folder_sort.find_cpr", return_value=other), \
                mock.patch("folder_plan.plan_for", return_value=MOVES[:1]):
            self.ctl._rescan()
        self.assertEqual(self.ctl.cpr, other)
        self.assertEqual(self.names(), ["Propheeet Pad Low"])

    def test_routing_switch(self):
        import routing_window as rw
        issue = lambda n: {"track": n, "kind": "none", "groups": [], "also": []}
        used, idle = issue("Piano Hit"), issue("Detuned Mid Pad")
        with mock.patch.object(rw, "callAfter", lambda f, *a: f(*a)):
            rw.show("1m09 Behind The Glass V1.1", [used], fixes=None, every=([idle, used], None))
            self.shot("routing-in-use.png")
            self.assertEqual(str(ow._state["seg"].labelForSegment_(0)), "Routing  1")
            rw._open[0][1].flip(True)
            self.shot("routing-everything.png")
            self.assertEqual(rw._open[0][1].n_issues, 2)
            rw._open[0][1].flip(False)
            self.assertEqual(rw._open[0][1].n_issues, 1)


if __name__ == "__main__":
    unittest.main()
