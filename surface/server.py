"""The web server the iPad talks to, and the hub that ties the parts together.

    GET  /                      the page (surface/web/), no key needed: it holds nothing private
    GET  /events?k=KEY          Server-Sent Events: "state" with everything the page shows
    POST /act                   {"id": control id, …} or {"block": …, "op": …}: run what the page file says
    POST /pin                   {"page": id or null}: keep a page on screen whatever is in front
    GET  /meta?k=KEY            what the editor offers (control types, actions, binds, pages)
    GET  /source?k=KEY&id=ID    a page file as written, for the editor
    GET  /commands?k=KEY&q=…    Eclectic command palette names containing every word, for the editor
    GET  /library?k=KEY         the template (track groups, tags), presets and effects, for template pages
    POST /save                  {"id", "page"}: check and save a page to the user's folder

POSTs carry the key in an X-Surface-Key header. The key is made once and kept in
~/Library/Application Support/ds-monitor/surface/key; the iPad gets it in the link
(http://<mac>:47292/#k=KEY) and keeps it.

    python3 -m surface.server [--mock]     runs it alone (--mock: with a stand-in Eclectic)
"""

import hmac
import json
import math
import os
import queue
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import actions, pages as P, snapshots as Snaps

PORT = 47292
WEB_DIR = Path(__file__).parent / "web"
BASE_DIR = P.USER_DIR.parent
KEY_FILE = BASE_DIR / "key"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
         ".png": "image/png", ".woff2": "font/woff2", ".webmanifest": "application/manifest+json"}
# Only "Play / Stop" is named in Eclectic's documentation; other commands go on buttons, found with
# the editor's command search (search_commands), so no palette name is guessed here.
TRANSPORT_OPS = {"play": "Play / Stop"}


def timecode_command(call):
    """Eclectic's Set Project Timecode window, from its command search: "at Playhead" (type the
    burn-in of the frame you're on, bar 1 is worked out) when there is one, else the plain one
    (the timecode at bar 1). The API can open it but can't type the timecode."""
    found = call("search_commands", {"query": "Set Project Timecode"}) or []
    names = [f if isinstance(f, str) else (f or {}).get("name") for f in found]
    names = [n for n in names if n and "project timecode" in n.lower()]
    for want in ("set project timecode at playhead", "set project timecode"):
        for n in names:
            if n.lower().rstrip(". \u2026") == want:
                return n
    return names[0] if names else None


def load_key(path: Path = KEY_FILE) -> str:
    try:
        key = path.read_text().strip()
        if len(key) >= 16:
            return key
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(18)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key + "\n")
    return key


