"""Track presets: notice presets Cubase saves, ask for tags and where to file them, keep an index.

Run by monitor.py (PresetWatcher.run_forever, a thread); the prompt itself is preset_window.py.

Every few seconds the Track Presets folder is listed (≈1,500 files, stat only). A preset that is
new or changed and has stopped changing is handled once:

  new, loose in a type folder ("Instrument/x.trackpreset")
      → prompt: Project or Developer, which folder, tags; saved tags, then moved there
  new, inside a film or developer folder
      → prompt: tags only (Project, and the cue when it's the film being worked on, filled in)
  same contents as a preset that vanished (moved/renamed in Finder) → index updated, no prompt
  known path, track changed (Cubase saved over it) → tags it had and lost are written back, no prompt
  known path, only tags changed (MediaBay edit) → index updated

Closing the prompt still writes what's certain: Author, and Project (plus the cue) for a film
folder. Nothing is moved without the prompt's Save. Presets found when DS Monitor starts (the first
run, or saved while it wasn't running) are indexed without prompts.

Index: ~/Library/Caches/ds-monitor/track-presets.json, {path: {size, mtime_ns, body, meta, name,
instrument, effects, type, kind, folder}}.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import trackpreset as tp

INDEX_PATH = Path.home() / "Library" / "Caches" / "ds-monitor" / "track-presets.json"
INTERVAL = 3.0
VANISHED_SECONDS = 120              # a preset gone this long can't be the source of a move any more
FRESH_PROJECT_SECONDS = 4 * 3600     # a cue saved this recently is "the one being worked on"


def entry_for(path: Path, root: Path, size: int, mtime_ns: int, data: bytes) -> dict:
    i = tp.info(data)
    where = tp.place(path, root)
    return {"size": size, "mtime_ns": mtime_ns, "body": tp.body_hash(data), "meta": i["meta"],
            "name": i["name"], "instrument": i["instrument"], "effects": i["effects"],
            "type": i["type"] or where["type"], "kind": where["kind"], "folder": where["folder"]}


def prompt_model(path: Path, entry: dict, root: Path, index: dict, ctx: dict | None,
                 cfg: dict | None = None) -> dict:
    """Everything the prompt shows, with its defaults.

    ctx: the cue being worked on, {"cpr": Path, "project": "33 Days", "mtime": float} or None."""
    cfg = cfg if cfg is not None else tp.config()
    ttype = entry.get("type") or tp.place(path, root)["type"] or "Instrument"
    projects = tp.project_folders(root, ttype)
    developers = tp.developer_folders(root, ttype)
    fresh = bool(ctx and ctx.get("cpr") and time.time() - ctx.get("mtime", 0) < FRESH_PROJECT_SECONDS)
    ctx_folder = tp.match_project_folder(ctx.get("project"), projects, index, cfg) if fresh else None
    ctx_new = ctx.get("project") if fresh and not ctx_folder else None   # a film with no folder yet
    kind, folder = entry.get("kind"), entry.get("folder")
    fixed = kind in ("project", "developer")
    if not fixed:
        guess = tp.guess_developer(entry.get("instrument"), developers, index)
        if ctx_folder or ctx_new:
            kind, folder = "project", ctx_folder or ctx_new
        elif guess:
            kind, folder = "developer", guess
        else:
            kind, folder = "project", None      # a synth of no developer folder (Zebra, Serum): pick
    proj_name = tp.project_name(folder, index, cfg) if kind == "project" and folder else None
    cue = None
    if kind == "project" and folder and fresh and folder in (ctx_folder, ctx_new):
        cue = tp.cue_title(ctx.get("cpr"))
    meta = entry.get("meta") or {}
    fields = {k: meta.get(f) for k, f in tp.FIELDS.items() if meta.get(f) not in (None, "")}
    fields.setdefault("author", cfg.get("preset_author") or tp.AUTHOR_DEFAULT)
    if proj_name:
        fields["project"] = meta.get("MediaProjectName") or proj_name
    if cue:
        fields.setdefault("cue", cue)
    return {
        "path": path, "name": entry.get("name") or path.stem, "type": ttype,
        "instrument": entry.get("instrument"), "effects": entry.get("effects") or [],
        "fixed": fixed, "kind": kind, "folder": folder,
        "projects": projects + ([ctx_new] if ctx_new and ctx_new not in projects else []),
        "developers": developers, "new_project": ctx_new,
        "project_names": dict({f: tp.project_name(f, index, cfg) for f in projects},
                              **({ctx_new: ctx_new} if ctx_new else {})),
        "ctx_folder": ctx_folder or ctx_new, "ctx_cue": tp.cue_title(ctx.get("cpr")) if fresh else None,
        "fields": fields, "vocab": tp.vocabulary(index),
    }


def result_meta(model: dict, result: dict | None, cfg: dict | None = None) -> tuple[dict, str | None, str | None]:
    """(fields to write, kind, folder) from the prompt's answer; result None = closed: what's certain
    only, nothing moves."""
    if result is None:
        f = {k: model["fields"].get(k) for k in ("author", "project")}
        if model["fixed"] and model["kind"] == "project":
            f["cue"] = model["fields"].get("cue")
        f = {k: v for k, v in f.items() if v not in (None, "")}
        if not (model["fixed"] and model["kind"] == "project"):
            f.pop("project", None)      # a loose preset's film is only a guess
        return f, None, None
    f = {k: v for k, v in (result.get("fields") or {}).items()}
    kind, folder = result.get("kind"), (result.get("folder") or "").strip() or None
    if kind == "developer":
        f.pop("project", None)
        f.pop("cue", None)
    return f, kind, folder


def apply(path: Path, model: dict, result: dict | None, root: Path, index: dict,
          cfg: dict | None = None) -> Path:
    """Write the prompt's answer into the preset and file it. Returns where it is now."""
    fields, kind, folder = result_meta(model, result, cfg)
    data = path.read_bytes()
    meta = tp.read_meta(data)
    for k, field in tp.FIELDS.items():
        if k in fields or result is not None:
            v = fields.get(k)
            if k == "rating":
                v = int(v) if str(v or "").strip().isdigit() and int(v) > 0 else None
            meta[field] = v
    if model.get("instrument") and "PlugInName" not in meta and model.get("type") == "Instrument":
        meta["PlugInName"] = model["instrument"]
    dest = None
    if result is not None and not model["fixed"] and kind in ("project", "developer") and folder:
        dest = tp.folder_for(root, model["type"], kind, folder) / path.name
    return tp.save_tags(path, meta, dest)


