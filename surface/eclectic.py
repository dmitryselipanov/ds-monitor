"""Eclectic's HTTP API and event feed, kept as a small state for the iPad page.

Calls:  POST http://127.0.0.1:17525/api/<name> with a JSON body → {"returned": …} or {"error": …}
Events: ws://127.0.0.1:17525/events, {"subscribe": [...]}, then {"event", "seq", "args"} frames;
        {"dropped": n} means events were lost and what's shown has to be read again.

The state follows the selected track (the first one when several are selected): its name and
colour, mute/solo/fader/pan, articulations and inserts, plus the transport. Opening a project
replays nothing, so the state is read again on connect, on projectOpened and after "dropped".
"""

import json
import math
import threading
import time
import urllib.error
import urllib.request

from . import ws

HOST, PORT = "127.0.0.1", 17525

EVENTS = [
    "selectedTracksChanged", "trackRenamed", "trackColorChanged", "trackDeleted",
    "trackMuteChanged", "trackSoloChanged", "trackVolumeChanged", "trackPanChanged",
    "activeArticulationChanged", "pluginArticulationsChanged",
    "insertEffect*", "effectChainAdded", "effectChainRemoved",
    "transportStarted", "transportStopped", "transportRecordStarted", "transportRecordStopped",
    "transportCycleChanged", "transportBarChanged", "transportSeeked", "tempoChanged",
    "projectOpened", "projectClosed",
]


class EclecticError(RuntimeError):
    pass


def db_of(gain) -> float:
    if not isinstance(gain, (int, float)) or gain <= 0:
        return -150.0
    return round(20 * math.log10(gain), 2)


def hex_color(c) -> str | None:
    if not isinstance(c, dict):
        return None
    try:
        return "#%02x%02x%02x" % (int(c["r"]), int(c["g"]), int(c["b"]))
    except (KeyError, TypeError, ValueError):
        return None


