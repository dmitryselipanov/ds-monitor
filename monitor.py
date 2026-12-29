#!/usr/bin/env python3
"""
DS//Monitor — Orchestration Assistant
Watches ~/Documents/projects for CPR saves, analyses active tracks, 
returns orchestration feedback via Claude API.
"""

import os
import sys
import json
import time
import struct
import re
import threading
from pathlib import Path
from datetime import datetime

LOG_PATH = Path.home() / "Library" / "Logs" / "ds-monitor.log"
LOG_MAX_BYTES = 10 * 1024 * 1024

def log(msg):
    """Write directly to log file, bypassing stdout buffering."""
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > LOG_MAX_BYTES:
            LOG_PATH.replace(LOG_PATH.with_suffix(".log.1"))
        with open(LOG_PATH, "a") as f:
            f.write(f"{datetime.now().strftime('%H:%M:%S')} {msg}\n")
            f.flush()
    except:
        pass
    try:
        import activity
        activity.see(msg)
    except Exception:
        pass

try:
    import rumps
    # Hide from Dock — LSUIElement makes it a pure menu bar app
    import AppKit
    info = AppKit.NSBundle.mainBundle().infoDictionary()
    info['LSUIElement'] = '1'
    HAS_RUMPS = True
except ImportError:
    HAS_RUMPS = False
    import http.server
    import webbrowser

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from wav_check import read_finished_wav
from video_publisher import VideoPublisher, cue_from_filename
from mixdown_publisher import publish_mixdown, review_folder
from bwf_check import DEFAULT_RATE, MODES as BWF_MODES, TC_RE, evaluate_mixdown, normalize_rate
from video_publisher import local_dropbox_project
from take_importer import TakeImporter, is_takes_path
from cue_colors import CueColors, DropboxColors, StageFeed

try:
    import rtmidi
    HAS_RTMIDI = True
except ImportError:
    HAS_RTMIDI = False

# ── Config ────────────────────────────────────────────────────────────────
# Primary watch directory (always watched)
WATCH_DIR = Path.home() / "Documents" / "PROJECTS"

# Additional watch directories — add more paths in ~/.ds-monitor-config.json:
# { "extra_watch_dirs": ["/Users/Dmitry/Documents/Arrangements", "/Users/Dmitry/Documents/Albums"] }
DS_CONFIG_PATH = Path.home() / ".ds-monitor-config.json"

def load_extra_watch_dirs():
    try:
        if DS_CONFIG_PATH.exists():
            data = json.loads(DS_CONFIG_PATH.read_text())
            return [Path(p) for p in data.get("extra_watch_dirs", []) if Path(p).exists()]
    except Exception as e:
        log(f"[config] failed to load extra watch dirs: {e}")
    return []

def load_music_start_bar():
    """Bar number where music starts — notes before this bar are ignored in AI analysis."""
    try:
        if DS_CONFIG_PATH.exists():
            data = json.loads(DS_CONFIG_PATH.read_text())
            return int(data.get("music_start_bar", 1))
    except Exception as e:
        log(f"[config] failed to load music_start_bar: {e}")
    return 1

def load_bwf_mode():
    """BWF timestamp check on review mixdowns: "warn" (default: publish, log and alert),
    "block" (a failing stamp isn't published) or "off". Set "bwf_check" in
    ~/.ds-monitor-config.json; read for every mixdown, so no restart is needed."""
    try:
        if DS_CONFIG_PATH.exists():
            mode = str(json.loads(DS_CONFIG_PATH.read_text()).get("bwf_check", "warn")).strip().lower()
            if mode in BWF_MODES:
                return mode
            log(f'[config] unknown bwf_check "{mode}" (use warn, block or off) — using warn')
    except Exception as e:
        log(f"[config] failed to load bwf_check: {e}")
    return "warn"

EXTRA_WATCH_DIRS = load_extra_watch_dirs()
ALL_WATCH_DIRS = [WATCH_DIR] + EXTRA_WATCH_DIRS

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
SYSTEM_PROMPT_PATH = Path(__file__).parent / "orchestration_knowledge.md"
PORT = 47291
AI_ENABLED = False  # toggle via menu bar

SB_URL = "https://ekfipctoizteywmqspcw.supabase.co"
SB_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImVrZmlwY3RvaXp0ZXl3bXFzcGN3Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzI4MjM1ODcsImV4cCI6MjA4ODM5OTU4N30.hFlhgzVvwnMrGep9gLroaT-iyiFK5raLQyuNW1rnXjA"

# ── Cubase Track Bridge (MIDI listener) ──────────────────────────────────

IAC_PORT_NAME = 'DS Bridge'  # must match IAC Driver bus name in Audio MIDI Setup
_selected_track = None       # the track selected in Cubase, for Find a Sound. Stays on this Mac.

def parse_track_name(data):
    """The name from cubase_track_bridge.js: F0 7D "track:" + percent-encoded name F7."""
    if len(data) < 3 or data[0] != 0xF0 or data[1] != 0x7D or data[-1] != 0xF7:
        return None
    text = bytes(data[2:-1]).decode('ascii', errors='replace')
    if not text.startswith('track:'):
        return None
    from urllib.parse import unquote
    return unquote(text[len('track:'):]).strip() or None

def track_selected(name):
    global _selected_track
    if _selected_track is None:
        log(f'[bridge] Cubase sends the selected track: {name!r}')     # once: it works
    _selected_track = name

def start_midi_listener():
    """Listen to IAC Driver for track name SysEx from Cubase."""
    if not HAS_RTMIDI:
        log('[bridge] python-rtmidi not installed — track bridge disabled')
        return
    def run():
        try:
            midi_in = rtmidi.MidiIn()
            ports = midi_in.get_ports()
            log(f'[bridge] MIDI ports: {ports}')
            port_idx = next((i for i, p in enumerate(ports) if IAC_PORT_NAME in p), None)
            if port_idx is None:
                log(f'[bridge] IAC port "{IAC_PORT_NAME}" not found — track bridge disabled')
                return
            midi_in.open_port(port_idx)
            midi_in.ignore_types(sysex=False)  # enable SysEx
            log(f'[bridge] listening on "{ports[port_idx]}"')
            while True:
                msg = midi_in.get_message()
                if msg:
                    data, _ = msg
                    track_name = parse_track_name(data)
                    if track_name:
                        track_selected(track_name)
                time.sleep(0.02)
        except Exception as e:
            log(f'[bridge] MIDI listener error: {e}')
    t = threading.Thread(target=run, daemon=True)
    t.start()
    log('[bridge] MIDI listener thread started')

# ── XML Parser ────────────────────────────────────────────────────────────

def parse_cubase_xml(xml_path: Path) -> list[dict]:
    """Parse Cubase marker XML, return list of cue dicts."""
    try:
        import xml.etree.ElementTree as ET
        tree = ET.parse(xml_path)
        root = tree.getroot()
    except Exception as e:
        print(f"  [xml error] {e}")
        return []

    # Find BPM and PPQ
    bpm = 120.0
    ppq = 480
    for node in root.iter():
        if node.get('name') == 'Tempo':
            try: bpm = float(node.get('value', 120))
            except: pass
        if node.get('name') == 'Ticks':
            try: ppq = int(node.get('value', 480))
            except: pass

    TC_SEPS = re.compile(r"['\u2019.:]")
    DOT_TC = re.compile(r'(\d{2})[.\':]\d{2}[.\':]\d{2}[.\':]\d{2}$')

    auto_num = [0]

    def parse_marker(name, length_ticks):
        name = name.strip()
        tc_match = re.search(r"(\d{2}['\u2019.:]\d{2}['\u2019.:]\d{2}['\u2019.:]\d{2})$", name)
        if tc_match:
            tc_str = tc_match.group(1)
            tc = re.sub(r"['\u2019.:]", ':', tc_str)
            rest = name[:name.rfind(tc_match.group(1))].strip()
            parts = rest.split()
            cue_number = parts[0] if parts else ''
            title = ' '.join(parts[1:]) if len(parts) > 1 else rest
            # Remove version suffix
            title = re.sub(r'\s+V\d+(\.\d+)*\s*$', '', title, flags=re.IGNORECASE).strip()
            in_tc = tc
            dur_secs = (length_ticks / ppq) * (60 / bpm) if length_ticks else 0
            h,rem = divmod(int(dur_secs),3600)
            m,s = divmod(rem,60)
            duration = f"{h:02d}:{m:02d}:{s:02d}"
            return dict(cue_number=cue_number, title=title or cue_number, in_tc=in_tc, out_tc=None, duration=duration, has_tc=True)
        else:
            auto_num[0] += 1
            dur_secs = (length_ticks / ppq) * (60 / bpm) if length_ticks else 0
            h,rem = divmod(int(dur_secs),3600)
            m,s = divmod(rem,60)
            duration = f"{h:02d}:{m:02d}:{s:02d}"
            return dict(cue_number=str(auto_num[0]).zfill(2), title=name, in_tc=None, out_tc=None, duration=duration, has_tc=False)

    cues = []
    for marker in root.iter('Marker'):
        name_node = marker.find(".//Name") or marker.find(".//string[@name='Name']")
        length_node = marker.find(".//Length") or marker.find(".//float[@name='Length']")
        name = (name_node.get('value','') if name_node is not None else
                marker.get('name',''))
        length_ticks = 0
        try:
            if length_node is not None:
                length_ticks = float(length_node.get('value', 0))
        except: pass
        if name:
            cue = parse_marker(name, length_ticks)
            if cue:
                cues.append(cue)

    return cues


def push_pending_imports(xml_path: Path, cues: list[dict]):
    """Push parsed cues to Supabase pending_imports table."""
    if not cues:
        return
    try:
        import urllib.request
        # Fetch projects from Supabase for matching
        project_id = None
        try:
            _preq = urllib.request.Request(
                f"{SB_URL}/rest/v1/projects?select=id,title,cubase_folder_name",
                headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}"}
            )
            with urllib.request.urlopen(_preq) as _pr:
                projects = json.loads(_pr.read())
        except Exception as _pe:
            log(f"[xml] could not fetch projects: {_pe}")
            projects = []

        # Find matching project by walking up from XML to nearest watch root
        # Structure: WATCH_DIR/[ProjectFolder]/...subdirs.../file.xml
        parts = xml_path.parts
        # Find which watch dir this XML belongs to
        active_watch_dir = WATCH_DIR
        for wd in ALL_WATCH_DIRS:
            try:
                xml_path.relative_to(wd)
                active_watch_dir = wd
                break
            except ValueError:
                continue
        watch_parts = active_watch_dir.parts
        log(f"[xml] project_folder='{parts[len(watch_parts)] if len(parts)>len(watch_parts) else '?'}' projects_loaded={len(projects)}")
        # Find the folder immediately under the watch dir
        if len(parts) > len(watch_parts):
            project_folder = parts[len(watch_parts)].lower()
            for p in projects:
                # First check cubase_folder_name (set in DS Scoring when folder != title)
                cubase_folder = (p.get('cubase_folder_name') or '').lower().strip()
                title = (p.get('title') or '').lower().strip()
                match_name = cubase_folder if cubase_folder else title
                if match_name and (match_name == project_folder or project_folder.startswith(match_name) or match_name.startswith(project_folder)):
                    project_id = p['id']
                    log(f"[xml] matched project '{p.get('title')}' via {'cubase_folder_name' if cubase_folder else 'title'} → '{match_name}'")
                    break
            # Fallback: check if any part of the path contains the title or cubase_folder_name
            if not project_id:
                for p in projects:
                    cubase_folder = (p.get('cubase_folder_name') or '').lower().strip()
                    title = (p.get('title') or '').lower().strip()
                    match_name = cubase_folder if cubase_folder else title
                    if match_name and any(match_name in part.lower() for part in parts):
                        project_id = p['id']
                        log(f"[xml] fallback matched project '{p.get('title')}' via path parts")
                        break

        rows = []
        for c in cues:
            rows.append({
                "project_id": project_id,
                "raw_xml_path": str(xml_path),
                "cue_number": c['cue_number'],
                "title": c['title'],
                "in_tc": c.get('in_tc'),
                "out_tc": c.get('out_tc'),
                "duration": c.get('duration'),
                "has_tc": c.get('has_tc', True),
                "status": "pending"
            })

        data = json.dumps(rows).encode()
        req = urllib.request.Request(
            f"{SB_URL}/rest/v1/pending_imports",
            data=data,
            method="POST",
            headers={
                "apikey": SB_KEY,
                "Authorization": f"Bearer {SB_KEY}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal"
            }
        )
        with urllib.request.urlopen(req) as r:
            print(f"  [xml] pushed {len(rows)} cues to pending_imports (project_id={project_id})")
    except Exception as e:
        log(f"[xml error] PUSH FAILED: {e}")


