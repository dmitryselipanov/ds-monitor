"""The surface end to end, in-process: stand-in Eclectic ⇄ event feed ⇄ hub ⇄ HTTP server."""

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from surface import actions, mock_eclectic, pages as P, server as S
from surface.eclectic import Eclectic, db_of

KEY = "k" * 24
TEST_PAGE = {
    "name": "Test", "match": {"app": "Finder"}, "columns": 4,
    "items": [
        {"label": "Save", "action": {"type": "keys", "keys": "cmd+s"}},
        {"type": "toggle", "label": "Mute", "bind": "eclectic.mute",
         "on": {"type": "eclectic", "call": "set_track_mute", "args": {"track_handle": "$track", "muted": True}},
         "off": {"type": "eclectic", "call": "set_track_mute", "args": {"track_handle": "$track", "muted": False}}},
        {"type": "fader", "label": "Vol", "min": -60, "max": 6, "bind": "eclectic.volume_db",
         "value": {"type": "eclectic", "call": "set_track_volume",
                   "args": {"track_handle": "$track", "value": "$value", "db": True}}},
        {"type": "multi", "label": "View", "options": [{"label": "1", "action": {"type": "keys", "keys": "cmd+1"}},
                                                       {"label": "2", "action": {"type": "keys", "keys": "cmd+2"}}]},
        {"type": "pad", "label": "Pad", "left": {"type": "keys", "keys": "left"}},
    ],
}


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class Surface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.user = Path(cls.tmp.name, "user")
        cls.builtin = Path(cls.tmp.name, "builtin")
        cls.builtin.mkdir()
        Path(cls.builtin, "test.json").write_text(json.dumps(TEST_PAGE))

        cls.mock = mock_eclectic.Mock()
        cls.msrv = mock_eclectic.make_server(cls.mock, port=0)
        threading.Thread(target=cls.msrv.serve_forever, daemon=True).start()
        eport = cls.msrv.server_address[1]

        cls.ran = []
        cls.ecl = Eclectic(on_change=lambda s: cls.hub.set_eclectic(s), port=eport)
        runner = actions.Runner(eclectic=cls.ecl)
        runner.keys = lambda c, f: cls.ran.append(("keys", c, f))
        runner.applescript = lambda s: cls.ran.append(("as", s))
        cls.hub = S.Hub(runner, cls.ecl, page_dirs=(cls.builtin, cls.user))
        cls.ecl.start()
        cls.srv = S.make_server(cls.hub, KEY, host="127.0.0.1", port=0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        assert wait(lambda: cls.ecl.snapshot()["connected"] and cls.ecl.track_handle == 3)
        cls.hub.set_front("Finder", "com.apple.finder", "Downloads")

    @classmethod
    def tearDownClass(cls):
        cls.ecl.stop()
        cls.srv.shutdown()
        cls.msrv.shutdown()
        cls.tmp.cleanup()

    def post(self, path, body, key=KEY):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Surface-Key": key})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=3) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    # ---------------------------------------------------------------------------------------
    def test_key_required(self):
        self.assertEqual(self.post("act", {"id": "test:0"}, key="wrong")[0], 403)
        self.assertEqual(self.get("events?k=wrong")[0], 403)
        self.assertEqual(self.get("meta")[0], 403)
        self.assertEqual(self.get("")[0], 200)                       # the page itself is public
        self.assertEqual(self.get("../server.py")[0], 404)
        self.assertEqual(self.get("%2e%2e/server.py")[0], 404)

    def test_events_stream_state(self):
        with urllib.request.urlopen(self.base + "events?k=" + KEY, timeout=3) as r:
            self.assertEqual(r.headers["Content-Type"], "text/event-stream")
            buf = b""
            while b"data: " not in buf or not buf.endswith(b"\n\n"):
                buf += r.read1(65536)
        snap = json.loads(buf.split(b"data: ", 1)[1].split(b"\n\n")[0])
        self.assertEqual(snap["page"]["id"], "test")
        self.assertNotIn("cmd+s", json.dumps(snap))                  # actions stay on the Mac
        self.assertEqual(snap["eclectic"]["track"]["name"], "Violins 1")

    def test_button_multi_pad(self):
        self.ran.clear()
        self.assertEqual(self.post("act", {"id": "test:0"})[0], 200)
        self.assertEqual(self.post("act", {"id": "test:3", "index": 1})[0], 200)
        self.assertEqual(self.post("act", {"id": "test:4", "dir": "left"})[0], 200)
        self.assertTrue(wait(lambda: len(self.ran) == 3))
        self.assertEqual([r[1] for r in self.ran], [1, 19, 123])
        self.assertEqual(self.post("act", {"id": "test:3", "index": 5})[0], 400)
        self.assertEqual(self.post("act", {"id": "test:4", "dir": "up"})[0], 400)
        self.assertEqual(self.post("act", {"id": "nope:0"})[0], 400)

    def test_bound_toggle_follows_eclectic(self):
        self.mock.api("set_track_mute", {"track_handle": 3, "muted": False})
        self.assertTrue(wait(lambda: self.ecl.snapshot()["mute"] is False))
        self.post("act", {"id": "test:1", "on": False})               # the bound state decides: on
        self.assertTrue(wait(lambda: self.mock.tracks[3]["mute"] is True))
        self.assertTrue(wait(lambda: self.hub.snapshot()["binds"]["test:1"] is True))
        self.post("act", {"id": "test:1"})
        self.assertTrue(wait(lambda: self.mock.tracks[3]["mute"] is False))

    def test_fader_sends_newest_value(self):
        for v in (-30, -20, -12.5, 99):                                # 99 is clamped to max (6)
            self.assertEqual(self.post("act", {"id": "test:2", "value": v})[0], 200)
        self.assertTrue(wait(lambda: abs(db_of(self.mock.tracks[3]["volume"]) - 6) < 0.01))
        self.assertTrue(wait(lambda: abs(self.ecl.snapshot()["volume_db"] - 6) < 0.01))
        for bad in ("loud", None, float("nan"), True):
            with self.subTest(bad=bad):
                self.assertEqual(self.post("act", {"id": "test:2", "value": bad})[0], 400)

    def test_blocks(self):
        self.assertEqual(self.post("act", {"block": "eclectic.articulations", "op": "set", "name": "Spiccato"})[0], 200)
        self.assertTrue(wait(lambda: self.ecl.snapshot()["articulation"] == 3))
        self.assertEqual(self.post("act", {"block": "eclectic.articulations", "op": "set", "name": "Rips"})[0], 400)
        solo = self.mock.tracks[3]["solo"]
        self.post("act", {"block": "eclectic.track", "op": "solo"})
        self.assertTrue(wait(lambda: self.mock.tracks[3]["solo"] is (not solo)))
        playing = self.mock.playing
        self.post("act", {"block": "eclectic.transport", "op": "play"})
        self.assertTrue(wait(lambda: self.ecl.snapshot()["transport"]["playing"] is (not playing)))

    def test_selection_follows(self):
        self.mock.select(5)
        try:
            self.assertTrue(wait(lambda: (self.ecl.snapshot()["track"] or {}).get("name") == "Pads"))
            self.assertEqual([i["name"] for i in self.ecl.snapshot()["inserts"]], ["Valhalla Room", "Pro-C 2", "Pro-L 2"])
        finally:
            self.mock.select(3)
            wait(lambda: self.ecl.track_handle == 3)

    def test_pin_and_follow(self):
        self.hub.set_front("Mail")
        self.assertIsNone(self.hub.snapshot()["page"])
        self.assertEqual(self.post("pin", {"page": "test"})[0], 200)
        self.assertEqual(self.hub.snapshot()["page"]["id"], "test")
        self.assertEqual(self.post("pin", {"page": "missing"})[0], 400)
        self.post("pin", {"page": None})
        self.hub.set_front("Finder", "com.apple.finder", "Downloads")
        self.assertEqual(self.hub.snapshot()["page"]["id"], "test")

    def test_editor_save_and_commands(self):
        code, src = self.get("source?id=test&k=" + KEY)
        self.assertEqual(code, 200)
        src = json.loads(src)
        src["name"] = "Edited"
        self.assertEqual(self.post("save", {"id": "test", "page": src})[0], 200)
        self.assertEqual(self.hub.pages["test"]["name"], "Edited")
        self.assertTrue(Path(self.user, "test.json").exists())
        self.assertEqual(json.loads(Path(self.builtin, "test.json").read_text())["name"], "Test")
        code, out = self.post("save", {"id": "bad", "page": {"match": {"app": "x"}, "items": [{"label": "x"}]}})
        self.assertEqual(code, 400)
        self.assertIn("action", out["error"])
        code, body = self.get("commands?q=play+stop&k=" + KEY)
        self.assertEqual(json.loads(body)["names"], ["Play / Stop"])
        meta = json.loads(self.get("meta?k=" + KEY)[1])
        self.assertIn("xy", meta["controls"])


class Reconnect(unittest.TestCase):
    def test_feed_comes_back(self):
        mock = mock_eclectic.Mock()
        srv = mock_eclectic.make_server(mock, port=0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        states = []
        e = Eclectic(on_change=states.append, port=port)
        e.start()
        try:
            self.assertTrue(wait(lambda: e.snapshot()["connected"]))
            srv.shutdown()
            srv.server_close()
            for conn, _ in list(mock.clients):
                conn.close()
            self.assertTrue(wait(lambda: not e.snapshot()["connected"], 5))
            srv2 = mock_eclectic.make_server(mock, port=port)
            threading.Thread(target=srv2.serve_forever, daemon=True).start()
            self.assertTrue(wait(lambda: e.snapshot()["connected"] and e.track_handle == 3, 8))
            srv2.shutdown()
        finally:
            e.stop()


if __name__ == "__main__":
    unittest.main()
