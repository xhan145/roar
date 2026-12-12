"""X11 active-window queries via xdotool. Verified on Ubuntu 24.04 / Xorg."""
import os
import subprocess

from session_guard import Destination


# /proc comm is at most 15 characters. Names here are the values Linux
# actually publishes, including truncations of longer browser executables.
_BROWSERS = frozenset({
    "firefox", "firefox-esr", "chrome", "google-chrome", "chromium",
    "chromium-browse", "brave", "brave-browser", "microsoft-edge",
    "microsoft-edg", "opera", "vivaldi", "vivaldi-bin", "waterfox",
    "librewolf", "zen", "zen-browser",
})
_ROAR_TITLES = frozenset({"ROAR Settings", "ROAR Live Transcript"})


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _browser(exe):
    return exe in _BROWSERS


class X11Focus:
    def destination(self):
        """Identity of the focused window. Browser tab titles are compared;
        other window titles are not, so a dirty-file rename is not a new target.
        """
        window = self.current_id()
        if not window:
            return None
        try:
            pid = int(subprocess.check_output(
                ["xdotool", "getwindowpid", window], timeout=0.35))
            if pid <= 0 or pid == os.getpid():
                return None
            # Field 22 of proc stat is the process start time. The comm field
            # can contain spaces or parentheses, so parse past its final ')'.
            started = int(_read(f"/proc/{pid}/stat").rsplit(")", 1)[1].split()[19])
            exe = _read(f"/proc/{pid}/comm").strip().lower()
            title = subprocess.check_output(
                ["xdotool", "getwindowname", str(window)], timeout=0.35).decode(
                    "utf-8", "replace").strip()
        except Exception:
            return None
        if self.current_id() != window or title in _ROAR_TITLES:
            return None
        if _browser(exe):
            if not (0 < len(title) <= 1023):
                return None
            tab = title
        else:
            tab = ""
        return Destination(window, window, pid, started, exe, title, tab)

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
