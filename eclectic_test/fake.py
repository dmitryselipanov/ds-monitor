"""A stand-in for Eclectic's API that really renders, so the bench runs end to end in tests.

Its effects are crude on purpose (Reverb = an echo, Glue Compressor = soft clip, Limiter =
hard clip), only so that processing is measurable. It knows nothing about how Eclectic
really treats stems: the bench's answers come from the real app, not from here.
"""

from pathlib import Path

from . import audio


class FakeEclectic:
    MASTER_ROUTE = 1

    def __init__(self, rate=48000, follow_solo=True, stems_raw=True):
        self.rate = rate
        self.follow_solo = follow_solo
        self.stems_raw = stems_raw          # track stems before the bus they feed (like a DAW)
        self.tracks = {1: {"name": "Master", "type": "Mix", "route": 1, "out": 0, "parent": 0,
                           "sends": [], "gain": 0.0, "solo": False, "inserts": [], "src": None}}
        self.next = 10
        self.calls = []
        self.exports = []

    # ---- plumbing ----
    def call(self, name, args=None):
        args = args or {}
        self.calls.append((name, args))
        fn = getattr(self, "api_" + name, None)
        if not fn:
            raise RuntimeError(f"fake: no {name}")
        return fn(**args)

    def _new(self, name, kind, parent=0):
        h = self.next
        self.next += 1
        self.tracks[h] = {"name": name, "type": kind, "route": h + 500 if kind in ("Auxiliary", "Folder") else 0,
                          "out": self.MASTER_ROUTE, "parent": parent, "sends": [], "gain": 0.0,
                          "solo": False, "inserts": [], "src": None, "auto": False}
        if parent and self.tracks[parent].get("auto"):
            self.tracks[h]["out"] = self.tracks[parent]["route"]
        return h

    def _by_route(self, r):
        return next(h for h, t in self.tracks.items() if t["route"] == r)

    # ---- API ----
    def api_get_app_info(self):
        return {"version": "fake"}

    def api_batch_get_project_snapshot(self, **_):
        return {"tracks": [{"handle": h, "name": t["name"], "type": t["type"],
                            "routing": {"output_handle": t["out"], "sends": []}} for h, t in self.tracks.items()]}

    def api_get_installed_effects(self):
        return [{"name": n, "format": "Intrinsic"} for n in ("Reverb", "Glue Compressor", "Compressor", "Limiter", "EQ")]

    def api_get_buses(self):
        return [{"handle": h, "route_handle": t["route"], "name": t["name"], "type": t["type"]}
                for h, t in self.tracks.items() if t["type"] in ("Auxiliary", "Folder") and t["route"]]

    def api_create_auxiliary_track(self, name, parent_handle=0):
        return self._new(name, "Auxiliary", parent_handle)

    def api_create_auxiliary_track_with_effect(self, name, effect_plugin_name, parent_handle=0):
        h = self._new(name, "Auxiliary", parent_handle)
        self.tracks[h]["inserts"].append((self.next, effect_plugin_name))
        self.next += 1
        return h

    def api_create_folder_track(self, name, parent_handle=0):
        return self._new(name, "Folder", parent_handle)

    def api_set_folder_auto_route(self, folder_track_handle, enabled):
        t = self.tracks[folder_track_handle]
        t["auto"] = enabled
        for c in self.tracks.values():
            if c["parent"] == folder_track_handle:
                c["out"] = t["route"] if enabled else self.MASTER_ROUTE

    def api_set_track_output(self, track_handle, destination_route_handle):
        self.tracks[track_handle]["out"] = destination_route_handle

    def api_batch_import_audio_tracks(self, file_paths, timecode=0, parent_track_handle=0):
        rows = []
        for p in file_paths:
            h = self._new(Path(p).stem, "Audio", parent_track_handle)
            self.tracks[h]["src"] = audio.read_wav(p).chans
            rows.append({"file_path": p, "track_handle": h, "error": ""})
        return rows

    def api_rename_track(self, handle, name):
        self.tracks[handle]["name"] = name

    def api_batch_create_sends(self, track_handles, destination_route_handle):
        for h in track_handles:
            self.tracks[h]["sends"].append((destination_route_handle, 0.66))

    def api_batch_set_tracks_mix(self, tracks):
        for row in tracks:
            t = self.tracks[row["track_handle"]]
            if "volume" in row:
                t["gain"] = row["volume"] if row.get("db") else audio.db(row["volume"])
            if "solo" in row:
                t["solo"] = row["solo"]

    def api_set_track_solo(self, track_handle, soloed):
        self.tracks[track_handle]["solo"] = soloed

    def api_get_primary_effect_chain(self, track_handle):
        return track_handle + 100000

    def api_get_effects(self, chain_handle):
        return [{"handle": h, "name": n} for h, n in self.tracks[chain_handle - 100000]["inserts"]]

    def api_create_insert_effect(self, plugin_name, chain_handle, **_):
        self.tracks[chain_handle - 100000]["inserts"].append((self.next, plugin_name))
        self.next += 1

    def api_delete_insert_effect(self, handle):
        for t in self.tracks.values():
            t["inserts"] = [i for i in t["inserts"] if i[0] != handle]

    def api_get_track_routing(self, track_handle):
        t = self.tracks[track_handle]
        return {"output_handle": t["out"], "sends": [{"handle": 0, "destination": r, "amount": a}
                                                      for r, a in t["sends"]]}

    def api_get_audio_regions(self, track_handle):
        t = self.tracks[track_handle]
        return [{"handle": 1, "position": 0, "duration": len(t["src"][0])}] if t["src"] else []

    def api_get_export_defaults(self):
        return {"index": -1, "folder": "", "name": "", "formats": ["wav"]}

    def api_preview_export_file_names(self, **spec):
        return []

    def api_get_export_status(self):
        return {"running": False}

    # ---- rendering ----
    def _fx(self, name, ch, tail):
        if name.startswith("Reverb"):
            d = int(0.05 * self.rate)
            return [[0.0] * d + [0.5 * v for v in c][:len(c) + tail - d] + [0.0] * max(0, tail - d)
                    if tail else ([0.0] * d + [0.5 * v for v in c])[:len(c)] for c in ch]
        if "Compressor" in name:
            return [[v / (1 + abs(v)) for v in c] for c in ch]
        if name == "Limiter":
            return [[max(-0.5, min(0.5, v)) for v in c] for c in ch]
        return ch

    def _active(self, h):
        """Soloed, inside a soloed folder, or feeding a soloed bus (directly or further down)."""
        if not self.follow_solo or not any(t["solo"] for t in self.tracks.values()):
            return True
        k = h
        while k:
            if self.tracks[k]["solo"]:
                return True
            k = self.tracks[k]["parent"]
        seen, r = set(), self.tracks[h]["out"]
        while r and r not in seen and r != self.MASTER_ROUTE:
            seen.add(r)
            bus = self._by_route(r)
            if self.tracks[bus]["solo"]:
                return True
            r = self.tracks[bus]["out"]
        return False

    def _render(self, h, n, tail, raw_inserts=False):
        t = self.tracks[h]
        g = 10 ** (t["gain"] / 20)
        if t["type"] == "Audio":
            if not self._active(h):
                return [[0.0] * n, [0.0] * n]
            ch = [[v * g for v in c[:n]] + [0.0] * (n - len(c[:n])) for c in t["src"]]
        else:
            ch = [[0.0] * n, [0.0] * n]
            for k, c in self.tracks.items():
                if k == h:
                    continue
                if c["out"] == t["route"]:
                    sub = self._render(k, n, tail)
                    ch = [[a + b for a, b in zip(x, y)] for x, y in zip(ch, sub)]
                for r, amt in c["sends"]:
                    if r == t["route"]:
                        sub = self._render(k, n, tail)
                        ch = [[a + amt * b for a, b in zip(x, y)] for x, y in zip(ch, sub)]
            ch = [[v * g for v in c] for c in ch]
        for _, name in t["inserts"]:
            ch = self._fx(name, ch, 0)
        return ch

    def api_run_export(self, folder, name, track_handles=(), export_master_channel=True, ranges=(),
                       print_sends_into_stems=False, stems_through_master_fx=False, extend_for_tails=False,
                       bits_per_sample=32, encoding="float", sample_rate=48000, **_):
        self.exports.append(dict(folder=folder, tracks=list(track_handles), true=stems_through_master_fx))
        secs = ranges[0]["end"] - ranges[0]["start"] if ranges else 1.0
        n = int(round(secs * self.rate)) + (int(0.5 * self.rate) if extend_for_tails else 0)
        bits = 24 if encoding == "pcm" else 32
        pre = self._render(1, n, 0) if not self.tracks[1]["inserts"] else None
        master = self._render(1, n, 0)
        if self.tracks[1]["inserts"]:
            saved, self.tracks[1]["inserts"] = self.tracks[1]["inserts"], []
            pre = self._render(1, n, 0)
            self.tracks[1]["inserts"] = saved
        out = Path(folder)
        if export_master_channel:
            audio.write_wav(out / f"{name}.wav", self.rate, master, bits)
        for h in track_handles:
            ch = self._render(h, n, 0)
            if print_sends_into_stems:
                feeds = [c for c in self.tracks.values()
                         if c["parent"] == h or (self.tracks[h]["route"] and c["out"] == self.tracks[h]["route"])]
                auxes = {self._by_route(r) for c in feeds for r, _ in c["sends"]}
                for aux in sorted(auxes):
                    ch = [[a + b for a, b in zip(x, y)] for x, y in zip(ch, self._render(aux, n, 0))]
            if stems_through_master_fx:
                ch = [[v * (m / p if p else 1.0) for v, m, p in zip(c, mc, pc)]
                      for c, mc, pc in zip(ch, master, pre)]
            audio.write_wav(out / f"{name} {self.tracks[h]['name']}.wav", self.rate, ch, bits)
