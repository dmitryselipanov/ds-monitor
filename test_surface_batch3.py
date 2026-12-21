"""Third batch: template pages read from Eclectic (track groups from the folder tree, scenes from
track tags, recent tracks, a mixer per group), instrument presets and insert effects, with the
usual effects first. In-process against the stand-in Eclectic."""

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
from surface.library import Library, Usage

KEY = "e" * 24


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class TestUsage(unittest.TestCase):
    def test_counts_persist(self):
        with tempfile.TemporaryDirectory() as d:
            u = Usage(Path(d, "u.json"))
            u.bump("effect", "Reverb")
            u.bump("effect", "Reverb")
            self.assertEqual(Usage(Path(d, "u.json")).count("effect", "Reverb"), 2)
            self.assertEqual(u.count("effect", "Gain"), 0)


class TestPage(unittest.TestCase):
    def test_template_page_loads(self):
        page = P.load_all()["eclectic-template"]
        self.assertEqual([i.get("block") for i in page["items"] if i.get("block")],
                         ["eclectic.track", "eclectic.transport", "eclectic.groups", "eclectic.presets", "eclectic.scoring"])


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        pages_dir = Path(cls.tmp.name, "pages")
        pages_dir.mkdir()
        Path(pages_dir, "t.json").write_text(json.dumps(
            {"match": {"app": "Eclectic"}, "items": [{"block": "eclectic.groups"}, {"block": "eclectic.presets"}]}))
        cls.mock = mock_eclectic.Mock()
        cls.msrv = mock_eclectic.make_server(cls.mock, port=0)
        threading.Thread(target=cls.msrv.serve_forever, daemon=True).start()
        cls.ecl = Eclectic(on_change=lambda s: cls.hub.set_eclectic(s), port=cls.msrv.server_address[1],
                           learned=Learned(Path(cls.tmp.name, "learned.json")))
        cls.ecl.library = Library(cls.ecl, Usage(Path(cls.tmp.name, "usage.json")), delay=0.05)
        runner = actions.Runner(eclectic=cls.ecl)
        cls.hub = S.Hub(runner, cls.ecl, page_dirs=(pages_dir,), snaps=Snaps.Store(Path(cls.tmp.name, "snaps.json")))
        cls.ecl.start()
        cls.srv = S.make_server(cls.hub, KEY, host="127.0.0.1", port=0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        assert wait(lambda: cls.ecl.snapshot()["connected"] and cls.ecl.track_handle == 3)
        assert wait(lambda: cls.ecl.library.data()["groups"])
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

    def get(self, path):
        with urllib.request.urlopen(self.base + path + "?k=" + KEY, timeout=3) as r:
            return json.loads(r.read())

    def calls(self, name):
        return [a for n, a in self.mock.calls if n == name]

    def test_library_groups_by_folder(self):
        d = self.get("library")
        self.assertEqual([g["name"] for g in d["groups"]], ["Strings", "Brass", "Synths"])
        brass = d["groups"][1]["items"]
        self.assertEqual([(x["name"], x["depth"], x["folder"]) for x in brass],
                         [("Horns a4", 0, False), ("Trumpets", 0, False), ("Low Brass", 0, True), ("Trombones", 1, False)])
        self.assertIn("strings", d["groups"][0]["items"][0]["tags"])
        self.assertIn({"tag": "low", "count": 3}, d["tags"])
        self.assertEqual(d["effects"][0:2], sorted(d["effects"], key=str.lower)[0:2])
        self.assertTrue(any(p["folder"] for p in d["presets"]))
        self.assertIn("library_rev", self.ecl.snapshot())

    def test_library_needs_key(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(self.base + "library?k=wrong", timeout=3)
        self.assertEqual(e.exception.code, 403)

    def test_go_selects_by_search_and_clears_it(self):
        self.assertEqual(self.act({"block": "eclectic.groups", "op": "go", "handle": 8, "show": "all"})[0], 200)
        self.assertTrue(wait(lambda: self.ecl.track_handle == 8))
        self.assertTrue(wait(lambda: self.calls("search")[-2:] == [{"text": "Celli"}, {}]))
        self.assertTrue(wait(lambda: self.ecl.snapshot()["recent"][:1] == [{"handle": 8, "name": "Celli", "color": "#1a78ef"}]))
        # show only it: the search stays
        self.act({"block": "eclectic.groups", "op": "go", "handle": 11, "show": "only"})
        self.assertTrue(wait(lambda: self.ecl.track_handle == 11))
        self.assertEqual(self.calls("search")[-1], {"text": "Trombones"})
        self.act({"block": "eclectic.groups", "op": "scene", "tag": ""})
        self.assertTrue(wait(lambda: self.mock.filter == ""))

    def test_go_refuses_a_name_another_track_matches_first(self):
        # "Violins" folder isn't there, but "Violins 1" comes before "Violins 2"? both are exact names:
        # searching "Violins 1" finds only it. A track whose name another one starts with is refused.
        self.mock.tracks[6]["name"] = "Violins"         # "Violins" also finds "Violins 1" first
        self.ecl.library.kick("tree")
        try:
            self.assertTrue(wait(lambda: self.ecl.library.track(6)["name"] == "Violins"))
            code, out = self.act({"block": "eclectic.groups", "op": "go", "handle": 6})
            self.assertEqual(code, 400)
            self.assertIn("another track", out["error"])
        finally:
            self.mock.tracks[6]["name"] = "Violins 2"
            self.ecl.library.kick("tree")
            wait(lambda: self.ecl.library.track(6)["name"] == "Violins 2")

    def test_scene_by_tag(self):
        self.assertEqual(self.act({"block": "eclectic.groups", "op": "scene", "tag": "brass"})[0], 200)
        self.assertTrue(wait(lambda: self.mock.filter == "#brass"))
        self.assertEqual(self.act({"block": "eclectic.groups", "op": "scene", "tag": "nope"})[0], 400)
        self.act({"block": "eclectic.groups", "op": "scene", "tag": ""})
        self.assertTrue(wait(lambda: self.mock.filter == ""))

    def test_mix_a_group(self):
        code, out = self.act({"block": "eclectic.groups", "op": "watch", "handles": [100, 7, 8, 999]})
        self.assertEqual((code, out.get("ok")), (200, "watching 2"))
        self.assertEqual(sorted(self.ecl.snapshot()["watched"]), ["7", "8"])
        self.act({"block": "eclectic.groups", "op": "vol", "handle": 7, "value": -6})
        self.assertTrue(wait(lambda: abs((self.ecl.snapshot()["watched"]["7"]["volume_db"] or 0) + 6) < 0.01))
        self.act({"block": "eclectic.groups", "op": "mute", "handle": 8})
        self.assertTrue(wait(lambda: self.ecl.snapshot()["watched"]["8"]["mute"]))
        self.act({"block": "eclectic.groups", "op": "mute", "handle": 8})
        self.assertTrue(wait(lambda: not self.ecl.snapshot()["watched"]["8"]["mute"]))
        self.assertEqual(self.act({"block": "eclectic.groups", "op": "solo", "handle": 9})[0], 400)  # not watched

    def test_preset_and_insert(self):
        self.mock.select(3)
        self.assertTrue(wait(lambda: self.ecl.track_handle == 3))
        self.assertEqual(self.act({"block": "eclectic.presets", "op": "preset", "name": "Strings"})[0], 400)  # a folder
        self.assertEqual(self.act({"block": "eclectic.presets", "op": "preset", "name": "Warm Strings"})[0], 200)
        self.assertTrue(wait(lambda: {"track_handle": 3, "preset_name": "Warm Strings"} in self.calls("apply_instrument_preset")))
        self.assertEqual(self.act({"block": "eclectic.presets", "op": "insert", "name": "Saturator"})[0], 200)
        self.assertTrue(wait(lambda: "Saturator" in self.mock.tracks[3]["fx"]))
        self.assertEqual(self.calls("create_insert_effect")[-1],
                         {"plugin_name": "Saturator", "chain_handle": 30, "open_editor": True})
        self.assertTrue(wait(lambda: self.get("library")["usual_effects"][:1] == ["Saturator"]))
        self.assertEqual(self.get("library")["effects"][0], "Saturator")
        self.assertEqual(self.act({"block": "eclectic.presets", "op": "insert", "name": "Nope"})[0], 400)

    def test_tree_events_reload(self):
        rev = self.ecl.snapshot()["library_rev"]
        self.mock.emit("trackRenamed", track_handle=9)
        self.assertTrue(wait(lambda: self.ecl.snapshot()["library_rev"] > rev))


if __name__ == "__main__":
    unittest.main()
