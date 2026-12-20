"""Context-aware parts of the surface: articulation groups, pages by editor and selection,
plug-in learn, CC lanes. In-process against the stand-in Eclectic."""

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from surface import actions, mock_eclectic, pages as P, server as S
from surface.eclectic import Eclectic, art_group
from surface.learn import Learned

KEY = "c" * 24
K = {"type": "keys", "keys": "cmd+s"}


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class TestArtGroup(unittest.TestCase):
    def test_axes(self):
        g = lambda **ax: art_group({"name": "x", "notation_axes": ax})
        self.assertEqual(art_group({"name": "x", "legato": "Legato", "notation_axes": {}}), "Legato")
        self.assertEqual(g(length="Staccato"), "Short")
        self.assertEqual(g(production="Pizzicato", length="Auto"), "Short")
        self.assertEqual(g(length="Sustained"), "Long")
        self.assertEqual(g(production="Arco", length="Auto"), "Long")
        self.assertEqual(g(reiteration="Tremolo"), "Trem & Trill")
        self.assertEqual(g(pitch="Harmonic"), "FX")
        self.assertEqual(g(onset="Rip"), "FX")

    def test_names_when_no_axes(self):
        for name, group in (("Spiccato", "Short"), ("Legato fast", "Legato"), ("Trills HT", "Trem & Trill"),
                            ("Sustain", "Long"), ("Marcato", "Short"), ("Harmonics", "FX")):
            self.assertEqual(art_group({"name": name}), group, name)


class TestPickContext(unittest.TestCase):
    def test_context(self):
        mk = lambda m, pid="x": P.parse_page({"match": m, "items": []}, pid)
        pages = {"a": mk({"app": "Eclectic"}, "a"), "b": mk({"app": "Eclectic", "editor": "midi"}, "b"),
                 "c": mk({"app": "Eclectic", "selection": "notes"}, "c"),
                 "d": mk({"app": "Eclectic", "title": "Pro-Q"}, "d")}
        pick = lambda title="", **ctx: P.pick(pages, "Eclectic", "", title, ctx)["id"]
        self.assertEqual(pick(), "a")
        self.assertEqual(pick(editor="midi"), "b")
        self.assertEqual(pick(editor="midi", selection="notes"), "c")
        self.assertEqual(pick("Pro-Q 4", editor="midi"), "d")             # plug-in window wins over editor
        self.assertEqual(pick("Pro-Q 4", selection="notes"), "c")       # selected notes win over it
        with self.assertRaises(P.PageError):
            mk({"app": "Eclectic", "editor": "piano roll"})