class PresetWatcher:
    def __init__(self, log, ask=None, context=None, root: Path | None = None,
                 index_path: Path = INDEX_PATH, interval: float = INTERVAL, cfg: dict | None = None,
                 notify=None, on_change=None):
        """ask(model, done): show the prompt; done(result or None) from any thread.
        context(): the cue being worked on (see prompt_model) or None."""
        self.log = log
        self.notify = notify or (lambda title, body: None)   # notify(title, body): Mac notification
        self.on_change = on_change or (lambda index: None)   # on_change(index): e.g. preset_sync
        self.ask = ask
        self.context = context or (lambda: None)
        self.cfg = cfg if cfg is not None else tp.config()
        self.root = root or tp.library_root(self.cfg)
        self.index_path = index_path
        self.interval = interval
        self.index: dict[str, dict] = {}
        self.pending: dict[str, tuple] = {}     # path → (size, mtime_ns) last poll, still settling
        self.asking: set[str] = set()           # prompt open or queued
        self.queue: list = []
        self.vanished: dict[str, tuple] = {}    # path → (entry, when): gone, may still turn up moved
        self.lock = threading.RLock()
        self.started = False
        self._load()

    # ── index ──
    def _load(self):
        try:
            if self.index_path.exists():
                self.index = json.loads(self.index_path.read_text())
        except Exception as e:
            self.log(f"[presets] index unreadable, rebuilding: {e}")
            self.index = {}

    def _save(self):
        try:
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.index_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.index, ensure_ascii=False))
            os.replace(tmp, self.index_path)
        except Exception as e:
            self.log(f"[presets] index not saved: {e}")

    def _refresh(self, path: Path):
        """Index a preset again after writing to it, so the write isn't taken for a new save."""
        st = path.stat()
        self.index[str(path)] = entry_for(path, self.root, st.st_size, st.st_mtime_ns, path.read_bytes())

    # ── one listing ──
    def scan(self, quiet: bool = False) -> list[tuple]:
        """List the folder once and handle what settled. quiet: index only (startup).
        Returns the actions taken: (kind, path) with kind new/moved/restored/retagged/gone."""
        if not self.root.is_dir():
            return []
        actions = []
        with self.lock:
            now = {str(p): (s, m) for p, s, m in tp.walk(self.root)}
            gone = [p for p in self.index if p not in now and p not in self.asking]
            fresh = []
            for p, sm in now.items():
                old = self.index.get(p)
                if old and (old["size"], old["mtime_ns"]) == sm:
                    self.pending.pop(p, None)
                    continue
                if p in self.asking:
                    continue
                if not quiet and self.pending.get(p) != sm:
                    self.pending[p] = sm            # wait one more listing: still being written?
                    continue
                self.pending.pop(p, None)
                fresh.append(p)
            for p in fresh:
                path = Path(p)
                try:
                    data = path.read_bytes()
                    if not data.rstrip().endswith(b"</trackpreset>"):
                        continue                    # not finished; next listing
                    s, m = now[p]
                    entry = entry_for(path, self.root, s, m, data)
                except Exception as e:
                    self.log(f"[presets] unreadable {path.name}: {e}")
                    continue
                old = self.index.get(p)
                if old:
                    actions.append(self._changed(path, old, entry, data))
                    continue
                twin = next((g for g in gone if self.index[g]["body"] == entry["body"]), None) \
                    or next((g for g, (e, _) in self.vanished.items() if e["body"] == entry["body"]), None)
                if twin:
                    if twin in gone:
                        gone.remove(twin)
                        del self.index[twin]
                    self.vanished.pop(twin, None)
                    self.index[p] = entry
                    actions.append(("moved", path))
                    self.log(f"[presets] moved: {Path(twin).name} → {path.relative_to(self.root)}")
                    continue
                self.index[p] = entry
                if quiet or not self.ask:
                    actions.append(("indexed", path))
                    continue
                actions.append(("new", path))
                self._prompt(path, entry)
            for g in gone:
                self.vanished[g] = (self.index.pop(g), time.time())
                actions.append(("gone", Path(g)))
            for g, (_, t) in list(self.vanished.items()):
                if time.time() - t > VANISHED_SECONDS:
                    del self.vanished[g]
            if actions:
                self._save()
                self.on_change(self.index)
        return actions

    def _changed(self, path: Path, old: dict, entry: dict, data: bytes) -> tuple:
        if old["body"] == entry["body"]:
            self.index[str(path)] = entry       # tags edited (MediaBay or us)
            return ("retagged", path)
        lost = tp.restore_lost(old.get("meta") or {}, entry["meta"])
        if lost:
            try:
                tp.save_tags(path, lost)
                self._refresh(path)
                self.log(f"[presets] saved over: {path.name} — tags put back: "
                         + ", ".join(k for k in lost if k not in entry["meta"]))
                return ("restored", path)
            except Exception as e:
                self.log(f"[presets] couldn't put tags back on {path.name}: {e}")
        self.index[str(path)] = entry
        return ("retagged", path)

    # ── the prompt ──
    def _prompt(self, path: Path, entry: dict):
        ctx = None
        try:
            ctx = self.context()
        except Exception as e:
            self.log(f"[presets] context: {e}")
        model = prompt_model(path, entry, self.root, self.index, ctx, self.cfg)
        self.asking.add(str(path))
        self.queue.append(model)
        if len(self.queue) == 1:
            self._ask_next()

    def _ask_next(self):
        model = self.queue[0]
        self.log(f"[presets] new preset: {model['path'].relative_to(self.root)} — asking")
        self.ask(model, lambda result, m=model: self.answer(m, result))

    def answer(self, model: dict, result: dict | None):
        """The prompt's Save (result) or close (None)."""
        path = model["path"]
        with self.lock:
            try:
                if path.exists():
                    known = {str(p) for p in self.index}
                    where = apply(path, model, result, self.root, self.index, self.cfg)
                    self.index.pop(str(path), None)
                    self._refresh(where)
                    self._save()
                    self.on_change(self.index)
                    self.log(f"[presets] {'saved' if result else 'closed'}: {where.relative_to(self.root)}")
                    if where.parent != path.parent and not any(
                            Path(k).parent == where.parent for k in known):
                        self.notify(f"New folder: {where.parent.name}",
                                    "MediaBay finds it after a rescan: right-click its parent folder "
                                    "in MediaBay's File Browser › Rescan Disk")
            except Exception as e:
                self.log(f"[presets] couldn't save {path.name}: {e}")
            finally:
                self.asking.discard(str(path))
                if self.queue and self.queue[0] is model:
                    self.queue.pop(0)
                if self.queue:
                    self._ask_next()

    def run_forever(self):
        try:
            acts = self.scan(quiet=True)
            self.on_change(self.index)              # the first send is a full sync
            self.log(f"[presets] watching {self.root} ({len(self.index)} presets, "
                     f"{sum(1 for a in acts if a[0] == 'indexed')} newly indexed)")
        except Exception as e:
            self.log(f"[presets] first scan failed: {e}")
        while True:
            time.sleep(self.interval)
            try:
                self.scan()
            except Exception as e:
                self.log(f"[presets] scan failed: {e}")
