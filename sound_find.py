"""Find a Sound: which cues play a track. The data and the search; the window is sound_window.py.

The database is DS Scoring's: the tracks of each cue's current version, from the full track XML
imports (the app's Sounds page › In cues). They come through the Worker's /monitor-sounds with
DS_MONITOR_SECRET, read only. A copy is kept in ~/Library/Caches/ds-monitor/sounds.json, so the
window searches at once (also offline) and catches up in the background.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

URL = "https://ds-note-worker.drumadima.workers.dev/monitor-sounds"
APP = "https://scoring.dmitryselipanov.com/"
CACHE = Path.home() / "Library" / "Caches" / "ds-monitor" / "sounds.json"
FRESH = 60            # seconds a copy is used without asking again
SHOWN = 80            # tracks listed at most
GAP = 3               # rests shorter than this still count as playing (as in DS Scoring)

CUE_NO = re.compile(r"^(\d{1,3}m(?:\d{1,3}[a-z]?|[a-z]))(?=$|[\s_.-])", re.I)

COPY = re.compile(r"\s*(?:\([^()]*\)|\s\d+)$")       # " 2" or "(D)" at the end of a name


def fold(s) -> str:
    return str(s or "").casefold().replace("ё", "е")


def norm(s) -> str:
    """Letters and digits only, to compare folder and film names."""
    return "".join(c for c in fold(s) if c.isalnum())


def cue_key(number: str):
    """Sorts 9m60 before 10m01."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.findall(r"\d+|\D+", fold(number))]


def play_secs(iv) -> float:
    total, start, end = 0.0, None, 0.0
    for a, b in sorted((x[0], x[1]) for x in iv or []):
        if start is None:
            start, end = a, b
        elif a <= end + GAP:
            end = max(end, b)
        else:
            total += end - start
            start, end = a, b
    return total if start is None else total + end - start


def clock(secs: float) -> str:
    secs = round(secs)
    return f"{secs // 60}:{secs % 60:02d}"


class Sounds:
    """/monitor-sounds' answer, ready to search."""

    def __init__(self, data: dict):
        self.projects = {p["id"]: p for p in data.get("projects") or []}
        self.cues = [c for c in data.get("cues") or [] if c.get("project_id") in self.projects]
        self.rows = []
        for c in self.cues:
            film = self.projects[c["project_id"]]
            for track, x in (c.get("tracks") or {}).items():
                self.rows.append({
                    "track": track, "tag": x.get("t") or "", "audio": bool(x.get("a")),
                    "secs": 0 if x.get("a") else play_secs(x.get("iv")), "cue": c,
                    "hay": fold(" \x01 ".join(str(v or "") for v in (
                        track, x.get("t"), c.get("cue_number"), c.get("title"), film.get("title"),
                        film.get("cubase_folder_name"), "audio" if x.get("a") else ""))),
                })

    def open_cue(self, name: str | None, cpr: Path | None = None) -> tuple[str | None, str | None]:
        """(project id, cue id) of the project Cubase shows: the film from the .cpr's folders,
        else the one film with a cue of that number and title."""
        if not name:
            return None, None
        m = CUE_NO.match(name.strip())
        number = fold(m.group(1)) if m else None
        same = [c for c in self.cues if number and fold(c.get("cue_number")) == number]
        folders = {norm(p) for p in Path(cpr).parts[:-1]} - {""} if cpr else set()
        film = next((i for i, p in self.projects.items()
                     if {norm(p.get("title")), norm(p.get("cubase_folder_name"))} & folders), None)
        if film is None:
            titled = [c for c in same if norm(c.get("title")) and norm(c["title"]) in norm(name)]
            if len(titled) != 1:
                return None, None
            return titled[0]["project_id"], titled[0]["id"]
        here = [c for c in same if c["project_id"] == film]
        return film, here[0]["id"] if len(here) == 1 else None    # episodes can share a number

    def search(self, query: str, film: str | None = None) -> dict:
        """Every word typed must be in the track's name, instrument, cue or film. →
        {"films": [{"id", "title", "tracks": [{"track", "tag", "rows"}]}], "tracks", "cues", "more"}:
        the open film first; in a film the closest names first, then the most used."""
        q = " ".join(fold(query).split())
        words = q.split()
        groups = {}
        cues = set()
        for r in self.rows if words else []:
            if all(w in r["hay"] for w in words):
                cues.add(r["cue"]["id"])
                groups.setdefault((r["cue"]["project_id"], r["track"]), []).append(r)

        def closeness(track):
            t = fold(track)
            return 0 if t == q else 1 if t.startswith(q) else 2 if all(w in t for w in words) else 3

        def order(item):
            (pid, track), rows = item
            return (pid != film, fold(self.projects[pid].get("title")), pid, closeness(track),
                    -len(rows), fold(track))

        films = []
        for (pid, track), rows in sorted(groups.items(), key=order)[:SHOWN]:
            if not films or films[-1]["id"] != pid:
                films.append({"id": pid, "title": self.projects[pid].get("title") or "Untitled",
                              "tracks": []})
            rows.sort(key=lambda r: cue_key(r["cue"].get("cue_number")))
            tags = list(dict.fromkeys(r["tag"] for r in rows if r["tag"]))
            films[-1]["tracks"].append({"track": track, "tag": ", ".join(tags), "rows": rows})
        return {"films": films, "tracks": len(groups), "cues": len(cues),
                "more": max(0, len(groups) - SHOWN)}

    def query_for(self, track: str) -> str:
        """What to search for a track selected in Cubase: its name, or, when no cue has that, the
        name without a copy's number or marks ("PRIM Vln Sus 2", "Cello 1 (D)")."""
        name = " ".join(track.split())
        short = name
        while short and not self.search(short)["tracks"]:
            cut = COPY.sub("", short)
            if cut == short:
                return name
            short = cut
        return short or name

    def coverage(self, film: str | None = None) -> str:
        """"33 Days: 30 of 43 cues searched" (the others have no track XML imported)."""
        cues = [c for c in self.cues if film is None or c["project_id"] == film]
        n = sum(1 for c in cues if c.get("tracks") is not None)
        title = self.projects[film].get("title") if film else "All films"
        return f"{title}: {n} of {len(cues)} cues searched"


