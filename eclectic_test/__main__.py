"""Eclectic test bench. Run from the ds-monitor folder, with Eclectic open:

    python3 -m eclectic_test stems            # in a NEW, EMPTY project (adds test tracks)
    python3 -m eclectic_test stems --realtime # also compare one realtime export
    python3 -m eclectic_test cpr "/path/Orchestral_v17.cpr"   # opens a COPY in Eclectic

Results go to ~/Documents/Eclectic Test Bench/<date time>/report.md (and report.json),
with the exported files beside it. Nothing in the project is saved.
"""

import argparse
import sys
import time
from pathlib import Path

from surface.eclectic import Client, EclecticError

from . import bench, cpr_import


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m eclectic_test", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["stems", "cpr"])
    p.add_argument("cpr", nargs="?", help="the .cpr to test opening (cpr only)")
    p.add_argument("--out", type=Path, default=Path.home() / "Documents" / "Eclectic Test Bench")
    p.add_argument("--force", action="store_true", help="run stems in a project that already has tracks")
    p.add_argument("--realtime", action="store_true", help="also run one realtime export (takes ~10 s)")
    p.add_argument("--port", type=int, default=17525)
    a = p.parse_args(argv)

    out = a.out / time.strftime("%Y-%m-%d %H.%M.%S")
    client = Client(port=a.port, timeout=120)
    try:
        info = client.call("get_app_info") or {}
    except EclecticError as e:
        print(f"Eclectic isn't answering: {e}. Open Eclectic first.")
        return 2
    version = info.get("version", "?")
    print(f"Eclectic {version}")
    try:
        if a.what == "stems":
            b = bench.Bench(client.call, out, realtime=a.realtime)
            results = b.run(force=a.force)
            header = f"Eclectic stem bench · {version} · {time.strftime('%Y-%m-%d %H:%M')}"
            footer = "\nThe test tracks stay in the open project: close it without saving.\n"
        else:
            if not a.cpr:
                p.error("give the .cpr to open")
            results = cpr_import.run(client.call, Path(a.cpr).expanduser(), out)
            header = f"Eclectic Cubase import · {Path(a.cpr).name} · {version} · {time.strftime('%Y-%m-%d %H:%M')}"
            footer = "\nThe copy is open in Eclectic: close it without saving.\n"
    except (EclecticError, RuntimeError) as e:
        print(f"Stopped: {e}")
        return 1
    text = bench.report(results, out, header)
    print("\n" + text + footer + f"Report: {out / 'report.md'}")
    return 1 if any(r["status"] == "fail" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
