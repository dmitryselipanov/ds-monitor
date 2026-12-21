"""A stand-in Eclectic: the same HTTP calls and event feed for a few made-up tracks, to build and
test the surface without Eclectic running.

    python3 -m surface.mock_eclectic [port]          (default 17525, Eclectic's own port)

Only what the surface uses is here. Calls answer {"returned": …} or {"error": …} like Eclectic.
"""

import json
from pathlib import Path
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import ws

TRACKS = [
    {"handle": 3, "name": "Violins 1", "type": "Instrument", "color": {"r": 26, "g": 120, "b": 239, "a": 255},
     "arts": ["Legato", "Long", "Long Con Sord", "Spiccato", "Pizzicato", "Tremolo", "Harmonics"],
     "fx": ["Pro-Q 4", "Gain"], "inst": "SINE Player"},
    {"handle": 4, "name": "Horns a4", "type": "Instrument", "color": {"r": 232, "g": 160, "b": 40, "a": 255},
     "arts": ["Long", "Staccato", "Rips"], "fx": [], "inst": "SINE Player"},
    {"handle": 5, "name": "Pads", "type": "Instrument", "color": {"r": 140, "g": 90, "b": 220, "a": 255},
     "arts": [], "fx": ["Valhalla Room", "Pro-C 2", "Pro-L 2"], "inst": "Pigments"},
]


def _inst(h, name, rgb, inst="SINE Player"):
    return {"handle": h, "name": name, "type": "Instrument", "color": dict(zip("rgba", rgb + (255,))),
            "arts": [], "fx": [], "inst": inst}


def _folder(h, name, rgb):
    return {"handle": h, "name": name, "type": "Folder", "color": dict(zip("rgba", rgb + (255,))),
            "arts": [], "fx": [], "inst": None}


# a small template: folders with tracks, in track-list order (handle, depth, parent)
TRACKS += [_folder(100, "Strings", (26, 120, 239)), _inst(6, "Violins 2", (26, 120, 239)),
           _inst(7, "Violas", (26, 120, 239)), _inst(8, "Celli", (26, 120, 239)), _inst(9, "Basses", (26, 120, 239)),
           _folder(101, "Brass", (232, 160, 40)), _inst(10, "Trumpets", (232, 160, 40)),
           _folder(103, "Low Brass", (232, 160, 40)), _inst(11, "Trombones", (232, 160, 40)),
           _folder(102, "Synths", (140, 90, 220)), _inst(12, "Bass Synth", (140, 90, 220), "Pigments"),
           dict(_inst(13, "Choir Audio", (90, 200, 160)), type="Audio", inst=None),
           dict(_inst(200, "Cue", (200, 200, 200)), type="Marker", inst=None)]
ORDER = [(100, 0, 0), (3, 1, 100), (6, 1, 100), (7, 1, 100), (8, 1, 100), (9, 1, 100),
         (101, 0, 0), (4, 1, 101), (10, 1, 101), (103, 1, 101), (11, 2, 103),
         (102, 0, 0), (5, 1, 102), (12, 1, 102), (13, 1, 102), (200, 0, 0)]
TAGS = {3: ["strings", "high"], 6: ["strings", "high"], 7: ["strings"], 8: ["strings", "low"],
        9: ["strings", "low"], 4: ["brass"], 10: ["brass"], 11: ["brass", "low"], 5: ["synth"], 12: ["synth"], 13: ["live"]}
PRESETS = [("Strings", 0, True), ("Warm Strings", 1, False), ("Bright Strings", 1, False),
           ("Synth", 0, True), ("Soft Pad", 1, False)]
EFFECTS = ["Gain", "Compressor", "Reverb", "Pro-Q 4", "Pro-C 2", "Valhalla Room", "Pro-L 2", "Saturator"]