class Client:
    """Synchronous calls to Eclectic's HTTP API."""

    def __init__(self, host=HOST, port=PORT, timeout=2.0):
        self.base = f"http://{host}:{port}/api/"
        self.timeout = timeout

    def call(self, name: str, args: dict | None = None):
        req = urllib.request.Request(self.base + name, data=json.dumps(args or {}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            body = e.read()
        except (urllib.error.URLError, OSError) as e:
            raise EclecticError(f"Eclectic isn't reachable ({getattr(e, 'reason', e)})") from None
        try:
            out = json.loads(body or b"{}")
        except json.JSONDecodeError:
            raise EclecticError(f"{name}: answer isn't JSON") from None
        if isinstance(out, dict) and "error" in out:
            raise EclecticError(f"{name}: {out['error']}")
        return out.get("returned") if isinstance(out, dict) else None


def empty_state() -> dict:
    return {"connected": False, "track": None, "mute": None, "solo": None, "volume_db": None,
            "pan": None, "articulations": [], "articulation": None, "inserts": [],
            "transport": {"playing": False, "recording": False, "cycle": False,
                          "position": "", "tempo": None}}


class Eclectic:
    """Keeps the state up to date from the event feed, on its own thread.

    on_change(state) is called (from that thread) with a copy whenever something shown changes.
    """

    def __init__(self, on_change=lambda s: None, log=lambda m: None, host=HOST, port=PORT):
        self.client = Client(host, port)
        self.host, self.port = host, port
        self.on_change = on_change
        self.log = log
        self.state = empty_state()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._conn = None
        self._thread = None
        self._art_plugin = None
        self._last_transport_read = 0.0

    # public ------------------------------------------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="surface-eclectic", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        conn = self._conn
        if conn:
            conn.close()

    def call(self, name, args=None):
        return self.client.call(name, args)

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self.state))

    @property
    def track_handle(self):
        with self._lock:
            t = self.state["track"]
            return t["handle"] if t else None

    @property
    def articulation_plugin(self):
        return self._art_plugin

    # feed loop ---------------------------------------------------------------------------------
    def _run(self):
        delay = 0.5
        while not self._stop.is_set():
            try:
                self._conn = ws.connect(self.host, self.port, "/events", timeout=2.0)
            except (OSError, ws.Closed):
                self._set_connected(False)
                self._stop.wait(delay)
                delay = min(delay * 2, 5.0)
                continue
            delay = 0.5
            try:
                self._conn.send_json({"subscribe": EVENTS})
                self._conn.send_json({"throttle_ms": 50})
                self._set_connected(True)
                self.refresh_all()
                self._read(self._conn)
            except (OSError, ws.Closed, EclecticError) as e:
                if not self._stop.is_set():
                    self.log(f"[surface] Eclectic feed: {e}")
            finally:
                self._conn.close()
                self._conn = None
                self._set_connected(False)

    def _read(self, conn):
        pinger = threading.Thread(target=self._ping, args=(conn,), daemon=True)
        pinger.start()
        conn.sock.settimeout(30)
        while not self._stop.is_set():
            try:
                msg = json.loads(conn.recv_text())
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            if "dropped" in msg:
                self.refresh_all()
            elif "event" in msg:
                try:
                    self.handle(msg["event"], msg.get("args") or {})
                except EclecticError as e:
                    self.log(f"[surface] Eclectic: {e}")

    def _ping(self, conn):
        n = 0
        while self._conn is conn and not self._stop.wait(10):
            n += 1
            try:
                conn.send_json({"ping": n})
            except OSError:
                return

    def _set_connected(self, on: bool):
        with self._lock:
            if self.state["connected"] == on:
                return
            if not on:
                self.state = empty_state()
                self._art_plugin = None
            else:
                self.state["connected"] = True
        self._changed()

    def _changed(self):
        try:
            self.on_change(self.snapshot())
        except Exception as e:  # a listener must never stop the feed
            self.log(f"[surface] state listener: {e}")

    # reading state -----------------------------------------------------------------------------
    def refresh_all(self):
        self.refresh_track(notify=False)
        self.refresh_transport(notify=False)
        self._changed()

    def refresh_track(self, notify=True):
        sel = self.call("get_selected_tracks") or []
        t = sel[0] if sel else None
        with self._lock:
            if not t:
                self.state.update(track=None, mute=None, solo=None, volume_db=None, pan=None,
                                  articulations=[], articulation=None, inserts=[])
                self._art_plugin = None
            else:
                self.state["track"] = {"handle": t["handle"], "name": t.get("name", ""),
                                       "type": t.get("type", ""), "color": hex_color(t.get("color")),
                                       "count": len(sel)}
        if t:
            self._read_mix(t["handle"])
            self._read_articulations(t["handle"])
            self._read_inserts(t["handle"])
        if notify:
            self._changed()

    def _read_mix(self, h):
        try:
            mix = self.call("get_track_mix_state", {"handle": h}) or {}
        except EclecticError:
            mix = {}
        with self._lock:
            self.state.update(mute=mix.get("mute"), solo=mix.get("solo"),
                              volume_db=mix.get("volume_db"), pan=mix.get("pan"))

    def _read_articulations(self, h):
        try:
            a = self.call("get_track_articulations", {"track_handle": h}) or {}
        except EclecticError:
            a = {}
        names = [p.get("name", "") for p in a.get("patches") or [] if isinstance(p, dict)]
        with self._lock:
            self._art_plugin = a.get("plugin_handle")
            self.state["articulations"] = names
            self.state["articulation"] = a.get("active_index") if names else None

    def _read_inserts(self, h):
        try:
            chain = self.call("get_primary_effect_chain", {"track_handle": h})
            fx = self.call("get_effects", {"chain_handle": chain}) if chain else []
        except EclecticError:
            fx = []
        ins = [{"handle": e.get("handle"), "name": e.get("plugin_name", "")}
               for e in fx or [] if isinstance(e, dict) and e.get("type") == "Insert"]
        with self._lock:
            self.state["inserts"] = ins

    def refresh_transport(self, notify=True):
        self._last_transport_read = time.monotonic()
        t = self.call("get_transport_state") or {}
        with self._lock:
            self.state["transport"] = {
                "playing": bool(t.get("is_playing")), "recording": bool(t.get("is_recording")),
                "cycle": bool(t.get("cycle_enabled")), "position": t.get("position_text", ""),
                "tempo": t.get("tempo")}
        if notify:
            self._changed()

    # events ------------------------------------------------------------------------------------
    def handle(self, name: str, args: dict):
        mine = args.get("track_handle") == self.track_handle and self.track_handle is not None
        if name in ("selectedTracksChanged", "projectOpened", "projectClosed", "trackDeleted"):
            self.refresh_track()
            if name != "selectedTracksChanged":
                self.refresh_transport()
        elif name in ("trackRenamed", "trackColorChanged"):
            if mine:
                self.refresh_track()
        elif name == "trackMuteChanged" and mine:
            self._set(mute=bool(args.get("muted")))
        elif name == "trackSoloChanged" and mine:
            self._set(solo=bool(args.get("soloed", args.get("solo"))))
        elif name == "trackVolumeChanged" and mine:
            self._set(volume_db=db_of(args.get("volume")))
        elif name == "trackPanChanged" and mine:
            self._set(pan=args.get("pan"))
        elif name == "activeArticulationChanged" and mine:
            self._set(articulation=args.get("articulation_index"))
        elif name == "pluginArticulationsChanged" or name.startswith("effectChain"):
            if mine or args.get("track_handle") is None:
                self.refresh_track()
        elif name.startswith("insertEffect"):
            if mine or args.get("track_handle") is None:
                h = self.track_handle
                if h is not None:
                    self._read_inserts(h)
                    self._changed()
        elif name.startswith("transport") or name == "tempoChanged":
            # bar changes come often while playing: read at most ~8 times a second
            if name != "transportBarChanged" or time.monotonic() - self._last_transport_read > 0.12:
                self.refresh_transport()

    def _set(self, **kw):
        with self._lock:
            if all(self.state.get(k) == v for k, v in kw.items()):
                return
            self.state.update(kw)
        self._changed()

    # live values for "bind" -------------------------------------------------------------------
    def bound(self, name: str):
        s = self.state
        return {
            "eclectic.mute": s["mute"], "eclectic.solo": s["solo"],
            "eclectic.volume_db": s["volume_db"], "eclectic.pan": s["pan"],
            "eclectic.playing": s["transport"]["playing"],
            "eclectic.recording": s["transport"]["recording"],
            "eclectic.cycle": s["transport"]["cycle"],
            "eclectic.articulation": s["articulation"],
        }.get(name)
