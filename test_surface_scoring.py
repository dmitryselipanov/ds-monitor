"""Send to DS Scoring: the open Eclectic project as the slim import DS Monitor makes from a Cubase
export (markers, tempo map, <ds_tracks>), so DS Scoring's importer reads it unchanged."""

import json
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from surface import actions, mock_eclectic, server as S, snapshots as Snaps
from surface import scoring_export as X
from surface.eclectic import Eclectic


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def secs_at(tempo, ticks):
    """DS Scoring's xmlSecsAt for step tempo maps."""
    s = 0.0
    for i, (ppq, bpm) in enumerate(tempo):
        nxt = tempo[i + 1][0] if i + 1 < len(tempo) else float("inf")
        x = min(ticks, nxt) - ppq
        if x <= 0:
            break
        s += x / 480 * 60 / bpm
    return s


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.mock = mock_eclectic.Mock()
        self.text, self.info = X.build(lambda n, a=None: self.mock.api(n, a or {}))
        self.doc = ET.fromstring(self.text)

    def objs(self, cls):
        return [o for o in self.doc.iter("obj") if o.get("class") == cls]

    def val(self, o, name):
        return next(c.get("value") for c in o if c.get("name") == name)

    def test_looks_like_a_slim_cubase_export(self):
        self.assertEqual(self.doc.tag, "tracklist2")
        self.assertEqual(self.doc.get("ds_slim"), "1")
        self.assertEqual(json.loads(self.doc.find("ds_routing").text), [])

    def test_cues_and_lengths_through_the_tempo_map(self):
        tempo = [(float(self.val(o, "PPQ")), float(self.val(o, "BPM"))) for o in self.objs("MTempoEvent")]
        self.assertEqual(tempo, [(0, 120), (15360, 90)])
        cues = {self.val(o, "Name"): (int(self.val(o, "Start")), int(self.val(o, "Length")))
                for o in self.objs("MRangeMarkerEvent")}
        self.assertEqual(set(cues), {"1m01 Opening", "1m02 The Glass"})
        self.assertTrue(all(o.get("ds_track") == "Cue" for o in self.objs("MRangeMarkerEvent")))
        # a cue marker starts 4 bars before the music: 1m01's marker is bars 1–8, its music bars 5–8
        s, l = cues["1m01 Opening"]
        self.assertEqual(s, 4 * 1920)
        self.assertAlmostEqual(secs_at(tempo, s + l) - secs_at(tempo, s), 8.0)
        s, l = cues["1m02 The Glass"]                                 # 4 bars long: taken whole
        self.assertAlmostEqual(secs_at(tempo, s + l) - secs_at(tempo, s), 16 * 60 / 90)
        self.assertEqual(len(self.objs("MMarkerEvent")), 1)          # the point marker stays a point
        # a 3/4 count-in: 4 bars are 3 whole notes
        doc = ET.fromstring(X.build(lambda n, a=None: self.mock.api(n, a or {}), preroll=3.0)[0])
        starts = {self.val(o, "Name"): int(self.val(o, "Start")) for o in doc.iter("obj") if o.get("class") == "MRangeMarkerEvent"}
        self.assertEqual(starts["1m01 Opening"], 3 * 1920)
        self.assertEqual(self.info["cues"], 2)

    def test_tracks_notes_and_audio(self):
        tracks = {t["name"]: t for t in json.loads(self.doc.find("ds_tracks").text)}
        self.assertNotIn("Cue", tracks)                               # the marker track
        self.assertNotIn("Strings", tracks)                           # folders
        v1 = tracks["Violins 1"]
        self.assertEqual(v1["f"], "Strings")
        self.assertEqual([n[:4] for n in v1["parts"][0]["n"][:2]], [[0, 3840, 67, 0], [3840, 3840, 69, 0]])
        self.assertEqual(v1["parts"][0]["n"][-1][3], 2)              # muted note keeps flag 2
        self.assertEqual(tracks["Trombones"]["f"], "Brass")           # under Brass › Low Brass
        choir = tracks["Choir Audio"]
        self.assertEqual(choir["cls"], "Audio")
        self.assertEqual([(p["s"], p["l"], p["m"], p["a"]) for p in choir["parts"]],
                         [(15360, 5760, 0, 1),      # 16 s → bar 9; 8 s at 90 BPM = 12 quarters
                          (25440, 1440, 2, 1)])     # 30 s, 2 s long, muted (flag 32 → 2)
        self.assertEqual(self.info["audio_regions"], 2)

    def test_articulations_and_tags(self):
        tracks = {t["name"]: t for t in json.loads(self.doc.find("ds_tracks").text)}
        v1 = tracks["Violins 1"]
        self.assertEqual(v1["al"], ["Con sordino", "Tremolo"])
        self.assertEqual([n[4] if len(n) > 4 else 0 for n in v1["parts"][0]["n"]], [0, 1, 2, 0])
        self.assertEqual(tracks["Celli"]["al"], ["Pizzicato"])
        self.assertEqual((tracks["Choir Audio"]["tg"], tracks["Choir Audio"]["l"]), (["live"], 1))
        self.assertNotIn("l", tracks["Violins 1"])                   # #strings #high say nothing
        self.assertEqual(X.art_label({"production": "Arco", "pitch": "Harmonic", "con_sordino": True}),
                         "Harmonic · Con sordino")

    def test_needs_cue_markers(self):
        self.mock.markers = [m for m in self.mock.markers if not m["end_time"]]
        with self.assertRaises(X.ExportError):
            X.build(lambda n, a=None: self.mock.api(n, a or {}))


class Live(unittest.TestCase):
    def test_send_from_the_ipad(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mock = mock_eclectic.Mock()
        msrv = mock_eclectic.make_server(mock, port=0)
        threading.Thread(target=msrv.serve_forever, daemon=True).start()
        self.addCleanup(msrv.shutdown)
        ecl = Eclectic(port=msrv.server_address[1])
        pushed = []

        def push(text, info):
            pushed.append((text, info))
            return "project-1"
        hub = S.Hub(actions.Runner(eclectic=ecl), ecl, page_dirs=(tmp.name,),
                    snaps=Snaps.Store(Path(tmp.name, "s.json")), push_import=push)
        self.assertEqual(hub.act({"block": "eclectic.scoring", "op": "send"}), "sending")
        self.assertTrue(wait(lambda: not hub.scoring["busy"] and hub.scoring["last"]))
        last = hub.snapshot()["scoring"]["last"]
        self.assertEqual((last["project"], last["cues"], last["matched"]), ("1m01 Opening", 2, True))
        self.assertIn("<ds_tracks>", pushed[0][0])
        self.assertTrue(pushed[0][1]["file"].endswith("1m01 Opening.kproj"))
        self.assertEqual(hub.snapshot()["scoring"]["sent_saves"], 0)
        ecl.handle("projectSaved", {})
        self.assertEqual(ecl.snapshot()["saves"], 1)              # the iPad shows "Saved since last send"

        def broken(text, info):
            raise RuntimeError("Supabase said no")
        hub.push_import = broken
        hub.act({"block": "eclectic.scoring", "op": "send"})
        self.assertTrue(wait(lambda: not hub.scoring["busy"] and "error" in (hub.scoring["last"] or {})))
        self.assertIn("Supabase said no", hub.scoring["last"]["error"])

    def test_without_ds_monitor(self):
        hub = S.Hub(actions.Runner(), Eclectic(port=1), page_dirs=())
        with self.assertRaises(RuntimeError):
            hub.act({"block": "eclectic.scoring", "op": "send"})


if __name__ == "__main__":
    unittest.main()
