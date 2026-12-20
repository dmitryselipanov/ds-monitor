import unittest

from surface import actions as A


class FakeEclectic:
    def __init__(self):
        self.calls = []

    def call(self, name, args=None):
        self.calls.append((name, args))


def runner():
    ecl = FakeEclectic()
    done = []
    r = A.Runner(eclectic=ecl, dsmonitor=lambda n: done.append(("ds", n)))
    r.applescript = lambda s: done.append(("as", s))
    r.keys = lambda c, f: done.append(("keys", c, f))
    r.spawn = lambda argv: done.append(("spawn", argv))
    r.sleep = lambda s: done.append(("sleep", s))
    return r, ecl, done


class TestKeys(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(A.parse_keys("cmd+s"), (1, 1 << 20))
        self.assertEqual(A.parse_keys("Cmd + Shift + N")[1], (1 << 20) | (1 << 17))
        code, flags = A.parse_keys("left")
        self.assertEqual(code, 123)
        self.assertTrue(flags & A.FN and flags & A.KEYPAD)
        for bad in ("", "cmd+", "hyper+s", "cmd+nope"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                A.parse_keys(bad)


class TestScripts(unittest.TestCase):
    def test_quoting(self):
        self.assertEqual(A.as_string('a "b" \\c'), '"a \\"b\\" \\\\c"')
        self.assertIn('do script "A6F8"', A.km_script("A6F8"))
        s = A.menu_script(["Window", "Move & Resize", "Top Left"])
        self.assertIn('menu item "Top Left"', s)
        self.assertIn('menu bar item "Window"', s)
        self.assertEqual(A.shortcut_command("Convert To WAV"), ["/usr/bin/shortcuts", "run", "Convert To WAV"])


class TestRunner(unittest.TestCase):
    def test_kinds(self):
        r, ecl, done = runner()
        r.run({"type": "sequence", "steps": [
            {"type": "keys", "keys": "cmd+s"},
            {"type": "pause", "seconds": 99},
            {"type": "km", "macro": "UUID"},
            {"type": "shortcut", "name": "Convert To WAV"},
            {"type": "dsmonitor", "action": "check_routing"},
            {"type": "eclectic_command", "name": "Play / Stop"},
            {"type": "eclectic", "call": "set_track_mute", "args": {"track_handle": 3, "muted": True}},
        ]})
        self.assertEqual(done[0], ("keys", 1, 1 << 20))
        self.assertEqual(done[1], ("sleep", 10.0))
        self.assertEqual(done[2][0], "as")
        self.assertEqual(done[3], ("spawn", ["/usr/bin/shortcuts", "run", "Convert To WAV"]))
        self.assertEqual(done[4], ("ds", "check_routing"))
        self.assertEqual(ecl.calls, [("run_command", {"name": "Play / Stop"}),
                                     ("set_track_mute", {"track_handle": 3, "muted": True})])

    def test_no_eclectic(self):
        r = A.Runner()
        with self.assertRaises(RuntimeError):
            r.run({"type": "eclectic_command", "name": "x"})


class TestFill(unittest.TestCase):
    def test_eclectic(self):
        a = {"type": "eclectic", "call": "set_track_volume",
             "args": {"track_handle": "$track", "value": "$value", "db": True, "note": "$values"}}
        out = A.fill(a, value=-6.0, track=3)
        self.assertEqual(out["args"], {"track_handle": 3, "value": -6, "db": True, "note": "$values"})
        self.assertEqual(a["args"]["value"], "$value")            # the page's own action is unchanged
        self.assertEqual(A.fill(a, value=0.123456789, track=3)["args"]["value"], 0.123457)

    def test_applescript_and_sequence(self):
        out = A.fill({"type": "applescript", "script": "set v to $value"}, value=0.5)
        self.assertEqual(out["script"], "set v to 0.5")
        seq = A.fill({"type": "sequence", "steps": [{"type": "eclectic", "call": "x", "args": {"h": "$track"}}]}, track=7)
        self.assertEqual(seq["steps"][0]["args"], {"h": 7})

    def test_no_track(self):
        with self.assertRaises(RuntimeError):
            A.fill({"type": "eclectic", "call": "x", "args": {"h": "$track"}})


if __name__ == "__main__":
    unittest.main()