# a project with two cues on a "Cue" marker track; 120 BPM for 8 bars (16 s), then 90 BPM
MARKERS = [{"handle": 1, "track_handle": 200, "title": "1m01 Opening", "start_time": 0.0, "end_time": 8.0},
           {"handle": 2, "track_handle": 200, "title": "1m02 The Glass", "start_time": 8.0, "end_time": 12.0},
           {"handle": 3, "track_handle": 200, "title": "hit", "start_time": 10.0, "end_time": 0.0}]
NOTES = {3: [(0.0, 2.0, 67, 0), (2.0, 4.0, 69, 0), (9.0, 10.0, 72, 0), (10.0, 11.0, 74, 2)],
         8: [(8.0, 12.0, 48, 0)],
         5: [(0.0, 8.0, 60, 0)]}
PLAIN_ART = {"production": "Arco", "position": "Ordinario", "stroke": "Normale", "reiteration": "None",
             "pitch": "Stopped", "length": "Auto", "stress": "None", "onset": "None", "release": "None",
             "legato": "Auto", "con_sordino": False, "tie_to_next": False, "trill_interval": 0}
ARTS = {(3, 1): {"con_sordino": True}, (3, 2): {"reiteration": "Tremolo"}, (8, 0): {"production": "Pizzicato"}}
REGIONS = {13: [(16.0, 8.0, 0), (30.0, 2.0, 32)]}     # seconds: start, length, flags
SAMPLE_RATE = 48000


def secs_at(whole):
    return whole * 2.0 if whole <= 8 else 16.0 + (whole - 8) * 4 * 60 / 90


def whole_at(secs):
    return secs / 2.0 if secs <= 16 else 8 + (secs - 16) * 90 / 240


def _norm(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())


COMMANDS = ["Play / Stop", "Toggle Cycle", "Undo", "Redo", "Save", "Go To Start", "Set Project Timecode...", "Set Project Timecode at Playhead...",
            "Open Instrument Editor", "Activate/Deactivate Track"]


AXES = {  # notation axes Eclectic gives each patch
    "Legato": {"legato": "Legato"}, "Long": {"length": "Sustained"},
    "Long Con Sord": {"length": "Sustained"}, "Spiccato": {"length": "Staccato"},
    "Staccato": {"length": "Staccato"}, "Pizzicato": {"production": "Pizzicato"},
    "Tremolo": {"reiteration": "Tremolo"}, "Harmonics": {"pitch": "Harmonic"}, "Rips": {"onset": "Rip"},
}


