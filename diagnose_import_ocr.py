"""Can DS Monitor read Cubase's "Import Options" track list from the screen? A test for a
"Select in Cubase" button. Read-only: it takes pictures of that one window and reads the text
in them with Apple's Vision framework. It never clicks, types or presses anything.

Run in Terminal, then use the dialog yourself while it watches:
    python3 ~/ds-monitor/diagnose_import_ocr.py
It saves a picture and the text read each time the dialog changes, in
~/Desktop/import_dialog_test/. Terminal needs Privacy & Security › Screen & System Audio
Recording.

    python3 diagnose_import_ocr.py --image some.png     read one picture instead
"""
import argparse
import hashlib
import sys
import time
from pathlib import Path

import Quartz

from import_select import DIALOG, capture, find_dialog, lines, read_image

SECONDS = 120
OUT = Path.home() / "Desktop" / "import_dialog_test"


def describe(found, width, height) -> str:
    out = [f"{width} x {height} px, {len(found)} pieces of text",
           "y      x      conf  text   (one screen row per block)"]
    for row in lines(found):
        out.append("")
        out += [f"{y:<6} {x:<6} {conf:.2f}  {text}" for text, conf, (x, y, _, _) in row]
    return "\n".join(out) + "\n"


def watch(seconds: int) -> int:
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        print("Terminal can't record the screen yet. Turn it on in System Settings › Privacy & "
              "Security › Screen & System Audio Recording, quit and reopen Terminal, run again.")
        return 1
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("frame_*"):
        old.unlink()
    print(f"Watching for {seconds} s. Open File › Import › Tracks from Project, pick a cue, then:\n"
          "  1. type a track name in the search box and select that track\n"
          "  2. search for a second track and select it too\n"
          "  3. clear the search box and scroll to see whether both are still selected\n"
          "  4. Cancel the dialog if you don't want to import. (Ctrl-C stops the test early.)\n")
    bounds_shown, last, n = False, None, 0
    shot = OUT / "latest.png"
    end = time.time() + seconds
    try:
        while time.time() < end:
            time.sleep(0.7)
            win = find_dialog(Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or [])
            if win is None or not capture(win["kCGWindowNumber"], shot):
                continue
            digest = hashlib.sha1(shot.read_bytes()).hexdigest()
            if digest == last:
                continue
            last, n = digest, n + 1
            frame = OUT / f"frame_{n:02}.png"
            shot.rename(frame)
            started = time.time()
            found, width, height = read_image(frame)
            took = time.time() - started
            text = describe(found, width, height)
            if not bounds_shown:
                b = win["kCGWindowBounds"]
                text = f"window on screen: {dict(b)}\n" + text
                bounds_shown = True
            frame.with_suffix(".txt").write_text(text, encoding="utf-8")
            print(f"{frame.name}: read {len(found)} pieces of text in {took:.1f} s")
    except KeyboardInterrupt:
        pass
    shot.unlink(missing_ok=True)
    if not n:
        print(f'Never saw a "{DIALOG}" window.')
        return 1
    print(f"\nDone: {n} pictures in {OUT}")
    return 0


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
