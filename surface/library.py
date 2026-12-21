"""What the template and the computer hold, read from Eclectic for the iPad's template pages:
the track tree grouped by folder, track tags (for scenes), instrument presets, installed
effects, recently selected tracks, and the mix state of the tracks a page shows.

The big lists (a template can hold ~2,000 tracks) are not part of every state message: the
state carries "library_rev", and the iPad fetches data() when it changes.
"""

import json
import os
import threading
from pathlib import Path

from .eclectic import EclecticError, db_of, hex_color

USAGE_FILE = Path.home() / "Library" / "Application Support" / "ds-monitor" / "surface" / "usage.json"
TREE_EVENTS = {"trackCreated", "trackDeleted", "trackDuplicated", "trackRenamed", "trackColorChanged",
               "trackMoved", "trackHierarchyChanged", "trackTagAdded", "trackTagRemoved",
               "projectOpened", "projectClosed"}
MAX_RECENT = 10
MAX_WATCH = 64


class Usage:
    """How often each preset / effect was used from the iPad, to put the usual ones first."""

    def __init__(self, path: Path | None = USAGE_FILE):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data = {}
        if self.path and self.path.is_file():
            try:
                d = json.loads(self.path.read_text())
                self._data = d if isinstance(d, dict) else {}
            except (OSError, ValueError):
                pass

    def bump(self, kind: str, name: str):
        with self._lock:
            k = self._data.setdefault(kind, {})
            k[name] = int(k.get(name, 0)) + 1
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self._data, indent=1))
                os.replace(tmp, self.path)

    def count(self, kind: str, name: str) -> int:
        with self._lock:
            return int(self._data.get(kind, {}).get(name, 0))


