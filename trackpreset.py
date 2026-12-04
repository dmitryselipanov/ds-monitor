"""Cubase track presets (.trackpreset): read and write their MediaBay tags, index the library,
and decide where a newly saved preset belongs.

A track preset is XML with bare CR line endings. Its last object is the MediaBay tag block:

   <obj class="Attributes" ID="…">
      <member name="Additional Attributes">
         <string name="MediaAuthor" value="Dmitry Selipanov"/>
         <string name="MediaProjectName" value="33 Days" wide="true"/>
         <int name="MediaRating" value="4"/>
         <string name="MediaType" value="TrackPreset|Instrument" wide="true"/>
      </member>
   </obj>

MediaBay writes the tags it shows into that block (checked against Dmitry's 146 film presets,
2026-12-04), so tagging here is the same as tagging in MediaBay. Only that block is ever
rewritten; everything before it (the track, its plugins and their saved state) is copied byte
for byte. The instrument is the `Synth Slot`'s "Original Plugin Name" (Kontakt 8, SINE Player).

Library layout (Track Presets folder, one folder per track type, Cubase's own):
  Instrument/PROJECTS/<film>/      presets made for a film (Project + cue tags)
  Instrument/DEVELOPERS/<dev>/     sounds kept by library developer (OT, SF, HEAVYOCITY …)
  Audio/<film>/, Multi/<film>/     older presets by film, no PROJECTS level
A preset saved loose in a type folder ("Instrument/x.trackpreset") is not filed yet.

Settings in ~/.ds-monitor-config.json (all optional):
  "track_presets": "~/Library/Application Support/Steinberg/Track Presets"
  "preset_author": "Dmitry Selipanov"
  "preset_projects": {"HG": "Holiguards"}   folder → project name written to new presets
  (a folder whose presets already carry a project name keeps using that name)
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
from collections import Counter
from pathlib import Path

ROOT_DEFAULT = Path.home() / "Library" / "Application Support" / "Steinberg" / "Track Presets"
CONFIG_PATH = Path.home() / ".ds-monitor-config.json"
AUTHOR_DEFAULT = "Dmitry Selipanov"
EXT = ".trackpreset"
PROJECTS, DEVELOPERS = "PROJECTS", "DEVELOPERS"

# Folder abbreviations used in Dmitry's library, 2026-12-04. "Keys" is unknown: its folder name stays.
PROJECT_NAMES = {
    "hg": "Holiguards", "om": "Огненный мальчик", "led": "Лёд", "kollektor": "Collector",
    "bratstvo": "Братство", "kola": "Superdeep",
}

# MediaBay column → field name in the file. Rating is an <int>; the rest are strings.
FIELDS = {
    "author": "MediaAuthor", "project": "MediaProjectName", "cue": "MediaTrackTitle",
    "rating": "MediaRating", "comment": "MediaComment",
    "category": "MusicalCategory", "subcategory": "MusicalInstrument",
    "style": "MusicalStyle", "substyle": "MusicalSubStyle", "character": "MusicalProperties",
}
INT_FIELDS = {"MediaRating"}
# Fields Cubase fills in itself; never offered, never removed.
SYSTEM_FIELDS = {"MediaType", "PlugInName"}
# Strings Cubase writes without wide="true"; everything else that holds text gets it.
NARROW_FIELDS = {"MediaAuthor", "PlugInName"}

# Built-in plugins on every track: not worth listing as a preset's effects.
BUILTIN_PLUGINS = {"Standard Panner", "Input Filter", "EQ", "Volume", "Channel Strip"}

_META_RE = re.compile(rb'<root name="metadata" ID="(\d+)"/>')
_ATTR_RE = re.compile(r'<(string|int|float) name="([A-Za-z]+)" value="([^"]*)"( wide="true")?/>')


class PresetError(ValueError):
    pass


def config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
    except Exception:
        return {}


def library_root(cfg: dict | None = None) -> Path:
    p = (cfg if cfg is not None else config()).get("track_presets")
    return Path(p).expanduser() if p else ROOT_DEFAULT


# ── the file ──────────────────────────────────────────────────────────────

def _newline(data: bytes) -> bytes:
    if b"\r\n" in data[:4096]:
        return b"\r\n"
    return b"\r" if b"\r" in data[:4096] else b"\n"


def _meta_span(data: bytes) -> tuple[int, int, bytes]:
    """(start, end, ID) of the tag block's <obj …>…</obj>, start at the line's indent."""
    m = _META_RE.search(data, 0, 4096)
    if not m:
        raise PresetError("no metadata root")
    oid = m.group(1)
    tag = b'<obj class="Attributes" ID="' + oid + b'">'
    start = data.rfind(tag)
    if start < 0:
        raise PresetError("metadata object missing")
    end = data.find(b"</obj>", start)
    if end < 0:
        raise PresetError("metadata object not closed")
    line = max(data.rfind(b"\r", 0, start), data.rfind(b"\n", 0, start)) + 1
    return line, end + len(b"</obj>"), oid


def read_meta(data: bytes) -> dict:
    """MediaBay tags, {field name: value}; MediaRating as int."""
    s, e, _ = _meta_span(data)
    out = {}
    for kind, name, value, _ in _ATTR_RE.findall(data[s:e].decode("utf-8")):
        v = html.unescape(value)
        out[name] = int(v) if kind == "int" and v.lstrip("-").isdigit() else v
    return out


def _meta_wide(data: bytes) -> dict:
    s, e, _ = _meta_span(data)
    return {name: bool(w) for _, name, _, w in _ATTR_RE.findall(data[s:e].decode("utf-8"))}


def body_hash(data: bytes) -> str:
    """Hash of everything but the tag block: the same after a MediaBay edit, different after
    Cubase saves the track again."""
    s, e, _ = _meta_span(data)
    return hashlib.sha1(data[:s] + data[e:]).hexdigest()


def write_meta(data: bytes, meta: dict) -> bytes:
    """The file with its tag block replaced by `meta` (field name → value; None or "" drops a
    field). Fields Cubase owns (MediaType, PlugInName) keep their value; a missing PlugInName
    can be added, as MediaBay does when tagging. Lines, indent,
    order (A–Z, as Cubase writes it) and wide="true" follow Cubase's own blocks."""
    s, e, oid = _meta_span(data)
    nl = _newline(data)
    old = read_meta(data)
    wide = _meta_wide(data)
    merged = dict(meta)
    for k in SYSTEM_FIELDS:         # Cubase's own: kept; only added where missing
        if k in old:
            merged[k] = old[k]
    lines = [b'   <obj class="Attributes" ID="' + oid + b'">',
             b'      <member name="Additional Attributes">']
    for name in sorted(merged):
        value = merged[name]
        if value is None or value == "":
            continue
        if not re.fullmatch(r"[A-Za-z]+", name):
            raise PresetError(f"bad field name {name!r}")
        if name in INT_FIELDS:
            lines.append(f'         <int name="{name}" value="{int(value)}"/>'.encode())
            continue
        text = html.escape(str(value), quote=True).replace("&#x27;", "'")
        w = ' wide="true"' if wide.get(name, name not in NARROW_FIELDS) else ""
        lines.append(f'         <string name="{name}" value="{text}"{w}/>'.encode("utf-8"))
    lines += [b"      </member>", b"   </obj>"]
    return data[:s] + nl.join(lines) + data[e:]