def link(row: dict) -> str:
    """The app's Sounds page › In cues, showing this track in this cue."""
    c = row["cue"]
    q = urllib.parse.urlencode({"q": f"{c.get('cue_number') or ''} {row['track']}".strip(),
                                "project": c["project_id"]}, quote_via=urllib.parse.quote)
    return f"{APP}#sounds?{q}"


class Store:
    """The copy of the data on this Mac and its refreshing."""

    def __init__(self, get=None, cache: Path = CACHE, secret: str | None = None):
        """get() -> dict fetches it (tests pass their own)."""
        self.secret = secret if secret is not None else os.environ.get("DS_MONITOR_SECRET", "").strip()
        self.get = get or self._get
        self.cache = cache
        self.sounds: Sounds | None = None
        self.at = 0.0                 # when the copy was fetched
        self.error = ""
        self._busy = threading.Lock()

    def _get(self) -> dict:
        if not self.secret:
            raise RuntimeError("DS_MONITOR_SECRET isn't set")
        req = urllib.request.Request(URL, headers={"Authorization": f"Bearer {self.secret}",
                                                   "User-Agent": "ds-monitor"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    def load(self) -> Sounds | None:
        """The copy in memory, or the one saved on disk."""
        if self.sounds is None:
            try:
                saved = json.loads(self.cache.read_text())
                self.sounds, self.at = Sounds(saved["data"]), float(saved["at"])
            except Exception:
                pass                  # none yet, or unreadable: the refresh brings one
        return self.sounds

    def stale(self) -> bool:
        return self.sounds is None or bool(self.error) or time.time() - self.at > FRESH

    def refresh(self) -> bool:
        """Fetch now (any thread). True if there is a new copy; else .error says why. Does
        nothing while another refresh runs."""
        if not self._busy.acquire(blocking=False):
            return False
        try:
            data = self.get()
            sounds = Sounds(data)
            if not isinstance(data.get("cues"), list):
                raise RuntimeError(data.get("error") or "unexpected answer")
            self.sounds, self.at, self.error = sounds, time.time(), ""
            try:
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.cache.with_suffix(".tmp")
                tmp.write_text(json.dumps({"at": self.at, "data": data}, ensure_ascii=False))
                tmp.replace(self.cache)
            except OSError:
                pass                  # only the copy for next time
            return True
        except Exception as e:
            self.error = str(e) or type(e).__name__
            return False
        finally:
            self._busy.release()