class Library:
    def __init__(self, ecl, usage: Usage | None = None, log=lambda m: None, delay=0.6):
        self.ecl = ecl
        self.usage = usage or Usage(None)
        self.log = log
        self.delay = delay
        self._lock = threading.RLock()
        self.rev = 0
        self.tracks = []           # tree order: {handle, name, type, color, depth, parent}
        self.tags = {}             # handle → [tag]
        self.presets = []          # {name, depth, folder: bool}
        self.effects = []          # installed effect names
        self.recent = []           # handles, newest first
        self.watched = {}          # handle → {volume_db, mute, solo}
        self._pending = set()
        self._timer = None

    # loading -----------------------------------------------------------------------------------
    def kick(self, *what):
        """Reload parts ("tree", "presets", "effects") a moment from now, once, off the feed thread."""
        with self._lock:
            self._pending.update(what or ("tree", "presets", "effects"))
            if self._timer is None:
                self._timer = threading.Timer(self.delay, self._load)
                self._timer.daemon = True
                self._timer.start()

    def _load(self):
        with self._lock:
            what, self._pending, self._timer = self._pending, set(), None
        try:
            if "tree" in what:
                self._load_tree()
            if "presets" in what:
                rows = self.ecl.call("get_instrument_presets") or []
                with self._lock:
                    self.presets = [{"name": str(p.get("name", "")), "depth": int(p.get("depth") or 0),
                                     "folder": bool(p.get("is_folder"))} for p in rows if p.get("name")]
            if "effects" in what:
                rows = self.ecl.call("get_installed_effects") or []
                names = sorted({str(e.get("name")) for e in rows if e.get("name")}, key=str.lower)
                with self._lock:
                    self.effects = names
        except EclecticError as e:
            self.log(f"[surface] template: {e}")
        with self._lock:
            self.rev += 1
        self.ecl._changed()

    def _load_tree(self):
        tree = self.ecl.call("get_track_tree") or []
        info = {t["handle"]: t for t in (self.ecl.call("get_tracks") or []) if isinstance(t, dict)}
        tracks = []
        for t in tree:
            h = t.get("handle")
            if not isinstance(h, int) or "Marker" in str(t.get("type", "")):
                continue
            tracks.append({"handle": h, "name": str(t.get("name", "")), "type": str(t.get("type", "")),
                           "color": hex_color(info.get(h, {}).get("color")),
                           "depth": int(t.get("depth") or 0), "parent": int(t.get("parent_handle") or 0)})
        tags = {}
        for t in tracks:
            if t["type"] == "Folder":
                continue
            try:
                got = self.ecl.call("get_track_tags", {"handle": t["handle"]}) or []
            except EclecticError:
                continue
            if got:
                tags[t["handle"]] = [str(x).lower() for x in got]
        with self._lock:
            self.tracks, self.tags = tracks, tags
            known = {t["handle"] for t in tracks}
            self.recent = [h for h in self.recent if h in known]
            self.watched = {h: v for h, v in self.watched.items() if h in known}

    # what the iPad gets ------------------------------------------------------------------------
    def track(self, handle):
        with self._lock:
            return next((t for t in self.tracks if t["handle"] == handle), None)

    def summary(self) -> dict:
        """Small enough for every state message."""
        with self._lock:
            by = {t["handle"]: t for t in self.tracks}
            return {"library_rev": self.rev,
                    "recent": [{"handle": h, "name": by[h]["name"], "color": by[h]["color"]}
                               for h in self.recent if h in by],
                    "watched": {str(h): dict(v) for h, v in self.watched.items()}}

    def data(self) -> dict:
        """Groups: each top-level folder with the tracks under it (sub-folders as headings);
        top-level tracks outside folders gather in "Other"."""
        with self._lock:
            groups, other, cur = [], [], None
            for t in self.tracks:
                if t["depth"] == 0:
                    if t["type"] == "Folder":
                        cur = {"handle": t["handle"], "name": t["name"], "color": t["color"], "items": []}
                        groups.append(cur)
                    else:
                        cur = None
                        other.append(self._item(t, 0))
                elif cur is not None:
                    cur["items"].append(self._item(t, t["depth"] - 1))
            if other:
                groups.append({"handle": 0, "name": "Other", "color": None, "items": other})
            counts = {}
            for tags in self.tags.values():
                for tag in tags:
                    counts[tag] = counts.get(tag, 0) + 1
            effects = sorted(self.effects, key=lambda n: (-self.usage.count("effect", n), n.lower()))
            return {"rev": self.rev, "groups": groups,
                    "tags": [{"tag": k, "count": v} for k, v in sorted(counts.items())],
                    "presets": list(self.presets), "effects": effects,
                    "usual_effects": [n for n in effects if self.usage.count("effect", n)][:8]}

    def _item(self, t, depth):
        return {"handle": t["handle"], "name": t["name"], "color": t["color"], "depth": depth,
                "folder": t["type"] == "Folder", "tags": self.tags.get(t["handle"], [])}

    # selection and mix -------------------------------------------------------------------------
    def note_selected(self, handle):
        if handle is None:
            return
        with self._lock:
            self.recent = [handle] + [h for h in self.recent if h != handle][:MAX_RECENT - 1]

    def set_watch(self, handles):
        handles = [h for h in handles if isinstance(h, int) and not isinstance(h, bool)][:MAX_WATCH]
        with self._lock:
            known = {t["handle"]: t for t in self.tracks}
        handles = [h for h in handles if h in known and known[h]["type"] != "Folder"]
        fresh = {}
        for h in handles:
            try:
                mix = self.ecl.call("get_track_mix_state", {"handle": h}) or {}
            except EclecticError:
                continue
            fresh[h] = {"volume_db": mix.get("volume_db"), "mute": bool(mix.get("mute")),
                        "solo": bool(mix.get("solo"))}
        with self._lock:
            self.watched = fresh
        self.ecl._changed()
        return len(fresh)

    def handle(self, name, args):
        """Events: tree changes reload the tree; mix changes of watched tracks update them."""
        if name in TREE_EVENTS:
            self.kick("tree")
            return
        if name.startswith("pluginScan"):
            self.kick("effects")
            return
        h = args.get("track_handle")
        with self._lock:
            w = self.watched.get(h)
            if w is None:
                return
            if name == "trackVolumeChanged":
                w["volume_db"] = db_of(args.get("volume"))
            elif name == "trackMuteChanged":
                w["mute"] = bool(args.get("muted"))
            elif name == "trackSoloChanged":
                w["solo"] = bool(args.get("soloed", args.get("solo")))
            else:
                return
        self.ecl._soon()