XML_SETTLE_SECONDS = 2.0  # quiet time after the last write event before an XML is read
_xml_timers = {}
_xml_timers_lock = threading.Lock()


def schedule_xml(xml_path: Path):
    """Debounce XML events. Cubase fires several create/modify events while it writes
    one export; reading on the first one pushed a cut-off file (plus duplicates).
    Each event restarts a per-file timer, so handle_xml runs once, after writes stop."""
    if is_takes_path(xml_path):
        return  # a takes Track Archive (take_importer): never slimmed or pushed
    with _xml_timers_lock:
        old = _xml_timers.pop(xml_path, None)
        if old:
            old.cancel()
        t = threading.Timer(XML_SETTLE_SECONDS, _run_settled_xml, args=(xml_path,))
        t.daemon = True
        _xml_timers[xml_path] = t
        t.start()


def _run_settled_xml(xml_path: Path):
    with _xml_timers_lock:
        _xml_timers.pop(xml_path, None)
    handle_xml(xml_path)


def wait_for_stable_file(path: Path, interval=0.5, checks=3, timeout=60) -> bool:
    """True once size and mtime are unchanged for `checks` polls in a row."""
    last, same = None, 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            st = path.stat()
        except FileNotFoundError:
            return False
        cur = (st.st_size, st.st_mtime)
        if cur == last:
            same += 1
            if same >= checks:
                return True
        else:
            last, same = cur, 0
        time.sleep(interval)
    return False


XML_RETRY_SECONDS = 15.0  # a full export still being written is checked again after this
XML_MAX_RETRIES = 20
_xml_retries = {}
_xml_slimmed = {}  # path -> (size, mtime_ns) of the slim file we just wrote in its place


def _retry_xml(xml_path: Path, reason: str):
    n = _xml_retries.get(xml_path, 0) + 1
    if n > XML_MAX_RETRIES:
        _xml_retries.pop(xml_path, None)
        log(f"[xml] {xml_path.name}: giving up after {XML_MAX_RETRIES} tries ({reason}) — original left as is")
        return
    _xml_retries[xml_path] = n
    log(f"[xml] {xml_path.name}: {reason} — trying again in {XML_RETRY_SECONDS:.0f}s ({n}/{XML_MAX_RETRIES})")
    t = threading.Timer(XML_RETRY_SECONDS, handle_xml, args=(xml_path,))
    t.daemon = True
    t.start()


def slim_xml_in_place(xml_path: Path) -> bool:
    """Replace a full Cubase export with its slim version (same name). False = not ready yet."""
    from xml_slim import replace_with_slim, SlimError
    from wav_check import file_is_open
    groups = every = None
    try:
        from cpr_routing import find_project, output_routing
        cpr = find_project(xml_path)
        if cpr:
            groups, every = output_routing(cpr)
            log(f"[xml] {cpr.name}: output group for {len(groups)} tracks")
        else:
            log(f"[xml] no .cpr next to {xml_path.name}; instruments will be named from track names only")
    except Exception as e:
        log(f"[xml] reading the project's routing failed ({e}); track names only")
    try:
        stats = replace_with_slim(xml_path, is_open=file_is_open, groups=groups, every=every)
    except SlimError as e:
        msg = str(e)
        if msg.startswith("not a Cubase track export") or msg == "already slim":
            return True  # not ours to shrink; handled as before
        _retry_xml(xml_path, msg)
        return False
    except Exception as e:
        _retry_xml(xml_path, f"slimming failed: {e}")
        return False
    _xml_retries.pop(xml_path, None)
    if stats:
        st = xml_path.stat()
        _xml_slimmed[xml_path] = (st.st_size, st.st_mtime_ns)
        log(f"[xml] slimmed {xml_path.name}: {stats['original_bytes'] / 1e6:.1f} MB → "
            f"{stats['slim_bytes'] / 1e3:.0f} KB, original deleted "
            f"({stats['range_markers']} cue markers, {stats['tracks']} MIDI tracks, "
            f"{stats['notes']} notes, {stats['muted_parts']} muted parts, "
            f"{stats['grouped']} tracks with an output group)")
        report_routing_issues(xml_path, stats.get("issues") or [])
    return True


# ── Check Routing (menu bar item) ─────────────────────────────────────────
_last_saved_cpr = None


def remember_saved_project(path: Path):
    global _last_saved_cpr
    _last_saved_cpr = path


def routing_template() -> Path:
    """The template the project is compared with: "routing_template" in ~/.ds-monitor-config.json,
    else Orchestral_v16 Colors.cpr in Cubase 15's Project Templates."""
    from cpr_routing import TEMPLATE_DEFAULT
    try:
        if DS_CONFIG_PATH.exists():
            p = json.loads(DS_CONFIG_PATH.read_text()).get("routing_template")
            if p:
                return Path(p).expanduser()
    except Exception as e:
        log(f"[routing] config: {e}")
    return TEMPLATE_DEFAULT


def template_routes() -> dict | None:
    """The template's routing (cached; the template is only read), for Sort into Folders to
    tell re-routed tracks inside folders from the template's own routing."""
    t = routing_template()
    if not t.exists():
        return None
    from cpr_routing import template_records
    return template_records(t)


try:
    import folder_plan as _folder_plan
    _folder_plan.template_file = lambda: routing_template()
except Exception as _e:                      # Sort then plans loose tracks only
    print(f"[sort] folder_plan: {_e}")


def newest_project() -> Path | None:
    """The .cpr saved most recently: the one DS Monitor saw being saved, else the newest in the
    watched folders (Cubase's numbered backups skipped)."""
    if _last_saved_cpr and _last_saved_cpr.exists():
        return _last_saved_cpr
    best, best_m = None, 0.0
    for root in ALL_WATCH_DIRS:
        for d, dirs, files in os.walk(root):
            # project folders hold thousands of audio/video files: don't walk into them
            dirs[:] = [x for x in dirs if not x.startswith(".") and x.lower() not in _NO_CPR_DIRS]
            for f in files:
                if f.endswith(".cpr") and not re.search(r"-\d{2}\.cpr$", f):
                    try:
                        m = os.stat(os.path.join(d, f)).st_mtime
                    except OSError:
                        continue
                    if m > best_m:
                        best, best_m = Path(d) / f, m
    return best


def project_to_check() -> tuple[Path | None, str]:
    """(the saved .cpr of the project open in Cubase, "" or why there is none). Never another
    cue while one is open: 2m20 was still being saved, so the last saved one was 1m04, and its
    result was shown as if it were 2m20's. Without a project window: the last one saved."""
    try:
        import folder_sort
        name = folder_sort.open_project_name()
        if name:
            cpr = folder_sort.find_cpr(name, _last_saved_cpr)
            return cpr, "" if cpr else f"Couldn't find {name}.cpr. Save it first."
    except Exception as e:
        log(f"[routing] couldn't ask Cubase which project is open: {e}")
    cpr = newest_project()
    return cpr, "" if cpr else "No saved Cubase project found in the watched folders."


_NO_CPR_DIRS = {"audio", "edits", "images", "mixdown", "video exports", "auto saves", "freeze",
                "track pictures", "fades", "presets", "stems", "bounces", "video", "renders"}


# ── Cue stages from work: first save → Writing, review mix → Composed ─────────
# A saved cue .cpr ("1m09 Behind The Glass.cpr", or any .cpr in a "1m09" folder) and a published
# review mix ("1m09 Behind The Glass V1.1.wav", see mixdown_publisher) are reported to the Worker's
# /monitor-cue-event. It moves the cue forward only: Spotting → Writing on a save, Spotting or
# Writing → Composed on a review mix. Once a cue is known to be past Spotting, saves of it aren't
# reported again until DS Monitor restarts. Mixes always are: a revision puts the cue back to
# Writing, and the next review mix should make it Composed again.
MONITOR_CUE_EVENT_URL = "https://ds-note-worker.drumadima.workers.dev/monitor-cue-event"
CPR_CUE_NUMBER = re.compile(r"^(\d{1,3}m(?:\d{1,3}[a-z]?|[a-z]))(?=$|[\s_.-])", re.IGNORECASE)
EPISODE_FOLDER = re.compile(r"^EP\s*0*(\d{1,3})$", re.IGNORECASE)
CUE_EVENT_STAGE = {"saved": "Writing", "mixdown": "Composed"}
_cue_saved_done = set()     # (project id, cue, episode) already at Writing or later
_cue_saved_logged = set()   # misses logged once per run


def cue_number_for_cpr(path: Path):
    """The cue number a .cpr (or a mixdown) belongs to (lower case), from its name, else its folder's name."""
    for name in (path.stem, path.parent.name):
        m = CPR_CUE_NUMBER.match(name.strip())
        if m:
            return m.group(1).lower()
    return None


def episode_for_path(path: Path):
    """The episode number from an EPxx folder in the path, or None."""
    for part in reversed(path.parts[:-1]):
        m = EPISODE_FOLDER.match(part.strip())
        if m:
            return int(m.group(1))
    return None


def _report_cue_event(path: Path, project, cue: str, event: str):
    """POST one cue event to the Worker; log, notify on a change. Returns the answer, or None."""
    secret = os.environ.get("DS_MONITOR_SECRET", "").strip()
    if not secret:
        if "secret" not in _cue_saved_logged:
            _cue_saved_logged.add("secret")
            log("[stage] DS_MONITOR_SECRET not set — cue stages aren't updated from your work")
        return None
    episode = episode_for_path(path)
    key = (project["id"], cue, episode)
    if event == "saved" and key in _cue_saved_done:
        return None
    body = {"project_id": project["id"], "cue_number": cue, "event": event}
    if episode is not None:
        body["episode"] = episode
    try:
        import urllib.request
        req = urllib.request.Request(
            MONITOR_CUE_EVENT_URL, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json",
                     "User-Agent": "ds-monitor"})
        with urllib.request.urlopen(req, timeout=10) as r:
            result = json.loads(r.read() or b"{}")
    except Exception as e:
        log(f"[stage] {path.name}: couldn't reach DS Scoring ({e})")
        return None
    title = project.get("title") or "DS Scoring"
    stage = CUE_EVENT_STAGE[event]
    if result.get("changed"):
        _cue_saved_done.add(key)
        name = f"{result.get('cue_number') or cue} {result.get('title') or ''}".strip()
        log(f"[stage] {title}: {name} → {stage} ({path.name})")
        notify("DS Monitor", title, f"{name} → {stage}")
    elif str(result.get("reason") or "").startswith("past "):
        _cue_saved_done.add(key)
    elif (key, event) not in _cue_saved_logged:
        _cue_saved_logged.add((key, event))
        why = {"no cue": "no such cue in DS Scoring",
               "ambiguous": "several cues share this number; keep the project under an EPxx folder"}
        log(f"[stage] {path.name}: not moved to {stage} — {why.get(result.get('reason'), result.get('error') or result)}")
    return result


def report_cue_saved(path: Path):
    """Tell DS Scoring a cue's project was saved (Spotting → Writing). Returns the Worker's answer, or None."""
    if not is_cue_project(path):
        return None
    cue = cue_number_for_cpr(path)
    project = resolve_project(path)
    if not project or not project.get("id"):
        return None
    return _report_cue_event(path, project, cue, "saved")


def report_cue_mixdown(wav_path: Path, project):
    """Tell DS Scoring a review mix of a cue was published (Spotting/Writing → Composed)."""
    cue = cue_number_for_cpr(wav_path)
    if not cue or not project or not project.get("id"):
        return None
    return _report_cue_event(wav_path, project, cue, "mixdown")

def notify(title: str, subtitle: str, body: str):
    try:
        import subprocess
        script = 'display notification %s with title %s subtitle %s' % (
            json.dumps(body, ensure_ascii=False), json.dumps(title, ensure_ascii=False), json.dumps(subtitle, ensure_ascii=False))
        subprocess.run(["/usr/bin/osascript", "-e", script], timeout=10, capture_output=True)
    except Exception as e:
        log(f"[notify] failed: {e}")


routing_state = {"status": "", "project": "", "lines": [], "secs": 0.0, "version": 0, "alert": False}


def _routing(status, project="", lines=None, secs=0.0):
    routing_state.update(status=status, project=project, lines=lines or [], secs=secs,
                         version=routing_state["version"] + 1)


def _same_file(a, b) -> bool:
    try:
        return bool(a and b) and os.path.samefile(a, b)
    except OSError:
        return False