class Mock:
    def __init__(self):
        self.lock = threading.Lock()
        self.tracks = {t["handle"]: dict(t, mute=False, solo=False, volume=1.0, pan=0.0, active=0)
                       for t in TRACKS}
        self.selected = [3]
        self.playing = False
        self.cycle = False
        self.bar = 1
        self.clients = []          # (Connection, set of subscriptions)
        self.calls = []            # (name, args) log for tests
        self.seq = 0
        self.notes_selected = 0
        self.midi = []             # bytes sent with send_midi
        self.params = {}           # (plugin handle, id) → value
        self.filter = ""           # the track list's search box
        self.markers = [dict(m) for m in MARKERS]
        self.exports = []               # run_export requests, newest last
        self.export_left = 0            # get_export_status calls until the stand-in export finishes
        self.order = list(ORDER)
        self.whole = 0.0           # playhead, whole notes
        self.meters = [(0.0, (4, 4))]   # (from whole note, time signature)
        self.project_file = "/Users/me/Documents/PROJECTS/33 Days/1m01 Opening.kproj"

    # events -----------------------------------------------------------------------------------
    def emit(self, name, **args):
        with self.lock:
            self.seq += 1
            frame = {"event": name, "seq": self.seq, "time": round(time.monotonic(), 3), "args": args}
            clients = list(self.clients)
        for conn, subs in clients:
            if any(s == "*" or s == name or (s.endswith("*") and name.startswith(s[:-1])) for s in subs):
                try:
                    conn.send_json(frame)
                except OSError:
                    pass

    def meter_at(self, whole):
        return [m for at, m in self.meters if at <= whole + 1e-9][-1]

    def seek(self, whole):
        self.whole = float(whole)
        self.bar = int(whole) + 1
        self.emit("transportSeeked")

    def select_notes(self, n, track=3):
        self.notes_selected = n
        self.emit("selectedNotesChanged", track_handle=track if n else 0, count=n)

    def focus_editor(self, editor: int):
        self.emit("focusedEditorChanged", editor=editor)

    def touch_param(self, plugin_handle, pid, value):
        """A knob moved in a plug-in's own window."""
        self.params[(plugin_handle, pid)] = value
        track = plugin_handle // 1000 if plugin_handle >= 1000 else plugin_handle // 100
        self.emit("pluginParameterChanged", track_handle=track, plugin_handle=plugin_handle,
                  parameter_index=pid, value=value)

    def select(self, handle):
        self.selected = [handle] if handle else []
        self.emit("selectedTracksChanged", count=len(self.selected))

    def _matches(self, query):
        """The track list's search: every term must match; #tag terms match tags."""
        terms = str(query or "").split()
        out = []
        for h, depth, parent in self.order:
            tr = self.tracks[h]
            ok = True
            for term in terms:
                if term.startswith("#"):
                    ok = ok and term[1:].lower() in TAGS.get(h, [])
                else:
                    ok = ok and _norm(term) in _norm(tr["name"])
            if ok:
                out.append(tr)
        return out

    # calls ------------------------------------------------------------------------------------
    def api(self, name, a):
        self.calls.append((name, a))
        t = lambda key="handle": self._track(a.get(key))
        if name == "get_selected_tracks":
            return [{k: self.tracks[h][k] for k in ("handle", "name", "type", "color")}
                    for h in self.selected]
        if name == "get_track_mix_state":
            tr = t()
            import math
            db = -150 if tr["volume"] <= 0 else round(20 * math.log10(tr["volume"]), 4)
            return {"volume": tr["volume"], "volume_db": db, "pan": tr["pan"], "mute": tr["mute"],
                    "solo": tr["solo"], "format": "Stereo"}
        if name == "get_track_articulations":
            tr = t("track_handle")
            return {"plugin_handle": tr["handle"] * 100 if tr["arts"] else 0,
                    "active_index": tr["active"] if tr["arts"] else -1,
                    "patches": [{"name": n, "legato": AXES.get(n, {}).get("legato", "None"),
                                 "notation_axes": dict({"production": "Arco", "length": "Auto"}, **AXES.get(n, {}))}
                                for n in tr["arts"]]}
        if name == "get_track_full":
            tr = t()
            return {"handle": tr["handle"], "name": tr["name"], "instrument_handle": tr["handle"] * 100,
                    "instrument_name": tr["name"] + " - patch"}
        if name == "get_loaded_instruments":
            return [{"track_handle": h, "name": x["name"], "instrument": x["inst"], "status": "Loaded"}
                    for h, x in self.tracks.items() if x["inst"]]
        if name == "get_workspaces":
            return [{"handle": 1, "name": self.project_file.rsplit("/", 1)[-1].rsplit(".", 1)[0],
                     "file_name": self.project_file, "is_active": True}]
        if name == "get_markers":
            return [dict(m, flags=0, group_handle=0) for m in self.markers
                    if a.get("track_handle") in (None, m["track_handle"])]
        if name == "create_marker_track":
            h = max(self.tracks) + 1
            self.tracks[h] = dict(_inst(h, a["name"], (200, 200, 200)), type="Marker", inst=None,
                                  mute=False, solo=False, volume=1.0, pan=0.0, active=0)
            self.order.append((h, 0, 0))
            self.emit("trackCreated", track_handle=h)
            return h
        if name == "batch_create_markers":
            rows = []
            for m in a["markers"]:
                tr = m.get("track_handle", a.get("track_handle"))
                if self.tracks.get(tr, {}).get("type") != "Marker":
                    rows.append({"handle": 0, "title": m.get("title", ""), "error": "not a marker track"})
                    continue
                h = max([x["handle"] for x in self.markers] + [0]) + 1
                self.markers.append({"handle": h, "track_handle": tr, "title": m["title"],
                                     "start_time": float(m["start"]), "end_time": float(m.get("end") or 0)})
                rows.append({"handle": h, "title": m["title"], "error": ""})
            self.emit("markerCreated")
            return rows
        if name in ("set_marker_start", "set_marker_end", "set_marker_title", "delete_marker"):
            m = next(x for x in self.markers if x["handle"] == a["handle"])
            if name == "delete_marker":
                self.markers.remove(m)
                self.emit("markerDeleted", handle=m["handle"])
                return None
            if name == "set_marker_start":
                if m["end_time"] and a["start"] > m["end_time"]:
                    raise ValueError("start passes the end")
                m["start_time"] = float(a["start"])
            elif name == "set_marker_end":
                if a["end"] and a["end"] < m["start_time"]:
                    raise ValueError("end before the start")
                m["end_time"] = float(a["end"])
            else:
                m["title"] = a["title"]
            self.emit("markerChanged", handle=m["handle"])
            return None
        if name == "get_notes":
            hs = [a["track_handle"]] if "track_handle" in a else list(NOTES)
            return [{"handle": h * 100 + i, "track_handle": h, "start_time": s0, "end_time": e0, "pitch": p0,
                     "velocity": 0.8, "flags": f0, "articulation": dict(PLAIN_ART, **ARTS.get((h, i), {}))}
                    for h in hs for i, (s0, e0, p0, f0) in enumerate(NOTES.get(h, []))]
        if name == "get_audio_regions":
            tr = t("track_handle")
            if tr["type"] != "Audio":
                return []
            return [{"handle": 900 + i, "track_handle": tr["handle"], "position": int(s0 * SAMPLE_RATE),
                     "duration": int(l0 * SAMPLE_RATE), "flags": f0} for i, (s0, l0, f0) in enumerate(REGIONS.get(tr["handle"], []))]
        if name == "list_audio_devices":
            return {"current_sample_rate": SAMPLE_RATE, "current_block_size": 256}
        if name == "musical_time_to_seconds":
            return secs_at(float(a["bars"]))
        if name == "seconds_to_musical_time":
            return whole_at(float(a["seconds"]))
        if name == "get_tracks":
            return [{k: self.tracks[h][k] for k in ("handle", "name", "type", "color")} for h, _, _ in self.order]
        if name == "get_track_tree":
            return [{"handle": h, "name": self.tracks[h]["name"], "type": self.tracks[h]["type"],
                     "depth": d, "parent_handle": p} for h, d, p in self.order]
        if name == "get_track_tags":
            return list(TAGS.get(t()["handle"], []))
        if name == "search_tracks":
            return [{k: tr[k] for k in ("handle", "name", "type", "color")} for tr in self._matches(a.get("query"))]
        if name == "search":
            self.filter = str(a.get("text") or "")
            hits = self._matches(self.filter) if self.filter else []
            if hits and self.selected != [hits[0]["handle"]]:
                self.select(hits[0]["handle"])
            return None
        if name == "get_instrument_presets":
            return [{"name": n, "path": f"/Presets/{n}.instrumentpreset", "depth": d, "is_folder": f}
                    for n, d, f in PRESETS]
        if name == "apply_instrument_preset":
            tr = t("track_handle")
            if a.get("preset_name") not in [n for n, _, f in PRESETS if not f]:
                raise KeyError(f"no preset {a.get('preset_name')!r}")
            tr["inst"] = "SINE Player"
            self.emit("trackInstrumentReplaced", track_handle=tr["handle"])
            return None
        if name == "get_installed_effects":
            return [{"name": n, "format": "Vst3"} for n in EFFECTS]
        if name == "create_insert_effect":
            if a.get("plugin_name") not in EFFECTS:
                raise KeyError(f"{a.get('plugin_name')!r} isn't installed")
            tr = self._track(a.get("chain_handle", 0) // 10)
            tr["fx"].append(a["plugin_name"])
            self.emit("insertEffectCreated", chain_handle=a["chain_handle"])
            return None
        if name == "get_automation_parameters":
            t("track_handle")
            return [{"handle": 57, "name": "Modulation", "kind": "cc", "cc_number": 1},
                    {"handle": 58, "name": "Vibrato", "kind": "cc", "cc_number": 21},
                    {"handle": 59, "name": "Cutoff", "kind": "plugin", "cc_number": -1}]
        if name == "send_midi":
            b = a.get("bytes")
            if not (isinstance(b, list) and b and all(isinstance(x, int) and 0 <= x <= 255 for x in b)):
                raise ValueError("bytes is a list of MIDI bytes")
            self.midi.append(b)
            return 1
        if name == "apply_playback_articulation_to_selected_notes":
            if not self.notes_selected:
                return 0
            return self.notes_selected
        if name in ("set_selected_note_velocities", "transpose_selected_notes",
                    "transpose_selected_notes_in_key", "duplicate_selected_notes",
                    "duplicate_selected_notes_in_key", "select_every_nth_selected_note"):
            return self.notes_selected
        if name == "get_primary_effect_chain":
            return t("track_handle")["handle"] * 10
        if name == "get_effects":
            tr = self._track(a.get("chain_handle", 0) // 10)
            return [{"handle": tr["handle"] * 1000 + i, "chain_handle": a["chain_handle"],
                     "type": "Insert", "plugin_name": n} for i, n in enumerate(tr["fx"])]
        if name == "set_track_mute":
            tr = t("track_handle")
            tr["mute"] = bool(a["muted"])
            self.emit("trackMuteChanged", track_handle=tr["handle"], muted=tr["mute"])
            return None
        if name == "set_track_solo":
            tr = t("track_handle")
            tr["solo"] = bool(a["soloed"])
            self.emit("trackSoloChanged", track_handle=tr["handle"], soloed=tr["solo"])
            return None
        if name == "set_track_volume":
            tr = t("track_handle")
            v = float(a["value"])
            tr["volume"] = 10 ** (v / 20) if a.get("db") else v
            self.emit("trackVolumeChanged", track_handle=tr["handle"], volume=tr["volume"])
            return None
        if name == "set_track_pan":
            tr = t("track_handle")
            tr["pan"] = max(-1.0, min(1.0, float(a["pan"])))
            self.emit("trackPanChanged", track_handle=tr["handle"], pan=tr["pan"])
            return None
        if name == "set_playback_articulation":
            tr = t("track_handle")
            if a.get("name") not in tr["arts"]:
                raise KeyError(f"no articulation {a.get('name')!r}")
            tr["active"] = tr["arts"].index(a["name"])
            self.emit("activeArticulationChanged", track_handle=tr["handle"], articulation_index=tr["active"])
            return None
        if name == "set_plugin_parameter":
            self.params[(a["plugin_handle"], a["param_id"])] = a["value"]
            return None
        if name == "get_transport_state":
            return {"bar": self.bar, "beat": 1, "sixteenth": 1, "tick": 0,
                    "position_text": f"{self.bar}.1.1.00", "tempo": 120, "is_playing": self.playing,
                    "is_recording": False, "cycle_enabled": self.cycle, "musical_time": self.whole,
                    "time_signature_numerator": self.meter_at(self.whole)[0],
                    "time_signature_denominator": self.meter_at(self.whole)[1],
                    "seconds": secs_at(self.whole)}
        if name == "get_export_defaults":
            return {"index": -1, "folder": str(Path(self.project_file).parent), "name": Path(self.project_file).stem,
                    "formats": ["wav"], "output_formats": ["stereo"], "encoding": "pcm", "bits_per_sample": 24,
                    "sample_rate": 48000, "export_master_channel": True, "mode": "foreground",
                    "extend_for_tails": True, "track_handles": [], "ranges": [{"name": "", "start": 0, "end": 60.0}]}
        if name == "get_export_status":
            left = self.export_left
            if left:
                self.export_left -= 1
            return {"running": bool(left), "stage": "rendering" if left else "idle",
                    "progress": 0.5 if left else 0, "pass_index": 0, "pass_count": 1 if left else 0}
        if name == "run_export":
            if self.export_left:
                raise RuntimeError("An export is already running")
            if not str(a.get("name") or "").strip():
                raise ValueError("name must not be empty")
            self.exports.append(dict(a))
            self.export_left = 2
            return None
        if name == "search_commands":
            words = str(a.get("query", "")).lower().split()
            return sorted(c for c in COMMANDS if all(w in c.lower() for w in words))
        if name == "run_command":
            cmd = a.get("name")
            if cmd == "Play / Stop":
                self.playing = not self.playing
                self.emit("transportStarted" if self.playing else "transportStopped")
            elif cmd == "Toggle Cycle":
                self.cycle = not self.cycle
                self.emit("transportCycleChanged", enabled=self.cycle)
            elif cmd == "Go To Start":
                self.seek(0.0)
            elif cmd.startswith("Set Project Timecode"):
                self.opened = cmd
            elif cmd not in ("Undo", "Redo", "Save"):
                raise KeyError(f"unknown command {cmd!r}")
            return None
        raise KeyError(f"unknown function {name!r}")

    def _track(self, h):
        if h not in self.tracks:
            raise KeyError(f"no track {h!r}")
        return self.tracks[h]


def make_server(mock: Mock, host="127.0.0.1", port=17525) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self.path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            n = int(self.headers.get("Content-Length") or 0)
            try:
                args = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return self._json(400, {"error": "body isn't JSON"})
            try:
                out = mock.api(self.path[5:], args)
            except (KeyError, TypeError, ValueError) as e:
                return self._json(400, {"error": str(e).strip("'\"")})
            self._json(200, {} if out is None else {"returned": out})

        def do_GET(self):
            if self.path != "/events":
                return self._json(404, {"error": "not found"})
            conn = ws.server_handshake(self)
            if conn is None:
                return self._json(400, {"error": "WebSocket only"})
            subs = set()
            entry = (conn, subs)
            conn.send_json({"hello": {"api": "eclectic-events", "version": 1, "events": 185}})
            with mock.lock:
                mock.clients.append(entry)
            try:
                while True:
                    msg = json.loads(conn.recv_text())
                    if "subscribe" in msg:
                        names = msg["subscribe"]
                        names = [names] if isinstance(names, str) else names
                        subs.update(n for n in names if isinstance(n, str))
                        conn.send_json({"ok": "subscribe", "events": names, "unknown": []})
                    elif "ping" in msg:
                        conn.send_json({"pong": msg["ping"]})
                    elif "throttle_ms" in msg:
                        conn.send_json({"ok": "throttle_ms"})
            except (ws.Closed, OSError, json.JSONDecodeError):
                pass
            finally:
                with mock.lock:
                    if entry in mock.clients:
                        mock.clients.remove(entry)
                conn.close()

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 17525
    mock = Mock()
    srv = make_server(mock, port=port)
    print(f"stand-in Eclectic on http://127.0.0.1:{port}  (type a track handle + Enter to select it:"
          f" {', '.join(str(h) for h in mock.tracks)}; p play; n4 select notes; e2 MIDI editor; k move a knob)")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for line in sys.stdin:
            line = line.strip()
            if line.isdigit() and int(line) in mock.tracks:
                mock.select(int(line))
            elif line == "p":
                mock.api("run_command", {"name": "Play / Stop"})
            elif line.startswith("n"):                       # n4: select 4 notes, n0: none
                mock.select_notes(int(line[1:] or 0))
            elif line.startswith("e"):                       # e2: MIDI editor has focus
                mock.focus_editor(int(line[1:] or 0))
            elif line.startswith("k"):                       # k: move a Pro-Q knob on track 3
                mock.touch_param(3000, 7, 0.4)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
