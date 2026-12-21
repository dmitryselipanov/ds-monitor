"""Eclectic's HTTP API and event feed, kept as a small state for the iPad page.

Calls:  POST http://127.0.0.1:17525/api/<name> with a JSON body → {"returned": …} or {"error": …}
Events: ws://127.0.0.1:17525/events, {"subscribe": [...]}, then {"event", "seq", "args"} frames;
        {"dropped": n} means events were lost and what's shown has to be read again.

The state follows the selected track (the first one when several are selected): its name and
colour, mute/solo/fader/pan, articulations (grouped Long / Short / Legato / Trem & Trill / FX
from each patch's notation axes), inserts, its instrument, its CC lanes and the plug-in whose
controls are shown; plus the transport and the context: which editor has focus and what is
selected. Opening a project replays nothing, so the state is read again on connect, on
projectOpened and after "dropped".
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
    "projectOpened", "projectClosed", "projectSaved",
    "markerCreated", "markerDeleted", "markerChanged",       # the cue under the playhead (scoring_link)
    "timeSignatureChanged",                                  # the count-in's is read again
    "selectedNotesChanged", "selectedAudioRegionsChanged", "focusedEditorChanged",
    "pluginParameterChanged", "automationParameterValueChanged",
    # the template's tree and tags (library.py)
    "trackCreated", "trackDuplicated", "trackMoved", "trackHierarchyChanged", "trackTag*", "pluginScan*",
]
EDITORS = {0: None, 1: "timeline", 2: "midi", 3: "score", 4: "modular"}
DEFAULT_CC = ((1, "Modulation"), (11, "Expression"))

GROUPS = {"Legato": "#4da3e5", "Long": "#3fbf7f", "Short": "#e8a028",
          "Trem & Trill": "#b07cf0", "FX": "#e5484d"}
SHORT_LENGTHS = {"Staccatissimo", "Staccato"}
SHORT_PRODUCTIONS = {"Pizzicato", "SnapPizzicato", "ColLegnoBattuto"}
_NAME_HINTS = (("Legato", ("legato", "slur", "lgt")),
               ("Trem & Trill", ("trem", "trill", "flutter", "flz")),
               ("FX", ("fx", "effect", "harmonic", "col legno", "rip", "fall", "gliss", "cluster", "bend")),
               ("Short", ("stacc", "spicc", "pizz", "short", "marc", "sfz", "stab", "bartok", "snap")))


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


def art_group(patch: dict) -> str:
    """Musical function of an articulation patch, from its notation axes (what Eclectic writes in
    the score), falling back to words in its name."""
    ax = patch.get("notation_axes") or {}
    legato = patch.get("legato") or ax.get("legato")
    if legato in ("Legato", "Fast"):
        return "Legato"
    if ax.get("reiteration") not in (None, "None"):
        return "Trem & Trill"
    if (ax.get("pitch") == "Harmonic" or ax.get("production") == "ColLegnoTratto"
            or ax.get("onset") not in (None, "None") or ax.get("release") not in (None, "None")
            or ax.get("stroke") == "Ricochet"):
        return "FX"
    if ax.get("production") in SHORT_PRODUCTIONS or ax.get("length") in SHORT_LENGTHS:
        return "Short"
    if ax.get("length") or ax.get("production"):
        return "Long"
    name = (patch.get("name") or "").lower()
    for group, words in _NAME_HINTS:
        if any(w in name for w in words):
            return group
    return "Long"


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
            "instrument": None, "cc": [], "plugin": None, "learn": False,
            "editor": None, "notes_selected": 0, "audio_selected": 0,
            "saves": 0,                # saves since the project was opened (Send to DS Scoring)
            "markers_rev": 0,          # bumps when markers change: the cue ranges are read again
            "project_rev": 0,          # bumps when a project opens or closes
            "meter_rev": 0,            # bumps when a time signature is added or edited
            "transport": {"playing": False, "recording": False, "cycle": False,
                          "position": "", "tempo": None, "whole": None, "ts": None}}


class Eclectic:
    """Keeps the state up to date from the event feed, on its own thread.

    on_change(state) is called (from that thread) with a copy whenever something shown changes.
    """

    def __init__(self, on_change=lambda s: None, log=lambda m: None, host=HOST, port=PORT,
                 learned=None):
        self.client = Client(host, port)
        self.host, self.port = host, port
        self.on_change = on_change
        self.log = log
        self.learned = learned
        self.state = empty_state()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._conn = None
        self._thread = None
        self._plugins = {}           # plugin handle → name, for the selected track
        self._values = {}            # (plugin handle, param id) → 0..1, as last seen
        self._cc_handles = {}        # automation parameter handle → CC number
        self._last_transport_read = 0.0
        self.library = None          # a library.Library, when template pages are wanted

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
            out = json.loads(json.dumps(self.state))
        if self.library is not None:
            out.update(self.library.summary())
        return out

    @property
    def track_handle(self):
        with self._lock:
            t = self.state["track"]
            return t["handle"] if t else None

    def context(self) -> dict:
        """What the page choice can use: the focused editor and the kind of selection."""
        with self._lock:
            s = self.state
            sel = "notes" if s["notes_selected"] else "audio" if s["audio_selected"] else None
            return {"editor": s["editor"], "selection": sel} if s["connected"] else {}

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
        threading.Thread(target=self._ping, args=(conn,), daemon=True).start()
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
                learn = self.state["learn"]
                self.state = empty_state()
                self.state["learn"] = learn
                self._plugins, self._values, self._cc_handles = {}, {}, {}
            else:
                self.state["connected"] = True
        self._changed()

    def _changed(self):
        try:
            self.on_change(self.snapshot())
        except Exception as e:  # a listener must never stop the feed
            self.log(f"[surface] state listener: {e}")

    def _try(self, name, args=None, default=None):
        try:
            out = self.call(name, args)
            return default if out is None else out
        except EclecticError:
            return default

    # reading state -----------------------------------------------------------------------------
    def refresh_all(self):
        if self.library is not None:
            self.library.kick()
        self.refresh_track(notify=False)
        self.refresh_transport(notify=False)
        self._changed()

    def refresh_track(self, notify=True):
        sel = self.call("get_selected_tracks") or []
        t = sel[0] if sel else None
        with self._lock:
            before = self.track_handle
            if not t:
                self.state.update(track=None, mute=None, solo=None, volume_db=None, pan=None,
                                  articulations=[], articulation=None, inserts=[], instrument=None,
                                  cc=[], plugin=None)
                self._plugins, self._cc_handles = {}, {}
            else:
                self.state["track"] = {"handle": t["handle"], "name": t.get("name", ""),
                                       "type": t.get("type", ""), "color": hex_color(t.get("color")),
                                       "count": len(sel)}
        if t:
            h = t["handle"]
            self._read_mix(h)
            self._read_articulations(h)
            self._read_plugins(h)
            self._read_cc(h)
            if before != h:
                if self.library is not None:
                    self.library.note_selected(h)
                with self._lock:
                    self.state["plugin"] = None
                inst = self.state["instrument"]
                if inst and self.learned and self.learned.params(inst["name"]):
                    self.focus_plugin(inst["handle"], notify=False)
        if notify:
            self._changed()

    def _read_mix(self, h):
        mix = self._try("get_track_mix_state", {"handle": h}, {})
        with self._lock:
            self.state.update(mute=mix.get("mute"), solo=mix.get("solo"),
                              volume_db=mix.get("volume_db"), pan=mix.get("pan"))

    def _read_articulations(self, h):
        a = self._try("get_track_articulations", {"track_handle": h}, {})
        arts = [{"name": p.get("name", ""), "group": art_group(p)}
                for p in a.get("patches") or [] if isinstance(p, dict)]
        active = a.get("active_index")
        with self._lock:
            self.state["articulations"] = arts
            self.state["articulation"] = active if arts and isinstance(active, int) and active >= 0 else None

    def _read_plugins(self, h):
        chain = self._try("get_primary_effect_chain", {"track_handle": h})
        fx = self._try("get_effects", {"chain_handle": chain}, []) if chain else []
        ins = [{"handle": e.get("handle"), "name": e.get("plugin_name", "")}
               for e in fx if isinstance(e, dict) and e.get("type") == "Insert"]
        full = self._try("get_track_full", {"handle": h}, {})
        inst = None
        ih = full.get("instrument_handle") if isinstance(full, dict) else None
        if ih:
            name = next((i.get("instrument") for i in self._try("get_loaded_instruments", None, [])
                         if isinstance(i, dict) and i.get("track_handle") == h and i.get("instrument")),
                        None) or full.get("instrument_name") or "Instrument"
            inst = {"handle": ih, "name": name}
        with self._lock:
            self.state["inserts"] = ins
            self.state["instrument"] = inst
            self._plugins = {i["handle"]: i["name"] for i in ins}
            if inst:
                self._plugins[inst["handle"]] = inst["name"]
            p = self.state["plugin"]
            if p and p["handle"] not in self._plugins:
                self.state["plugin"] = None

    def _read_cc(self, h):
        params = self._try("get_automation_parameters", {"track_handle": h}, [])
        lanes, handles = {}, {}
        for p in params:
            if isinstance(p, dict) and p.get("kind") == "cc" and isinstance(p.get("cc_number"), int) \
                    and 0 <= p["cc_number"] < 128:
                lanes[p["cc_number"]] = p.get("name") or f"CC{p['cc_number']}"
                handles[p.get("handle")] = p["cc_number"]
        for n, name in DEFAULT_CC:
            lanes.setdefault(n, name)
        with self._lock:
            old = {c["cc"]: c.get("value") for c in self.state["cc"]}
            self.state["cc"] = [{"cc": n, "name": lanes[n], "value": old.get(n)} for n in sorted(lanes)]
            self._cc_handles = handles

    def refresh_transport(self, notify=True):
        self._last_transport_read = time.monotonic()
        t = self.call("get_transport_state") or {}
        with self._lock:
            self.state["transport"] = {
                "playing": bool(t.get("is_playing")), "recording": bool(t.get("is_recording")),
                "cycle": bool(t.get("cycle_enabled")), "position": t.get("position_text", ""),
                "tempo": t.get("tempo"), "whole": t.get("musical_time"),
                "ts": [t.get("time_signature_numerator"), t.get("time_signature_denominator")]
                if t.get("time_signature_numerator") else None}
        if notify:
            self._changed()

    # plug-in controls ------------------------------------------------------------------------
    def _plugin_view(self, handle) -> dict | None:
        name = self._plugins.get(handle)
        if name is None:
            return None
        params = self.learned.params(name) if self.learned else []
        for p in params:
            p["value"] = self._values.get((handle, p["id"]))
        return {"handle": handle, "name": name, "params": params}

    def focus_plugin(self, handle, notify=True) -> bool:
        with self._lock:
            view = self._plugin_view(handle)
            if view is None:
                return False
            self.state["plugin"] = view
        if notify:
            self._changed()
        return True

    def focus_by_title(self, title: str):
        """A plug-in window in front: show that plug-in's controls (its name is in the title)."""
        t = (title or "").lower()
        with self._lock:
            hits = sorted(((len(n), h) for h, n in self._plugins.items() if n and n.lower() in t), reverse=True)
            cur = self.state["plugin"]
        if hits and (not cur or cur["handle"] != hits[0][1]):
            self.focus_plugin(hits[0][1])

    def set_learn(self, on: bool):
        self._set(learn=bool(on))

    def plugin_name(self, handle):
        return self._plugins.get(handle)

    def note_value(self, handle, pid, value):
        """A value the surface itself sent, shown at once."""
        with self._lock:
            self._values[(handle, pid)] = value
            p = self.state["plugin"]
            if p and p["handle"] == handle:
                for q in p["params"]:
                    if q["id"] == pid:
                        q["value"] = value

    def relearned(self):
        """After a rename or removal: re-read the shown plug-in's controls."""
        p = self.state["plugin"]
        if p:
            self.focus_plugin(p["handle"])

    def note_cc(self, cc, value):
        with self._lock:
            for c in self.state["cc"]:
                if c["cc"] == cc:
                    c["value"] = value
        self._soon()

    def _soon(self, delay=0.08):
        """Tell listeners within delay seconds, once: CC moves come many per second."""
        with self._lock:
            if getattr(self, "_soon_timer", None) is not None:
                return
            self._soon_timer = threading.Timer(delay, self._soon_fire)
            self._soon_timer.daemon = True
            self._soon_timer.start()

    def _soon_fire(self):
        with self._lock:
            self._soon_timer = None
        self._changed()

    # events ------------------------------------------------------------------------------------
    def handle(self, name: str, args: dict):
        if self.library is not None:
            self.library.handle(name, args)
        mine = args.get("track_handle") == self.track_handle and self.track_handle is not None
        if name == "projectSaved":
            with self._lock:
                saves = self.state.get("saves", 0) + 1
            self._set(saves=saves)
            return
        if name == "timeSignatureChanged":
            with self._lock:
                rev = self.state.get("meter_rev", 0) + 1
            self._set(meter_rev=rev)
            return
        if name.startswith("marker"):
            with self._lock:
                rev = self.state.get("markers_rev", 0) + 1
            self._set(markers_rev=rev)
            return
        if name in ("projectOpened", "projectClosed"):
            with self._lock:
                rev = self.state.get("project_rev", 0) + 1
            self._set(saves=0, project_rev=rev)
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
            i = args.get("articulation_index")
            self._set(articulation=i if isinstance(i, int) and i >= 0 else None)
        elif name == "pluginArticulationsChanged" or name.startswith("effectChain"):
            if mine or args.get("track_handle") is None:
                self.refresh_track()
        elif name.startswith("insertEffect"):
            if mine or args.get("track_handle") is None:
                h = self.track_handle
                if h is not None:
                    self._read_plugins(h)
                    self._changed()
        elif name == "selectedNotesChanged":
            self._set(notes_selected=int(args.get("count") or 0))
        elif name == "selectedAudioRegionsChanged":
            self._set(audio_selected=int(args.get("count") or 0))
        elif name == "focusedEditorChanged":
            self._set(editor=EDITORS.get(args.get("editor")))
        elif name == "pluginParameterChanged":
            self._plugin_param(args)
        elif name == "automationParameterValueChanged" and mine:
            cc = self._cc_handles.get(args.get("parameter_handle"))
            if cc is not None and isinstance(args.get("value"), (int, float)):
                self.note_cc(cc, args["value"])
                self._changed()
        elif name.startswith("transport") or name == "tempoChanged":
            # bar changes come often while playing: read at most ~8 times a second
            if name != "transportBarChanged" or time.monotonic() - self._last_transport_read > 0.12:
                self.refresh_transport()

    def _plugin_param(self, args):
        ph, pid, v = args.get("plugin_handle"), args.get("parameter_index"), args.get("value")
        if not isinstance(pid, int) or ph not in self._plugins:
            return                    # a plug-in on another track
        if isinstance(v, (int, float)):
            self._values[(ph, pid)] = v
        name = self._plugins[ph]
        learned = False
        if self.state["learn"] and self.learned:
            learned = self.learned.add(name, pid)
        cur = self.state["plugin"]
        if learned or not cur or cur["handle"] != ph:
            if learned or (self.learned and self.learned.params(name)):
                self.focus_plugin(ph)
            return
        self.note_value(ph, pid, v)
        if any(p["id"] == pid for p in cur["params"]):
            self._changed()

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
