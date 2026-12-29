import json
import plistlib
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import activity
import shortcuts
import trigger


class ShortcutTests(unittest.TestCase):
    def test_parse_label_and_text(self):
        self.assertEqual(shortcuts.parse("ctrl+alt+shift+s"),
                         (1, shortcuts.CONTROL | shortcuts.OPTION | shortcuts.SHIFT))
        self.assertEqual(shortcuts.label("ctrl+alt+shift+s"), "⌃⌥⇧S")
        self.assertEqual(shortcuts.label("f13"), "F13")
        self.assertEqual(shortcuts.text(*shortcuts.parse("cmd+shift+k")), "shift+cmd+k")
        self.assertIsNone(shortcuts.parse("s"))            # a bare letter would stop typing
        self.assertIsNone(shortcuts.parse("ctrl+banana"))
        self.assertIsNone(shortcuts.parse(""))

    def test_clashes_with_cubase_keyboard_maestro_and_itself(self):
        with tempfile.TemporaryDirectory() as d:
            cub = Path(d) / "Key Commands.xml"
            cub.write_text('<item><string name="Name" value="Track Preset: Reload"/>'
                           '<string name="Key" value="Control+Option+R"/></item>')
            km = Path(d) / "km.plist"
            km.write_bytes(plistlib.dumps({"Groups": [{"Macros": [{"Name": "6 Text-to-speech",
                "Triggers": [{"MacroTriggerType": "HotKey", "KeyCode": 17, "Modifiers": 2560}]}]}]}))
            with mock.patch.object(shortcuts, "CUBASE_KEYS", cub), \
                    mock.patch.object(shortcuts, "KM_MACROS", km):
                self.assertEqual(shortcuts.clashes("ctrl+alt+r"), ["Cubase: Track Preset: Reload"])
                self.assertEqual(shortcuts.clashes("alt+shift+t"),
                                 ["Keyboard Maestro: 6 Text-to-speech"])
                self.assertEqual(shortcuts.clashes("ctrl+alt+shift+s", {"data": "ctrl+alt+shift+s"}),
                                 ["DS Monitor: Tracks with data"])
                self.assertEqual(shortcuts.clashes("ctrl+alt+shift+p"), [])

    def test_saving_keeps_the_rest_of_the_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text('{"routing_template": "x.cpr"}')
            shortcuts.save("sort", "f13", cfg)
            with mock.patch.object(shortcuts, "CONFIG", cfg):
                self.assertEqual(shortcuts.load()["sort"], "f13")
                self.assertEqual(shortcuts.load()["data"], shortcuts.ACTIONS["data"][1])
            self.assertIn("routing_template", cfg.read_text())


class TriggerTests(unittest.TestCase):
    def test_post_runs_an_action_and_web_pages_cant(self):
        ran = []
        server = trigger.serve(ran.append, port=47391)
        try:
            def call(path, method="POST", headers=None):
                req = urllib.request.Request(f"http://127.0.0.1:47391/{path}", method=method,
                                             headers=headers or {}, data=b"" if method == "POST" else None)
                try:
                    return urllib.request.urlopen(req, timeout=3).status
                except urllib.error.HTTPError as e:
                    return e.code
            self.assertEqual(call("sort"), 200)
            self.assertEqual(call("sort", "GET"), 405)
            self.assertEqual(call("sort", headers={"Origin": "https://example.com"}), 403)
            self.assertEqual(call("format-disk"), 404)
            self.assertEqual(ran, ["sort"])
        finally:
            server.shutdown()


    def test_questions_are_answered_as_json(self):
        def broken():
            raise OSError("gone")
        ran = []
        server = trigger.serve(ran.append, port=47392, ask={"last-stems": lambda: {"name": "2m20 É"}, "broken": broken})
        try:
            def post(path, headers={}):
                return urllib.request.urlopen(urllib.request.Request(
                    f"http://127.0.0.1:47392/{path}", method="POST", data=b"", headers=headers), timeout=3)
            self.assertEqual(json.loads(post("last-stems").read()), {"name": "2m20 É"})
            for path, headers, code in (("broken", {}, 500), ("last-stems", {"Origin": "https://example.com"}, 403)):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    post(path, headers)
                self.assertEqual(e.exception.code, code)
            self.assertEqual(ran, [])
        finally:
            server.shutdown()


class ActivityTests(unittest.TestCase):
    def test_log_lines_become_activity(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(activity, "PATH", Path(d) / "a.json"), \
                mock.patch.object(activity, "_items", []):
            activity.see("[sort] Moved 19 in 34 s · 3 not (orange)")
            activity.see("[mixdown] published 123 bytes to Dropbox: /Film/1m09/1m09 Glass V1.1.wav")
            activity.see("[poll] nothing to see")
            self.assertEqual([a["text"] for a in activity.recent(5)],
                             ["Mixdown published: 1m09 Glass V1.1.wav",
                              "Sorted 19 tracks into folders (34 s)"])
            self.assertEqual(activity.ago(time.time() - 300), "5 min ago")


if __name__ == "__main__":
    unittest.main()
