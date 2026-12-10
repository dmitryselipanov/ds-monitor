"""Keep Cubase in front for the screen tools (Select in Cubase, Sort into Folders, Fix Outputs).

Focus slips away without Dmitry doing anything (a notification, DS Monitor's own panel after
a click), and the tools used to stop then ("Cubase is no longer in front"). Now they bring
Cubase back and go on, a few times per run; moving the mouse still stops them at once.
"""

import subprocess
import time

TRIES = 5            # times per run Cubase is brought back before the run stops


def front_pid():
    """The app owning the frontmost normal window, asked of the window server (NSWorkspace's
    answer goes stale off the main thread)."""
    import Quartz
    for w in Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") == 0:
            return w.get("kCGWindowOwnerPID")
    return None


def _wait_front(pid, seconds, front=front_pid) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if front() == pid:
            return True
        time.sleep(0.025)
    return front() == pid


def bring_to_front(pid, front=front_pid, activate=None, system_events=None) -> bool:
    """Bring app `pid` to the front: asking macOS (NSRunningApplication), else, as newer macOS
    may refuse that to a background app, through System Events (DS Monitor's Accessibility /
    Automation permission). True once it is in front."""
    if front() == pid:
        return True
    try:
        (activate or _activate)(pid)
    except Exception:
        pass
    if _wait_front(pid, 0.8, front):
        return True
    try:
        (system_events or _system_events)(pid)
    except Exception:
        pass
    return _wait_front(pid, 1.2, front)


def _activate(pid):
    import AppKit
    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)


def _system_events(pid):
    subprocess.run(["/usr/bin/osascript", "-e",
                    'tell application "System Events" to set frontmost of '
                    f'(first process whose unix id is {int(pid)}) to true'],
                   capture_output=True, timeout=5)


def keep_front(tool, pid, stop, front=front_pid, bring=bring_to_front):
    """For a tool's guard(): nothing if `pid` is in front; else bring it back (counted on
    tool.refocused, TRIES per run) or raise stop(why)."""
    if front() == pid:
        return
    done = getattr(tool, "refocused", 0)
    if done < TRIES and bring(pid):
        tool.refocused = done + 1
        return
    raise stop("Stopped because Cubase is no longer in front and couldn't be brought back"
               if done < TRIES else
               f"Stopped because Cubase kept leaving the front ({TRIES} times brought back)")