def lan_address() -> str:
    """The Mac's address on the local network (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def local_hostname() -> str | None:
    """The Mac's Bonjour name (Name.local): it survives the router handing out a new address,
    so a Home Screen link keeps working."""
    try:
        import subprocess
        out = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"], capture_output=True,
                             text=True, timeout=2).stdout.strip()
        return f"{out}.local" if out else None
    except (OSError, subprocess.SubprocessError):
        return None


class Hub:
    """Everything the page shows, and who is listening."""

    def __init__(self, runner: actions.Runner, eclectic=None, page_dirs=(P.BUILTIN_DIR, P.USER_DIR),
                 log=lambda m: None, snaps: Snaps.Store | None = None, push_import=None, link=None):
        self.runner = runner
        self.link = link                # scoring_link.ScoringLink: cue markers and notes from DS Scoring
        self._follow = threading.Event()
        self.push_import = push_import  # (slim XML text, info) → project id: DS Monitor's pending_imports push
        self.scoring = {"busy": False, "last": None, "sent_saves": None}
        self.export = {"busy": False, "name": None, "progress": 0.0, "last": None}
        self.export_poll = 0.5          # seconds between export progress reads
        self.eclectic = eclectic
        self.page_dirs = tuple(page_dirs)
        self.log = log
        self.lock = threading.RLock()
        self.pages = {}
        self.front = {"app": "", "bundle": "", "title": ""}
        self.pinned = None
        self.ecl_state = None
        self.listeners: list[queue.Queue] = []
        self._dir_stamp = None
        self._values = {}              # control id → latest (action, value…) waiting to be sent
        self._last = {}                # control id → the value it last sent (for snapshots and other iPads)
        self.snaps = snaps or Snaps.Store(None)
        self._values_ready = threading.Event()
        threading.Thread(target=self._value_worker, name="surface-values", daemon=True).start()
        if link is not None and eclectic is not None:
            link.on_change = self.broadcast
            threading.Thread(target=self._follow_worker, name="surface-cue-notes", daemon=True).start()
        self.reload_pages()

    # pages ------------------------------------------------------------------------------------
    def _stamp(self):
        out = []
        for d in self.page_dirs:
            try:
                out.extend((f.name, f.stat().st_mtime_ns) for f in Path(d).glob("*.json"))
            except OSError:
                pass
        return sorted(out)

    def reload_pages(self, force=True):
        stamp = self._stamp()
        if not force and stamp == self._dir_stamp:
            return False
        self._dir_stamp = stamp
        loaded = P.load_all(self.page_dirs, self.log)
        with self.lock:
            self.pages = loaded
            if self.pinned and self.pinned not in loaded:
                self.pinned = None
        self.broadcast()
        return True

    def current_page(self):
        with self.lock:
            if self.pinned:
                return self.pages.get(self.pinned)
            ctx = self.eclectic.context() if self.eclectic is not None else {}
            return P.pick(self.pages, self.front["app"], self.front["bundle"], self.front["title"], ctx)

    # inputs -----------------------------------------------------------------------------------
    def set_front(self, app, bundle="", title=""):
        with self.lock:
            new = {"app": app, "bundle": bundle, "title": title}
            if new == self.front:
                return
            self.front = new
        self.broadcast()

    def set_eclectic(self, state):
        with self.lock:
            self.ecl_state = state
        self._follow.set()
        self.broadcast()

    def _follow_worker(self):
        """The notes on the cue under the playhead: looked up off Eclectic's event thread, and read
        again every so often while a cue is showing."""
        from .scoring_link import NOTES_TTL
        while True:
            self._follow.wait(NOTES_TTL)
            self._follow.clear()
            with self.lock:
                state = self.ecl_state
            try:
                self.link.follow(self.eclectic.call, state)
            except Exception as e:
                self.log(f"[surface] cue notes: {e}")
            time.sleep(0.15)          # playing: at most a few look-ups a second

    # what the page gets -----------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self.lock:
            page = self.current_page()
            ecl = self.ecl_state
            binds = {}
            if page and self.eclectic is not None:
                for it in page["items"]:
                    if "bind" in it:
                        binds[it["id"]] = self.eclectic.bound(it["bind"])
            values, snaps = {}, {}
            for it in (page["items"] if page else []):
                if it.get("id") in self._last:
                    values[it["id"]] = self._last[it["id"]]
                if it["kind"] == "snapshots":
                    snaps[it["id"]] = {"filled": self.snaps.filled(it["id"], it["slots"]),
                                       "last": self.snaps.last.get(it["id"])}
            return {"page": P.public(page), "front": {"app": self.front["app"], "title": self.front["title"]},
                    "pinned": self.pinned, "eclectic": ecl, "binds": binds, "values": values, "snaps": snaps,
                    "scoring": dict(self.scoring), "export": dict(self.export),
                    "link": self.link.snapshot() if self.link is not None else None,
                    "pages": sorted(({"id": p["id"], "name": p["name"]} for p in self.pages.values()),
                                    key=lambda p: p["name"].lower())}

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=50)
        with self.lock:
            self.listeners.append(q)
        q.put(self.snapshot())
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.listeners:
                self.listeners.remove(q)

    def broadcast(self):
        snap = self.snapshot()
        with self.lock:
            listeners = list(self.listeners)
        for q in listeners:
            try:
                while q.qsize() > 5:          # a slow page only needs the newest state
                    q.get_nowait()
                q.put_nowait(snap)
            except (queue.Full, queue.Empty):
                pass

    def pin(self, page_id):
        with self.lock:
            if page_id is not None and page_id not in self.pages:
                raise KeyError("no such page")
            self.pinned = page_id
        self.broadcast()

    # acting -----------------------------------------------------------------------------------
    def _track(self):
        return self.eclectic.track_handle if self.eclectic is not None else None

    def act(self, req: dict) -> str:
        """Run what a control stands for. Returns a short description; raises on a bad request."""
        if "block" in req:
            return self._block(req)
        with self.lock:
            ctl = P.find_control(self.pages, str(req.get("id", "")))
        if not ctl:
            raise KeyError("no such control (page changed?)")
        kind = ctl["kind"]
        label = ctl.get("label") or ctl["id"]
        if kind == "button":
            return self._run(ctl["action"], label)
        if kind == "toggle":
            on = req.get("on")
            if "bind" in ctl and self.eclectic is not None:
                on = not bool(self.eclectic.bound(ctl["bind"]))
            if not isinstance(on, bool):
                raise ValueError("toggle needs on: true/false")
            self._last[ctl["id"]] = on
            return self._run(ctl["on" if on else "off"], f"{label} {'on' if on else 'off'}")
        if kind in ("multi", "menu"):
            i = req.get("index")
            if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(ctl["options"]):
                raise ValueError(f"{kind} needs an option index")
            opt = ctl["options"][i]
            if kind == "multi":
                self._last[ctl["id"]] = i
            return self._run(opt["action"], f"{label} {opt['label']}")
        if kind == "snapshots":
            return self._snapshot_op(ctl, req)
        if kind == "pad":
            d = req.get("dir")
            if d not in P.PAD_DIRS or d not in ctl:
                raise ValueError("pad needs a direction it has")
            return self._run(ctl[d], f"{label} {d}")
        if kind in ("fader", "knob"):
            self._last[ctl["id"]] = self._value(ctl["id"], [(ctl, req.get("value"))])[0]
            return f"{label} = {req.get('value')}"
        if kind == "xy":
            self._last[ctl["id"]] = self._value(ctl["id"], [(ctl["x"], req.get("x")), (ctl["y"], req.get("y"))])
            return f"{label} = {req.get('x')}, {req.get('y')}"
        raise ValueError(f"can't act on {kind}")

    def _run(self, action, label):
        if _needs_track(action):
            action = actions.fill(action, track=self._track())
        self.runner.submit(action, label)
        return label

    def _value(self, cid, axes) -> list[float]:
        """Queue values to send (newest wins per control); returns them clamped to range."""
        jobs, out = [], []
        for spec, v in axes:
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                raise ValueError("value must be a number")
            v = min(spec["max"], max(spec["min"], float(v)))
            out.append(v)
            if "cc" in spec:
                n = round((v - spec["min"]) / (spec["max"] - spec["min"]) * 127)
                for cc in spec["cc"]:
                    if self.eclectic is not None:
                        self.eclectic.note_cc(cc, n / 127)
                    jobs.append((_cc_action(cc), n))
            else:
                jobs.append((spec["value"], v))
        with self.lock:
            self._values[cid] = jobs
        self._values_ready.set()
        return out

    # snapshots --------------------------------------------------------------------------------
    def _snapshot_op(self, ctl, req) -> str:
        i = req.get("slot")
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < ctl["slots"]:
            raise ValueError("snapshots need a slot")
        slot, op, cid = Snaps.LETTERS[i], req.get("op"), ctl["id"]
        page = self.pages.get(cid.partition(":")[0])
        if op == "save":
            snap = self._capture(page)
            if not snap["controls"] and not snap["cc"]:
                raise ValueError("nothing on this page has a value to keep yet")
            self.snaps.put(cid, slot, snap)
            self.broadcast()
            return f"saved {slot}"
        if op == "clear":
            self.snaps.clear(cid, slot)
            self.broadcast()
            return f"cleared {slot}"
        if op == "recall":
            snap = self.snaps.get(cid, slot)
            if not snap:
                raise ValueError(f"{slot} is empty")
            self._recall(page, snap)
            self.snaps.last[cid] = slot
            self.broadcast()
            return f"recalled {slot}"
        raise ValueError("snapshot op is save, recall or clear")

    def _current_value(self, it):
        if "bind" in it and self.eclectic is not None:
            v = self.eclectic.bound(it["bind"])
            if v is not None:
                return v
        return self._last.get(it["id"])

    def _capture(self, page) -> dict:
        controls, cc = {}, {}
        for it in page["items"]:
            if it["kind"] in ("fader", "knob", "xy", "toggle", "multi"):
                v = self._current_value(it)
                if v is not None:
                    controls[it["id"]] = v
            if it.get("block") == "eclectic.cc" and self.eclectic is not None:
                for c in self.eclectic.snapshot().get("cc", []):
                    if c.get("value") is not None:
                        cc[str(c["cc"])] = c["value"]
        return {"controls": controls, "cc": cc}

    def _recall(self, page, snap):
        items = {it.get("id"): it for it in page["items"]}
        for cid, v in snap.get("controls", {}).items():
            it = items.get(cid)
            if not it:
                continue
            kind = it["kind"]
            try:
                if kind in ("fader", "knob"):
                    self._last[cid] = self._value(cid, [(it, v)])[0]
                elif kind == "xy" and isinstance(v, list) and len(v) == 2:
                    self._last[cid] = self._value(cid, [(it["x"], v[0]), (it["y"], v[1])])
                elif kind == "toggle" and isinstance(v, bool):
                    if "bind" not in it or bool(self._current_value(it)) != v:
                        self._last[cid] = v
                        self._run(it["on" if v else "off"], f"{it.get('label')} {'on' if v else 'off'}")
                elif kind == "multi" and isinstance(v, int) and 0 <= v < len(it["options"]):
                    if self._current_value(it) != v:
                        self._last[cid] = v
                        self._run(it["options"][v]["action"], it["options"][v]["label"])
            except ValueError as e:
                self.log(f"[surface] snapshot {cid}: {e}")
        for cc, v in snap.get("cc", {}).items():
            try:
                cc, v = int(cc), self._unit(v)
            except (TypeError, ValueError):
                continue
            self._value(f"cc:{cc}", [({"min": 0, "max": 1, "cc": [cc]}, v)])

    def _value_worker(self):
        """Faders send many values; only the newest per control is sent, one at a time."""
        while True:
            self._values_ready.wait()
            with self.lock:
                batch, self._values = self._values, {}
                self._values_ready.clear()
            for cid, jobs in batch.items():
                for action, v in jobs:
                    try:
                        self.runner.run(actions.fill(action, value=v, track=self._track()))
                    except Exception as e:
                        self.log(f"[surface] {cid}: {e}")

    def _block(self, req) -> str:
        ecl = self.eclectic
        if ecl is None:
            raise RuntimeError("Eclectic isn't set up")
        block, op = req.get("block"), req.get("op")
        h = ecl.track_handle
        st = ecl.snapshot()
        if block == "eclectic.groups":
            return self._groups_op(ecl, op, req)
        if block == "eclectic.scoring":
            return self._scoring_op(ecl, op, req)
        if block == "eclectic.transport":
            if op not in TRANSPORT_OPS:
                raise ValueError("unknown transport op")
            self.runner.submit({"type": "eclectic_command", "name": TRANSPORT_OPS[op]}, op)
            return op
        if h is None:
            raise RuntimeError("no track selected in Eclectic")
        if block == "eclectic.track" and op in ("mute", "solo"):
            cur = bool(st[op])
            call = "set_track_mute" if op == "mute" else "set_track_solo"
            arg = "muted" if op == "mute" else "soloed"
            self.runner.submit({"type": "eclectic", "call": call, "args": {"track_handle": h, arg: not cur}}, op)
            return f"{op} {'off' if cur else 'on'}"
        if block == "eclectic.articulations" and op == "set":
            name = req.get("name")
            if name not in [a["name"] for a in st["articulations"]]:
                raise ValueError("no such articulation on this track")
            if st["notes_selected"]:
                # notes selected: they get the articulation (one undo step), as in the editor
                self.runner.submit({"type": "eclectic", "call": "apply_playback_articulation_to_selected_notes",
                                    "args": {"name": name}}, f"{name} → {st['notes_selected']} notes")
                return f"{name} on {st['notes_selected']} notes"
            self.runner.submit({"type": "eclectic", "call": "set_playback_articulation",
                                "args": {"track_handle": h, "name": name}}, name)
            return name
        if block == "eclectic.cc" and op == "set":
            cc = req.get("cc")
            if cc not in [c["cc"] for c in st["cc"]]:
                raise ValueError("no such CC lane")
            v = self._unit(req.get("value"))
            ecl.note_cc(cc, v)
            # played in as if from a keyboard: the selected track hears it, and records it
            self._value(f"cc:{cc}", [({"min": 0, "max": 1, "cc": [cc]}, v)])
            return f"CC{cc}"
        if block == "eclectic.plugin":
            return self._plugin_op(ecl, st, op, req)
        if block == "eclectic.presets":
            return self._presets_op(ecl, h, op, req)
        raise ValueError("unknown block op")

    # DS Scoring ------------------------------------------------------------------------------
    def send_to_scoring(self) -> str:
        """Build the slim import from the open Eclectic project and push it, off this thread."""
        if self.eclectic is None:
            raise RuntimeError("Eclectic isn't set up")
        return self._scoring_op(self.eclectic, "send", {})

    def _scoring_op(self, ecl, op, req) -> str:
        if op in ("markers", "settings", "notes"):
            return self._link_op(ecl, op, req)
        if op == "export":
            return self._export_cue(ecl)
        if op == "timecode":
            name = timecode_command(ecl.call)
            if not name:
                raise RuntimeError("Eclectic has no Set Project Timecode command")
            ecl.call("run_command", {"name": name})
            return "opened " + name
        if op != "send":
            raise ValueError("unknown DS Scoring op")
        if self.push_import is None:
            raise RuntimeError("sending to DS Scoring needs DS Monitor")
        with self.lock:
            if self.scoring["busy"]:
                raise RuntimeError("already sending")
            self.scoring["busy"] = True
        self.broadcast()
        threading.Thread(target=self._send, args=(ecl,), name="surface-scoring", daemon=True).start()
        return "sending"

    def _export_cue(self, ecl) -> str:
        """Export the cue under the playhead (a cue project: its cue) with Eclectic's own export
        settings, as one file named after its cue marker ("1m01 Opening V1.1 01.00.00.00")."""
        from .scoring_link import cue_ranges, cue_to_export, file_name, bars_whole, parse_meter, PREROLL_BARS
        call = ecl.call
        with self.lock:
            if self.export["busy"]:
                raise RuntimeError("already exporting")
        if (call("get_export_status") or {}).get("running"):
            raise RuntimeError("Eclectic is already exporting")
        ranges, only, file = cue_ranges(call)
        with self.lock:
            whole = ((self.ecl_state or {}).get("transport") or {}).get("whole")
        st = self.link.settings(file) if self.link is not None and file else {}
        meter = parse_meter(st.get("meter")) or parse_meter(st.get("meter_read")) or (4, 4)
        r = cue_to_export(ranges, only, whole, bars_whole(PREROLL_BARS, meter))
        if r is None:
            raise RuntimeError("no cue marker here: put the playhead in one, or tap Cue markers"
                               if ranges else "no cue markers in this project: tap Cue markers")
        spec = {k: v for k, v in (call("get_export_defaults") or {}).items() if k != "index"}
        if not spec.get("folder"):
            spec.pop("folder", None)
        start = float(call("musical_time_to_seconds", {"bars": r[0]}) or 0)
        end = float(call("musical_time_to_seconds", {"bars": r[1]}) or 0)
        name = file_name(r[3])
        spec.update(name=name, ranges=[{"name": "", "start": start, "end": end}])
        call("run_export", spec)
        with self.lock:
            self.export = {"busy": True, "name": name, "progress": 0.0, "last": self.export.get("last")}
        self.broadcast()
        threading.Thread(target=self._export_wait, args=(ecl, name), name="surface-export", daemon=True).start()
        return "exporting " + name

    def _export_wait(self, ecl, name, limit=3600):
        last, end, every = {"name": name}, time.time() + limit, self.export_poll
        try:
            while time.time() < end:
                time.sleep(every)
                st = ecl.call("get_export_status") or {}
                if not st.get("running"):
                    break
                n, i = st.get("pass_count") or 1, st.get("pass_index") or 0
                with self.lock:
                    self.export["progress"] = min(1.0, (i + float(st.get("progress") or 0)) / max(1, n))
                self.broadcast()
        except Exception as e:
            last["error"] = str(e)
        last["at"] = time.strftime("%H:%M")
        with self.lock:
            self.export = {"busy": False, "name": None, "progress": 0.0, "last": last}
        self.broadcast()

    def _send(self, ecl):
        from . import scoring_export
        saves = (ecl.snapshot() or {}).get("saves")
        try:
            info = scoring_export.send(ecl.host, ecl.port, self.push_import, self.log)
            last = {k: info.get(k) for k in ("project", "cues", "tracks", "notes", "audio_regions")}
            last["matched"] = bool(info.get("project_id"))
        except Exception as e:
            self.log(f"[surface] DS Scoring: {e}")
            last = {"error": str(e)}
        last["at"] = time.strftime("%H:%M")
        with self.lock:
            self.scoring = {"busy": False, "last": last,
                            "sent_saves": saves if "error" not in last else self.scoring.get("sent_saves")}
        self.broadcast()

    def _link_op(self, ecl, op, req) -> str:
        link = self.link
        if link is None or not link.ready:
            raise RuntimeError("needs DS Monitor (and DS_MONITOR_SECRET) to reach DS Scoring")
        if op == "notes":
            with self.lock:
                state = self.ecl_state
            threading.Thread(target=lambda: link.follow(ecl.call, state, force=True),
                             name="surface-cue-notes-now", daemon=True).start()
            return "reading notes"
        if op == "settings":
            from .scoring_link import rates, tc_frames
            w = link.active(ecl.call)
            file = w.get("file_name") or ""
            if not file:
                raise RuntimeError("save the Eclectic project first")
            kw = {}
            if "start_tc" in req:
                tc = str(req.get("start_tc") or "").strip()
                if tc and tc_frames(tc, 30) is None:
                    raise ValueError("timecode like 01:00:00:00")
                if tc.count(":") == 2:
                    tc += ":00"
                kw.update(start_tc=tc, start_how="set" if tc else None)
            if "episode" in req:
                ep = req.get("episode")
                if ep not in (None, "") and not str(ep).isdigit():
                    raise ValueError("episode number")
                kw["episode"] = int(ep) if ep not in (None, "") else None
            if "cue_bar" in req:
                bar = str(req.get("cue_bar") or "").strip()
                if bar and (not bar.isdigit() or not 1 <= int(bar) <= 999):
                    raise ValueError("bar number")
                kw["cue_bar"] = int(bar) if bar and int(bar) != 1 else None
            if "meter" in req:
                from .scoring_link import parse_meter
                m = str(req.get("meter") or "").strip()
                if m and not parse_meter(m):
                    raise ValueError("time signature like 3/4")
                kw["meter"] = m.replace(" ", "") or None
            link.set_setting(file, **kw)
            self.broadcast()
            return "saved"
        # markers: lay down cue markers and director notes, off this thread
        with self.lock:
            if link.busy:
                raise RuntimeError("already placing markers")
            link.busy = True
        self.broadcast()

        def run():
            from .scoring_link import NeedEpisode
            try:
                last = link.bring_in(ecl.call)
            except NeedEpisode as e:
                last = {"error": str(e), "episodes": e.episodes}
            except Exception as e:
                self.log(f"[surface] cue markers: {e}")
                last = {"error": str(e)}
            last.setdefault("at", time.strftime("%H:%M"))
            with self.lock:
                link.last, link.busy = last, False
            self._follow.set()
            self.broadcast()
        threading.Thread(target=run, name="surface-cue-markers", daemon=True).start()
        return "placing markers"

    # template pages ---------------------------------------------------------------------------
    def _lib(self, ecl):
        if ecl.library is None:
            raise RuntimeError("the template isn't read yet")
        return ecl.library

    def _groups_op(self, ecl, op, req) -> str:
        lib = self._lib(ecl)
        if op == "go":
            t = lib.track(req.get("handle"))
            if not t:
                raise ValueError("no such track (template changed?)")
            # Eclectic has no "select this track" call; its track list search selects the first
            # match. Check first that the name finds this track before any other.
            hits = ecl.call("search_tracks", {"query": t["name"]}) or []
            if not hits or hits[0].get("handle") != t["handle"]:
                raise ValueError(f"another track matches \u201c{t['name']}\u201d first: rename one to pick it here")
            steps = [{"type": "eclectic", "call": "search", "args": {"text": t["name"]}}]
            if req.get("show") != "only":
                steps.append({"type": "eclectic", "call": "search", "args": {}})
            self.runner.submit({"type": "sequence", "steps": steps}, t["name"])
            return t["name"]
        if op == "scene":
            tag = str(req.get("tag") or "").strip().lower()
            if tag and tag not in {x["tag"] for x in lib.data()["tags"]}:
                raise ValueError("no track has that tag")
            args = {"text": "#" + tag} if tag else {}
            self.runner.submit({"type": "eclectic", "call": "search", "args": args}, tag or "all tracks")
            return f"#{tag}" if tag else "all tracks"
        if op == "watch":
            hs = req.get("handles")
            if not isinstance(hs, list):
                raise ValueError("watch needs handles")
            return f"watching {lib.set_watch(hs)}"
        h = req.get("handle")
        w = lib.summary()["watched"].get(str(h))
        if w is None:
            raise ValueError("that track isn't shown")
        if op == "vol":
            self._value(f"vol:{h}", [({"min": -60.0, "max": 6.0, "value": {
                "type": "eclectic", "call": "set_track_volume",
                "args": {"track_handle": h, "value": "$value", "db": True}}}, req.get("value"))])
            return "volume"
        if op in ("mute", "solo"):
            cur = bool(w[op])
            call, arg = ("set_track_mute", "muted") if op == "mute" else ("set_track_solo", "soloed")
            self.runner.submit({"type": "eclectic", "call": call, "args": {"track_handle": h, arg: not cur}}, op)
            return f"{op} {'off' if cur else 'on'}"
        raise ValueError("unknown groups op")

    def _presets_op(self, ecl, h, op, req) -> str:
        lib = self._lib(ecl)
        if op == "reload":
            lib.kick("presets", "effects")
            return "reloading"
        name = req.get("name")
        if op == "preset":
            if name not in [p["name"] for p in lib.presets if not p["folder"]]:
                raise ValueError("no such preset")
            # replaces the track's instrument and can't be undone: the iPad asks first
            self.runner.submit({"type": "eclectic", "call": "apply_instrument_preset",
                                "args": {"track_handle": h, "preset_name": name}}, name)
            lib.usage.bump("preset", name)
            return name
        if op == "insert":
            if name not in lib.effects:
                raise ValueError("that effect isn't installed")
            chain = ecl.call("get_primary_effect_chain", {"track_handle": h})
            if not isinstance(chain, int) or not chain:
                raise RuntimeError("this track has no insert chain")
            self.runner.submit({"type": "eclectic", "call": "create_insert_effect",
                                "args": {"plugin_name": name, "chain_handle": chain, "open_editor": True}}, name)
            lib.usage.bump("effect", name)
            lib.kick("effects")
            return name
        raise ValueError("unknown presets op")

    @staticmethod
    def _unit(v) -> float:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError("value must be a number")
        return min(1.0, max(0.0, float(v)))

    def _plugin_op(self, ecl, st, op, req) -> str:
        if op == "learn":
            ecl.set_learn(bool(req.get("on")))
            return "learn " + ("on" if req.get("on") else "off")
        if op == "focus":
            if not ecl.focus_plugin(req.get("handle")):
                raise ValueError("no such plug-in on this track")
            return "focus"
        plug = st["plugin"]
        if not plug:
            raise RuntimeError("no plug-in shown")
        pid = req.get("id")
        if pid not in [p["id"] for p in plug["params"]]:
            raise ValueError("no such control")
        if op == "set":
            v = self._unit(req.get("value"))
            ecl.note_value(plug["handle"], pid, v)
            self._value(f"plugin:{plug['handle']}:{pid}", [({"min": 0, "max": 1, "value": {
                "type": "eclectic", "call": "set_plugin_parameter",
                "args": {"plugin_handle": plug["handle"], "param_id": pid, "value": "$value"}}}, v)])
            return "set"
        if op in ("rename", "remove") and ecl.learned:
            if op == "rename":
                ecl.learned.rename(plug["name"], pid, str(req.get("name", "")))
            else:
                ecl.learned.remove(plug["name"], pid)
            ecl.relearned()
            return op
        raise ValueError("unknown plug-in op")


def _cc_action(cc: int) -> dict:
    # played in as if from a keyboard: Eclectic's selected track hears it, and records it
    return {"type": "eclectic", "call": "send_midi", "args": {"bytes": [176, cc, "$value"]}}


def _needs_track(obj) -> bool:
    if obj == "$track":
        return True
    if isinstance(obj, dict):
        return any(_needs_track(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_needs_track(v) for v in obj)
    return False


def meta(hub: Hub) -> dict:
    return {"controls": list(P.CONTROLS), "actions": {k: list(v) for k, v in P.ACTION_FIELDS.items()},
            "value_actions": list(P.VALUE_TYPES), "binds": list(P.BINDS), "blocks": list(P.BLOCKS),
            "pad_dirs": list(P.PAD_DIRS), "front": hub.front,
            "pages": [{"id": p["id"], "name": p["name"], "match": p["match"]} for p in hub.pages.values()]}


def make_server(hub: Hub, key: str, host="0.0.0.0", port=PORT, web_dir=WEB_DIR) -> ThreadingHTTPServer:
    web_dir = Path(web_dir).resolve()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "DSSurface"

        def log_message(self, *a):
            pass

        # helpers -------------------------------------------------------------------------------
        def _send(self, code, body: bytes, ctype="application/json", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj).encode())

        def _query(self):
            return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

        def _key_ok(self):
            given = self.headers.get("X-Surface-Key") or (self._query().get("k") or [""])[0]
            return hmac.compare_digest(given.encode(), key.encode())

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                raise ValueError("too large")
            data = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("body is a JSON object")
            return data

        # routes --------------------------------------------------------------------------------
        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/events":
                return self._events()
            if path in ("/meta", "/source", "/commands", "/library"):
                if not self._key_ok():
                    return self._json(403, {"error": "wrong key"})
                if path == "/meta":
                    return self._json(200, meta(hub))
                if path == "/library":
                    lib = hub.eclectic.library if hub.eclectic else None
                    return self._json(200, lib.data() if lib else {"rev": 0, "groups": [], "tags": [],
                                                                    "presets": [], "effects": [],
                                                                    "usual_effects": []})
                if path == "/commands":
                    q = (self._query().get("q") or [""])[0][:100]
                    try:
                        names = hub.eclectic.call("search_commands", {"query": q}) if hub.eclectic else []
                    except Exception as e:
                        return self._json(502, {"error": str(e)})
                    return self._json(200, {"names": (names or [])[:200]})
                pid = (self._query().get("id") or [""])[0]
                src = P.source(pid, hub.page_dirs) if P.SAFE_ID.match(pid) else None
                return self._json(200 if src is not None else 404,
                                  src if src is not None else {"error": "no such page"})
            return self._static(path)

        do_HEAD = do_GET

        def _static(self, path):
            name = "index.html" if path in ("/", "") else path.lstrip("/")
            f = (web_dir / name).resolve()
            if web_dir not in f.parents or not f.is_file():
                return self._json(404, {"error": "not found"})
            self._send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))

        def _events(self):
            if not self._key_ok():
                return self._json(403, {"error": "wrong key"})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True
            q = hub.subscribe()
            try:
                self.wfile.write(b"retry: 700\n\n")
                while True:
                    try:
                        snap = q.get(timeout=15)
                        msg = b"event: state\ndata: " + json.dumps(snap, separators=(",", ":")).encode() + b"\n\n"
                    except queue.Empty:
                        msg = b": keepalive\n\n"
                    self.wfile.write(msg)
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                hub.unsubscribe(q)

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            if not self._key_ok():
                return self._json(403, {"error": "wrong key"})
            try:
                req = self._body()
                if path == "/act":
                    return self._json(200, {"ok": hub.act(req)})
                if path == "/pin":
                    hub.pin(req.get("page"))
                    return self._json(200, {"ok": True})
                if path == "/save":
                    dest = P.save(str(req.get("id", "")), req.get("page"), hub.page_dirs[-1])
                    hub.reload_pages()
                    return self._json(200, {"ok": True, "file": dest.name})
            except (KeyError, ValueError, P.PageError, RuntimeError, TypeError) as e:
                return self._json(400, {"error": str(e).strip("'\"")})
            self._json(404, {"error": "not found"})

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv


class Surface:
    """Everything together, as DS Monitor runs it: server, focus watcher, Eclectic feed."""

    def __init__(self, dsmonitor=None, log=print, port=PORT, use_focus=True, eclectic_port=17525,
                 push_import=None, worker=None, resolve_project=None):
        from .eclectic import Eclectic
        from .learn import Learned
        from .library import Library, Usage
        self.log = log
        self.port = port
        self.key = load_key()
        self.eclectic = Eclectic(on_change=lambda s: self.hub.set_eclectic(s), log=log,
                                 port=eclectic_port, learned=Learned())
        self.eclectic.library = Library(self.eclectic, Usage(), log)
        self.runner = actions.Runner(eclectic=self.eclectic, dsmonitor=dsmonitor, log=log)
        from .scoring_link import ScoringLink
        link = ScoringLink(worker, resolve_project, log) if worker and resolve_project else None
        self.hub = Hub(self.runner, self.eclectic, log=log, snaps=Snaps.Store(), push_import=push_import,
                       link=link)
        self.server = None
        self.watcher = None
        self.use_focus = use_focus
        self._stop = threading.Event()

    @property
    def link(self) -> str:
        return f"http://{local_hostname() or lan_address()}:{self.port}/#k={self.key}"

    def start(self):
        self.server = make_server(self.hub, self.key, port=self.port)
        threading.Thread(target=self.server.serve_forever, name="surface-http", daemon=True).start()
        self.eclectic.start()
        if self.use_focus:
            from .focus import Watcher
            self.watcher = Watcher(self._front, log=self.log)
            self.watcher.start()
        threading.Thread(target=self._watch_pages, name="surface-pages", daemon=True).start()
        self.log(f"[surface] iPad page on port {self.port}")

    def _front(self, f):
        if "eclectic" in f.app.lower() or "eclectic" in f.bundle.lower():
            self.eclectic.focus_by_title(f.title)     # a plug-in window: show its controls
        self.hub.set_front(f.app, f.bundle, f.title)

    def _watch_pages(self):
        while not self._stop.wait(2.0):
            try:
                self.hub.reload_pages(force=False)
            except Exception as e:
                self.log(f"[surface] reading pages: {e}")

    def stop(self):
        self._stop.set()
        if self.watcher:
            self.watcher.stop()
        self.eclectic.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def main():
    import argparse
    ap = argparse.ArgumentParser(description="DS Surface: the iPad page, without DS Monitor")
    ap.add_argument("--mock", action="store_true", help="with a stand-in Eclectic on port 17526")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-focus", action="store_true", help="don't follow the front app (not on a Mac)")
    a = ap.parse_args()
    eport = 17525
    if a.mock:
        from . import mock_eclectic
        eport = 17526
        m = mock_eclectic.Mock()
        srv = mock_eclectic.make_server(m, port=eport)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    s = Surface(log=print, port=a.port, use_focus=not a.no_focus, eclectic_port=eport)
    s.start()
    print("Open on the iPad:", s.link)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()


if __name__ == "__main__":
    main()
