import json
import tempfile
import unittest
from pathlib import Path

from surface import pages as P

KEYS = {"type": "keys", "keys": "cmd+s"}
VAL = {"type": "eclectic", "call": "set_track_pan", "args": {"track_handle": "$track", "pan": "$value"}}


def page(**kw):
    p = {"name": "T", "match": {"app": "Finder"}, "items": []}
    p.update(kw)
    return p


class TestParse(unittest.TestCase):
    def test_builtin_pages_load(self):
        errors = []
        loaded = P.load_all((P.BUILTIN_DIR,), errors.append)
        self.assertEqual(errors, [])
        self.assertIn("eclectic", loaded)
        self.assertIn("finder", loaded)

    def test_every_control(self):
        items = [
            {"section": "S"},
            {"block": "eclectic.track"},
            {"label": "B", "action": KEYS, "span": 2, "rows": 2, "at": [1, 3], "color": "#123456"},
            {"type": "toggle", "label": "T", "on": KEYS, "off": KEYS, "bind": "eclectic.mute"},
            {"type": "multi", "label": "M", "options": [{"label": "a", "action": KEYS}, {"label": "b", "action": KEYS}]},
            {"type": "fader", "label": "F", "min": -1, "max": 1, "default": 5, "value": VAL},
            {"type": "knob", "label": "K", "min": 0, "max": 1, "value": {"type": "applescript", "script": "x $value"}},
            {"type": "xy", "label": "XY", "x": {"min": 0, "max": 1, "value": VAL}, "y": {"min": 0, "max": 1, "value": VAL}},
            {"type": "pad", "label": "P", "tap": KEYS, "left": KEYS},
        ]
        out = P.parse_page(page(items=items), "t")
        kinds = [i["kind"] for i in out["items"]]
        self.assertEqual(kinds, ["section", "block", "button", "toggle", "multi", "fader", "knob", "xy", "pad"])
        self.assertEqual(out["items"][5]["default"], 1)          # clamped into range
        self.assertEqual(out["items"][2]["id"], "t:2")

    def test_errors(self):
        bad = [
            {"label": "x"},                                            # no action
            {"label": "x", "action": {"type": "rm", "path": "/"}},       # unknown type
            {"type": "fader", "min": 1, "max": 0, "value": VAL},       # range
            {"type": "fader", "value": KEYS},                          # not a value action
            {"type": "fader", "value": {"type": "eclectic", "call": "x", "args": {}}},   # no $value
            {"type": "toggle", "on": KEYS},                            # no off
            {"type": "multi", "options": []},
            {"type": "pad"},
            {"type": "dial", "action": KEYS},
            {"label": "x", "action": KEYS, "bind": "cubase.mute"},
            {"label": "x", "action": KEYS, "span": 0},
            {"label": "x", "action": KEYS, "at": [0, 1]},
            {"label": "x", "action": {"type": "sequence", "steps": [{"type": "sequence", "steps": []}]}},
            {"label": "x", "action": {"type": "menu", "path": []}},
        ]
        for item in bad:
            with self.subTest(item=item), self.assertRaises(P.PageError):
                P.parse_page(page(items=[item]), "t")
        with self.assertRaises(P.PageError):
            P.parse_page(page(match={"app": "X", "title": "("}), "t")
        with self.assertRaises(P.PageError):
            P.parse_page({"items": []}, "t")

    def test_public_hides_actions(self):
        items = [{"label": "B", "action": KEYS},
                 {"type": "multi", "options": [{"label": "a", "action": KEYS}]},
                 {"type": "fader", "min": 0, "max": 1, "value": VAL},
                 {"type": "xy", "x": {"min": 0, "max": 1, "value": VAL}, "y": {"min": 0, "max": 1, "value": VAL}},
                 {"type": "pad", "up": KEYS}]
        pub = P.public(P.parse_page(page(items=items), "t"))
        text = json.dumps(pub)
        self.assertNotIn("cmd+s", text)
        self.assertNotIn("set_track_pan", text)
        self.assertEqual(pub["items"][1]["options"], ["a"])
        self.assertEqual(pub["items"][4]["dirs"], ["up"])
        self.assertEqual(pub["items"][3]["x"], {"min": 0, "max": 1})


class TestPick(unittest.TestCase):
    def setUp(self):
        self.pages = {
            "a_any": P.parse_page(page(match={"app": "*"}), "a_any"),
            "finder": P.parse_page(page(), "finder"),
            "finder2": P.parse_page(page(manual=True), "finder2"),
            "proq": P.parse_page(page(match={"app": "com.oti.eclectic", "title": "pro-q"}), "proq"),
            "ecl": P.parse_page(page(match={"app": "Eclectic"}), "ecl"),
        }

    def test_scores(self):
        pick = lambda *a: (P.pick(self.pages, *a) or {}).get("id")
        self.assertEqual(pick("Finder"), "finder")
        self.assertEqual(pick("finder"), "finder")
        self.assertEqual(pick("Mail"), "a_any")
        self.assertEqual(pick("Eclectic", "com.oti.eclectic", "Violins 1 – Pro-Q 4"), "proq")
        self.assertEqual(pick("Eclectic", "com.oti.eclectic", "Project"), "ecl")
        del self.pages["a_any"]
        self.assertIsNone(pick("Mail"))

    def test_find_control(self):
        pages = {"p": P.parse_page(page(items=[{"section": "x"}, {"label": "B", "action": KEYS}]), "p")}
        self.assertEqual(P.find_control(pages, "p:1")["label"], "B")
        self.assertIsNone(P.find_control(pages, "p:0"))      # a section isn't a control
        self.assertIsNone(P.find_control(pages, "q:1"))


class TestFiles(unittest.TestCase):
    def test_user_page_replaces_builtin_and_bad_page_is_skipped(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            Path(a, "x.json").write_text(json.dumps(page(name="built-in")))
            Path(b, "x.json").write_text(json.dumps(page(name="mine")))
            Path(b, "broken.json").write_text("{")
            log = []
            got = P.load_all((a, b), log.append)
            self.assertEqual(got["x"]["name"], "mine")
            self.assertNotIn("broken", got)
            self.assertEqual(len(log), 1)
            self.assertEqual(P.source("x", (a, b))["name"], "mine")

    def test_save(self):
        with tempfile.TemporaryDirectory() as d:
            P.save("Finder 2", page(), d)
            P.save("Finder 2", page(name="again"), d)
            self.assertEqual(json.loads(Path(d, "Finder 2.json").read_text())["name"], "again")
            self.assertTrue(Path(d, "Finder 2.json.bak").exists())
            for bad in ("../x", "", ".hidden", "a/b", "x" * 80):
                with self.assertRaises(P.PageError):
                    P.save(bad, page(), d)
            with self.assertRaises(P.PageError):
                P.save("ok", {"match": {}}, d)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["Finder 2.json", "Finder 2.json.bak"])


if __name__ == "__main__":
    unittest.main()
