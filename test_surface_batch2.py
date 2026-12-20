"""Second batch of surface controls: menu button, snapshots, CC targets on faders and XY pads,
multi-finger pad gestures. In-process against the stand-in Eclectic."""

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from surface import actions, mock_eclectic, pages as P, server as S, snapshots as Snaps
from surface.eclectic import Eclectic
from surface.learn import Learned

KEY = "d" * 24
ECL = lambda call, **args: {"type": "eclectic", "call": call, "args": args}


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


PAGE = {"match": {"app": "Eclectic"}, "items": [
    {"type": "fader", "label": "Vol", "min": 0, "max": 1,
     "value": ECL("set_track_volume", track_handle="$track", value="$value")},              # b2:0
    {"type": "fader", "label": "Expr", "cc": 11},                                              # b2:1
    {"type": "xy", "label": "XY", "x": {"cc": 21}, "y": {"cc": [1, 11]}},                     # b2:2
    {"type": "menu", "label": "Mute", "options": [
        {"label": "On", "action": ECL("set_track_mute", track_handle="$track", muted=True)},
        {"label": "Off", "action": ECL("set_track_mute", track_handle="$track", muted=False)}]},  # b2:3
    {"type": "toggle", "label": "Solo", "on": ECL("set_track_solo", track_handle="$track", soloed=True),
     "off": ECL("set_track_solo", track_handle="$track", soloed=False)},                       # b2:4
    {"type": "multi", "label": "Art", "options": [
        {"label": "Long", "action": ECL("set_playback_articulation", track_handle="$track", name="Long")},
        {"label": "Spic", "action": ECL("set_playback_articulation", track_handle="$track", name="Spiccato")}]},  # b2:5
    {"type": "snapshots", "label": "Snaps", "slots": 4},                                      # b2:6
    {"block": "eclectic.cc"},
]}


class TestFormat(unittest.TestCase):
    def ok(self, item):
        return P.parse_page({"match": {"app": "X"}, "items": [item]}, "t")["items"][0]

    def bad(self, item):
        with self.assertRaises(P.PageError):
            self.ok(item)

    def test_menu(self):
        opt = {"label": "a", "action": {"type": "keys", "keys": "a"}}
        self.assertEqual(self.ok({"type": "menu", "options": [opt]})["mode"], "tap")
        self.assertEqual(self.ok({"type": "menu", "mode": "hold", "options": [opt]})["mode"], "hold")
        self.bad({"type": "menu", "options": [opt] * 11})
        self.bad({"type": "menu", "mode": "swipe", "options": [opt]})
        self.bad({"type": "menu", "options": []})
        pub = P.public({"id": "t", "name": "t", "columns": 4, "items": [self.ok({"type": "menu", "options": [opt]})]})
        self.assertEqual(pub["items"][0]["options"], ["a"])

    def test_snapshots(self):
        self.assertEqual(self.ok({"type": "snapshots"})["slots"], 4)
        for n in (1, 9, "4", True):
            self.bad({"type": "snapshots", "slots": n})

    def test_cc_axes(self):
        f = self.ok({"type": "fader", "cc": 1})
        self.assertEqual((f["min"], f["max"], f["cc"]), (0, 127, [1]))
        self.assertEqual(self.ok({"type": "knob", "cc": [1, 11], "min": -1, "max": 1})["cc"], [1, 11])
        for cc in (128, -1, [], list(range(17)), "1", [1.5], True):
            self.bad({"type": "fader", "cc": cc})
        xy = self.ok({"type": "xy", "x": {"cc": 21}, "y": {"cc": [1, 11]}, "spring": True})
        self.assertTrue(xy["spring"])
        pub = P.public({"id": "t", "name": "t", "columns": 4, "items": [xy]})["items"][0]
        self.assertEqual(pub["x"], {"min": 0, "max": 127, "cc": [21]})

    def test_gestures(self):
        k = {"type": "keys", "keys": "a"}
        pad = self.ok({"type": "pad", "double": k, "left2": k, "tap3": k})
        pub = P.public({"id": "t", "name": "t", "columns": 4, "items": [pad]})["items"][0]
        self.assertEqual(pub["dirs"], ["double", "left2", "tap3"])
        self.bad({"type": "pad", "left4": k})


