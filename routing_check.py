"""The routing check of one saved cue, and the quiet check after every save.

run() is the whole check, read from the .cpr alone: Check Routing calls it directly.
QuietRouting runs it by itself after each save of a cue and keeps the result per cue, so the
list is ready when Dmitry turns to delivery (menu › Routing by Cue). While writing it shows
nothing: no window, no notification, no change in the menu bar icon, no line under Recent.
OpenCues asks for the check when a cue is opened in Cubase; the panel comes up only when
something is routed wrong (warns).

It must never get in Cubase's way: the project is only read, once per save, a while after the
last write, in a process of its own that macOS runs as background work (taskpolicy -b: the
efficiency cores, throttled disk access) and whose memory is gone when it ends. The log says
what each check cost.

    python3 routing_check.py "/path/cue.cpr" ["/path/template.cpr"]     → the result as JSON
"""

import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import cpr_routing as cr
import folder_plan
import routing_fix
import stem_check
import track_sends

STORE = cr.TEMPLATE_CACHE.with_name("quiet-routing")     # one JSON file per cue project
SETTLE_SECONDS = 10.0       # quiet time after the last write before a save is read
TIMEOUT = 300
TASKPOLICY = "/usr/sbin/taskpolicy"
VERSION = 7                 # of the stored result: raise it when the check itself changes

# A double, Cubase's name for a new audio track, or a recording named by its date. Such tracks
# may well be leftovers, so their slips are listed under "Check these" and not ticked.
RAW_TAKE = re.compile(r"\(D\)|^Audio \d+$|_\d{6,}")
DEMO = re.compile(r"\b(demo|ref|reference|guide)\b", re.I)


def mark_unsure(issues: list[dict], tracks: list[dict]) -> list[dict]:
    """Adds "unsure" (why) to the issues of tracks that may not matter. Nothing is left out."""
    for i in issues:
        if i["kind"] == "group":
            continue
        used = [t for t in tracks if t["name"].strip() == i["track"].strip() and folder_plan.in_use(t)]
        if i["kind"] == "none":
            used = [t for t in used if t.get("stereo")] or used
        if RAW_TAKE.search(i["track"]):
            i["unsure"] = "Named like a raw take or a double"
        elif i["kind"] in ("none", "family") and DEMO.search(i["track"]):
            i["unsure"] = "Named like a demo or a reference"
        elif i["kind"] == "family" and stem_check.fam(i["groups"][0]) not in stem_check.PLAIN:
            i["unsure"] = "In the mix but in no section's stem: fine when it's exported on its own"
        elif i.get("unsure"):
            continue
        elif used and all(t.get("concealed") for t in used):
            i["unsure"] = "Hidden in the project"
    return issues


ACCEPTED = Path.home() / ".ds-monitor-routing-ok.json"      # {cue folder: [slips left as they are]}


def _slip(i: dict) -> list:
    return [i["track"], i["kind"], *i["groups"]]


def _accepted(cpr: Path) -> list:
    try:
        return json.loads(ACCEPTED.read_text()).get(str(Path(cpr).parent), [])
    except (OSError, ValueError, AttributeError):
        return []


def accept(cpr: Path, issues: list[dict]):
    """Don't Warn Again: these slips are meant to be, so opening the cue no longer shows them.
    Check Routing still lists them."""
    try:
        data = json.loads(ACCEPTED.read_text())
    except FileNotFoundError:
        data = {}
    mine = data.setdefault(str(Path(cpr).parent), [])
    mine += [s for s in map(_slip, issues) if s not in mine]
    tmp = ACCEPTED.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    tmp.replace(ACCEPTED)


def warns(r: dict) -> list[dict]:
    """The slips worth a window when the cue is opened: the certain ones that put music in the
    wrong stem or leave it out of the mix, not yet accepted. Into its own family's ALL or SUM bus
    is still the right stem, and straight to 00_2MIX or 09_ORCH DRY is in the mix (Dmitry exports
    most tracks on their own: 1m01's Dima Voc Filtered), so those are only listed."""
    fine = _accepted(r["cpr"])
    def right_stem(i):
        return i["kind"] == "family" or i["kind"] == "bus" and i["groups"][0].endswith(" SUM")
    return [i for i in r["issues"] if not i.get("unsure") and not right_stem(i) and _slip(i) not in fine]


