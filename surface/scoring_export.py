"""Send the open Eclectic project to DS Scoring without exporting XML.

DS Scoring's importer reads the slim file DS Monitor makes from a full Cubase track export
(xml_slim.py): cue markers as MRangeMarkerEvent, the project tempo map as MTempoEvent, and
<ds_tracks> with every track's notes and audio regions in ticks (480 per quarter). This builds
the same file from Eclectic's HTTP API, so the importer, its instrument rules and the
Recorded/Sampled settings work unchanged:

- markers: get_markers (whole notes) → ticks; each carries its marker track as ds_track, so the
  importer takes the cues from the track named Cue/Cues when there are several
- tempo: musical_time_to_seconds sampled every quarter note; a tempo event wherever the tempo
  changes (a ramp becomes quarter-note steps, which the importer measures the same to within ms)
- notes: get_notes per track; muted notes keep flag 2 as in Cubase. One part spans each track
- audio: get_audio_regions (samples) → seconds → whole notes; muted regions (flag 32) are muted
- each track also carries "f", its top-level folder, for DS Scoring to use later

Nothing is written to disk: the text goes straight to pending_imports.
"""

import html
import json
import math

from .eclectic import Client

PPQ = 480
WHOLE = 4 * PPQ                 # ticks per whole note
NOTE_MUTED = 2
REGION_MUTED = 32
MAX_QUARTERS = 20000            # tempo samples: well over two hours at 120


class ExportError(Exception):
    pass


def _ticks(whole: float) -> int:
    return int(round(float(whole) * WHOLE))