def _saved_at(path: Path):
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def check_routing_now(project: Path | None = None, tries=3):
    """Menu item: compare a project's routing, as saved (the one open in Cubase, unless given),
    with the template and report slips: tracks added or re-routed since, and anything that ends up
    in the wrong stem. Save in Cubase (Cmd+S) first: it reads the file on disk. A save that lands
    while it reads is read again (`tries` times in all).
    The result opens in its own window (and as a notification, when macOS allows them)."""
    from cpr_routing import describe
    import routing_check
    t0 = time.time()
    _routing("checking")
    given, why = project, ""
    if project is None:
        project, why = project_to_check()
    if not project:
        _routing("error", lines=[why])
        notify("DS Monitor", "Check Routing", why)
        return
    _routing("checking", project.stem)
    template = routing_template()
    if not template.exists():
        log(f"[routing] template not found: {template}")
        _routing("error", project.stem, ['Template not found. Set "routing_template" in ~/.ds-monitor-config.json.'])
        notify("DS Monitor", "Check Routing", 'Template not found. Set "routing_template" in ~/.ds-monitor-config.json.')
        return
    log(f"[routing] checking {project} against {template.name}")
    saved = _saved_at(project)
    try:
        r = routing_check.run(project, template)
    except Exception as e:
        if tries > 1 and _saved_at(project) != saved:
            return check_routing_now(given, tries - 1)        # read halfway through a save
        log(f"[routing] check failed: {e}")
        _routing("error", project.stem, [f"Couldn't read the project's routing: {e}"[:120]])
        notify("DS Monitor", f"Check Routing: {project.stem}", "Couldn't read the project's routing.")
        return
    if tries > 1 and _saved_at(project) != saved:
        log(f"[routing] {project.stem} was saved meanwhile: checking the new save")
        return check_routing_now(given, tries - 1)
    issues = r["issues"]
    names = {i["track"] for i in issues}
    skipped = [i["track"] for i in r["every"] if i["track"] not in names]
    log(f"[routing] not in use, only under Everything: {', '.join(skipped) or 'none'}")
    secs = time.time() - t0
    log(f"[routing] {project.stem}: {r['tracks']} tracks, {len(issues)} issue(s) in {secs:.1f}s "
        f"(template {r['secs']['template']:.1f}s, project {r['secs']['project']:.1f}s)")
    for i in issues:
        log(f"[routing] {project.stem}: {describe(i)}")
    log(f"[routing] {project.stem}: " + (f"{len(issues)} routing issue{'s' if len(issues) != 1 else ''}"
                                         if issues else "routing OK"))
    if r["error"]:
        log(f"[routing] suggestions failed: {r['error']}")
    keep_routing_result(project, r, secs)
    if issues:
        names = ", ".join(i["track"] for i in issues[:4]) + (" …" if len(issues) > 4 else "")
        notify("DS Monitor", f"{project.stem}: {len(issues)} routing issue{'s' if len(issues) != 1 else ''}", names)
    else:
        notify("DS Monitor", f"{project.stem}: routing OK", "No issues in tracks added or changed since the template.")


def keep_routing_result(project: Path, r: dict, secs: float = 0.0):
    """A routing_check result as what the Routing tab shows."""
    from cpr_routing import short
    routing_state.update(issues=r["issues"], cpr=project, fixes=r["fixes"],
                         every=(r["every"], r["every_fixes"]), channels=r.get("channels") or [], note="")
    # last: the panel opens as soon as the status changes
    _routing("issues" if r["issues"] else "ok", project.stem, [short(i) for i in r["issues"]], secs)


# ── Quiet routing check: after every save of a cue, nothing shown (routing_check.py) ──
def quiet_routing_on() -> bool:
    """Settings › Check Routing Quietly on Save ("quiet_routing" in the config; on by default)."""
    try:
        return bool(json.loads(DS_CONFIG_PATH.read_text()).get("quiet_routing", True))
    except Exception:
        return True


def set_quiet_routing(on: bool):
    try:
        data = json.loads(DS_CONFIG_PATH.read_text())
    except FileNotFoundError:
        data = {}
    data["quiet_routing"] = on
    tmp = DS_CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    tmp.replace(DS_CONFIG_PATH)


try:
    from routing_check import QuietRouting
    quiet_routing = QuietRouting(log, routing_template, quiet_routing_on)
except Exception as _e:
    quiet_routing = None
    print(f"[quiet] {_e}")


# ── New cut: do a saved cue's start, marker, video and planned time agree? (conform_check.py) ──
def _start_conform_check():
    import conform_check
    return conform_check.SaveCheck(
        log, notify, conform_check.scoring_fetch,
        cue_of=lambda path: (cue_number_for_cpr(path), episode_for_path(path)),
        project_of=lambda path: resolve_project(path))


try:
    conform_checker = _start_conform_check()
except Exception as _e:
    conform_checker = None
    print(f"[conform check] {_e}")


def dropbox_project_of(folder: Path):
    """The running project whose Dropbox folder holds this one, or None."""
    from video_publisher import local_dropbox_project
    for p in stage_feed.last():
        try:
            if (p.get("dropbox_base_path") or "").strip("/ ") and \
                    local_dropbox_project(p["dropbox_base_path"]) in folder.parents:
                return p
        except (OSError, ValueError):
            continue
    return None


def cue_opened(name: str, show) -> bool:
    """A project was opened in Cubase: check it as saved and call show(cpr, result) when something
    in it is routed wrong. False: it's being saved, ask again."""
    import folder_plan
    import folder_sort
    import routing_check
    cpr = folder_sort.find_cpr(name, _last_saved_cpr)
    if not cpr or not is_cue_project(cpr):
        return True
    r = quiet_routing.check(cpr)
    if r is None:
        return False
    if routing_check.warns(r):
        folder_plan.prepare(cpr)             # the Sort tab's plan, off the main thread
        show(cpr, r)
    return True


def is_cue_project(path: Path) -> bool:
    """A cue's own .cpr: not a numbered backup or an autosave, and it has a cue number."""
    return not (re.search(r"-\d{2}$", path.stem) or any(p.lower() in _NO_CPR_DIRS for p in path.parts[:-1])) \
        and cue_number_for_cpr(path) is not None


def report_routing_issues(xml_path: Path, issues: list):
    """Log routing slips in the exported cue and show a Mac notification, so they can be fixed
    while the project is still open. DS Scoring's import dialog lists them too."""
    if not issues:
        return
    from cpr_routing import describe
    for i in issues:
        log(f"[routing] {xml_path.stem}: {describe(i)}")
    names = ", ".join(i["track"] for i in issues[:4]) + (" …" if len(issues) > 4 else "")
    notify("DS Monitor", f"{xml_path.stem}: {len(issues)} routing issue{'s' if len(issues) != 1 else ''}", names)


_xml_active = set()
_xml_active_lock = threading.Lock()


def handle_xml(xml_path: Path):
    """One run per file at a time: a retry timer and a new write event can both fire."""
    if is_takes_path(xml_path):
        log(f"[xml] {xml_path.name}: takes archive — left alone")
        return
    with _xml_active_lock:
        if xml_path in _xml_active:
            log(f"[xml] {xml_path.name} already being handled — skipped")
            return
        _xml_active.add(xml_path)
    try:
        _handle_xml(xml_path)
    finally:
        with _xml_active_lock:
            _xml_active.discard(xml_path)


def _handle_xml(xml_path: Path):
    """Slim a full Cubase export in place, then push it to pending_imports for DS Scoring."""
    log(f"[xml detected] {xml_path.name} (full: {xml_path})")
    log(f"[xml] inside watch? {any(str(xml_path).lower().startswith(str(wd).lower()) for wd in ALL_WATCH_DIRS)}")
    try:
        st = xml_path.stat()
        if _xml_slimmed.get(xml_path) == (st.st_size, st.st_mtime_ns):
            log(f"[xml] {xml_path.name} is the slim file just written and pushed — skipped")
            return
    except FileNotFoundError:
        return
    if not wait_for_stable_file(xml_path):
        _retry_xml(xml_path, "still changing")
        return
    if not slim_xml_in_place(xml_path):
        return
    try:
        raw_xml = xml_path.read_text(encoding='utf-8', errors='ignore')
    except Exception as e:
        log(f"[xml error] could not read: {e}")
        return
    # A cut-off file pushed from here shows up in DS Scoring as an unreadable import
    import xml.etree.ElementTree as ET
    try:
        ET.fromstring(raw_xml)
    except ET.ParseError as e:
        log(f"[xml] {xml_path.name} is not complete XML ({e}) — skipped, will retry on next write")
        return

    try:
        import urllib.request
        # Find matching project (may 403 with anon key — that's OK, app handles null project_id)
        project_id = None
        try:
            req = urllib.request.Request(
                f"{SB_URL}/rest/v1/projects?select=id,title,cubase_folder_name",
                headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}"}
            )
            with urllib.request.urlopen(req) as r:
                projects = json.loads(r.read())
            parts = xml_path.parts
            # Determine which watch dir contains this XML
            _active_wd = WATCH_DIR
            for _wd in ALL_WATCH_DIRS:
                try:
                    xml_path.relative_to(_wd)
                    _active_wd = _wd
                    break
                except ValueError:
                    pass
            watch_parts = _active_wd.parts
            if len(parts) > len(watch_parts):
                project_folder = parts[len(watch_parts)].lower()
                log(f"[xml] project_folder='{project_folder}' projects_loaded={len(projects)}")
                def _matches(candidate):
                    c = (candidate or '').lower().strip()
                    return bool(c and (c == project_folder or project_folder.startswith(c) or c.startswith(project_folder)))
                for p in projects:
                    cubase_folder = p.get('cubase_folder_name') or ''
                    title = p.get('title') or ''
                    if _matches(cubase_folder):
                        project_id = p['id']
                        log(f"[xml] matched project '{title}' via cubase_folder_name → '{cubase_folder}'")
                        break
                    if _matches(title):
                        project_id = p['id']
                        log(f"[xml] matched project '{title}' via title")
                        break
                if not project_id:
                    for p in projects:
                        cubase_folder = (p.get('cubase_folder_name') or '').lower().strip()
                        title = (p.get('title') or '').lower().strip()
                        for candidate in filter(None, [cubase_folder, title]):
                            if any(candidate in part.lower() for part in parts):
                                project_id = p['id']
                                log(f"[xml] fallback matched project '{p.get('title')}' via path parts → '{candidate}'")
                                break
                        if project_id:
                            break
                if not project_id:
                    log(f"[xml] no match found — titles checked: {[p.get('title') for p in projects]}")
        except Exception as proj_err:
            log(f"[xml] project_id unresolved ({proj_err}), pushing null")

        # Compress XML to reduce payload size and avoid Supabase statement timeout
        import gzip, base64
        compressed = base64.b64encode(gzip.compress(raw_xml.encode('utf-8'))).decode('ascii')
        log(f"[xml] raw={len(raw_xml)} bytes, compressed={len(compressed)} bytes")

        row = {
            "project_id": project_id,
            "raw_xml_path": str(xml_path),
            "raw_xml": compressed,
            "title": xml_path.stem,
            "status": "pending"
        }
        data = json.dumps(row).encode()
        req = urllib.request.Request(
            f"{SB_URL}/rest/v1/pending_imports",
            data=data,
            method="POST",
            headers={
                "apikey": SB_KEY,
                "Authorization": f"Bearer {SB_KEY}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
                "X-Statement-Timeout": "30000"
            }
        )
        with urllib.request.urlopen(req) as r:
            log(f"[xml] PUSHED OK project_id={project_id}")
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:300]
        log(f"[xml error] PUSH FAILED: {e.code} {body}")
    except Exception as e:
        log(f"[xml error] PUSH FAILED: {e}")


# ── Mixdown → Dropbox publish ─────────────────────────────────────────────
# Cubase mixdown exports are named "{cue_number} {title} {version} {timecode}.wav".
# The cue number picks the Dropbox cue folder under .../Scoring/ and the file is
# written into the local Dropbox folder for the desktop app to sync.