def matters(i: dict, groups) -> bool:
    """Clicks go where they like, and a cue without band sections (13a …) has only 13_BAND ALL."""
    if stem_check.CLICK.match(i["track"].strip()):
        return False
    return not (i["kind"] == "family" and i["groups"][0].startswith("13_")
                and not any(re.match(r"13[a-z]_", g) for g in groups))


def run(project: Path, template: Path) -> dict:
    """{"tracks", "issues", "every", "fixes", "every_fixes", "channels", "error", "secs"}. issues: slips on
    tracks in use; every: empty and disabled ones too; fixes: what each output should become
    (None, with "error", if that couldn't be worked out). Raises if the project can't be read."""
    t0 = time.time()
    tmpl = cr.template_records(Path(template))
    t1 = time.time()
    data = Path(project).read_bytes()
    records = cr.routing_records(data)
    read = folder_plan.read(data)
    tracks = read["tracks"]
    sends = track_sends.read_sends(data, tracks)
    history = routing_fix.cue_history(project)          # where these names go in the film's other cues
    stems = stem_check.template_stems(Path(template))
    groups_off = stem_check.group_issues(read, stem_check.group_outputs(data), stems["groups"])
    groups = list(cr.group_names(data).values())
    def listed(recs, everything):
        wrong = stem_check.track_issues(read, stems["tracks"], history, everything)
        merged = stem_check.merge(cr.project_issues(recs, tmpl), wrong + groups_off)
        merged += stem_check.send_issues(tracks, sends, wrong, everything)
        return mark_unsure([i for i in merged if matters(i, groups)], tracks)
    every = listed(records, True)
    issues = listed(folder_plan.used_records(tracks, records), False)
    out = {"tracks": len(records), "issues": issues, "every": every, "fixes": None,
           "every_fixes": None, "channels": sorted(set(groups)), "error": ""}
    try:
        out["fixes"] = routing_fix.fixes_for(issues, tmpl, groups, history)
        out["every_fixes"] = routing_fix.fixes_for(every, tmpl, groups, history)
    except Exception as e:
        out["error"] = str(e)
    out["secs"] = {"template": t1 - t0, "project": time.time() - t1}
    return out


def headline(issues: list[dict]) -> str:
    """"2 to fix, 1 to check", or "routing OK"."""
    check = sum(1 for i in issues if i.get("unsure"))
    fix = len(issues) - check
    return ", ".join([f"{fix} to fix"] * bool(fix) + [f"{check} to check"] * bool(check)) or "routing OK"


def run_apart(project: Path, template: Path, background=True) -> dict:
    """run() in a process of its own; background: at macOS's lowest priority."""
    cmd = [sys.executable, str(Path(__file__).resolve()), str(project), str(template)]
    if background and Path(TASKPOLICY).exists():
        cmd = [TASKPOLICY, "-b"] + cmd
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT)
    if p.returncode:
        raise RuntimeError((p.stderr.strip().splitlines() or [f"exit code {p.returncode}"])[-1])
    return json.loads(p.stdout)


def _stamp(path: Path) -> list:
    st = Path(path).stat()
    return [str(path), st.st_size, st.st_mtime_ns]


