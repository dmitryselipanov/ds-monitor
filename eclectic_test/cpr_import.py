"""How faithfully Eclectic opens a Cubase project: tracks and output routing.

Copies the .cpr (the original is never opened), opens the copy in Eclectic, then compares
every track's output group with what DS Monitor's own .cpr reader (cpr_routing) finds in the
file. Most template tracks are disabled, so this also answers whether disabled tracks come
across with their routing.
"""

import shutil
import time
from collections import Counter
from pathlib import Path

import cpr_routing

from .bench import norm


def run(call, cpr: Path, out: Path, log=print, wait=900) -> list[dict]:
    results = []

    def result(rid, title, status, detail, **data):
        results.append({"id": rid, "title": title, "status": status, "detail": detail, **data})
        log(f"[{status.upper():4}] {title}: {detail}")

    out.mkdir(parents=True, exist_ok=True)
    copy = out / f"import copy - {cpr.name}"
    shutil.copy2(cpr, copy)
    log(f"reading {cpr.name} with DS Monitor's parser …")
    chosen, every = cpr_routing.output_routing(copy)
    if not chosen:
        result("cpr_parse", "Read the .cpr", "fail", "DS Monitor's parser found no routed tracks")
        return results

    log("opening the copy in Eclectic (this replaces the open project) …")
    t0 = time.time()
    call("open_project", {"path": str(copy), "without_ve_pro": True})
    snap = None
    while time.time() - t0 < wait:
        try:
            snap = call("batch_get_project_snapshot", {"include_mix": True, "include_routing": True})
            if snap and snap.get("tracks"):
                break
        except Exception:
            pass
        time.sleep(2)
    if not snap or not snap.get("tracks"):
        result("open", "Open the .cpr in Eclectic", "fail", f"no tracks after {wait} s")
        return results
    secs = time.time() - t0
    tracks = snap["tracks"]
    kinds = Counter(t.get("type") for t in tracks)
    result("open", "Open the .cpr in Eclectic", "info",
           f"{len(tracks)} tracks in {secs:.0f} s (" + ", ".join(f"{n} {k}" for k, n in kinds.most_common()) + ")")

    route_name = {b["route_handle"]: b["name"] for b in call("get_buses") or []}
    by_name: dict[str, list] = {}
    for t in tracks:
        by_name.setdefault(norm(t.get("name", "")), []).append(t)

    missing, right, wrong, unrouted = [], 0, [], []
    for name, group in chosen.items():
        rows = by_name.get(norm(name))
        if not rows:
            missing.append(name)
            continue
        outs = [route_name.get((r.get("routing") or {}).get("output_handle")) for r in rows]
        if any(o and norm(o) in {norm(g) for g in every.get(name, [group])} for o in outs):
            right += 1
        elif not any(outs):
            unrouted.append(name)
        else:
            wrong.append(f"{name}: Cubase {group} → Eclectic {', '.join(o or '-' for o in outs)}")
    total = len(chosen)
    result("tracks", "Tracks routed to a group in Cubase that exist in Eclectic",
           "pass" if not missing else "fail", f"{total - len(missing)} of {total}"
           + (f"; missing e.g. {', '.join(missing[:8])}" if missing else ""), missing=missing)
    result("routing", "Same output group as in Cubase", "pass" if right == total - len(missing) else "fail",
           f"{right} of {total - len(missing)}"
           + (f"; {len(unrouted)} not routed at all" if unrouted else "")
           + (f"; e.g. {'; '.join(wrong[:5])}" if wrong else ""), wrong=wrong, unrouted=unrouted)
    return results
