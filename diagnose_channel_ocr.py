"""What DS Monitor can see of Cubase's Channel Settings window and its output routing list,
for fixing outputs from Check Routing. Read-only: it takes pictures of Cubase's windows and
reads the text in them with Apple's Vision framework. It never clicks, types or presses anything.

Run in Terminal, then do this in Cubase while it watches (2 minutes):
    python3 ~/ds-monitor/diagnose_channel_ocr.py
  1. select a track and open its Channel Settings (⌥E)
  2. click the output routing field at the top of that window, so the routing list opens
  3. type a few letters in the list's search box (e.g. 12m) and wait a second
  4. press Esc (or click away) to close the list without changing anything, then close the window
It saves, for every Cubase window other than the project window, a picture and the text read
each time it changes, plus every window's name, layer and position, in
~/Desktop/channel_settings_test/. Terminal needs Privacy & Security › Screen & System Audio
Recording (it has it from the Import Options test).

    python3 diagnose_channel_ocr.py --image some.png     read one picture instead
"""
import argparse
import hashlib
import re
import sys
import time
from pathlib import Path

import Quartz

from diagnose_import_ocr import describe
from import_select import capture, read_image

SECONDS = 120
OUT = Path.home() / "Desktop" / "channel_settings_test"
PROJECT = "Cubase Pro Project"


def cubase_windows():
    return [w for w in Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
        if str(w.get("kCGWindowOwnerName", "")).startswith("Cubase")]


def summary(w) -> str:
    b = w.get("kCGWindowBounds", {})
    return (f'#{w["kCGWindowNumber"]} layer {w.get("kCGWindowLayer")} '
            f'"{w.get("kCGWindowName", "")}" at {int(b.get("X", 0))},{int(b.get("Y", 0))} '
            f'{int(b.get("Width", 0))}x{int(b.get("Height", 0))}')


def watch(seconds: int) -> int:
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        print("Terminal can't record the screen yet. Turn it on in System Settings › Privacy & "
              "Security › Screen & System Audio Recording, quit and reopen Terminal, run again.")
        return 1
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*"):
        old.unlink()
    log = open(OUT / "windows.txt", "w", encoding="utf-8")
    print(f"Watching for {seconds} s. In Cubase:\n"
          "  1. select a track, open its Channel Settings (⌥E)\n"
          "  2. click the output routing field at the top so the list opens\n"
          "  3. type a few letters in its search box (e.g. 12m), wait a second\n"
          "  4. Esc / click away to close the list unchanged, then close the window\n"
          "(Ctrl-C stops early.)\n")
    seen, last_list, n = {}, None, 0
    end = time.time() + seconds
    try:
        while time.time() < end:
            time.sleep(0.6)
            wins = cubase_windows()
            listing = [summary(w) for w in wins]
            if listing != last_list:
                log.write(time.strftime("%H:%M:%S ") + "\n  ".join([""] + listing) + "\n")
                log.flush()
                last_list = listing
            for w in wins:
                b = w.get("kCGWindowBounds", {})
                if str(w.get("kCGWindowName", "")).startswith(PROJECT) or b.get("Width", 0) < 40:
                    continue
                shot = OUT / "latest.png"
                if not capture(w["kCGWindowNumber"], shot):
                    continue
                digest = hashlib.sha1(shot.read_bytes()).hexdigest()
                if seen.get(w["kCGWindowNumber"]) == digest:
                    continue
                seen[w["kCGWindowNumber"]] = digest
                n += 1
                tag = re.sub(r"[^\w-]+", "_", str(w.get("kCGWindowName", "")) or "untitled")[:40]
                frame = OUT / f"frame_{n:02}_{tag}.png"
                shot.rename(frame)
                found, width, height = read_image(frame)
                frame.with_suffix(".txt").write_text(summary(w) + "\n" + describe(found, width, height),
                                                     encoding="utf-8")
                print(f"{frame.name}: {len(found)} pieces of text")
    except KeyboardInterrupt:
        pass
    log.close()
    (OUT / "latest.png").unlink(missing_ok=True)
    print(f"\nDone: {n} pictures in {OUT}" if n else "\nSaw no Cubase window besides the project.")
    return 0 if n else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--image", type=Path, help="read one picture instead of watching Cubase")
    p.add_argument("--seconds", type=int, default=SECONDS)
    args = p.parse_args(argv)
    if args.image:
        print(describe(*read_image(args.image)), end="")
        return 0
    return watch(args.seconds)


if __name__ == "__main__":
    sys.exit(main())