def resolve_project(path: Path):
    """Match a file path to a project's Supabase record by walking to the folder under the watch root."""
    try:
        import urllib.request
        req = urllib.request.Request(
            f"{SB_URL}/rest/v1/projects?select=id,title,cubase_folder_name,dropbox_base_path",
            headers={"apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}"}
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            projects = json.loads(r.read())
    except Exception as e:
        log(f"[resolve_project] could not fetch projects: {e}")
        return None

    active_watch_dir = WATCH_DIR
    for wd in ALL_WATCH_DIRS:
        try:
            path.relative_to(wd)
            active_watch_dir = wd
            break
        except ValueError:
            continue
    parts = path.parts
    watch_parts = active_watch_dir.parts
    if len(parts) <= len(watch_parts):
        return None
    project_folder = parts[len(watch_parts)].lower()

    def _matches(candidate):
        c = (candidate or '').lower().strip()
        return bool(c and (c == project_folder or project_folder.startswith(c) or c.startswith(project_folder)))

    for p in projects:
        if _matches(p.get('cubase_folder_name')) or _matches(p.get('title')):
            return p
    for p in projects:
        for candidate in filter(None, [p.get('cubase_folder_name'), p.get('title')]):
            if candidate.lower().strip() in [part.lower() for part in parts]:
                return p
    return None

MONITOR_CUES_URL = "https://ds-note-worker.drumadima.workers.dev/monitor-cues"
CUE_NAMES_TTL = 60
MIXDOWN_WAITING_PATH = Path.home() / "Library" / "Caches" / "ds-monitor" / "mixdown-waiting.json"
MIXDOWN_WAITING_DAYS = 14
MONITOR_NOTIFY_URL = "https://ds-note-worker.drumadima.workers.dev/monitor-notify"
_monitor_cues_cache = {}    # project id -> (fetched at, /monitor-cues response or None)
_cue_names_error = None     # last failure logged, so a long outage is logged once
_frame_rate_logged = set()  # projects whose 23.976 fallback was already logged


def _fetch_monitor_cues(project):
    """The Worker's /monitor-cues response for the project, or None if it can't be read.

    Cues are hidden from the anon key, so they come through the Worker with
    DS_MONITOR_SECRET (the Worker's MONITOR_SECRET), set in the LaunchAgent plist.
    """
    global _cue_names_error
    secret = os.environ.get("DS_MONITOR_SECRET", "").strip()
    if not secret or not project.get("id"):
        return None
    cached = _monitor_cues_cache.get(project["id"])
    if cached and time.time() - cached[0] < CUE_NAMES_TTL:
        return cached[1]
    try:
        import urllib.request
        import urllib.parse
        req = urllib.request.Request(
            f"{MONITOR_CUES_URL}?{urllib.parse.urlencode({'project_id': project['id']})}",
            # Cloudflare refuses urllib's default User-Agent (error 1010).
            headers={"Authorization": f"Bearer {secret}", "User-Agent": "ds-monitor"})
        with urllib.request.urlopen(req, timeout=10) as r:
            payload = json.loads(r.read())
        if not isinstance(payload.get("cues"), list):
            raise ValueError("response has no cue list")
        _cue_names_error = None
    except Exception as e:
        if str(e) != _cue_names_error:
            _cue_names_error = str(e)
            log(f"[mixdown] couldn't read DS Scoring cue titles ({e}) — matching Dropbox folder names only")
        payload = None
    _monitor_cues_cache[project["id"]] = (time.time(), payload)
    return payload


def fetch_cue_names(project):
    """The project's "{cue} {title}" names from DS Scoring, or None if they can't be read."""
    payload = _fetch_monitor_cues(project)
    if payload is None:
        return None
    return [f"{c['cue_number'].strip()} {c['title'].strip()}" for c in payload["cues"]]


def project_frame_rate(project):
    """DS Scoring's frame rate for the project (projects.frame_rate via /monitor-cues), or None.
    The BWF check prefers the export's own iXML; this is its fallback."""
    return normalize_rate((_fetch_monitor_cues(project) or {}).get("frame_rate"))


_telegram_error = None


def send_telegram(text):
    """Message Dmitry through the DS Scoring bot. The bot token stays in the Worker
    (ds-note-worker /monitor-notify, behind DS_MONITOR_SECRET). Returns True if sent."""
    global _telegram_error
    secret = os.environ.get("DS_MONITOR_SECRET", "").strip()
    if not secret:
        reason = "DS_MONITOR_SECRET not set"
    else:
        try:
            import urllib.request
            req = urllib.request.Request(
                MONITOR_NOTIFY_URL, data=json.dumps({"text": text}).encode(), method="POST",
                headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json",
                         "User-Agent": "ds-monitor"})
            with urllib.request.urlopen(req, timeout=10) as r:
                if json.loads(r.read() or b"{}").get("ok"):
                    _telegram_error = None
                    return True
                reason = "Worker didn't confirm delivery"
        except Exception as e:
            reason = str(e)
    if reason != _telegram_error:
        _telegram_error = reason
        log(f"[telegram] couldn't send ({reason}) — Mac notification and log only")
    return False


def bwf_alert(project, text):
    """A BWF/silence alert: log, Mac notification and Telegram."""
    title = project.get("title") or "DS Monitor"
    log(f"[bwf] alert: {text}")
    notify("DS Monitor", f"{title}: mixdown check", text)
    send_telegram(f"\U0001F3BC {title}\n{text}")


# Open BWF / silence alerts per cue, so the export that fixes one says so. Keyed by the
# Mixdown folder and the cue name without version or timecode: a V1.2 can fix a V1.1.
# Kept on disk so a restart between the bad export and the fix doesn't lose it.
MIXDOWN_BWF_ALERTS_PATH = Path.home() / "Library" / "Caches" / "ds-monitor" / "mixdown-bwf-alerts.json"
BWF_ALERT_DAYS = 14


def _bwf_alert_key(wav_path):
    return f"{wav_path.parent}|{cue_from_filename(wav_path)[1].casefold()}"


def _load_bwf_alerts():
    try:
        data = json.loads(MIXDOWN_BWF_ALERTS_PATH.read_text())
        return {k: v for k, v in data.items() if time.time() - v.get("at", 0) < BWF_ALERT_DAYS * 86400}
    except Exception:
        return {}


def _save_bwf_alerts():
    try:
        MIXDOWN_BWF_ALERTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        MIXDOWN_BWF_ALERTS_PATH.write_text(json.dumps(_bwf_open_alerts))
    except Exception as e:
        log(f"[bwf] couldn't save the list of open alerts: {e}")


def bwf_problem_kinds(verdict):
    """What a re-export can fix: a failing stamp, a silent mix (not a frame-rate mismatch)."""
    kinds = []
    if verdict.stamp is not None and verdict.stamp.status == "FAIL":
        kinds.append("stamp")
    if verdict.silence:
        kinds.append("silent")
    return kinds


def bwf_fixed_message(wav_path, kinds, verdict):
    """"✓ 3m37 Help Us V1.2: BWF stamp OK now (03:14:54:19), published"."""
    stem = TC_RE.sub("", wav_path.stem).strip() or wav_path.stem
    fixed = []
    if "stamp" in kinds:
        tc = verdict.stamp.detail.split(" | ")[0].removeprefix("name ").strip() if verdict.stamp else ""
        fixed.append(f"BWF stamp OK now ({tc})" if tc.count(":") == 3 else "BWF stamp OK now")
    if "silent" in kinds:
        fixed.append("has audio now")
    return f"\u2705 {stem}: " + ", ".join(fixed) + ", published"


def _load_mixdown_waiting():
    try:
        return {Path(p): tuple(v) for p, v in json.loads(MIXDOWN_WAITING_PATH.read_text()).items()}
    except Exception:
        return {}


def _save_mixdown_waiting():
    try:
        MIXDOWN_WAITING_PATH.parent.mkdir(parents=True, exist_ok=True)
        MIXDOWN_WAITING_PATH.write_text(json.dumps({str(p): v for p, v in _mixdown_waiting.items()}))
    except Exception as e:
        log(f"[mixdown] couldn't save the list of unpublished mixdowns: {e}")


def _set_mixdown_waiting(wav_path, identity, reason=None):
    """Add (identity = (size, mtime_ns)) or remove (None) a skipped mixdown. `reason` is set
    for one held back by the BWF check: re-checking the same bytes can't change the result,
    so those wait for a re-export instead of the name recheck."""
    with _mixdown_inflight_lock:
        if identity is None:
            if _mixdown_waiting.pop(wav_path, None) is None:
                return
        else:
            _mixdown_waiting[wav_path] = list(identity[:2]) + ([reason] if reason else [])
        _save_mixdown_waiting()


def retry_waiting_mixdowns(video_publisher=None):
    """Publish skipped mixdowns once their cue appears in DS Scoring or Dropbox.

    Only the name check runs here; the WAV is read again only when it would now
    be published. Production versions stay on the list until they age out.
    """
    with _mixdown_inflight_lock:
        waiting = list(_mixdown_waiting.items())
    projects = {}  # one project lookup per Mixdown folder per pass
    for wav_path, identity in waiting:
        try:
            st = wav_path.stat()
        except OSError:
            _set_mixdown_waiting(wav_path, None)
            continue
        if [st.st_size, st.st_mtime_ns] != list(identity[:2]) or time.time() - st.st_mtime > MIXDOWN_WAITING_DAYS * 86400:
            _set_mixdown_waiting(wav_path, None)  # a change is picked up by the watcher
            continue
        if len(identity) > 2:
            continue  # held back by the BWF check: waits for a re-export
        try:
            if wav_path.parent not in projects:
                projects[wav_path.parent] = resolve_project(wav_path)
            proj = projects[wav_path.parent]
            if not proj or not (proj.get("dropbox_base_path") or "").strip():
                continue
            scoring = local_dropbox_project(proj["dropbox_base_path"].strip()) / "Scoring"
            if review_folder(scoring, wav_path, fetch_cue_names(proj)) is None:
                continue
        except Exception as e:
            log(f"[mixdown] retry check failed for {wav_path.name}: {e}")
            continue
        with _mixdown_inflight_lock:
            if wav_path in _mixdown_inflight:
                continue
            _mixdown_inflight.add(wav_path)
        log(f"[mixdown] {wav_path.name} now has a place in Dropbox — publishing")
        threading.Thread(target=run_mixdown_upload, args=(wav_path, video_publisher), daemon=True).start()


def handle_mixdown_wav(wav_path: Path, video_publisher=None):
    """New WAV export detected under a Mixdown folder — publish it to the matching cue's Dropbox folder."""
    try:
        log(f"[mixdown] detected {wav_path.name}")
        finished = read_finished_wav(wav_path, log)
        if not finished:
            return
        wav_bytes, identity = finished
        if _mixdown_uploaded.get(wav_path) == identity:
            log(f"[mixdown] {wav_path.name} unchanged since last publish — skipping")
            return
        if video_publisher and video_publisher.is_video_render_wav(wav_path):
            log(f"[mixdown] skipped video render companion WAV: {wav_path}")
            return
        proj = resolve_project(wav_path)
        if not proj:
            log(f"[mixdown] no project matched for {wav_path}")
            return
        base_path = (proj.get('dropbox_base_path') or '').strip()
        if not base_path:
            log(f"[mixdown] project '{proj.get('title')}' has no dropbox_base_path set — skipping")
            return
        try:
            cue_from_filename(wav_path)
        except ValueError:
            log(f"[mixdown] {wav_path.name} doesn't start with a cue number and title — not published")
            return
        cue_names = fetch_cue_names(proj)
        mode = load_bwf_mode()
        fixed_alert = None  # an open alert this export clears, sent once it's published
        if mode != "off":
            scoring = local_dropbox_project(base_path) / "Scoring"
            if review_folder(scoring, wav_path, cue_names) is not None:  # production versions aren't checked
                verdict = evaluate_mixdown(wav_path.name, wav_bytes, rate=project_frame_rate(proj), mode=mode)
                for line in verdict.log_lines:
                    log(line)
                key = proj.get("id") or proj.get("title")
                if verdict.rate_source == "default" and key not in _frame_rate_logged:
                    _frame_rate_logged.add(key)
                    log(f"[bwf] {proj.get('title')}: no iXML frame rate in the export and none from DS Scoring "
                        f"— checking stamps at {DEFAULT_RATE} fps")
                if verdict.alert and _bwf_alerted.get(wav_path) != identity:
                    _bwf_alerted[wav_path] = identity
                    bwf_alert(proj, verdict.alert)
                alert_key, kinds = _bwf_alert_key(wav_path), bwf_problem_kinds(verdict)
                with _mixdown_inflight_lock:
                    open_alert = _bwf_open_alerts.get(alert_key)
                    if kinds:
                        _bwf_open_alerts[alert_key] = {"kinds": sorted(set(kinds) | set((open_alert or {}).get("kinds", []))), "at": time.time()}
                if kinds:
                    _save_bwf_alerts()
                elif open_alert:
                    fixed_alert = (alert_key, bwf_fixed_message(wav_path, open_alert["kinds"], verdict))
                if not verdict.publish:
                    _set_mixdown_waiting(wav_path, identity, f"bwf: {verdict.stamp.summary}")
                    log(f"[mixdown] {wav_path.name} held back by the BWF check (bwf_check = block) — "
                        f"re-export it with a correct stamp to publish")
                    return
        destination = publish_mixdown(wav_path, wav_bytes, proj, log, cue_names=cue_names)
        if destination is None:
            log(f"[mixdown] {wav_path.name} isn't named exactly like a DS Scoring cue or its Dropbox folder — "
                f"treated as a production version, not published (rechecked every minute in case the cue is added)")
            _set_mixdown_waiting(wav_path, identity)
            return
        _mixdown_uploaded[wav_path] = identity
        _set_mixdown_waiting(wav_path, None)
        log(f"[mixdown] published {len(wav_bytes)} bytes to Dropbox: {destination}")
        if fixed_alert:
            with _mixdown_inflight_lock:
                _bwf_open_alerts.pop(fixed_alert[0], None)
            _save_bwf_alerts()
            log(f"[bwf] fixed: {fixed_alert[1]}")
            send_telegram(f"\U0001F3BC {proj.get('title') or 'DS Monitor'}\n{fixed_alert[1]}")
        report_cue_mixdown(wav_path, proj)
    except Exception as e:
        log(f"[mixdown] error: {e}")


