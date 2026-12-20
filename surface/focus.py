"""Which app and window are in front, so the iPad can show the page that fits.

The window server is asked for the frontmost normal window's owner (NSWorkspace goes stale off the
main thread, see front.py), and Accessibility for that app's focused window title (DS Monitor
already has the Accessibility permission). Asked about 6 times a second: each look costs well under
a millisecond and needs no notifications or run loop, so it keeps working whatever else DS Monitor
is doing. on_change(Front) is called only when app, bundle or title changes.
"""

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class Front:
    app: str = ""
    bundle: str = ""
    title: str = ""
    pid: int = 0


def _look() -> Front:
    import Quartz
    for w in Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") != 0:
            continue
        pid = int(w.get("kCGWindowOwnerPID") or 0)
        return Front(app=str(w.get("kCGWindowOwnerName") or ""), bundle=_bundle(pid),
                     title=_title(pid), pid=pid)
    return Front()


_bundles: dict[int, str] = {}


def _bundle(pid: int) -> str:
    if pid not in _bundles:
        try:
            import AppKit
            app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            _bundles[pid] = str(app.bundleIdentifier() or "") if app else ""
        except Exception:
            _bundles[pid] = ""
        if len(_bundles) > 500:
            _bundles.clear()
    return _bundles.get(pid, "")


def _title(pid: int) -> str:
    try:
        from ApplicationServices import AXUIElementCopyAttributeValue, AXUIElementCreateApplication
        app = AXUIElementCreateApplication(pid)
        err, win = AXUIElementCopyAttributeValue(app, "AXFocusedWindow", None)
        if err or win is None:
            return ""
        err, title = AXUIElementCopyAttributeValue(win, "AXTitle", None)
        return "" if err or title is None else str(title)
    except Exception:
        return ""


class Watcher:
    def __init__(self, on_change, interval=0.16, look=_look, log=lambda m: None):
        self.on_change = on_change
        self.interval = interval
        self.look = look
        self.log = log
        self.current = Front()
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="surface-focus", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def poll_once(self) -> bool:
        try:
            now = self.look()
        except Exception as e:
            self.log(f"[surface] front window: {e}")
            return False
        if (now.app, now.bundle, now.title) == (self.current.app, self.current.bundle,
                                                  self.current.title):
            return False
        self.current = now
        self.on_change(now)
        return True

    def _run(self):
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self.interval)