def info(data: bytes) -> dict:
    """What the preset is: track type, track name, instrument plugin, insert effects, tags."""
    head = data[:20000].decode("utf-8", "replace")
    track = re.search(r'<string name="tracktype" value="([^"]*)"', head)
    name = re.search(r'<obj class="MListNode" name="Node"[^>]*>\s*<string name="Name" value="([^"]*)"', head)
    text = data.decode("utf-8", "replace")
    instrument = None
    slot = text.find('<member name="Synth Slot">')
    if slot >= 0:
        m = re.search(r'<string name="Original Plugin Name" value="([^"]*)"', text[slot:slot + 4000])
        instrument = html.unescape(m.group(1)) if m else None
    synth_names = set()
    if slot >= 0:
        m = re.search(r'<string name="Plugin Name" value="([^"]*)"', text[slot:slot + 4000])
        if m:
            synth_names.add(html.unescape(m.group(1)))
    effects = []
    # An insert's "Plugin Name" is what the slot shows; a renamed one has its real name in the
    # "Original Plugin Name" right after it.
    for m in re.finditer(r'<string name="Plugin Name" value="([^"]*)"[^\n\r]*[\r\n]+\s*'
                         r'(?:<string name="Original Plugin Name" value="([^"]*)")?', text):
        n = html.unescape(m.group(2) or m.group(1))
        if n not in BUILTIN_PLUGINS and n != instrument and m.group(1) not in synth_names \
                and n not in effects:
            effects.append(n)
    meta = read_meta(data)
    return {
        "type": track.group(1) if track else None,
        "name": html.unescape(name.group(1)) if name else None,
        "instrument": instrument or meta.get("PlugInName"),
        "effects": effects,
        "meta": meta,
    }