class QuietRouting:
    """saved(cpr) after each save; get(cpr) or cues() when the list is wanted."""

    def __init__(self, log, template, enabled=lambda: True, runner=run_apart, store: Path = STORE):
        self.log, self.template, self.enabled = log, template, enabled      # template, enabled: called
        self.runner, self.store = runner, Path(store)
        self.version = 0                     # goes up with every new result
        self._due: dict[Path, float] = {}
        self._wake = threading.Condition()
        self._one = threading.Lock()         # one project read at a time
        self._results: dict[str, dict] = {}
        for f in self.store.glob("*.json"):
            try:
                r = json.loads(f.read_text())
                self._results[r["cpr"]] = r
            except Exception:
                continue                     # checked again at the next save

    def saved(self, cpr: Path):
        with self._wake:
            self._due[Path(cpr)] = time.monotonic() + SETTLE_SECONDS      # restarts while it's written
            self._wake.notify()

    def run_forever(self):
        while True:
            with self._wake:
                while not self._due:
                    self._wake.wait()
                cpr, at = min(self._due.items(), key=lambda kv: kv[1])
                left = at - time.monotonic()
                if left > 0:
                    self._wake.wait(left)
                    continue
                del self._due[cpr]
            try:
                if self.enabled():
                    self.check(cpr)
            except Exception as e:
                self.log(f"[quiet] {cpr.name}: not checked ({e})")

    def _key(self, cpr: Path) -> list:
        return [VERSION, _stamp(cpr), _stamp(self.template())]

    def check(self, cpr: Path, background=True) -> dict | None:
        """The result for the project as saved now: the one kept, or a new check. None when it
        was saved again meanwhile (that save gets its own check)."""
        cpr = Path(cpr)
        with self._one:
            key = self._key(cpr)
            kept = self._results.get(str(cpr))
            if kept and kept["key"] == key:
                return kept
            t0 = time.time()
            r = self.runner(cpr, self.template(), background)
            if self._key(cpr) != key:
                self.log(f"[quiet] {cpr.name}: saved again while being read")
                self.saved(cpr)
                return None
            r.update(cpr=str(cpr), key=key, saved=key[1][2] / 1e9)
            self._results[str(cpr)] = r
            self._keep(r)
            self.version += 1
        cost = r.get("cost") or {}
        self.log(f"[quiet] {cpr.stem}: {headline(r['issues'])} (took {time.time() - t0:.1f}s"
                 + (f", processor {cost['cpu']:.1f}s, memory {cost['mb']:.0f} MB" if cost else "") + ")")
        return r

    def _keep(self, r: dict):
        try:
            self.store.mkdir(parents=True, exist_ok=True)
            f = self.store / (hashlib.sha1(r["cpr"].encode()).hexdigest()[:16] + ".json")
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(r, ensure_ascii=False))
            tmp.replace(f)
        except OSError as e:
            self.log(f"[quiet] couldn't keep the result: {e}")

    def current(self, r: dict) -> bool:
        """Whether a result is of the project (and template) as they are now."""
        try:
            return r["key"] == self._key(Path(r["cpr"]))
        except OSError:
            return False

    def cues(self) -> list[dict]:
        """The film last checked, one result per cue folder (its newest project), in cue order."""
        newest: dict[Path, dict] = {}
        for r in list(self._results.values()):
            p = Path(r["cpr"])
            if p.exists() and (p.parent not in newest or r["saved"] > newest[p.parent]["saved"]):
                newest[p.parent] = r
        if not newest:
            return []
        film = max(newest.items(), key=lambda kv: kv[1]["saved"])[0].parent
        order = lambda r: [int(x) if x.isdigit() else x.lower()
                           for x in re.split(r"(\d+)", Path(r["cpr"]).stem)]
        return sorted((r for d, r in newest.items() if d.parent == film), key=order)


class OpenCues:
    """Notices projects being opened in Cubase and hands each name over once: opened(name) →
    False to be asked again (not found, or being saved). names(): every project open now."""

    EVERY = 3.0
    TRIES = 20

    def __init__(self, log, names, opened, enabled=lambda: True):
        self.log, self.names, self.opened, self.enabled = log, names, opened, enabled
        self._open: set[str] = set()
        self._todo: dict[str, int] = {}

    def again(self, name):
        """The list couldn't be shown just now: hand the cue over once more, as long as it's open."""
        self._todo[name] = self.TRIES

    def tick(self):
        now = set(self.names())
        for n in now - self._open:
            self._todo[n] = self.TRIES
        self._open = now
        for n in list(self._todo):
            left = self._todo.pop(n)
            if n not in now or not self.enabled():
                continue
            try:
                if self.opened(n):
                    continue
                if left > 1:
                    self._todo[n] = left - 1
                else:
                    self.log(f"[quiet] {n}: not checked on opening (no saved file found, or still being saved)")
            except Exception as e:
                self.log(f"[quiet] {n}: not checked on opening ({e})")

    def run_forever(self):
        while True:
            try:
                self.tick()
            except Exception as e:
                self.log(f"[quiet] open projects: {e}")
            time.sleep(self.EVERY)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    result = run(Path(sys.argv[1]).expanduser(),
                 Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else folder_plan.default_template())
    import resource
    used = resource.getrusage(resource.RUSAGE_SELF)
    result["cost"] = {"cpu": used.ru_utime + used.ru_stime,
                      "mb": used.ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)}
    print(json.dumps(result, ensure_ascii=False))
