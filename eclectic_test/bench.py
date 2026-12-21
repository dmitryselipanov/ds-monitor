"""Stem and export test bench for Eclectic, driven through its HTTP API.

Builds a small project shaped like Dmitry's Cubase template (tracks in library folders →
role DRY aux → SUM, HALL/ROOM sends → role RVB → SUM, SUM → family ALL → 00_2MIX; roles split
by register and long/short), from test signals the
bench writes itself, then exports it in several ways and checks the files:

  clean        no dynamics: do section DRY + RVB stems add up to the mix?
  drum bus     Glue Compressor on the 03a DRY aux: are single-track stems compressed by it,
               and does the bus stem include the bus's inserts?
  2mix limiter Limiter on the 00_2MIX aux: do section stems still add up?
  master limit Limiter on the master: section stems with True stems off and on
  once         first audio block, sample timing (and latency compensation under the
               limiters), print sends, solo, tails, determinism, 24-bit/48k + BWF, API read-back

Everything is measured, nothing is listened to. Run it in a NEW, EMPTY Eclectic project:
it adds tracks there and leaves them for you to look at; close the project without saving.
"""

import json
import re
import shutil
import time
from pathlib import Path

from . import audio

RATE, SECS = 48000, 8.0
NAME = "BENCH"
EFFECTS = {"reverb": ("Reverb", "Room Reverb", "Hall"), "comp": ("Glue Compressor", "Compressor"),
           "limiter": ("Limiter",)}