# ── the library ───────────────────────────────────────────────────────────

def place(path: Path, root: Path) -> dict:
    """Where a preset sits: {"type", "kind": loose/project/developer/folder, "folder"}."""
    rel = path.relative_to(root).parts
    if len(rel) < 2:
        return {"type": None, "kind": "outside", "folder": None}
    t = rel[0]
    if len(rel) == 2:
        return {"type": t, "kind": "loose", "folder": None}
    if rel[1].upper() == PROJECTS and len(rel) >= 4:
        return {"type": t, "kind": "project", "folder": rel[2]}
    if rel[1].upper() == DEVELOPERS and len(rel) >= 4:
        return {"type": t, "kind": "developer", "folder": rel[2]}
    if rel[1].upper() in (PROJECTS, DEVELOPERS):
        return {"type": t, "kind": "loose", "folder": None}
    # Audio/Bratstvo, Multi/KOLA: a film folder directly under the type
    return {"type": t, "kind": "project", "folder": rel[1]}


def walk(root: Path):
    """Every preset under root: (path, size, mtime_ns)."""
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            if f.endswith(EXT) and not f.startswith("."):
                p = os.path.join(d, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                yield Path(p), st.st_size, st.st_mtime_ns


def project_folders(root: Path, track_type: str = "Instrument") -> list[str]:
    """The film folders for a track type: Instrument/PROJECTS/*, else <type>/* (not DEVELOPERS)."""
    base = root / track_type
    proj = base / PROJECTS
    if track_type == "Instrument" or proj.is_dir():
        d = proj
    else:
        d = base
    try:
        return sorted((x.name for x in d.iterdir()
                       if x.is_dir() and not x.name.startswith(".")
                       and x.name.upper() not in (PROJECTS, DEVELOPERS)), key=str.lower)
    except OSError:
        return []


def developer_folders(root: Path, track_type: str = "Instrument") -> list[str]:
    d = root / track_type / DEVELOPERS
    try:
        return sorted((x.name for x in d.iterdir() if x.is_dir() and not x.name.startswith(".")),
                      key=str.lower)
    except OSError:
        return []


def folder_for(root: Path, track_type: str, kind: str, folder: str) -> Path:
    base = root / track_type
    if kind == "developer":
        return base / DEVELOPERS / folder
    if track_type == "Instrument" or (base / PROJECTS).is_dir():
        return base / PROJECTS / folder
    return base / folder


def project_name(folder: str, index: dict, cfg: dict | None = None) -> str:
    """The project name to write for a film folder: what its presets already say (most common
    MediaProjectName), else the config's name, else the built-in abbreviations, else the folder."""
    names = Counter(e["meta"].get("MediaProjectName") for e in index.values()
                    if e.get("kind") == "project" and e.get("folder") == folder
                    and e.get("meta", {}).get("MediaProjectName"))
    if names:
        return names.most_common(1)[0][0]
    mapping = (cfg if cfg is not None else config()).get("preset_projects") or {}
    for k, v in mapping.items():
        if k.lower() == folder.lower():
            return v
    return PROJECT_NAMES.get(folder.lower(), folder)


def match_project_folder(project: str, folders: list[str], index: dict, cfg: dict | None = None) -> str | None:
    """The film folder for a Cubase project folder name ("33 Days", "Holiguards", "HG")."""
    want = _norm(project)
    if not want:
        return None
    for f in folders:
        if _norm(f) == want or _norm(project_name(f, index, cfg)) == want:
            return f
    return None


def _norm(s: str | None) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", "", (s or "").lower())


# Players that hold many developers' libraries: the developer can't come from the plugin.
SHARED_PLAYERS = re.compile(r"^(kontakt|halion|sampler track|groove agent|komplete|maschine|"
                            r"decent sampler|omnisphere|uvi|falcon|engine)", re.I)
KNOWN_PLAYERS = {"sine player": "OT", "spitfire": "SF", "bbc symphony orchestra": "SF", "labs": "SF",
                 "abbey road one": "SF", "originals": "SF"}


def guess_developer(instrument: str | None, folders: list[str], index: dict) -> str | None:
    """The developer folder for a plugin: where presets of that plugin already live (four out of
    five or more of them), else a known player's developer. Kontakt and other shared players: None."""
    if not instrument or SHARED_PLAYERS.match(instrument):
        return None
    where = Counter(e["folder"] for e in index.values()
                    if e.get("kind") == "developer" and e.get("instrument") == instrument)
    if where:
        best, n = where.most_common(1)[0]
        if n >= 0.8 * sum(where.values()) and best in folders:
            return best
    low = instrument.lower()
    for key, dev in KNOWN_PLAYERS.items():
        if low.startswith(key):
            for f in folders:
                if f.lower() == dev.lower():
                    return f
    return None


def vocabulary(index: dict) -> dict:
    """The values already used per MediaBay field, most used first: {field name: [values]}."""
    counts: dict[str, Counter] = {}
    for e in index.values():
        for k, v in (e.get("meta") or {}).items():
            if k in SYSTEM_FIELDS or k in INT_FIELDS or not isinstance(v, str) or not v:
                continue
            counts.setdefault(k, Counter())[v] += 1
    return {k: [v for v, _ in c.most_common()] for k, c in counts.items()}


def cue_title(cpr: Path | None) -> str | None:
    """MediaTrackTitle for a cue's project: its file name less Cubase's backup number
    ("1m13 Meditating Through Dimensions-02.cpr" → "1m13 Meditating Through Dimensions")."""
    if not cpr:
        return None
    return re.sub(r"-\d{2}$", "", cpr.stem).strip() or None


def free_path(dest: Path) -> Path:
    """dest, or "name 2.trackpreset", "name 3…" when taken."""
    if not dest.exists():
        return dest
    i = 2
    while True:
        p = dest.with_name(f"{dest.stem} {i}{dest.suffix}")
        if not p.exists():
            return p
        i += 1


def restore_lost(old_meta: dict, new_meta: dict) -> dict | None:
    """After Cubase saves over a preset (its track changed), the tags it had and the new file
    lacks; None when nothing was lost. Tags the new file has are never changed."""
    lost = {k: v for k, v in old_meta.items()
            if k not in SYSTEM_FIELDS and v not in (None, "") and k not in new_meta}
    if not lost:
        return None
    return dict(new_meta, **lost)


def save_tags(path: Path, meta: dict, dest: Path | None = None) -> Path:
    """Write tags into the preset (temp file in the same folder, then swapped in), then move it to
    dest (a free name there) when given. Returns where it ends up."""
    data = path.read_bytes()
    new = write_meta(data, meta)
    read_meta(new)                      # the result must still read back
    if new != data:
        tmp = path.with_name(f".{path.name}.ds-tmp")
        tmp.write_bytes(new)
        os.replace(tmp, path)
    if dest is not None and dest.parent != path.parent:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest = free_path(dest)
        os.replace(path, dest)
        return dest
    return path


if __name__ == "__main__":
    import sys
    # python3 trackpreset.py show FILE           tags and what the preset is
    # python3 trackpreset.py tag FILE Field=Value …  write tags (Field= removes one)
    if len(sys.argv) >= 3 and sys.argv[1] in ("show", "tag"):
        f = Path(sys.argv[2]).expanduser()
        if sys.argv[1] == "tag":
            meta = read_meta(f.read_bytes())
            for a in sys.argv[3:]:
                k, _, v = a.partition("=")
                meta[FIELDS.get(k.lower(), k)] = v
            save_tags(f, meta)
        print(json.dumps(info(f.read_bytes()), ensure_ascii=False, indent=2))
    else:
        print(__doc__)
