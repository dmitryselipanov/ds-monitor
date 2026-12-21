"""DS Scoring → Eclectic: cue markers from In/Out timecodes, director notes as markers, and the notes
on the cue under the playhead (surface/scoring_link.py), against the stand-in Eclectic."""

import tempfile
import threading
import time
import unittest
from pathlib import Path

from surface import actions, mock_eclectic, server as S, snapshots as Snaps
from surface import scoring_link as L
from surface.eclectic import Eclectic


def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


PROJECT = {"id": "f8f8e02b-697b-4bda-8c3a-5fdc68ccca0d", "title": "33 Days"}
NOTE = {"id": "n1", "cue_number": "1m02", "episode": None, "text": "Softer   here, let the dialogue breathe",
        "by": "Anna Berg", "kind": "director", "task": False, "done": False, "at": "2026-12-20T10:00:00Z",
        "secs": 2.0, "image": False}


def sheet(**over):
    cues = [
        {"cue_number": "1m01", "title": "Opening", "episode": None, "in_tc": "01:00:00:00", "out_tc": "01:00:16:00",
         "version": "V1"},
        {"cue_number": "1m02", "title": "The Glass", "episode": None, "in_tc": "01:00:16:00", "out_tc": "01:00:26:16",
         "version": "V1.1"},
        {"cue_number": "1m03", "title": "New", "episode": None, "in_tc": "01:00:30:00", "out_tc": "", "duration": "0:05"},
        {"cue_number": "1m04", "title": "Unspotted", "episode": None, "in_tc": "", "out_tc": ""},
    ]
    out = {"project": {"title": "33 Days", "frame_rate": "24"}, "cues": cues, "director_notes": [NOTE]}
    out.update(over)
    return out