# The template's chain, scaled down. As in Cubase, the track list is by LIBRARY (folders that
# don't submix) and the buses are by ROLE: register and long/short (07b HIGH LONGS, 07d SHORTS …).
# Each track outputs to its role's DRY aux and sends to the role's HALL/ROOM; those feed the
# role's RVB; DRY and RVB feed SUM → family ALL → 00_2MIX. Drums run +12 dB to drive dynamics.
SECTIONS = [
    {"name": "07b_STR HIGH LONGS", "family": "07_STR ALL", "fx": ["HALL", "ROOM"], "tracks": [
        ("SSS Vlns I Sus", "SSS", lambda r, s: audio.tone(r, s, (440.0, 554.4, 659.3), 0.2), 0.0),
        ("SCS Vlas Sus", "SCS", lambda r, s: audio.tone(r, s, (293.7, 349.2), 0.2), 0.0)]},
    {"name": "07d_STR SHORTS", "family": "07_STR ALL", "fx": ["ROOM"], "tracks": [
        ("SSS Vlns I Spicc", "SSS", lambda r, s: audio.hits(r, s, 0.25, 0.125, 660.0, 30.0, 0.3, 0.1, 4), 0.0),
        ("SCS Celli Spicc", "SCS", lambda r, s: audio.hits(r, s, 0.5, 0.375, 130.0, 25.0, 0.3, 0.1, 5), 0.0)]},
    {"name": "02e_BRS SHORTS", "family": "02_BRS ALL", "fx": ["HALL"], "tracks": [
        ("JXL 4 Horns Stacc", "JXL BRASS", lambda r, s: audio.hits(r, s, 1.0, 0.6, 220.0, 15.0, 0.4, 0.0, 6), 0.0)]},
    {"name": "03a_BASS DRUMS", "family": "03_ORCH PERC ALL", "fx": ["HALL"], "drums": True, "tracks": [
        ("SF Bass Drum", "SF PERC", lambda r, s: audio.hits(r, s, 0.5, 0.0, 55.0, 10.0, 0.7, 0.0, 1), 12.0),
        ("SF Toms", "SF PERC", lambda r, s: audio.hits(r, s, 2.0, 0.75, 90.0, 8.0, 0.5, 0.2, 3), 12.0),
        ("D2 Cassa-BDrum", "DMG 2", lambda r, s: audio.hits(r, s, 1.0, 0.25, 70.0, 12.0, 0.5, 0.3, 2), 12.0)]},
]
DRUMS = next(s for s in SECTIONS if s.get("drums"))
CLICK, REF = "TEST Click", "TEST Ref Sine"
MIX = "00_2MIX"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class Bench:
    def __init__(self, call, out: Path, log=print, rate=RATE, secs=SECS, realtime=False, wait=600):
        self.call, self.out, self.log = call, Path(out), log
        self.rate, self.secs, self.realtime, self.wait = rate, secs, realtime, wait
        self.h: dict[str, int] = {}          # name → track handle
        self.route: dict[str, int] = {}      # name → route handle
        self.src: dict[str, list] = {}       # track name → mono (L+R) source samples
        self.gain: dict[str, float] = {}     # track name → fader dB
        self.inserts: dict[str, int] = {}    # variant insert → effect handle
        self.fx: dict[str, str] = {}
        self.master = None
        self.results: list[dict] = []
        self.poll = 0.25

    # ---- results ----
    def result(self, rid, title, status, detail, **data):
        self.results.append({"id": rid, "title": title, "status": status, "detail": detail, **data})
        self.log(f"[{status.upper():4}] {title}: {detail}")

    # ---- setup ----
    def check_empty(self, force=False):
        snap = self.call("batch_get_project_snapshot", {"include_mix": False, "include_routing": False}) or {}
        tracks = [t for t in snap.get("tracks", []) if t.get("type") not in ("Mix", "Master", "Tempo", "Ruler")]
        if tracks and not force:
            raise RuntimeError(f"the open project has {len(tracks)} tracks: open a new, empty project "
                               "(or pass --force to add the test tracks anyway)")
        for t in snap.get("tracks", []):
            if t.get("type") in ("Mix", "Master"):
                self.master = t["handle"]

    def pick_effects(self):
        names = [e.get("name", "") for e in (self.call("get_installed_effects") or [])]
        for key, wanted in EFFECTS.items():
            hit = next((n for w in wanted for n in names if n.lower() == w.lower()), None) \
                or next((n for w in wanted for n in names if w.lower() in n.lower()), None)
            if not hit:
                raise RuntimeError(f"no built-in {wanted[0]} among the installed effects")
            self.fx[key] = hit
        self.log("effects: " + ", ".join(f"{k}={v}" for k, v in self.fx.items()))

    def write_sources(self):
        d = self.out / "sources"
        d.mkdir(parents=True, exist_ok=True)
        files = {}
        for sec in SECTIONS:
            for name, _lib, make, gain in sec["tracks"]:
                files[name] = (make(self.rate, self.secs), gain)
        files[CLICK] = (audio.clicks(self.rate, self.secs), 0.0)
        files[REF] = (audio.sine(self.rate, self.secs, 1000.0, 0.1), 0.0)
        paths = {}
        for name, (chans, gain) in files.items():
            p = d / f"{name}.wav"
            audio.write_wav(p, self.rate, chans)
            paths[name] = p
            self.src[name] = [a + b for a, b in zip(*chans)]
            self.gain[name] = gain
        return paths

    def _buses(self):
        for b in self.call("get_buses") or []:
            self.route[b["name"]] = b["route_handle"]
            self.h.setdefault(b["name"], b["handle"])

    def _aux(self, name, effect=None):
        if effect:
            h = self.call("create_auxiliary_track_with_effect", {"name": name, "effect_plugin_name": effect})
        else:
            h = self.call("create_auxiliary_track", {"name": name})
        self.h[name] = h
        self._buses()
        return h

    def _out(self, track, dest):
        self.call("set_track_output", {"track_handle": self.h[track], "destination_route_handle": self.route[dest]})

    def _import(self, names, paths, parent=None):
        args = {"file_paths": [str(paths[n]) for n in names], "timecode": 0}
        if parent:
            args["parent_track_handle"] = parent
        rows = self.call("batch_import_audio_tracks", args) or []
        for name, row in zip(names, rows):
            if row.get("error") or not row.get("track_handle"):
                raise RuntimeError(f"import of {name} failed: {row.get('error')}")
            self.h[name] = row["track_handle"]
            self.call("rename_track", {"handle": row["track_handle"], "name": name})

    def build(self, paths):
        self.log("building the test project …")
        self._aux(MIX)
        for fam in dict.fromkeys(s["family"] for s in SECTIONS):
            self._aux(fam)
            self._out(fam, MIX)
        for sec in SECTIONS:
            n = sec["name"]
            for bus in ("SUM", "RVB", "DRY"):
                self._aux(f"{n} {bus}")
            self._out(f"{n} SUM", sec["family"])
            self._out(f"{n} RVB", f"{n} SUM")
            self._out(f"{n} DRY", f"{n} SUM")
            for fx in sec["fx"]:
                self._aux(f"{n} {fx}", self.fx["reverb"])
                self._out(f"{n} {fx}", f"{n} RVB")
        libraries: dict[str, list] = {}
        for sec in SECTIONS:
            for t in sec["tracks"]:
                libraries.setdefault(t[1], []).append(t[0])
        for lib, names in libraries.items():                 # library folders: no submix
            self.h[lib] = self.call("create_folder_track", {"name": lib})
            self.call("set_folder_auto_route", {"folder_track_handle": self.h[lib], "enabled": False})
            self._import(names, paths, parent=self.h[lib])
        for sec in SECTIONS:
            n = sec["name"]
            names = [t[0] for t in sec["tracks"]]
            for t in names:
                self._out(t, f"{n} DRY")
            for fx in sec["fx"]:
                self.call("batch_create_sends", {"track_handles": [self.h[t] for t in names],
                                                 "destination_route_handle": self.route[f"{n} {fx}"]})
        self._import([CLICK, REF], paths)
        mix = [{"track_handle": self.h[n], "volume": g, "db": True} for n, g in self.gain.items()]
        self.call("batch_set_tracks_mix", {"tracks": mix})

    # ---- inserts for the variants ----
    def _chain(self, track_handle):
        return self.call("get_primary_effect_chain", {"track_handle": track_handle})

    def add_insert(self, key, track_handle, effect):
        chain = self._chain(track_handle)
        if not chain:
            return False
        before = {e.get("handle") for e in self.call("get_effects", {"chain_handle": chain}) or []}
        self.call("create_insert_effect", {"plugin_name": effect, "chain_handle": chain})
        new = [e.get("handle") for e in self.call("get_effects", {"chain_handle": chain}) or []
               if e.get("handle") not in before]
        if not new:
            return False
        self.inserts[key] = new[0]
        return True

    def remove_insert(self, key):
        h = self.inserts.pop(key, None)
        if h:
            self.call("delete_insert_effect", {"handle": h})

    # ---- export ----
    def export(self, tag, stems=(), master=True, **opts) -> dict:
        folder = self.out / "exports" / tag
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        spec = dict(self.call("get_export_defaults") or {})
        spec.pop("index", None)
        spec.update({
            "folder": str(folder), "name": NAME, "formats": ["wav"], "output_formats": ["stereo"],
            "encoding": "float", "bits_per_sample": 32, "sample_rate": self.rate,
            "export_master_channel": master, "track_handles": [self.h[s] for s in stems],
            "ranges": [{"name": "", "start": 0.0, "end": self.secs}],
            "mode": "foreground", "print_sends_into_stems": False, "stems_through_master_fx": False,
            "extend_for_tails": False, "split_mic_stems": False, "mic_stems_per_instrument": False,
        })
        spec.update(opts)
        try:
            preview = self.call("preview_export_file_names", spec)
        except Exception as e:                                   # only for the log
            preview = f"({e})"
        while (self.call("get_export_status") or {}).get("running"):
            time.sleep(self.poll)
        self.call("run_export", spec)
        t0 = time.time()
        time.sleep(self.poll)
        while (self.call("get_export_status") or {}).get("running"):
            if time.time() - t0 > self.wait:
                raise RuntimeError(f"export {tag} still running after {self.wait} s")
            time.sleep(self.poll)
        files = sorted(folder.glob("*.wav"))
        (folder / "files.json").write_text(json.dumps({"preview": preview, "written": [f.name for f in files]},
                                                      indent=1, default=str))
        return self._match(tag, files, stems, master)

    def _match(self, tag, files, stems, master) -> dict:
        got, left = {}, list(files)
        for s in sorted(stems, key=len, reverse=True):              # longest name first
            hit = next((f for f in left if norm(s) in norm(f.stem)), None)
            if hit:
                got[s] = audio.read_wav(hit)
                left.remove(hit)
        if master and left:
            hit = next((f for f in left if norm(f.stem) == norm(NAME)), None) or left[0]
            got["MASTER"] = audio.read_wav(hit)
            left.remove(hit)
        missing = [s for s in stems if s not in got] + (["master"] if master and "MASTER" not in got else [])
        if missing:
            raise RuntimeError(f"export {tag}: no file for {', '.join(missing)} "
                               f"(written: {', '.join(f.name for f in files) or 'nothing'})")
        return got

    # ---- the tests ----
    def section_stems(self):
        names = []
        for sec in SECTIONS:
            names += [f"{sec['name']} DRY", f"{sec['name']} RVB"]
        return names + [CLICK, REF]

    def null_sections(self, rid, title, files, pass_below=-60.0, expect=True):
        parts = [files[s].mono for s in self.section_stems()]
        r = audio.residual_db(parts, files["MASTER"].mono)
        ok = r <= pass_below
        status = ("pass" if ok else "fail") if expect else "info"
        verdict = "add up to the mix" if ok else "do NOT add up to the mix"
        self.result(rid, title, status, f"section DRY + RVB stems {verdict} (residual {r:.1f} dB)",
                    residual_db=round(r, 1))
        return r

    def timing(self, rid, title, wav, where="the click stem"):
        x = wav.mono
        found = audio.peaks(x, 0.2)
        want = [int(round(t * self.rate)) for t in (0.0, 2.0, 4.0) if t < self.secs]
        if not found:
            self.result(rid, title, "fail", f"no click found in {where}")
            return
        offs = [f - w for f, w in zip(found, want)]
        first = abs(x[0]) > 0.2
        if all(o == 0 for o in offs) and first:
            self.result(rid, title, "pass", f"clicks land on the exact sample in {where}, the first on sample 0")
        else:
            ms = ", ".join(f"{o} samples ({1000 * o / self.rate:.2f} ms)" for o in offs)
            self.result(rid, title, "fail", f"clicks off in {where}: {ms}; first sample "
                        f"{'present' if first else 'MISSING (first block lost?)'}", offsets=offs)

    def shift(self, rid, title, before, after):
        n = min(len(before.mono), int(self.rate * 0.5))
        k = audio.lag(before.mono, after.mono, maxlag=min(256, n // 4), n=n)
        self.result(rid, title, "pass" if k == 0 else "fail",
                    "lined up to the sample" if k == 0 else f"shifted by {k} samples ({1000 * k / self.rate:.2f} ms)",
                    lag=k)

    def run(self, force=False):
        self.check_empty(force)
        self.pick_effects()
        self.build(self.write_sources())
        self.readback()

        # 1. clean: no dynamics anywhere
        clean = self.export("1 clean", self.section_stems() + [t[0] for s in SECTIONS for t in s["tracks"]])
        g0, res0 = audio.fit_gain(clean[REF].mono, self.src[REF])
        self.result("calibration", "Unity gain (reference sine, fader 0 dB, centre pan)",
                    "pass" if abs(g0) < 0.1 and res0 < -60 else "fail",
                    f"stem = source {g0:+.2f} dB, residual {res0:.1f} dB", gain_db=round(g0, 2))
        self.timing("timing", "Export starts on sample 0, clicks sample-accurate", clean[CLICK])
        self.null_sections("null_clean", "Clean mix: section stems add up", clean)
        kick = DRUMS["tracks"][0][0]
        gk, rk = audio.fit_gain(clean[kick].mono, self.src[kick])
        self.result("track_stem_fader", "Track stem follows its fader (+12 dB)",
                    "pass" if abs(gk - 12) < 0.1 and rk < -60 else "fail",
                    f"kick stem = source {gk:+.2f} dB, residual {rk:.1f} dB")

        self.once(clean)

        self.clean = clean

        # 2. drum bus compression
        drums = f"{DRUMS['name']} DRY"
        if self.add_insert("drumbus", self.h[drums], self.fx["comp"]):
            names = [t[0] for t in DRUMS["tracks"]]
            comp = self.export("2 drum bus comp", self.section_stems() + names)
            raw = audio.summed([[v * 10 ** (12 / 20) for v in self.src[n]] for n in names])
            r_folder = audio.residual_db([comp[drums].mono], raw)
            engaged = r_folder > -30
            self.result("drumbus_engaged", "Drum bus compressor engaged (sanity)",
                        "pass" if engaged else "fail",
                        f"drum bus stem differs from the raw drums by {r_folder:.1f} dB"
                        + ("" if engaged else ": the compressor didn't act, so the next answers are inconclusive"))
            self.result("bus_inserts", "A bus stem includes the bus's own inserts", "info",
                        "yes: the 03a DRY stem is compressed" if engaged else "unclear (compressor idle)")
            gk, rk = audio.fit_gain(comp[kick].mono, self.src[kick])
            processed = rk > -40
            self.result("track_stem_bus", "Single-track stem under a compressed bus", "info",
                        ("the kick stem IS shaped by the drum bus compressor (residual "
                         f"{rk:.1f} dB against the raw kick)") if processed else
                        ("the kick stem is the raw track, WITHOUT the drum bus compression "
                         f"(residual {rk:.1f} dB): track stems under a bus compressor won't add up to the bus"),
                        residual_db=round(rk, 1))
            r = audio.residual_db([comp[n].mono for n in names], comp[drums].mono)
            self.result("track_stems_sum_bus", "The drum tracks' stems summed vs the drum bus stem", "info",
                        f"residual {r:.1f} dB" + (" (they add up)" if r < -60 else " (they don't add up)"))
            self.null_sections("null_drumbus", "Drum bus compression: section stems add up", comp)
            self.remove_insert("drumbus")
        else:
            self.result("drumbus_engaged", "Drum bus compressor", "skip", "couldn't add an insert to the drum bus")

        # 3. limiter on the 00_2MIX aux (not the master)
        if self.add_insert("2mix", self.h[MIX], self.fx["limiter"]):
            lim = self.export("3 2mix limiter", self.section_stems())
            self.null_sections("null_2mix", "Limiter on 00_2MIX: section stems add up", lim, expect=False)
            self.shift("timing_2mix", "Limiter on 00_2MIX doesn't shift the mix (latency compensation)",
                       clean["MASTER"], lim["MASTER"])
            self.remove_insert("2mix")

        # 4. limiter on the master, True stems off / on
        if self.master and self.add_insert("master", self.master, self.fx["limiter"]):
            off = self.export("4a master limiter", self.section_stems())
            self.null_sections("null_master_off", "Master limiter, True stems OFF", off, expect=False)
            on = self.export("4b master limiter true stems", self.section_stems(), stems_through_master_fx=True)
            self.null_sections("null_master_true", "Master limiter, True stems ON", on, pass_below=-40.0)
            self.shift("timing_master", "Limiter on the master doesn't shift the mix (latency compensation)",
                       clean["MASTER"], on["MASTER"])
            self.remove_insert("master")
        else:
            self.result("null_master_true", "True stems", "skip", "master track or its effect chain not found")

        return self.results

    def once(self, clean):
        """Tests that don't depend on the dynamics."""
        n = SECTIONS[0]["name"]
        dry, rvb = f"{n} DRY", f"{n} RVB"

        # print sends: the DRY stem should then carry its reverb too
        ps = self.export("5 print sends", [dry], master=False, print_sends_into_stems=True)
        r_with = audio.residual_db([clean[dry].mono, clean[rvb].mono], ps[dry].mono)
        r_dry = audio.residual_db([clean[dry].mono], ps[dry].mono)
        self.result("print_sends", "Print sends into stems", "info",
                    f"DRY stem with print sends ≈ DRY + RVB: residual {r_with:.1f} dB; vs DRY alone {r_dry:.1f} dB. "
                    "For section dry + reverb-only stems keep it OFF.")

        # solo: does the export follow it?
        self.call("set_track_solo", {"track_handle": self.h[dry], "soloed": True})
        try:
            so = self.export("6 solo", [], master=True)
        finally:
            self.call("set_track_solo", {"track_handle": self.h[dry], "soloed": False})
        r_full = audio.residual_db([clean["MASTER"].mono], so["MASTER"].mono)
        r_sec = audio.residual_db([clean[dry].mono, clean[rvb].mono], so["MASTER"].mono)
        r_dry = audio.residual_db([clean[dry].mono], so["MASTER"].mono)
        if r_full < -60:
            verdict = "the export IGNORES solo (full mix written)"
        elif r_sec < -40:
            verdict = "the export follows solo, and the section's reverb comes with it"
        elif r_dry < -40:
            verdict = "the export follows solo, dry only (reverb returns muted)"
        else:
            verdict = "the export follows solo, but the result matches neither dry nor dry + reverb"
        self.result("solo", "Export follows solo (shared-reverb loop)", "info",
                    f"{verdict} (vs full {r_full:.1f}, dry+rvb {r_sec:.1f}, dry {r_dry:.1f} dB)")

        # determinism
        again = self.export("7 repeat", [], master=True)
        d = audio.max_diff(again["MASTER"].mono, clean["MASTER"].mono)
        self.result("determinism", "Same export twice is identical", "pass" if d < 1e-6 else "fail",
                    f"largest difference {audio.db(d) if d else audio.SILENT:.1f} dBFS")

        # tails
        tl = self.export("8 tails", [], master=True, extend_for_tails=True)
        extra = tl["MASTER"].frames / self.rate - self.secs
        self.result("tails", "Extend for tails keeps the reverb tail",
                    "pass" if extra > 0.05 else "fail", f"file runs {extra:+.2f} s past the range end")

        # 24-bit PCM at 48k, exact length, BWF time reference
        pcm = self.export("9 pcm24", [], master=True, encoding="pcm", bits_per_sample=24)
        w = pcm["MASTER"]
        exact = w.frames == int(round(self.secs * self.rate))
        ok = w.bits == 24 and w.fmt_tag == 1 and w.rate == self.rate and exact
        self.result("format", f"24-bit PCM, {self.rate // 1000} kHz, exact length", "pass" if ok else "fail",
                    f"{w.bits}-bit {'PCM' if w.fmt_tag == 1 else 'float'}, {w.rate} Hz, {w.frames} frames "
                    f"(range = {int(round(self.secs * self.rate))})")
        self.result("bwf", "BWF time stamp", "info",
                    "no bext chunk" if w.bext_time_ref is None else
                    f"bext time reference {w.bext_time_ref} samples = {w.bext_time_ref / self.rate:.3f} s "
                    "(range start + project timecode)")

        if self.realtime:
            rt = self.export("10 realtime", [], master=True, mode="realtime")
            r = audio.residual_db([rt["MASTER"].mono], clean["MASTER"].mono)
            self.result("realtime", "Realtime export = offline export", "pass" if r < -60 else "fail",
                        f"residual {r:.1f} dB")

    def readback(self):
        """Does the API report back what was built (open questions in the Overview)?"""
        sec = SECTIONS[0]
        track = sec["tracks"][0][0]
        try:
            routing = self.call("get_track_routing", {"track_handle": self.h[track]}) or {}
            dests = {s.get("destination") for s in routing.get("sends", [])}
            want = {self.route[f"{sec['name']} {fx}"] for fx in sec["fx"]}
            self.result("api_sends", "API reads a track's sends", "pass" if want <= dests else "fail",
                        f"{len(dests & want)} of {len(want)} sends reported")
            bus = self.call("get_track_routing", {"track_handle": self.h[f"{sec['name']} DRY"]}) or {}
            ok = bus.get("output_handle") == self.route[f"{sec['name']} SUM"]
            self.result("api_output", "API reads a bus output (DRY → SUM)", "pass" if ok else "fail",
                        f"output_handle {bus.get('output_handle')}, SUM route {self.route[sec['name'] + ' SUM']}")
        except Exception as e:
            self.result("api_routing", "API routing read-back", "fail", str(e))
        try:
            regs = self.call("get_audio_regions", {"track_handle": self.h[CLICK]}) or []
            ok = len(regs) == 1 and regs[0].get("position") == 0
            self.result("api_regions", "API reads audio regions", "pass" if ok else "fail",
                        f"{len(regs)} region(s), first at sample {regs[0].get('position') if regs else '-'}")
        except Exception as e:
            self.result("api_regions", "API reads audio regions", "fail", str(e))


def report(results, out: Path, header: str) -> str:
    marks = {"pass": "✅", "fail": "❌", "info": "ℹ️", "skip": "⏭"}
    lines = [f"# {header}", ""]
    lines += [f"- {marks.get(r['status'], '?')} **{r['title']}**: {r['detail']}" for r in results]
    counts = {k: sum(r["status"] == k for r in results) for k in marks}
    lines += ["", f"{counts['pass']} passed · {counts['fail']} failed · {counts['info']} answers · {counts['skip']} skipped"]
    text = "\n".join(lines) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(text)
    (out / "report.json").write_text(json.dumps(results, indent=1))
    return text