def build(call) -> tuple[str, dict]:
    """(slim XML text, info) for the active project. call(name, args) is Eclectic's API."""
    ws = call("get_workspaces") or []
    proj = next((w for w in ws if w.get("is_active")), ws[0] if ws else {})
    tree = call("get_track_tree") or []
    by = {t["handle"]: t for t in tree if isinstance(t, dict) and isinstance(t.get("handle"), int)}
    markers = [m for m in (call("get_markers") or []) if isinstance(m, dict)]
    marker_tracks = {m.get("track_handle") for m in markers}
    if not any((m.get("end_time") or 0) > (m.get("start_time") or 0) for m in markers):
        raise ExportError("no cycle markers: add a marker track with a range marker per cue "
                          "(name it like \u201c1m01 Opening\u201d)")

    def top_folder(h):
        t, top = by.get(h), None
        while t is not None:
            if t.get("type") == "Folder" and not t.get("parent_handle"):
                top = t["name"]
            t = by.get(t.get("parent_handle"))
        return top

    sr = None
    tracks, end = [], max(float(m.get("end_time") or m.get("start_time") or 0) for m in markers)
    for h, t in by.items():
        if t.get("type") == "Folder" or h in marker_tracks or "Marker" in str(t.get("type")):
            continue
        notes = call("get_notes", {"track_handle": h}) or []
        regions = []
        if t.get("type") != "Instrument":
            try:
                regions = call("get_audio_regions", {"track_handle": h}) or []
            except Exception:
                regions = []
        parts = []
        if notes:
            n = sorted(([_ticks(x["start_time"]), max(0, _ticks(x["end_time"]) - _ticks(x["start_time"])),
                         int(x.get("pitch", 0)), NOTE_MUTED if int(x.get("flags") or 0) & NOTE_MUTED else 0]
                        for x in notes if x.get("start_time") is not None), key=lambda x: x[0])
            end = max(end, max(float(x.get("end_time") or 0) for x in notes))
            parts.append({"s": 0, "l": None, "o": 0, "m": 0, "n": n})
        for r in regions:
            if sr is None:
                sr = float((call("list_audio_devices") or {}).get("current_sample_rate") or 48000)
            a = call("seconds_to_musical_time", {"seconds": float(r["position"]) / sr})
            b = call("seconds_to_musical_time", {"seconds": float(r["position"] + r["duration"]) / sr})
            end = max(end, float(b))
            parts.append({"s": _ticks(a), "l": max(0, _ticks(b) - _ticks(a)), "o": 0,
                          "m": NOTE_MUTED if int(r.get("flags") or 0) & REGION_MUTED else 0, "a": 1, "n": []})
        if not parts and t.get("type") != "Instrument":
            continue
        tr = {"cls": "Instrument" if notes or t.get("type") == "Instrument" else "Audio",
              "name": str(t.get("name", "")), "parts": parts}
        f = top_folder(h)
        if f:
            tr["f"] = f
        tracks.append(tr)
    end_ticks = _ticks(end) + WHOLE
    for tr in tracks:
        for p in tr["parts"]:
            if p["l"] is None:
                p["l"] = end_ticks

    tempo = _tempo_map(call, end + 1)
    names = {h: t.get("name", "") for h, t in by.items()}
    blocks, ids = [], iter(range(1, 1 << 30))
    for ppq, bpm in tempo:
        blocks.append('<obj class="MTempoEvent" ID="%d"><float name="BPM" value="%s"/><float name="PPQ" value="%s"/></obj>'
                      % (next(ids), _num(bpm), _num(ppq)))
    ranges = 0
    for m in sorted(markers, key=lambda m: float(m.get("start_time") or 0)):
        s, e = float(m.get("start_time") or 0), float(m.get("end_time") or 0)
        cls = "MRangeMarkerEvent" if e > s else "MMarkerEvent"
        ranges += cls == "MRangeMarkerEvent"
        q = lambda v: html.escape(str(v), quote=True)
        x = ('<obj class="%s" ID="%d" ds_track="%s"><string name="Name" value="%s"/>'
             '<float name="Start" value="%d"/>' % (cls, next(ids), q(names.get(m.get("track_handle"), "Markers")),
                                                     q(m.get("title", "")), _ticks(s)))
        if e > s:
            x += '<float name="Length" value="%d"/>' % (_ticks(e) - _ticks(s))
        blocks.append(x + "</obj>")

    cdata = lambda x: x.replace("]]>", "]]]]><![CDATA[>")
    payload = json.dumps(tracks, separators=(",", ":"), ensure_ascii=False)
    text = ('<?xml version="1.0" encoding="utf-8"?>\n<tracklist2 ds_slim="1" ds_source="eclectic">\n'
            + "\n".join(blocks) + "\n<ds_tracks><![CDATA[" + cdata(payload) + "]]></ds_tracks>\n"
            + "<ds_routing><![CDATA[[]]]></ds_routing>\n</tracklist2>\n")
    info = {"project": str(proj.get("name") or "Eclectic project"), "file": str(proj.get("file_name") or ""),
            "cues": ranges, "tracks": len(tracks), "tempo_events": len(tempo),
            "notes": sum(len(p["n"]) for t in tracks for p in t["parts"]),
            "audio_regions": sum(1 for t in tracks for p in t["parts"] if p.get("a"))}
    return text, info


def _tempo_map(call, end_whole: float) -> list[tuple[float, float]]:
    """[(ticks, bpm)] where the tempo changes, from seconds at every quarter note."""
    n = min(MAX_QUARTERS, max(1, math.ceil(end_whole * 4)))
    secs = [float(call("musical_time_to_seconds", {"bars": q / 4})) for q in range(n + 1)]
    out = []
    for q in range(n):
        d = secs[q + 1] - secs[q]
        if d <= 0:
            continue
        bpm = round(60.0 / d, 4)
        if not out or abs(out[-1][1] - bpm) > 1e-3:
            out.append((q * PPQ, bpm))
    return out or [(0, 120.0)]


def _num(v) -> str:
    v = float(v)
    return str(int(v)) if v.is_integer() else ("%.6f" % v).rstrip("0").rstrip(".")


def send(host: str, port: int, push, log=lambda m: None) -> dict:
    """Build from the running Eclectic and hand the text to push(text, info) → project id or None."""
    client = Client(host, port, timeout=30.0)
    text, info = build(client.call)
    info["project_id"] = push(text, info)
    log(f"[surface] sent {info['project']} to DS Scoring: {info['cues']} cues, {info['tracks']} tracks, "
        f"{info['notes']} notes")
    return info