class Timecode(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(L.rates("24"), (24, 24.0))
        self.assertEqual(L.rates("25"), (25, 25.0))
        n, r = L.rates("23.976")
        self.assertEqual(n, 24)
        self.assertAlmostEqual(r, 23.976, places=3)
        self.assertEqual(L.rates("29.97 DF")[0], 30)
        self.assertEqual(L.rates(None), (24, 24.0))

    def test_frames(self):
        self.assertEqual(L.tc_frames("01:00:00:01", 24), 86401)
        self.assertEqual(L.tc_frames("01;00;00;01", 24), 86401)
        self.assertIsNone(L.tc_frames("01:00:00:24", 24))
        self.assertIsNone(L.tc_frames("soon", 24))
        self.assertEqual(L.frames_tc(86401, 24), "01:00:00:01")
        self.assertEqual(L.duration_secs("0:52"), 52)
        self.assertEqual(L.duration_secs("00:01:02"), 62)
        self.assertIsNone(L.duration_secs(""))

    def test_names(self):
        self.assertEqual(L.cue_number("1M09 Behind The Glass"), "1m09")
        self.assertIsNone(L.cue_number("hit"))
        self.assertEqual(L.episode_of("/x/Holod/EP03/Reel.kproj"), 3)
        self.assertEqual(L.episode_of("Episode 12 mix"), 12)
        self.assertIsNone(L.episode_of("/x/Deep/1m01.kproj"))

    def test_23976_runs_slow(self):
        # five minutes of timecode at 23.976 is 0.3 s longer in real time
        places = L.cue_places([{"cue_number": "2m01", "in_tc": "01:05:00:00"}], 86400, *L.rates("23.976"))
        self.assertAlmostEqual(places["2m01"][0], 300.3, places=2)

    def test_where_the_project_starts(self):
        cues = sheet()["cues"]
        # a marker already at 1m02: In TC 01:00:16:00 at 6 s → the project starts at 01:00:10:00
        self.assertEqual(L.start_from_markers(cues, [("1m02", 6.0)], 24, 24.0), L.tc_frames("01:00:10:00", 24))
        # one misplaced marker doesn't move the rest
        f = L.start_from_markers(cues, [("1m01", 0.0), ("1m02", 16.0), ("1m03", 99.0)], 24, 24.0)
        self.assertEqual(f, L.tc_frames("01:00:00:00", 24))
        self.assertEqual(L.start_from_cues(cues, 24), L.tc_frames("01:00:00:00", 24))
        self.assertIsNone(L.start_from_cues([{"in_tc": ""}], 24))


class Markers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mock = mock_eclectic.Mock()
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/Reel 1.kproj"
        self.sheet = sheet()
        self.asked = []

        def worker(path, params):
            self.asked.append((path, dict(params)))
            if path == "/monitor-cue-sheet":
                return self.sheet
            return {"cue": {"cue_number": params["cue_number"], "title": "x"}, "notes": [NOTE]}
        self.link = L.ScoringLink(worker, lambda p: PROJECT, store=Path(tmp.name, "link.json"))
        self.call = lambda n, a=None: self.mock.api(n, a or {})

    def cue_markers(self):
        return {m["title"]: (round(m["start_time"], 4), round(m["end_time"], 4))
                for m in self.mock.markers if m["track_handle"] == 200}

    def director(self):
        tr = next(h for h, t in self.mock.tracks.items() if t["name"] == "Director")
        return [m for m in self.mock.markers if m["track_handle"] == tr]

    def test_places_missing_cues_where_the_markers_say_the_project_starts(self):
        out = self.link.bring_in(self.call)
        # In TC = bar 1 = the marker's start. The two markers there get the file-name titles
        self.assertEqual((out["placed"], out["moved"], out["same"], out["no_tc"]), (1, 2, 0, 1))
        self.assertEqual((out["start_tc"], out["start_how"]), ("01:00:00:00", "markers"))
        m = self.cue_markers()
        self.assertEqual(m["1m01 Opening V1 01.00.00.00"], (0.0, 8.0))
        self.assertEqual(m["1m02 The Glass V1.1 01.00.16.00"], (8.0, 12.0))
        # 1m03 from 30 s for 5 s, through the tempo change (90 BPM after 16 s); no version in DS Scoring
        self.assertEqual(m["1m03 New 01.00.30.00"], (13.25, 15.125))
        self.assertEqual(m["hit"], (10.0, 0.0))                              # other markers untouched
        self.assertEqual(self.link.settings(self.mock.project_file)["start_tc"], "01:00:00:00")
        self.assertEqual(self.link.bring_in(self.call)["same"], 3)

    def test_the_version_in_the_marker_title_is_kept(self):
        self.link.bring_in(self.call)
        h = next(x["handle"] for x in self.mock.markers if x["title"].startswith("1m02"))
        self.call("set_marker_title", {"handle": h, "title": "1m02 The Glass v1.3 01.00.16.00"})
        out = self.link.bring_in(self.call)
        self.assertEqual((out["moved"], out["same"]), (1, 2))                 # only the case is tidied
        self.assertIn("1m02 The Glass V1.3 01.00.16.00", self.cue_markers())
        self.assertEqual(L.marker_title({"cue_number": "2m29", "title": "The Gift", "version": "1.2",
                                         "in_tc": "02:48:01:19"}), "2m29 The Gift 02.48.01.19")
        self.assertEqual(L.marker_title({"cue_number": "2m29", "title": "The Gift", "version": "V2",
                                         "in_tc": "02;48;01;19"}), "2m29 The Gift V2 02.48.01.19")
        self.assertEqual(L.version_of("1m10 Back V1.2.1 01.22.17.07"), "V1.2.1")
        self.assertIsNone(L.version_of("1m10 Vow 01.22.17.07"))

    def test_director_notes_once_and_taken_away_when_resolved(self):
        out = self.link.bring_in(self.call)
        self.assertEqual(out["notes_placed"], 1)
        [m] = self.director()
        self.assertEqual(m["title"], "1m02 · Anna: Softer here, let the dialogue breathe")
        self.assertAlmostEqual(m["start_time"], mock_eclectic.whole_at(16 + 2.0))     # 2 s into 1m02
        self.assertEqual(self.link.bring_in(self.call)["notes_placed"], 0)          # not twice
        self.sheet["director_notes"] = []                                            # resolved in DS Scoring
        out = self.link.bring_in(self.call)
        self.assertEqual((out["notes_placed"], out["notes_removed"]), (0, 1))
        self.assertEqual(self.director(), [])

    def test_a_renamed_director_marker_stays(self):
        self.link.bring_in(self.call)
        [m] = self.director()
        self.call("set_marker_title", {"handle": m["handle"], "title": "keep this"})
        self.sheet["director_notes"] = []
        self.assertEqual(self.link.bring_in(self.call)["notes_removed"], 0)
        self.assertEqual([x["title"] for x in self.director()], ["keep this"])

    def test_a_moved_cue_moves_its_marker(self):
        self.link.bring_in(self.call)
        self.sheet["cues"][1] = dict(self.sheet["cues"][1], in_tc="01:00:20:00", title="The Glass Rev")
        out = self.link.bring_in(self.call)
        self.assertEqual(out["moved"], 1)
        self.assertEqual(self.cue_markers()["1m02 The Glass Rev V1.1 01.00.20.00"][0], round(mock_eclectic.whole_at(20), 4))

    def test_start_set_on_the_ipad_wins(self):
        self.link.set_setting(self.mock.project_file, start_tc="00:59:58:00", start_how="set")
        out = self.link.bring_in(self.call)
        self.assertEqual((out["start_tc"], out["start_how"]), ("00:59:58:00", "set"))
        self.assertEqual(out["moved"], 2)
        self.assertEqual(self.cue_markers()["1m01 Opening V1 01.00.00.00"][0], round(mock_eclectic.whole_at(2), 4))

    def test_no_cue_track_makes_one(self):
        self.mock.markers = [m for m in self.mock.markers if m["track_handle"] != 200]
        self.mock.tracks.pop(200)
        self.mock.order = [o for o in self.mock.order if o[0] != 200]
        out = self.link.bring_in(self.call)
        self.assertTrue(out["track_made"])
        self.assertEqual(out["start_how"], "assumed")              # nothing to go by: the first cue's hour
        self.assertEqual(out["placed"], 3)

    def test_episodes(self):
        for i, c in enumerate(self.sheet["cues"]):
            c["episode"] = 1 if i < 2 else 2
        with self.assertRaises(L.NeedEpisode) as e:
            self.link.bring_in(self.call)
        self.assertEqual(e.exception.episodes, [1, 2])
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/EP02/Reel.kproj"
        out = self.link.bring_in(self.call)
        self.assertEqual(out["placed"], 1)                          # 1m03; 1m04 has no In TC
        self.assertIn("1m03 New 01.00.30.00", self.cue_markers())

    def test_a_cue_project_takes_only_its_cue(self):
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m03 New.kproj"
        self.link.set_setting(self.mock.project_file, start_tc="01:00:30:00")
        out = self.link.bring_in(self.call)
        self.assertEqual((out["placed"], out["same"], out["moved"]), (1, 0, 0))
        self.assertEqual(self.cue_markers()["1m03 New 01.00.30.00"], (0.0, 2.5))

    def test_a_cue_project_puts_its_cue_at_bar_1(self):
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m03 New/1m03 New v2.kproj"
        out = self.link.bring_in(self.call)
        self.assertEqual((out["start_how"], out["cue_bar"], out["start_tc"]), ("bar", 1, "01:00:30:00"))
        self.assertEqual(self.mock.whole, 0.0)
        self.assertEqual(self.cue_markers()["1m03 New 01.00.30.00"], (0.0, 2.5))
        # re-spotted in DS Scoring: still at bar 1, the start moves instead
        self.sheet["cues"][2] = dict(self.sheet["cues"][2], in_tc="01:00:31:00")
        out = self.link.bring_in(self.call)
        self.assertEqual(out["start_tc"], "01:00:31:00")
        self.assertEqual(self.cue_markers()["1m03 New 01.00.31.00"], (0.0, 2.5))
        # another bar, set on the iPad: 4 bars of 4/4 at 120 before it
        self.link.set_setting(self.mock.project_file, cue_bar=5)
        out = self.link.bring_in(self.call)
        self.assertEqual((out["cue_bar"], out["start_tc"]), (5, "01:00:23:00"))
        self.assertEqual(self.cue_markers()["1m03 New 01.00.31.00"][0], 4.0)
        # a start timecode set on the iPad still wins
        self.link.set_setting(self.mock.project_file, start_tc="01:00:30:00", start_how="set")
        self.link.bring_in(self.call)
        self.assertEqual(self.cue_markers()["1m03 New 01.00.31.00"], (0.5, 3.0))

    def test_a_cue_project_shows_its_cue_anywhere(self):
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m02 The Glass.kproj"
        st = {"connected": True, "markers_rev": 0, "project_rev": 0, "transport": {"whole": 0.5}}
        self.link.follow(self.call, st)                       # in 1m01's marker, but this is 1m02's project
        self.assertEqual(self.link.snapshot()["cue"]["cue"], "1m02")
        self.link.follow(self.call, dict(st, transport={"whole": 30.0}))
        self.assertEqual(self.link.snapshot()["cue"]["cue"], "1m02")

    def test_a_later_cue_bar_follows_the_count_in_read_at_bar_1(self):
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m03 New.kproj"
        self.link.set_setting(self.mock.project_file, cue_bar=5)
        self.mock.meters = [(0.0, (3, 4)), (3.0, (5, 8))]       # the cue changes meter at bar 5
        self.mock.seek(7.0)                                       # stopped, somewhere in the cue
        out = self.link.bring_in(self.call)
        self.assertEqual(self.mock.whole, 0.0)                    # it jumped to the start to look
        # 4 bars of 3/4 = 3 whole notes = 6 s at 120: In 01:00:30:00 sits at bar 5
        self.assertEqual(out["start_tc"], "01:00:24:00")
        self.mock.seek(7.0)
        self.link.bring_in(self.call)
        self.assertEqual(self.mock.whole, 7.0)                    # known now: no second jump

    def test_a_later_cue_bar_while_playing_or_set(self):
        self.mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m03 New.kproj"
        self.link.set_setting(self.mock.project_file, cue_bar=5)
        self.mock.meters = [(0.0, (7, 8))]
        self.mock.playing = True
        self.mock.seek(7.0)
        out = self.link.bring_in(self.call)
        self.assertEqual((out["start_tc"], self.mock.whole), ("01:00:22:00", 7.0))   # never jumps while playing: 4/4
        self.link.set_setting(self.mock.project_file, meter="7/8")
        self.assertEqual(self.link.bring_in(self.call)["start_tc"], "01:00:23:00")    # 3.5 whole notes = 7 s

    def test_count_in_seen_while_working_and_forgotten_on_a_change(self):
        f = self.mock.project_file
        st = {"connected": True, "markers_rev": 0, "project_rev": 0, "meter_rev": 0,
              "transport": {"whole": 0.4, "ts": [6, 8]}}
        self.link.follow(self.call, st)
        self.assertEqual(self.link.settings(f)["meter_read"], "6/8")
        self.link.follow(self.call, dict(st, transport={"whole": 9.0, "ts": [4, 4]}))   # later bars say nothing
        self.assertEqual(self.link.settings(f)["meter_read"], "6/8")
        self.link.follow(self.call, dict(st, meter_rev=1, transport={"whole": 9.0, "ts": [4, 4]}))
        self.assertNotIn("meter_read", self.link.settings(f))

    def test_the_cue_whose_music_plays(self):
        self.sheet["cues"][1] = dict(self.sheet["cues"][1], in_tc="01:00:12:00")
        self.link.bring_in(self.call)                 # 1m01 0–8 (music from 4), 1m02 6–12 (music from 10)
        self.link.read_ranges(self.call)
        self.assertEqual(self.link.cue_at(7.0)[2], "1m01")       # 1m02's count-in over 1m01's end
        self.assertEqual(self.link.cue_at(10.5)[2], "1m02")
        self.assertEqual(self.link.cue_at(2.0)[2], "1m01")

    def test_follows_the_playhead(self):
        st = lambda whole, rev=0: {"connected": True, "markers_rev": rev, "project_rev": 0,
                                   "transport": {"whole": whole}}
        self.assertTrue(self.link.follow(self.call, st(9.0)))
        v = self.link.snapshot()["cue"]
        self.assertEqual((v["cue"], v["title"], v["loading"]), ("1m02", "1m02 The Glass", False))
        self.assertEqual(v["notes"][0]["id"], "n1")
        self.assertEqual(self.asked[-1], ("/monitor-cue-notes", {"project_id": PROJECT["id"], "cue_number": "1m02"}))
        n = len(self.asked)
        self.assertFalse(self.link.follow(self.call, st(9.5)))      # same cue: no new read
        self.assertEqual(len(self.asked), n)
        self.link.follow(self.call, st(20.0))                         # past the last cue
        self.assertIsNone(self.link.snapshot()["cue"]["cue"])
        self.link.follow(self.call, st(9.0))                          # back: cached at once
        self.assertEqual(self.link.snapshot()["cue"]["notes"][0]["id"], "n1")
        # a new marker shows up once markers change
        self.link.bring_in(self.call)
        self.link.follow(self.call, st(14.0, rev=1))
        self.assertEqual(self.link.snapshot()["cue"]["cue"], "1m03")


class Live(unittest.TestCase):
    def test_from_the_ipad(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mock = mock_eclectic.Mock()
        mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/Reel 1.kproj"
        msrv = mock_eclectic.make_server(mock, port=0)
        threading.Thread(target=msrv.serve_forever, daemon=True).start()
        self.addCleanup(msrv.shutdown)
        ecl = Eclectic(port=msrv.server_address[1])
        link = L.ScoringLink(lambda p, q: sheet() if p == "/monitor-cue-sheet" else {"cue": {}, "notes": [NOTE]},
                             lambda p: PROJECT, store=Path(tmp.name, "link.json"))
        hub = S.Hub(actions.Runner(eclectic=ecl), ecl, page_dirs=(tmp.name,),
                    snaps=Snaps.Store(Path(tmp.name, "s.json")), link=link)
        self.assertEqual(hub.act({"block": "eclectic.scoring", "op": "markers"}), "placing markers")
        self.assertTrue(wait(lambda: not link.busy and link.last))
        snap = hub.snapshot()["link"]
        self.assertEqual((snap["last"]["placed"], snap["last"]["notes_placed"]), (1, 1))
        self.assertEqual(snap["settings"]["start_tc"], "01:00:00:00")
        self.assertEqual(hub.act({"block": "eclectic.scoring", "op": "settings", "start_tc": "00:59:58:00",
                                  "episode": "3"}), "saved")
        self.assertEqual({k: v for k, v in hub.snapshot()["link"]["settings"].items() if k != "meter_read"},
                         {"start_tc": "00:59:58:00", "start_how": "set", "episode": 3})
        with self.assertRaises(ValueError):
            hub.act({"block": "eclectic.scoring", "op": "settings", "start_tc": "soon"})
        hub.act({"block": "eclectic.scoring", "op": "settings", "start_tc": "00:59:58", "cue_bar": "9"})
        self.assertEqual(hub.snapshot()["link"]["settings"]["cue_bar"], 9)
        with self.assertRaises(ValueError):
            hub.act({"block": "eclectic.scoring", "op": "settings", "cue_bar": "five"})
        self.assertEqual(hub.snapshot()["link"]["settings"]["start_tc"], "00:59:58:00")
        # the playhead into 1m02: the follow thread reads its notes
        hub.set_eclectic({"connected": True, "markers_rev": 1, "project_rev": 0, "transport": {"whole": 9.0}})
        self.assertTrue(wait(lambda: hub.snapshot()["link"]["cue"]["notes"]))
        self.assertEqual(hub.snapshot()["link"]["cue"]["cue"], "1m02")

    def test_export_cue(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mock = mock_eclectic.Mock()
        mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/Reel 1.kproj"
        msrv = mock_eclectic.make_server(mock, port=0)
        threading.Thread(target=msrv.serve_forever, daemon=True).start()
        self.addCleanup(msrv.shutdown)
        ecl = Eclectic(port=msrv.server_address[1])
        hub = S.Hub(actions.Runner(eclectic=ecl), ecl, page_dirs=(tmp.name,),
                    snaps=Snaps.Store(Path(tmp.name, "s.json")))
        mock.markers[0]["title"] = "1m01 Opening V1.1 01.00.00.00"
        # playhead in 1m01's music (bars 1–8 of it, music from bar 5): that cue, named after its marker
        hub.set_eclectic({"connected": True, "transport": {"whole": 5.0}})
        hub.export_poll = 0.01
        self.assertEqual(hub.act({"block": "eclectic.scoring", "op": "export"}), "exporting 1m01 Opening V1.1 01.00.00.00")
        req = mock.exports[-1]
        self.assertEqual(req["name"], "1m01 Opening V1.1 01.00.00.00")
        self.assertEqual(req["ranges"], [{"name": "", "start": 0.0, "end": 16.0}])
        self.assertEqual((req["formats"], req["bits_per_sample"], req["extend_for_tails"]), (["wav"], 24, True))
        self.assertNotIn("index", req)
        with self.assertRaises(RuntimeError):
            hub.act({"block": "eclectic.scoring", "op": "export"})          # one at a time
        self.assertTrue(wait(lambda: not hub.snapshot()["export"]["busy"]))
        self.assertEqual(hub.snapshot()["export"]["last"]["name"], "1m01 Opening V1.1 01.00.00.00")
        # 1m02's count-in over 1m01's end is still 1m01; past it, 1m02 (90 BPM after 16 s)
        hub.set_eclectic({"connected": True, "transport": {"whole": 9.0}})
        hub.act({"block": "eclectic.scoring", "op": "export"})
        self.assertEqual(mock.exports[-1]["name"], "1m02 The Glass")
        self.assertTrue(wait(lambda: not hub.snapshot()["export"]["busy"]))
        # nowhere near a cue
        hub.set_eclectic({"connected": True, "transport": {"whole": 40.0}})
        with self.assertRaises(RuntimeError) as e:
            hub.act({"block": "eclectic.scoring", "op": "export"})
        self.assertIn("playhead", str(e.exception))
        # a cue project exports its own cue wherever the playhead is
        mock.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m02 The Glass/1m02 The Glass.kproj"
        hub.act({"block": "eclectic.scoring", "op": "export"})
        self.assertEqual(mock.exports[-1]["name"], "1m02 The Glass")
        self.assertEqual(L.file_name("1m03 A/B: Twins"), "1m03 A-B- Twins")

    def test_set_timecode_opens_eclectics_window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mock = mock_eclectic.Mock()
        msrv = mock_eclectic.make_server(mock, port=0)
        threading.Thread(target=msrv.serve_forever, daemon=True).start()
        self.addCleanup(msrv.shutdown)
        ecl = Eclectic(port=msrv.server_address[1])
        hub = S.Hub(actions.Runner(eclectic=ecl), ecl, page_dirs=(tmp.name,),
                    snaps=Snaps.Store(Path(tmp.name, "s.json")))          # works without DS Monitor too
        self.assertEqual(hub.act({"block": "eclectic.scoring", "op": "timecode"}),
                         "opened Set Project Timecode at Playhead...")
        self.assertEqual(mock.opened, "Set Project Timecode at Playhead...")
        only_plain = lambda n, a=None: (["Set Project Timecode..."] if n == "search_commands" else None)
        self.assertEqual(S.timecode_command(only_plain), "Set Project Timecode...")
        self.assertIsNone(S.timecode_command(lambda n, a=None: [{"name": "Undo"}]))

    def test_without_ds_monitor(self):
        hub = S.Hub(actions.Runner(), Eclectic(port=1), page_dirs=())
        with self.assertRaises(RuntimeError):
            hub.act({"block": "eclectic.scoring", "op": "markers"})


if __name__ == "__main__":
    unittest.main()