class TestLearned(unittest.TestCase):
    def test_store(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "l.json")
            lr = Learned(f)
            self.assertTrue(lr.add("Pro-Q 4", 3))
            self.assertFalse(lr.add("Pro-Q 4", 3))
            lr.add("Pro-Q 4", 9)
            lr.rename("Pro-Q 4", 3, "Band 1 Gain")
            lr.remove("Pro-Q 4", 9)
            self.assertEqual(Learned(f).params("Pro-Q 4"), [{"id": 3, "name": "Band 1 Gain"}])
            f.write_text("not json")
            self.assertEqual(Learned(f).params("Pro-Q 4"), [])


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pages_dir = Path(cls.tmp.name, "pages")
        cls.pages_dir.mkdir()
        for name, match in (("ecl", {"app": "Eclectic"}), ("ecl-notes", {"app": "Eclectic", "selection": "notes"}),
                            ("ecl-midi", {"app": "Eclectic", "editor": "midi"})):
            Path(cls.pages_dir, name + ".json").write_text(json.dumps({"match": match, "items": [{"label": "x", "action": K}]}))
        cls.mock = mock_eclectic.Mock()
        cls.msrv = mock_eclectic.make_server(cls.mock, port=0)
        threading.Thread(target=cls.msrv.serve_forever, daemon=True).start()
        cls.ecl = Eclectic(on_change=lambda s: cls.hub.set_eclectic(s), port=cls.msrv.server_address[1],
                           learned=Learned(Path(cls.tmp.name, "learned.json")))
        runner = actions.Runner(eclectic=cls.ecl)
        cls.hub = S.Hub(runner, cls.ecl, page_dirs=(cls.pages_dir,))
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

    # ---------------------------------------------------------------------------------------
    def test_articulations_grouped(self):
        arts = {a["name"]: a["group"] for a in self.ecl.snapshot()["articulations"]}
        self.assertEqual(arts, {"Legato": "Legato", "Long": "Long", "Long Con Sord": "Long", "Spiccato": "Short",
                                "Pizzicato": "Short", "Tremolo": "Trem & Trill", "Harmonics": "FX"})

    def test_articulation_goes_to_selected_notes(self):
        self.mock.select_notes(4)
        try:
            self.assertTrue(wait(lambda: self.ecl.snapshot()["notes_selected"] == 4))
            self.assertTrue(wait(lambda: self.hub.snapshot()["page"]["id"] == "ecl-notes"))
            code, out = self.act({"block": "eclectic.articulations", "op": "set", "name": "Pizzicato"})
            self.assertEqual((code, out["ok"]), (200, "Pizzicato on 4 notes"))
            self.assertTrue(wait(lambda: self.calls("apply_playback_articulation_to_selected_notes") == [{"name": "Pizzicato"}]))
        finally:
            self.mock.select_notes(0)
        self.assertTrue(wait(lambda: self.hub.snapshot()["page"]["id"] == "ecl"))
        self.act({"block": "eclectic.articulations", "op": "set", "name": "Long"})
        self.assertTrue(wait(lambda: {"track_handle": 3, "name": "Long"} in self.calls("set_playback_articulation")))

    def test_editor_page(self):
        self.mock.focus_editor(2)
        self.assertTrue(wait(lambda: self.hub.snapshot()["page"]["id"] == "ecl-midi"))
        self.mock.focus_editor(1)
        self.assertTrue(wait(lambda: self.hub.snapshot()["page"]["id"] == "ecl"))
        self.hub.set_front("Finder")
        self.mock.focus_editor(2)
        self.assertTrue(wait(lambda: self.ecl.snapshot()["editor"] == "midi"))
        self.assertIsNone(self.hub.snapshot()["page"])            # Eclectic pages only with Eclectic in front
        self.hub.set_front("Eclectic", "com.example.eclectic", "Project")
        self.mock.focus_editor(1)

    def test_cc_lanes_and_send(self):
        lanes = [(c["cc"], c["name"]) for c in self.ecl.snapshot()["cc"]]
        self.assertEqual(lanes, [(1, "Modulation"), (11, "Expression"), (21, "Vibrato")])
        self.assertEqual(self.act({"block": "eclectic.cc", "op": "set", "cc": 11, "value": 0.5})[0], 200)
        self.assertTrue(wait(lambda: [176, 11, 64] in self.mock.midi))
        self.assertEqual(self.act({"block": "eclectic.cc", "op": "set", "cc": 7, "value": 0.5})[0], 400)
        self.mock.emit("automationParameterValueChanged", track_handle=3, parameter_handle=58, value=0.25)
        self.assertTrue(wait(lambda: [c["value"] for c in self.ecl.snapshot()["cc"] if c["cc"] == 21] == [0.25]))

    def test_learn_plugin_controls(self):
        snap = self.ecl.snapshot()
        self.assertEqual(snap["instrument"], {"handle": 300, "name": "SINE Player"})
        self.mock.touch_param(3000, 5, 0.3)                       # not learning: nothing is added
        time.sleep(0.2)
        self.assertIsNone(self.ecl.snapshot()["plugin"])
        self.act({"block": "eclectic.plugin", "op": "learn", "on": True})
        self.mock.touch_param(3000, 5, 0.3)
        self.mock.touch_param(3000, 8, 0.7)
        self.mock.touch_param(3000, 5, 0.35)
        self.assertTrue(wait(lambda: [(p["id"], p["value"]) for p in (self.ecl.snapshot()["plugin"] or {}).get("params", [])]
                             == [(5, 0.35), (8, 0.7)]))
        self.assertEqual(self.ecl.snapshot()["plugin"]["name"], "Pro-Q 4")
        self.act({"block": "eclectic.plugin", "op": "learn", "on": False})
        self.assertEqual(self.act({"block": "eclectic.plugin", "op": "set", "id": 8, "value": 0.9})[0], 200)
        self.assertTrue(wait(lambda: self.mock.params.get((3000, 8)) == 0.9))
        self.act({"block": "eclectic.plugin", "op": "rename", "id": 5, "name": "Low Gain"})
        self.act({"block": "eclectic.plugin", "op": "remove", "id": 8})
        self.assertTrue(wait(lambda: [p["name"] for p in self.ecl.snapshot()["plugin"]["params"]] == ["Low Gain"]))
        self.assertEqual(self.act({"block": "eclectic.plugin", "op": "set", "id": 99, "value": 0.1})[0], 400)
        # another plug-in on the track; a plug-in window in front brings the learned one back
        self.act({"block": "eclectic.plugin", "op": "focus", "handle": 3001})
        self.assertTrue(wait(lambda: self.ecl.snapshot()["plugin"]["name"] == "Gain"))
        self.ecl.focus_by_title("Violins 1 – Pro-Q 4")
        self.assertTrue(wait(lambda: self.ecl.snapshot()["plugin"]["name"] == "Pro-Q 4"))
        self.assertEqual(self.act({"block": "eclectic.plugin", "op": "focus", "handle": 5000})[0], 400)


if __name__ == "__main__":
    unittest.main()
