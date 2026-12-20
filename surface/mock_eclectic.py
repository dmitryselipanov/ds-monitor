"""A stand-in Eclectic: the same HTTP calls and event feed for a few made-up tracks, to build and
test the surface without Eclectic running.

    python3 -m surface.mock_eclectic [port]          (default 17525, Eclectic's own port)

Only what the surface uses is here. Calls answer {"returned": …} or {"error": …} like Eclectic.
"""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import ws

TRACKS = [
    {"handle": 3, "name": "Violins 1", "type": "Instrument", "color": {"r": 26, "g": 120, "b": 239, "a": 255},
     "arts": ["Long", "Long Con Sord", "Spiccato", "Pizzicato", "Tremolo"], "fx": ["Pro-Q 4", "Gain"]},
    {"handle": 4, "name": "Horns a4", "type": "Instrument", "color": {"r": 232, "g": 160, "b": 40, "a": 255},
     "arts": ["Long", "Staccato", "Rips"], "fx": []},
    {"handle": 5, "name": "Pads", "type": "Instrument", "color": {"r": 140, "g": 90, "b": 220, "a": 255},
     "arts": [], "fx": ["Valhalla Room", "Pro-C 2", "Pro-L 2"]},
]


COMMANDS = ["Play / Stop", "Toggle Cycle", "Undo", "Redo", "Save", "Go To Start",
            "Open Instrument Editor", "Activate/Deactivate Track"]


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

    def select(self, handle):
        self.selected = [handle] if handle else []
        self.emit("selectedTracksChanged", count=len(self.selected))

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
            return {"plugin_handle": tr["handle"] * 100, "active_index": tr["active"],
                    "patches": [{"name": n} for n in tr["arts"]]}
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
            return None
        if name == "get_transport_state":
            return {"bar": self.bar, "beat": 1, "sixteenth": 1, "tick": 0,
                    "position_text": f"{self.bar}.1.1.00", "tempo": 120, "is_playing": self.playing,
                    "is_recording": False, "cycle_enabled": self.cycle}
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
            elif cmd not in ("Undo", "Redo", "Save", "Go To Start"):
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
          f" {', '.join(str(h) for h in mock.tracks)})")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for line in sys.stdin:
            line = line.strip()
            if line.isdigit() and int(line) in mock.tracks:
                mock.select(int(line))
            elif line == "p":
                mock.api("run_command", {"name": "Play / Stop"})
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