class TestStore(unittest.TestCase):
    def test_kept_between_runs(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "snaps.json")
            s = Snaps.Store(f)
            s.put("p:1", "B", {"controls": {"p:0": 0.5}, "cc": {}})
            self.assertEqual(Snaps.Store(f).get("p:1", "B")["controls"], {"p:0": 0.5})
            self.assertEqual(Snaps.Store(f).filled("p:1", 4), [False, True, False, False])
            s.clear("p:1", "B")
            self.assertIsNone(Snaps.Store(f).get("p:1", "B"))
            f.write_text("[broken")
            self.assertIsNone(Snaps.Store(f).get("p:1", "B"))


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        pages_dir = Path(cls.tmp.name, "pages")
        pages_dir.mkdir()
        Path(pages_dir, "b2.json").write_text(json.dumps(PAGE))
        cls.mock = mock_eclectic.Mock()
        cls.msrv = mock_eclectic.make_server(cls.mock, port=0)
        threading.Thread(target=cls.msrv.serve_forever, daemon=True).start()
        cls.ecl = Eclectic(on_change=lambda s: cls.hub.set_eclectic(s), port=cls.msrv.server_address[1],
                           learned=Learned(Path(cls.tmp.name, "learned.json")))
        runner = actions.Runner(eclectic=cls.ecl)
        cls.hub = S.Hub(runner, cls.ecl, page_dirs=(pages_dir,), snaps=Snaps.Store(Path(cls.tmp.name, "snaps.json")))
        cls.ecl.start()
        cls.srv = S.make_server(cls.hub, KEY, host="127.0.0.1", port=0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        assert wait(lambda: cls.ecl.snapshot()["connected"] and cls.ecl.track_handle == 3)
        cls.hub.set_front("Eclectic", "com.example.eclectic", "Project")

    @classmethod
    def tearDownClass(cls):
        cls.ecl.stop()
        cls.srv.shutdown()
        cls.msrv.shutdown()
        cls.tmp.cleanup()

    def act(self, body):
        req = urllib.request.Request(self.base + "act", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Surface-Key": KEY})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def calls(self, name):
        return [a for n, a in self.mock.calls if n == name]

    def test_menu_runs_the_choice(self):
        self.assertEqual(self.act({"id": "b2:3", "index": 1})[0], 200)
        self.assertTrue(wait(lambda: {"track_handle": 3, "muted": False} in self.calls("set_track_mute")))
        self.assertEqual(self.act({"id": "b2:3", "index": 2})[0], 400)

    def test_cc_fader_and_xy(self):
        self.act({"id": "b2:1", "value": 64})
        self.assertTrue(wait(lambda: [176, 11, 64] in self.mock.midi))
        self.act({"id": "b2:2", "x": 127, "y": 0})
        self.assertTrue(wait(lambda: all(b in self.mock.midi for b in ([176, 21, 127], [176, 1, 0], [176, 11, 0]))))
        self.assertEqual(self.act({"id": "b2:1", "value": "loud"})[0], 400)

    def test_snapshots_save_recall_clear(self):
        self.act({"id": "b2:0", "value": 0.25})
        self.act({"id": "b2:2", "x": 10, "y": 20})
        self.act({"id": "b2:4", "on": True})
        self.act({"id": "b2:5", "index": 1})
        code, out = self.act({"id": "b2:6", "slot": 0, "op": "save"})
        self.assertEqual((code, out["ok"]), (200, "saved A"))
        snap = self.hub.snaps.get("b2:6", "A")
        self.assertEqual(snap["controls"]["b2:0"], 0.25)
        self.assertEqual(snap["controls"]["b2:2"], [10, 20])
        self.assertEqual((snap["controls"]["b2:4"], snap["controls"]["b2:5"]), (True, 1))
        self.assertIn("1", snap["cc"])                      # the CC lanes the block shows

        self.act({"id": "b2:0", "value": 0.9})
        self.act({"id": "b2:4", "on": False})
        self.act({"id": "b2:5", "index": 0})
        self.mock.midi.clear()
        self.assertEqual(self.act({"id": "b2:6", "slot": 0, "op": "recall"})[1]["ok"], "recalled A")
        self.assertTrue(wait(lambda: self.calls("set_track_volume")[-1:] == [{"track_handle": 3, "value": 0.25}]))
        self.assertTrue(wait(lambda: self.calls("set_track_solo")[-1:] == [{"track_handle": 3, "soloed": True}]))
        self.assertTrue(wait(lambda: self.calls("set_playback_articulation")[-1:] == [{"track_handle": 3, "name": "Spiccato"}]))
        self.assertTrue(wait(lambda: [176, 21, 10] in self.mock.midi and [176, 1, 20] in self.mock.midi))
        st = self.hub.snapshot()
        self.assertEqual(st["values"]["b2:0"], 0.25)
        self.assertEqual(st["snaps"]["b2:6"], {"filled": [True, False, False, False], "last": "A"})

        self.assertEqual(self.act({"id": "b2:6", "slot": 1, "op": "recall"})[0], 400)    # empty
        self.assertEqual(self.act({"id": "b2:6", "slot": 4, "op": "save"})[0], 400)      # no slot E
        self.act({"id": "b2:6", "slot": 0, "op": "clear"})
        self.assertEqual(self.hub.snapshot()["snaps"]["b2:6"], {"filled": [False] * 4, "last": None})


if __name__ == "__main__":
    unittest.main()