def run_mixdown_upload(wav_path: Path, video_publisher=None):
    """Upload a mixdown, then again if it changed while that was running.

    Events that arrive mid-upload mark the path dirty instead of being dropped,
    so Cubase's final header write always gets uploaded.
    """
    while True:
        handle_mixdown_wav(wav_path, video_publisher)
        with _mixdown_inflight_lock:
            if wav_path in _mixdown_dirty:
                _mixdown_dirty.discard(wav_path)
                rerun = True
            else:
                _mixdown_inflight.discard(wav_path)
                rerun = False
        if not rerun:
            return
        log(f"[mixdown] {wav_path.name} changed during upload — checking it again")


def diagnose_cpr(cpr_path: Path):
    """Dump bytes around first note record to find track name pattern."""
    data = cpr_path.read_bytes()
    adcn = data.find(b'adcn\x00\x01')
    if adcn < 0:
        print("No adcn\\x00\\x01 found")
        return
    
    print(f"\n=== First note record at byte {adcn} ===")
    
    # Show 200 bytes before the note
    before = data[max(0,adcn-200):adcn]
    print(f"\nBytes before note (hex):")
    for i in range(0, len(before), 16):
        chunk = before[i:i+16]
        hex_str = ' '.join(f'{b:02x}' for b in chunk)
        ascii_str = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
        print(f"  {hex_str:<48}  {ascii_str}")
    
    # Find any readable strings near the note
    print(f"\nReadable strings in 2KB before note:")
    chunk = data[max(0,adcn-2000):adcn]
    for m in re.finditer(rb'[\x20-\x7e]{4,}', chunk):
        s = m.group(0).decode('ascii', errors='ignore')
        print(f"  pos -{adcn - (max(0,adcn-2000) + m.start())}: '{s}'")


# ── State ─────────────────────────────────────────────────────────────────
state = {
    "status": "idle",
    "cue": "",
    "last_saved": "",
    "checks": [],
    "summary": "",
    "error": "",
}

# ── CPR MIDI Extraction ───────────────────────────────────────────────────

def extract_midi_tracks(cpr_path: Path) -> list[dict]:
    """
    CPR parser using exact track name prefix pattern discovered via binary analysis.
    Pattern: \x00\x00\x00\x00\x00\x00\x00\x00\x80\x00\x00\xbf + 8 bytes + name + \x00\xef\xbb\xbf
    Notes live within 500KB of their track name position.
    """
    data = cpr_path.read_bytes()
    print(f"  [read] {len(data)//1024//1024}MB loaded")

    # Extract tempo
    tempo = 120.0
    bpm_match = re.search(rb'BPM\x00\x00\x04(.{8})', data)
    if bpm_match:
        try:
            t = struct.unpack('>d', bpm_match.group(1))[0]
            if 20 < t < 300:
                tempo = t
        except:
            pass

    # Extract time signature
    time_sig = "4/4"
    ts_match = re.search(rb'Numerator\x00\x00\x01(.{8}).*?Denominator\x00\x00\x01(.{8})', data, re.DOTALL)
    if ts_match:
        try:
            num = struct.unpack('>q', ts_match.group(1))[0]
            den = struct.unpack('>q', ts_match.group(2))[0]
            if 1 <= num <= 16 and den in [2,4,8,16]:
                time_sig = f"{num}/{den}"
        except:
            pass

    # Find track names using exact prefix pattern
    PREFIX = b'\x00\x00\x00\x00\x00\x00\x00\x00\x80\x00\x00\xbf'
    BOM = b'\x00\xef\xbb\xbf'
    pattern = re.escape(PREFIX) + rb'.{8}([\x21-\x7e][\x20-\x7e]{1,58}?)' + re.escape(BOM)
    
    name_positions = []
    for m in re.finditer(pattern, data, re.DOTALL):
        name = m.group(1).decode('ascii', errors='ignore').strip()
        # Must look like an instrument name
        if (name and len(name) >= 2 and 
            re.match(r'^[A-Za-z]', name) and
            not re.match(r'^[A-Z][a-z]+[A-Z]', name)):  # skip camelCase internal names
            name_positions.append((m.start(), name))

    print(f"  [names] found {len(name_positions)} track names")

    if not name_positions:
        return []

    # Find all note records
    adcn_matches = list(re.finditer(rb'adcn\x00\x01(.{8})', data, re.DOTALL))
    print(f"  [notes] found {len(adcn_matches)} total note records")
    if not adcn_matches:
        return []

    cap7_set = {m.group(1)[7] for m in adcn_matches}
    use_block24 = cap7_set == {0}

    # Build note position list for fast lookup
    import bisect
    note_positions = [m.start() for m in adcn_matches]

    # Voronoi assignment: each note goes to its nearest track name
    # Build sorted list of name positions for bisect
    sorted_name_positions = sorted(name_positions, key=lambda x: x[0])
    spos = [p for p,n in sorted_name_positions]
    snames = [n for p,n in sorted_name_positions]

    tracks_dict = {}

    for i, nm in enumerate(adcn_matches):
        captured = nm.group(1)
        block = data[nm.end():nm.end()+37]
        if len(block) < 37:
            continue
        try:
            pitch = block[24] if use_block24 else captured[7]
            note_length = struct.unpack_from(">d", block, 0)[0]
            note_pos_val = struct.unpack_from(">d", block, 26)[0]
            on_vel = block[35]
            if not (0 < pitch <= 127 and 0 < on_vel <= 127):
                continue
            if not (0 < note_length < 1000000):
                continue

            # Find nearest name (Voronoi)
            idx = bisect.bisect_left(spos, nm.start())
            best_name = None
            best_dist = float('inf')
            for j in [idx-1, idx]:
                if 0 <= j < len(spos):
                    dist = abs(nm.start() - spos[j])
                    if dist < best_dist:
                        best_dist = dist
                        best_name = snames[j]

            if not best_name:
                continue

            if best_name not in tracks_dict:
                tracks_dict[best_name] = {
                    'name': best_name,
                    'track_type': 'Instrument',
                    'notes': [],
                    'tempo': tempo,
                    'time_sig': time_sig,
                }
            tracks_dict[best_name]['notes'].append({
                'pitch': pitch,
                'position': round(note_pos_val, 2),
                'length': round(note_length, 2),
                'velocity': on_vel,
            })
        except (struct.error, IndexError):
            continue

    result = []
    for t in tracks_dict.values():
        # Deduplicate notes by pitch+position
        seen = set()
        deduped = []
        for n in sorted(t['notes'], key=lambda n: n['position']):
            key = (n['pitch'], round(n['position'], 1))
            if key not in seen:
                seen.add(key)
                deduped.append(n)
        t['notes'] = deduped
        result.append(t)

    # Only return tracks with musically meaningful content:
    # at least 2 notes with more than 1 unique pitch (filters controller data)
    result = [t for t in result if t['notes'] and len(set(n['pitch'] for n in t['notes'])) > 1]
    print(f"  [tracks] {[(t['name'], len(t['notes'])) for t in result[:10]]}")
    return result


