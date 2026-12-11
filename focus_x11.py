"""X11 active-window queries via xdotool. Verified on Ubuntu 24.04 / Xorg."""
import os
import subprocess

from session_guard import Destination


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


class X11Focus:
    def destination(self):
        window = self.current_id()
        if not window:
            return None
        pid = int(subprocess.check_output(
            ["xdotool", "getwindowpid", window], timeout=0.35))
        if pid == os.getpid():
            return None
        # Field 22 of proc stat is the process start time. The comm field
        # can contain spaces or parentheses, so parse past its final ')'.
        started = int(_read(f"/proc/{pid}/stat").rsplit(")", 1)[1].split()[19])
        exe = _read(f"/proc/{pid}/comm").strip().lower()
        title = self.active_title()
        if self.current_id() != window or title in {"ROAR Settings", "ROAR Live Transcript"}:
            return None
        return Destination(window, window, pid, started, exe, title, title)

    def current_id(self):
        try:
            return subprocess.check_output(
                ["xdotool", "getactivewindow"], timeout=0.35).decode().strip()
        except Exception:
            return ""

    def active_process(self):
        """Lowercased exe basename (via /proc/<pid>/comm), or '' on failure."""
        try:
            pid = subprocess.check_output(
                ["xdotool", "getactivewindow", "getwindowpid"]).decode().strip()
        except Exception:
            return ""
        comm = f"/proc/{pid}/comm"
        if not os.path.exists(comm):
            return ""
        try:
            return _read(comm).strip().lower()
        except Exception:
            return ""

    def active_title(self):
        """Window title of the focused window, or '' on failure."""
        try:
            return subprocess.check_output(
                ["xdotool", "getactivewindow", "getwindowname"], timeout=0.35).decode(
                    "utf-8", "replace").strip()
        except Exception:
            return ""