def describe_passage(tracks: list[dict], music_start_bar: int = 1) -> str:
    """Convert extracted MIDI tracks into a readable passage description for Claude."""
    if not tracks:
        return "No active MIDI tracks found."

    tempo = tracks[0].get("tempo", 120) if tracks else 120
    time_sig = tracks[0].get("time_sig", "4/4") if tracks else "4/4"
    ppq = 480

    beats_per_bar = int(time_sig.split("/")[0]) if "/" in time_sig else 4
    ticks_per_bar = ppq * beats_per_bar
    start_tick = (music_start_bar - 1) * ticks_per_bar

    lines = [f"Tempo: ♩={tempo}, Time signature: {time_sig}\n"]

    note_names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

    def midi_to_name(pitch):
        octave = (pitch // 12) - 1
        name = note_names[pitch % 12]
        return f"{name}{octave}"

    def ticks_to_bar_beat(ticks):
        bar = int(ticks // ticks_per_bar) + 1
        beat = ((ticks % ticks_per_bar) / ppq) + 1
        return bar, round(beat, 2)

    # Get double stop analysis
    double_stops = detect_double_stops(tracks)

    for track in tracks:
        lines.append(f"## {track['name']} ({track['track_type']})")
        notes = track["notes"]
        if not notes:
            continue

        # Group notes by bar, skipping pre-music content
        bars = {}
        for note in notes:
            if note["position"] < start_tick:
                continue
            bar, beat = ticks_to_bar_beat(note["position"])
            if bar not in bars:
                bars[bar] = []
            duration_beats = note["length"] / ppq
            bars[bar].append(f"{midi_to_name(note['pitch'])}(beat {beat}, dur {duration_beats:.1f}b, vel {note['velocity']})")

        for bar_num in sorted(bars.keys()):
            lines.append(f"  Bar {bar_num}: {', '.join(bars[bar_num])}")

        # Summary stats
        pitches = [n["pitch"] for n in notes]
        lines.append(f"  Range: {midi_to_name(min(pitches))} – {midi_to_name(max(pitches))}, {len(notes)} notes total")

        # Double stops for this track
        if track["name"] in double_stops:
            lines.append(f"  Double stops detected:")
            for ds in double_stops[track["name"]]:
                lines.append(f"    Bar {ds['bar']}: {ds['lower_name']}+{ds['upper_name']} ({ds['interval_name']}, {ds['semitones']} semitones)")
        lines.append("")

    return "\n".join(lines)


# ── Double Stop Detection ─────────────────────────────────────────────────

def detect_double_stops(tracks: list[dict]) -> dict[str, list[dict]]:
    """
    Find simultaneous notes per track and calculate intervals.
    Returns {track_name: [{bar, notes, interval_semitones, interval_name}]}
    """
    try:
        from music21 import interval, pitch
    except ImportError:
        return {}

    ppq = 480
    result = {}

    note_names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

    def midi_to_pitch(midi_num):
        octave = (midi_num // 12) - 1
        name = note_names[midi_num % 12]
        return pitch.Pitch(f"{name}{octave}")

    for track in tracks:
        notes = track["notes"]
        if not notes:
            continue

        tempo = track.get("tempo", 120)
        time_sig = track.get("time_sig", "4/4")
        beats_per_bar = int(time_sig.split("/")[0]) if "/" in time_sig else 4
        ticks_per_bar = ppq * beats_per_bar

        double_stops = []

        # Find overlapping notes
        for i, n1 in enumerate(notes):
            n1_end = n1["position"] + n1["length"]
            for n2 in notes[i+1:]:
                if n2["position"] >= n1_end:
                    break
                if n2["position"] >= n1["position"]:
                    # Simultaneous — calculate interval
                    try:
                        p1 = midi_to_pitch(min(n1["pitch"], n2["pitch"]))
                        p2 = midi_to_pitch(max(n1["pitch"], n2["pitch"]))
                        iv = interval.Interval(noteStart=p1, noteEnd=p2)
                        semitones = abs(n1["pitch"] - n2["pitch"])
                        bar = int(n1["position"] // ticks_per_bar) + 1
                        double_stops.append({
                            "bar": bar,
                            "lower": n1["pitch"],
                            "upper": n2["pitch"],
                            "semitones": semitones,
                            "interval_name": iv.niceName,
                            "lower_name": note_names[min(n1["pitch"], n2["pitch"]) % 12],
                            "upper_name": note_names[max(n1["pitch"], n2["pitch"]) % 12],
                        })
                    except Exception:
                        continue

        if double_stops:
            result[track["name"]] = double_stops

    return result


def analyse_with_claude(passage_text: str, cue_name: str) -> dict:
    """Send passage to Claude API, return parsed JSON response."""
    if not AI_ENABLED:
        return {"status": "ok", "checks": [], "summary": "AI analysis disabled."}
    if not ANTHROPIC_API_KEY:
        # Test mode — mock response showing the pipeline works
        track_lines = [l.strip() for l in passage_text.split('\n') if l.startswith('##')]
        track_names = [l.replace('## ', '').split(' (')[0] for l in track_lines]
        
        # Count double stops mentioned
        ds_lines = [l for l in passage_text.split('\n') if 'Double stops' in l or 'Bar' in l and '+' in l]
        
        checks = []
        for name in track_names[:3]:  # show first 3 tracks
            checks.append({
                "track": name,
                "severity": "ok",
                "bar": None,
                "issue": "TEST MODE — pipeline working, no API key set",
                "suggestion": "Set ANTHROPIC_API_KEY to enable real analysis"
            })
        
        return {
            "status": "warning",
            "checks": checks,
            "summary": f"TEST MODE: Found {len(track_names)} active track(s). Set ANTHROPIC_API_KEY for real analysis."
        }

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        system_prompt = SYSTEM_PROMPT_PATH.read_text()

        message = client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=1500,
            system=system_prompt,
            messages=[{
                "role": "user",
                "content": f"Analyse this passage from cue '{cue_name}':\n\n{passage_text}"
            }]
        )

        text = message.content[0].text.strip()
        text = re.sub(r"^```(?:json)?\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
        return json.loads(text)

    except json.JSONDecodeError:
        return {"status": "warning", "checks": [], "summary": text}
    except Exception as e:
        return {"status": "error", "checks": [], "summary": str(e)}


# ── Analysis Pipeline ─────────────────────────────────────────────────────

def run_analysis(cpr_path: Path):
    """Full pipeline: parse CPR → describe → analyse → update state."""
    global state
    cue_name = cpr_path.stem
    state["status"] = "checking"
    state["cue"] = cue_name
    state["last_saved"] = datetime.now().strftime("%H:%M:%S")
    state["checks"] = []
    state["summary"] = ""
    state["error"] = ""
    print(f"[parsing] {cpr_path.name} ({cpr_path.stat().st_size // 1024 // 1024}MB)...")

    try:
        tracks = extract_midi_tracks(cpr_path)
        print(f"[parsed] found {len(tracks)} active MIDI track(s)")
        if not tracks:
            state["status"] = "ok"
            state["summary"] = f"No active MIDI tracks in {cue_name}."
            return

        # Log first note positions per track for debugging bar offset issues
        for t in tracks[:5]:
            first_notes = t['notes'][:3]
            log(f"[parse] track={t['name']!r} first_note_ticks={[n['position'] for n in first_notes]}")
        music_start_bar = load_music_start_bar()
        log(f"[analysis] music_start_bar={music_start_bar}")
        passage = describe_passage(tracks, music_start_bar=music_start_bar)
        result = analyse_with_claude(passage, cue_name)

        state["status"] = result.get("status", "ok")
        state["checks"] = result.get("checks", [])
        state["summary"] = result.get("summary", "")
        print(f"[done] status={state['status']}")

    except Exception as e:
        state["status"] = "error"
        state["error"] = str(e)
        state["summary"] = f"Analysis failed: {e}"
        print(f"[error] {e}")


# ── File Watcher ──────────────────────────────────────────────────────────

SEEN_CACHE_PATH = Path.home() / ".ds-monitor-seen.json"
_mixdown_inflight = set()   # paths with an upload thread running
_mixdown_dirty = set()      # in-flight paths that changed again; re-run when done
_mixdown_uploaded = {}      # path -> (size, mtime_ns) last uploaded, avoids duplicate Prev Versions
_mixdown_inflight_lock = threading.Lock()
_mixdown_waiting = _load_mixdown_waiting()  # path -> [size, mtime_ns(, bwf reason)] of skipped mixdowns
_bwf_alerted = {}           # path -> (size, mtime_ns) last alerted, so one export alerts once
_bwf_open_alerts = _load_bwf_alerts()  # cue key -> {"kinds": [...], "at": time} until a fixed export publishes

def load_seen_cache():
    """Load persisted seen cache from disk."""
    try:
        if SEEN_CACHE_PATH.exists():
            data = json.loads(SEEN_CACHE_PATH.read_text())
            return {Path(k): v for k, v in data.items()}
    except Exception as e:
        log(f"[cache] failed to load: {e}")
    return {}

def save_seen_cache(seen):
    """Persist seen cache to disk."""
    try:
        SEEN_CACHE_PATH.write_text(json.dumps({str(k): v for k, v in seen.items()}))
    except Exception as e:
        log(f"[cache] failed to save: {e}")

def preset_context():
    """The cue being worked on, for a new track preset's Project and Cue: the .cpr DS Monitor saw
    saved last (else the newest one), its project folder under the watched folders, and when."""
    cpr = newest_project()
    if not cpr:
        return None
    for root in ALL_WATCH_DIRS:
        try:
            rel = cpr.relative_to(root)
        except ValueError:
            continue
        if len(rel.parts) >= 2:
            try:
                return {"cpr": cpr, "project": rel.parts[0], "mtime": cpr.stat().st_mtime}
            except OSError:
                return None
    return None


def start_preset_watcher():
    from preset_watch import PresetWatcher
    try:
        from PyObjCTools.AppHelper import callAfter
        import preset_window
        preset_window.log = log
    except Exception as e:
        log(f"[presets] no prompt window ({e}); presets are indexed only")
        callAfter = preset_window = None
    watcher = None

    def ask(model, done):
        # done runs on the main thread; the file work goes back to a thread of its own
        def answered(result):
            threading.Thread(target=done, args=(result,), daemon=True).start()
        callAfter(preset_window.show, model, answered)

    try:
        from preset_sync import PresetSync
        import trackpreset
        sync = PresetSync(log, trackpreset.library_root())
        threading.Thread(target=sync.run_forever, daemon=True, name="preset-sync").start()
        watcher = PresetWatcher(log, ask=ask if preset_window else None, context=preset_context,
                                notify=lambda title, body: notify("DS Monitor", title, body),
                                on_change=sync.changed)
        watcher.run_forever()
    except Exception as e:
        log(f"[presets] watcher stopped: {e}")


def watch_loop():
    """Use FSEvents (macOS) / inotify (Linux) for zero-CPU instant file detection."""
    seen = load_seen_cache()
    EXTRA_WATCH_DIRS = load_extra_watch_dirs()
    ALL_WATCH_DIRS_LOCAL = [WATCH_DIR] + EXTRA_WATCH_DIRS
    log(f"[poll] watching {len(ALL_WATCH_DIRS_LOCAL)} dir(s): {', '.join(str(d) for d in ALL_WATCH_DIRS_LOCAL)} (loaded {len(seen)} cached entries)")
    video_publisher = VideoPublisher(ALL_WATCH_DIRS_LOCAL, resolve_project, log)
    video_publisher.scan_staging()

    class Handler(FileSystemEventHandler):
        def _handle(self, event):
            path = Path(event.src_path)
            in_mixdown = "mixdown" in [p.lower() for p in path.parts]
            if in_mixdown:
                log(f"[watch-debug] {type(event).__name__} is_dir={event.is_directory} path={path}")
            if event.is_directory:
                return
            if video_publisher.schedule(path):
                return
            ext = path.suffix.lower()
            try:
                mtime = path.stat().st_mtime
            except Exception as e:
                if in_mixdown:
                    log(f"[watch-debug] stat failed: {e}")
                return
            if in_mixdown:
                log(f"[watch-debug] ext={ext!r} mtime={mtime} seen_prev={seen.get(path)!r}")
            if ext == ".xml":
                if seen.get(path) != mtime:
                    log(f"[poll] xml detected: {path.name}")
                    seen[path] = mtime
                    save_seen_cache(seen)
                    schedule_xml(path)
            elif ext == ".cpr":
                if not re.search(r"-\d{2}$", path.stem):
                    remember_saved_project(path)
                    if path not in seen or seen[path] != mtime:
                        threading.Thread(target=report_cue_saved, args=(path,), daemon=True).start()
                        if quiet_routing and is_cue_project(path):
                            quiet_routing.saved(path)
                        if conform_checker and is_cue_project(path):
                            conform_checker.saved(path)
                        if path in seen:
                            threading.Thread(target=run_analysis, args=(path,), daemon=True).start()
                        seen[path] = mtime
            elif ext == ".wav":
                if in_mixdown:
                    changed = seen.get(path) != mtime
                    with _mixdown_inflight_lock:
                        already_inflight = path in _mixdown_inflight
                        started = changed and not already_inflight
                        if started:
                            _mixdown_inflight.add(path)
                        elif changed:
                            _mixdown_dirty.add(path)
                    if changed:
                        seen[path] = mtime
                        save_seen_cache(seen)
                    if started:
                        log(f"[poll] mixdown wav detected: {path.name}")
                        threading.Thread(target=run_mixdown_upload,
                                         args=(path, video_publisher), daemon=True).start()
                    elif changed:
                        log(f"[watch-debug] wav changed during upload — will re-check when it finishes")
                    else:
                        log(f"[watch-debug] wav skipped — already in seen cache with same mtime")

        def on_created(self, event): self._handle(event)
        def on_modified(self, event): self._handle(event)
        def on_moved(self, event):
            # treat move destination as a new file
            if not event.is_directory:
                class _E: src_path=event.dest_path; is_directory=False
                self._handle(_E())

    observer = Observer()
    handler = Handler()
    for wd in ALL_WATCH_DIRS_LOCAL:
        observer.schedule(handler, str(wd), recursive=True)
    observer.start()
    log("[poll] FSEvents observer started — zero CPU, instant detection")
    # Takes Inbox → cue projects (take_importer.py), checked every minute.
    threading.Thread(target=TakeImporter(log, send_telegram).run_forever, daemon=True, name="takes").start()
    # Each cue's Cubase folder in its DS Scoring stage's colour (cue_colors.py), and the
    # Dropbox ones once they're filled; a finished stem export is reported to DS Scoring.
    stages = stage_feed

    def moved_to_mixing(name):
        stages.expire()  # no notification: the export notice has just said it's finished
    threading.Thread(target=CueColors(ALL_WATCH_DIRS_LOCAL, log, fetch=stages).run_forever, daemon=True, name="colors").start()
    # Its own thread: listing Dropbox can be slow.
    dropbox = DropboxColors(log, fetch=stages, on_moved=moved_to_mixing, on_export=export_finished)
    threading.Thread(target=dropbox.run_forever, daemon=True, name="dropbox-colors").start()
    # Its own thread too: the notice should come seconds after an export, not after the next check.
    threading.Thread(target=dropbox.exports.run_forever, daemon=True, name="export-watch").start()
    # A cue saved → its routing checked, silently (routing_check.py).
    if quiet_routing:
        threading.Thread(target=quiet_routing.run_forever, daemon=True, name="quiet-routing").start()
    # Track presets saved in Cubase → tag and file prompt (preset_watch.py, preset_window.py).
    threading.Thread(target=start_preset_watcher, daemon=True, name="presets").start()
    try:
        while True:
            time.sleep(60)
            video_publisher.scan_staging()  # retry exports missed during a restart or network outage
            retry_waiting_mixdowns(video_publisher)
    except Exception as e:
        log(f"[poll error] {e}")
    finally:
        observer.stop()
        observer.join()

def open_in_qc(folder: Path):
    """In the background: a cue's Mix/Prep folder, in DS QC."""
    def work():
        try:
            import last_export
            last_export.open_in_qc(folder)
            log(f"[export] opened in QC: {folder}")
        except Exception as e:
            log(f"[export] couldn't open {folder} in QC: {e}")
            notify("DS Monitor", folder.name, f"Couldn't open it in QC: {e}")
    threading.Thread(target=work, daemon=True).start()


def export_finished(folder: Path, stems: int):
    """A finished stem export: a notice with an Open in QC button (export_notice.py). Opens nothing."""
    log(f"[export] finished: {folder.name}, {stems} stems")
    if conform_checker:     # speaks up only if a WAV's start isn't what its name, project and list say
        conform_checker.exported(folder, dropbox_project_of(folder))
    from PyObjCTools.AppHelper import callAfter

    def show():
        try:
            import export_notice
            export_notice.show(folder.name, f"Export finished: {stems} stem{'s' if stems != 1 else ''} and the mix",
                               lambda: open_in_qc(folder))
        except Exception as e:
            log(f"[export] couldn't show the notice: {e}")
            notify("DS Monitor", folder.name, "Export finished")
    callAfter(show)


# Every running project's cues and Dropbox folder, shared by everything that needs them.
stage_feed = StageFeed()

# Keep poll_loop as alias so existing call sites work
poll_loop = watch_loop


# ── Local HTTP Server (floating window) ───────────────────────────────────


# ── Menu Bar App ──────────────────────────────────────────────────────────

STATUS_ICONS = {
    "idle":     "♩",
    "checking": "⟳",
    "ok":       "✓",
    "warning":  "⚠",
    "error":    "✗",
}

STATUS_COLORS = {
    "idle":     "DS//ORCH",
    "checking": "DS//ORCH — Checking…",
    "ok":       "DS//ORCH — OK",
    "warning":  "DS//ORCH — ⚠ Issues",
    "error":    "DS//ORCH — Error",
}

class DSMonitorApp(rumps.App):
    def __init__(self):
        super().__init__("♩", quit_button=None)
        self.ai_item = rumps.MenuItem("AI analysis", callback=self.toggle_ai)
        self.routing_item = rumps.MenuItem("Check Routing", callback=self.check_routing)
        self.quiet_item = rumps.MenuItem("Check Routing Quietly on Save", callback=self.toggle_quiet)
        self.data_item = rumps.MenuItem("Tracks with Data…", callback=self.tracks_with_data)
        self.sound_item = rumps.MenuItem("Find a Sound…", callback=self.find_sound)
        self.export_item = rumps.MenuItem("Show Last Export", callback=self.show_last_export)
        self.qc_item = rumps.MenuItem("Check Last Export in QC", callback=self.check_last_export)
        self.conform_item = rumps.MenuItem("Conform to New Cut…", callback=self.conform_to_new_cut)
        self.sort_item = rumps.MenuItem("Sort into Folders…", callback=self.sort_folders)
        self.palette_item = rumps.MenuItem("Show Palette", callback=lambda _: self.run_action("palette"))
        self.auto_item = rumps.MenuItem("Open Tracks with Data on Import Tracks", callback=self.toggle_auto)
        self.keys_item = rumps.MenuItem("Keyboard Shortcuts…", callback=self.edit_shortcuts)
        self.log_item = rumps.MenuItem("Open Log", callback=lambda _: os.system(f'open -a Console "{LOG_PATH}"'))
        self._auto = True
        self._import_events = []
        self._auto_panel = None
        self._hotkeys = None
        self._cpr_cache = {}            # project name → saved .cpr (Spotlight is slow-ish)
        self._cpr_tried = {}            # project name → when Spotlight last found nothing
        self._header = None
        self.settings_item = None
        threading.Thread(target=self._watch_imports, daemon=True).start()
        self.menu = ["DS//Monitor"]
        self._last_status = "idle"
        self._routing_version = 0
        self._started = False

    def conform_to_new_cut(self, _):
        """The conform tool is its own program with a page in the browser, so a long match never
        slows DS Monitor, and restarting DS Monitor doesn't interrupt it."""
        import subprocess
        import conform
        lacking = conform.missing()
        if lacking:
            rumps.alert("Conform to New Cut", lacking)
            return
        with open(LOG_PATH, "a") as out:
            subprocess.Popen([sys.executable, str(Path(conform.__file__))], stdin=subprocess.DEVNULL,
                             stdout=out, stderr=out, start_new_session=True)

    # ── actions: menu, shortcuts, MetaGrid (trigger.py) and the palette all come here ──
    def run_action(self, action):
        """Main thread only."""
        try:
            import sort_window
            if action == "sort":
                open_ = sort_window._open
                if open_ and not open_[0][1].running:
                    ctl = open_[0][1]
                    if sum(ctl.picker.on):
                        ctl.sort_(ctl.button)           # second press: sort
                        return
                self.sort_folders(None)
            elif action == "rescan":
                if sort_window._open:
                    ctl = sort_window._open[0][1]
                    ctl.rescan_(ctl.again)
                else:
                    self.sort_folders(None)
            elif action == "data":
                self.tracks_with_data(None)
            elif action == "sound":
                self.find_sound(None)
            elif action == "routing":
                self.check_routing(None)
            elif action == "fix":
                # like Sort: with the Check Routing window open and rows ticked, press its
                # Fix Outputs; otherwise check first (the window shows what would change)
                import routing_window
                open_ = routing_window._open
                ctl = open_[0][1] if open_ else None
                if ctl is not None and ctl.button is not None and not ctl.running and ctl.chosen():
                    ctl.fixOutputs_(ctl.button)
                else:
                    self.check_routing(None)
            elif action == "export":
                self.show_last_export(None)
            elif action == "qc":
                self.check_last_export(None)
            elif action == "palette":
                import palette_window
                palette_window.toggle(self.run_action, self.status_info())
                self.update_menu()
        except Exception as e:
            log(f"[action] {action} failed: {e}")

    def _start_services(self):
        """Once the app is running: global shortcuts and the MetaGrid trigger."""
        self._started = True
        try:
            import shortcuts
            self._hotkeys = shortcuts.HotKeys(self.run_action)
            failed = self._hotkeys.register(shortcuts.load())
            for a, why in failed.items():
                log(f"[shortcuts] {a}: {why}")
        except Exception as e:
            log(f"[shortcuts] couldn't register: {e}")
        try:
            import trigger
            from PyObjCTools.AppHelper import callAfter
            import last_export
            trigger.serve(lambda a: callAfter(self.run_action, a), log, ask={
                "last-stems": lambda: last_export.describe(last_export.newest_stems(stage_feed.last()))})
        except Exception as e:
            log(f"[trigger] failed: {e}")
        if quiet_routing:
            threading.Thread(target=self.watch_open_cues, daemon=True, name="open-cues").start()

    def apply_shortcuts(self, mapping):
        if self._hotkeys is None:
            return
        import shortcuts
        failed = self._hotkeys.register(mapping or {})
        for a, why in failed.items():
            log(f"[shortcuts] {a}: {why}")
        if mapping is not None:
            self.update_menu()

    def edit_shortcuts(self, _):
        import settings_window
        settings_window.show(self.apply_shortcuts)

    def _prepare_sort(self, cpr):
        """After each save, work out the Sort into Folders plan in the background, so the panel
        opens at once (reading a 300 MB project takes about a second)."""
        key = (str(cpr), cpr.stat().st_mtime_ns)
        if key == getattr(self, "_prepared", None):
            return
        self._prepared = key

        def work():
            import folder_plan
            folder_plan.prepare(cpr)

        threading.Thread(target=work, daemon=True).start()

    def status_info(self) -> dict:
        """What the menu header and the palette show about the open project."""
        import activity
        info = {"project": None, "saved": None, "routing": ("", ""), "last": ""}
        try:
            import folder_sort
            name = folder_sort.open_project_name()
        except Exception:
            name = None
        if name:
            info["project"] = name
            cpr = self._cpr_cache.get(name)
            if _last_saved_cpr and _last_saved_cpr.stem == name:
                cpr = self._cpr_cache[name] = _last_saved_cpr      # just saved (maybe elsewhere)
            elif name not in self._cpr_cache or (cpr is None and time.time() - self._cpr_tried.get(name, 0) > 20):
                self._cpr_tried[name] = time.time()               # not saved yet: look again later
                try:
                    import folder_sort
                    cpr = self._cpr_cache[name] = folder_sort.find_cpr(name, _last_saved_cpr)
                except Exception:
                    cpr = self._cpr_cache[name] = None
            if cpr and cpr.exists():
                info["saved"] = "Saved " + activity.ago(cpr.stat().st_mtime)
                self._prepare_sort(cpr)
            else:
                info["saved"] = "Not saved yet"
            r = routing_state
            if r.get("project") == name:
                if r["status"] == "ok":
                    info["routing"] = ("Routing OK", "ok")
                elif r["status"] == "issues":
                    n = len(r["lines"])
                    info["routing"] = (f"{n} routing issue{'s' if n != 1 else ''}", "issues")
                elif r["status"] == "checking":
                    info["routing"] = ("Checking…", "")
        last = activity.recent(1)
        if last:
            info["last"] = f"{last[0]['text']} · {activity.ago(last[0]['t'])}"
        return info

    def check_routing(self, _, cpr=None):
        """cpr: the project to check; without one, the last one saved."""
        if routing_state["status"] == "checking":
            return
        routing_state["pinned"] = cpr          # Check Again stays with it
        _routing("checking")
        routing_state["alert"] = True          # show the result in a window when it's done
        self.update_menu()
        threading.Thread(target=check_routing_now, args=(cpr,), daemon=True).start()

    # ── Routing by Cue: what the quiet checks found ──
    def toggle_quiet(self, _):
        on = not quiet_routing_on()
        try:
            set_quiet_routing(on)
        except Exception as e:
            rumps.alert("Check Routing Quietly on Save", f"Couldn't save the setting: {e}")
            return
        self.quiet_item.state = 1 if on else 0
        log(f"[quiet] check on save {'on' if on else 'off'}")

    def quiet_menu(self, open_name):
        """The Routing by Cue submenu: each cue of the film checked so far."""
        from routing_check import headline
        menu = rumps.MenuItem("Routing by Cue")
        cues = quiet_routing.cues() if quiet_routing else []
        for r in cues:
            cpr = Path(r["cpr"])
            text = f"{'✓' if not r['issues'] else '•'} {cpr.stem}: {headline(r['issues'])}"
            if cpr.stem == open_name:
                text += " (open)"
            if not quiet_routing.current(r):
                text += " (before the last save)"
            menu.add(rumps.MenuItem(text, callback=lambda _, p=cpr: self.show_quiet(p)))
        if not cues:
            menu.add(self._info("Nothing yet: save a cue in Cubase"))
        return menu

    def show_quiet(self, cpr):
        """A cue's kept result in the Routing tab, at once; checked now if it was saved since."""
        def work():
            from PyObjCTools.AppHelper import callAfter
            try:
                r = quiet_routing.check(cpr, background=False)
                why = "It's being saved right now. Try again in a moment."
            except Exception as e:
                r, why = None, f"Couldn't check it: {e}"
            callAfter(self.quiet_ready, cpr, r, why)

        threading.Thread(target=work, daemon=True).start()

    def watch_open_cues(self):
        """Opening a cue with routing mistakes brings up its list (routing_check.OpenCues)."""
        import folder_sort
        import routing_check
        from PyObjCTools.AppHelper import callAfter
        routing_check.OpenCues(
            log, folder_sort.open_projects,
            lambda name: cue_opened(name, lambda cpr, r: callAfter(self.warn_opened, cpr, r)),
            enabled=quiet_routing_on).run_forever()

    def warn_opened(self, cpr, r):
        """Main thread: the usual panel, without taking the keyboard from Cubase."""
        import folder_sort
        import organise_window
        if folder_sort.open_project_name() != cpr.stem:
            return                                # already on to another cue
        organise_window.keep_focus = True
        try:
            self.quiet_ready(cpr, r, "")
        finally:
            organise_window.keep_focus = False

    def quiet_ready(self, cpr, r, why):
        """Main thread. The cue open in Cubase gets the usual panel, with Fix Outputs and Sort;
        any other only its list, since fixing works on the project that's open."""
        try:
            import folder_sort
            import routing_window
            import sort_window
            if r is None:
                rumps.alert(cpr.stem, why)
                return
            if (sort_window._open and sort_window._open[0][1].running) or \
                    (routing_window._open and routing_window._open[0][1].running):
                return                            # sorting or fixing: leave the panel alone
            if folder_sort.open_project_name() == cpr.stem:
                keep_routing_result(cpr, r)
                routing_state["pinned"] = cpr
                self.show_routing_result()
            else:
                routing_window.show(cpr.stem, r["issues"], "Open this cue in Cubase to fix these from here.",
                                    every=(r["every"], None), log=log)
        except Exception as e:
            log(f"[quiet] panel failed: {e}")
            rumps.alert("Routing by Cue", f"Couldn't open the list: {e}")

    def sort_folders(self, _):
        """Move the loose tracks below the folders of the open Cubase project into the folders
        their outputs belong to (folder_sort.py). Plans from the saved file: save first."""
        try:
            import folder_plan
            import folder_sort
            name = folder_sort.open_project_name()
            if not name:
                rumps.alert("Sort into Folders", "Open the project in Cubase first.")
                return
            cpr = self._cpr_cache.get(name)       # found by the menu's refresh: no search
            if not (cpr and cpr.exists()):
                cpr = self._cpr_cache[name] = folder_sort.find_cpr(name, _last_saved_cpr)
            if not cpr:
                rumps.alert("Sort into Folders", f"Couldn't find {name}.cpr. Save it first.")
                return
            moves = folder_plan.plan_for(cpr)
            log(f"[sort] {cpr.name}: {folder_plan.summary(moves)}")
            import sort_window
            import routing_window
            import organise_window
            sort_window.log = log
            sort_window.show(cpr, moves, select=False)
            # the Routing tab: this save's check if there is one, else a Check Routing button
            r = routing_state
            if _same_file(r.get("cpr"), cpr) and r["status"] in ("ok", "issues"):
                routing_window.show(r["project"], r.get("issues") or [], r.get("note", ""), r["secs"],
                                    recheck=lambda: self.check_routing(None),
                                    fixes=r.get("fixes"), log=log, select=False, every=r.get("every"),
                                    channels=r.get("channels") or [],
                                    wrong_folder=sum(1 for m in folder_plan.to_sort(moves) if m.get("src")))
            else:
                routing_window.placeholder(cpr.stem, recheck=lambda: self.check_routing(None))
            organise_window.select("Sort" if any(m["dest"] for m in moves) else "Routing")
            log(f"[sort] panel for {cpr.name}: {len(folder_plan.to_sort(moves))} in use to sort")
        except Exception as e:
            log(f"[sort] failed: {e}")
            rumps.alert("Sort into Folders", f"Couldn't plan the sort: {e}")

    def tracks_with_data(self, _):
        """Pick a cue (.cpr or its XML export) and float a list of its tracks that hold MIDI or
        audio above Cubase, to tick off in Import Tracks from Project."""
        try:
            import data_window
            last = newest_project()
            start = last.parent.parent if last else None      # the film's folder: its cues sit inside
            path = data_window.choose_project(start)
            if path:
                data_window.show(path)
                log(f"[data] tracks with data: {path}")
        except Exception as e:
            log(f"[data] failed: {e}")
            rumps.alert("Tracks with Data", f"Couldn't read the tracks: {e}")

    def find_sound(self, _):
        """The Find a Sound window: which cues play a track (sound_window.py)."""
        try:
            import sound_window
            sound_window.log = log
            try:
                import folder_sort
                name = folder_sort.open_project_name()
            except Exception:
                name = None              # no film goes first, that's all
            sound_window.toggle(name, self._cpr_cache.get(name), _selected_track)
        except Exception as e:
            log(f"[sounds] failed: {e}")
            rumps.alert("Find a Sound", f"Couldn't open the window: {e}")

    def show_last_export(self, _):
        """The newest exported audio (Dropbox Mix/Prep and the like, Mixdown folders), in Finder."""
        def show(last_export):
            path = last_export.newest(stage_feed.last(), [WATCH_DIR] + load_extra_watch_dirs())
            if path:
                last_export.reveal(path)
            return path
        self._last_export("Show Last Export", show)

    def check_last_export(self, _):
        """The newest stem export's folder (Dropbox Mix/Prep), in DS QC."""
        try:
            import export_notice
            export_notice.close()       # its button would open the same
        except Exception as e:
            log(f"[export] notice: {e}")

        def check(last_export):
            path = last_export.newest_stems(stage_feed.last())
            if path:
                last_export.open_in_qc(path.parent)
            return path
        self._last_export("Check Last Export in QC", check)

    @staticmethod
    def _last_export(title, find):
        """In the background: Dropbox can be slow to list. find returns the file it used, or None."""
        def work():
            try:
                import last_export
                path = find(last_export)
                if path is None:
                    notify("DS Monitor", title, "No export found")
                else:
                    log(f"[export] {title}: {path}")
            except Exception as e:
                log(f"[export] {title} failed: {e}")
                notify("DS Monitor", title, f"Didn't work: {e}")

        threading.Thread(target=work, daemon=True).start()

    def toggle_auto(self, _):
        self._auto = not self._auto
        self.auto_item.state = 1 if self._auto else 0
        log(f"[data] automatic panel {'on' if self._auto else 'off'}")

    def _watch_imports(self):
        """Background: follow Cubase's Import Tracks from Project (import_watch.Watcher) and hand
        each event to the main thread at once (callAfter); the 0.5 s timer is a fallback."""
        import import_watch
        from tracks_with_data import report
        import_watch.log = log
        import data_window
        data_window.log = log
        w = import_watch.Watcher()
        log("[data] watching for Cubase's Import Tracks from Project")
        try:
            from PyObjCTools.AppHelper import callAfter
        except Exception:
            callAfter = None
        while True:
            time.sleep(w.interval())
            if not self._auto:
                continue
            try:
                evs = w.poll(lambda p: report(Path(p)))
            except Exception as e:
                log(f"[data] import watch: {e}")
                continue
            if evs:
                self._import_events.extend(evs)
                if callAfter:
                    callAfter(self.handle_imports, None)

    @rumps.timer(0.5)
    def handle_imports(self, _):
        """Main thread: open, hide/show again, or close the automatic panel."""
        while self._import_events:
            ev = self._import_events.pop(0)
            try:
                import data_window
                if ev[0] == "visible":
                    if self._auto_panel is not None:
                        if ev[1]:
                            self._auto_panel.orderFrontRegardless()
                        else:
                            self._auto_panel.orderOut_(None)
                    continue
                if self._auto_panel is not None:          # only the panel opened by itself
                    self._auto_panel.close()
                    self._auto_panel = None
                if ev[0] == "show":
                    _, path, rep, visible = ev
                    log(f"[data] Import Tracks from Project: {path}")
                    p = self._auto_panel = data_window.show(Path(path), activate=False, rep=rep, visible=visible)
                    f = p.frame()
                    log(f"[data] panel shown: visible={bool(p.isVisible())} "
                        f"at x={f.origin.x:.0f} y={f.origin.y:.0f} w={f.size.width:.0f} h={f.size.height:.0f}")
            except Exception as e:
                log(f"[data] automatic panel failed: {e}")

    def show_routing_result(self):
        """An open menu doesn't redraw, so the result also pops up in a small window."""
        r = routing_state
        routing_state["alert"] = False
        if r["status"] in ("ok", "issues"):
            try:
                import routing_window
                import sort_window
                cpr = r.get("cpr")
                if cpr and sort_window._open and sort_window._open[0][1].running:
                    return                            # sorting: leave the panel alone
                # the same cue's Sort plan, from the same save
                moves = None
                import folder_plan
                import routing_check
                if cpr:
                    try:
                        moves = folder_plan.plan_for(cpr)
                        log(f"[sort] {cpr.name}: {folder_plan.summary(moves)}")
                    except Exception as e:
                        log(f"[sort] no Sort tab for {cpr.name}: {e}")
                to_sort = folder_plan.to_sort(moves or [])      # in use: what the Sort tab opens on
                wrong = sum(1 for m in to_sort if m.get("src"))
                routing_window.show(r["project"], r.get("issues") or [], r.get("note", ""), r["secs"],
                                    recheck=lambda: self.check_routing(None, r.get("pinned")),
                                    fixes=r.get("fixes"), log=log, select=False, wrong_folder=wrong,
                                    every=r.get("every"), channels=r.get("channels") or [],
                                    accept=(lambda i=list(r.get("issues") or []): routing_check.accept(cpr, i))
                                    if cpr and is_cue_project(cpr) else None)
                if moves is not None:
                    sort_window.log = log
                    sort_window.show(cpr, moves, select=False)
                import organise_window
                organise_window.select("Sort" if not r.get("issues") and to_sort else "Routing")
                return
            except Exception as e:
                log(f"[routing] result window failed ({e}); plain alert instead")
        if r["status"] == "ok":
            note = f"\n\n{r['note']}" if r.get("note") else ""
            rumps.alert(f"{r['project']}: routing OK", "No issues in tracks added or changed since the template." + note)
        elif r["status"] == "issues":
            n = len(r["lines"])
            more = f"\n… and {n - 15} more (see the log)" if n > 15 else ""
            note = f"\n\n{r['note']}" if r.get("note") else ""
            rumps.alert(f"{r['project']}: {n} routing issue{'s' if n != 1 else ''}", "\n".join(r["lines"][:15]) + more + note)
        elif r["status"] == "error":
            rumps.alert("Check Routing", "\n".join(r["lines"]))

    def toggle_ai(self, _):
        global AI_ENABLED
        AI_ENABLED = not AI_ENABLED
        self.ai_item.state = 1 if AI_ENABLED else 0
        print(f"[ai] {'enabled' if AI_ENABLED else 'disabled'}")

    @staticmethod
    def _decorate(item, symbol=None, shortcut=None):
        """An SF Symbol icon and the shortcut shown on the right (rumps has neither)."""
        try:
            from AppKit import NSImage
            mi = item._menuitem
            if symbol and hasattr(NSImage, "imageWithSystemSymbolName_accessibilityDescription_"):
                img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None)
                if img is not None:
                    mi.setImage_(img)
            if shortcut:
                import shortcuts
                p = shortcuts.parse(shortcut)
                key = shortcuts.NAMES.get(p[0], "") if p else ""
                if p and len(key) == 1:
                    mask = ((1 << 18) if p[1] & shortcuts.CONTROL else 0) | \
                           ((1 << 19) if p[1] & shortcuts.OPTION else 0) | \
                           ((1 << 17) if p[1] & shortcuts.SHIFT else 0) | \
                           ((1 << 20) if p[1] & shortcuts.CMD else 0)
                    mi.setKeyEquivalent_(key)
                    mi.setKeyEquivalentModifierMask_(mask)
                else:
                    mi.setKeyEquivalent_("")
        except Exception:
            pass
        return item

    @staticmethod
    def _info(text, symbol=None):
        item = rumps.MenuItem(text, callback=None)
        return DSMonitorApp._decorate(item, symbol)

    def update_menu(self):
        import activity
        import shortcuts
        s = state["status"]
        self.title = STATUS_ICONS.get(s, "♩")
        info = self.status_info()
        keys = shortcuts.load()
        items = []

        # the open project
        if info["project"]:
            items.append(self._info(info["project"], "music.note.list"))
            line = info["saved"]
            if info["routing"][0]:
                line += " · " + info["routing"][0]
            items.append(self._info(line))
        else:
            items.append(self._info("No Cubase project open", "music.note.list"))
        # the AI analysis results, when it's on and has something to say
        checks = state.get("checks", [])
        if checks:
            items.append(None)
            for c in checks[:8]:
                sev = {"ok": "✓", "warning": "⚠", "error": "✗"}.get(c.get("severity", ""), "•")
                bar = f" bar {c['bar']}" if c.get("bar") else ""
                items.append(self._info(f"{sev} {c.get('track', '')}{bar}: {c.get('issue', '')}"[:80]))
        items.append(None)

        # actions
        r = routing_state
        self.routing_item.title = ("Checking Routing…" if r["status"] == "checking" else "Check Routing")
        import palette_window
        self.palette_item.title = "Hide Palette" if palette_window.visible() else "Show Palette"
        for item, symbol, action in ((self.sort_item, "folder.badge.gearshape", "sort"),
                                     (self.data_item, "checklist", "data"),
                                     (self.sound_item, "waveform.badge.magnifyingglass", "sound"),
                                     (self.export_item, "square.and.arrow.up.on.square", "export"),
                                     (self.qc_item, "checkmark.seal", "qc"),
                                     (self.routing_item, "arrow.triangle.branch", "routing"),
                                     (self.conform_item, "film", "conform"),
                                     (self.palette_item, "rectangle.on.rectangle", "palette")):
            items.append(self._decorate(item, symbol, keys.get(action)))
            if action == "routing":
                items.append(self._decorate(self.quiet_menu(info["project"]), "list.bullet"))
        items.append(None)

        # recent activity
        recent = activity.recent(5)
        if recent:
            items.append(self._info("Recent"))
            for a in recent:
                items.append(self._info(f"   {a['text']}  ·  {activity.ago(a['t'])}"))
            items.append(None)

        # settings
        if self.settings_item is None:      # built once: an item can only be in one menu
            self.settings_item = rumps.MenuItem("Settings")
            for it in (self.keys_item, self.auto_item, self.quiet_item, self.ai_item, self.log_item):
                self.settings_item.add(it)
            self._decorate(self.settings_item, "gearshape")
        self.auto_item.state = 1 if self._auto else 0
        self.quiet_item.state = 1 if quiet_routing_on() else 0
        self.ai_item.state = 1 if AI_ENABLED else 0
        items.append(self.settings_item)
        items.append(rumps.MenuItem("Quit DS//Monitor", callback=rumps.quit_application))

        self.menu.clear()
        for item in items:
            if item is None:
                self.menu.add(rumps.separator)
            else:
                self.menu.add(item)
        self._header = (info["project"], info["saved"], info["routing"], len(activity.recent(30)),
                        tuple(sorted(keys.items())), palette_window.visible(), s,
                        quiet_routing.version if quiet_routing else 0)

    @rumps.timer(2)
    def refresh(self, _):
        if not self._started:
            self._start_services()
        import activity
        import palette_window
        import shortcuts
        info = self.status_info()
        palette_window.refresh(info)
        now = (info["project"], info["saved"], info["routing"], len(activity.recent(30)),
               tuple(sorted(shortcuts.load().items())), palette_window.visible(), state["status"],
               quiet_routing.version if quiet_routing else 0)
        if now != self._header or state.get("checks") or routing_state["version"] != self._routing_version:
            self._last_status = state["status"]
            self._routing_version = routing_state["version"]
            self.update_menu()
            if routing_state["alert"] and routing_state["status"] in ("ok", "issues", "error"):
                self.show_routing_result()


def run_menubar():
    app = DSMonitorApp()
    # Start poll loop in background thread (no Full Disk Access permission needed)
    start_midi_listener()
    t = threading.Thread(target=poll_loop, daemon=True)
    t.start()
    log(f"DS//Monitor started — watching {WATCH_DIR}"); print(f"DS//Monitor started — watching {WATCH_DIR}")
    if not ANTHROPIC_API_KEY:
        print("⚠ No ANTHROPIC_API_KEY — running in test mode")
    app.run()



if __name__ == "__main__":
    if HAS_RUMPS:
        run_menubar()
    else:
        print("Install rumps for menu bar: pip3 install rumps")
        print("Falling back to browser mode...")
        # fallback
