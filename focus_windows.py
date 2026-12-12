"""Windows active-window queries (extracted from app.py, behavior unchanged)."""
import ctypes
from ctypes import wintypes as wt
from functools import cached_property
import os

from session_guard import Destination


_BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
             "vivaldi.exe", "opera.exe", "opera_gx.exe", "arc.exe",
             "waterfox.exe", "librewolf.exe", "zen.exe"}


class _GUIThreadInfo(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("flags", wt.DWORD),
                *((name, wt.HWND) for name in
                  ("active", "focus", "capture", "menu", "move_size", "caret")),
                ("caret_rect", wt.RECT)]


class _IdentityAPI:
    def __init__(self):
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.a = ctypes.WinDLL("advapi32", use_last_error=True)
        p = ctypes.POINTER
        for dll, name, result, args in (
            (self.u, "GetForegroundWindow", wt.HWND, []),
            (self.u, "GetWindowThreadProcessId", wt.DWORD, [wt.HWND, p(wt.DWORD)]),
            (self.u, "GetGUIThreadInfo", wt.BOOL, [wt.DWORD, p(_GUIThreadInfo)]),
            (self.u, "GetAncestor", wt.HWND, [wt.HWND, wt.UINT]),
            (self.u, "GetWindowTextW", ctypes.c_int, [wt.HWND, wt.LPWSTR, ctypes.c_int]),
            (self.k, "OpenProcess", wt.HANDLE, [wt.DWORD, wt.BOOL, wt.DWORD]),
            (self.k, "GetCurrentProcess", wt.HANDLE, []),
            (self.k, "GetProcessTimes", wt.BOOL, [wt.HANDLE, *([p(wt.FILETIME)] * 4)]),
            (self.k, "QueryFullProcessImageNameW", wt.BOOL,
             [wt.HANDLE, wt.DWORD, wt.LPWSTR, p(wt.DWORD)]),
            (self.k, "CloseHandle", wt.BOOL, [wt.HANDLE]),
            (self.a, "OpenProcessToken", wt.BOOL, [wt.HANDLE, wt.DWORD, p(wt.HANDLE)]),
            (self.a, "GetTokenInformation", wt.BOOL,
             [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD, p(wt.DWORD)]),
            (self.a, "GetSidSubAuthorityCount", p(ctypes.c_ubyte), [wt.LPVOID]),
            (self.a, "GetSidSubAuthority", p(wt.DWORD), [wt.LPVOID, wt.DWORD]),
        ):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args
        self.integrity = self.integrity_of(self.k.GetCurrentProcess())

    def integrity_of(self, process):
        token = wt.HANDLE()
        if not self.a.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
            return None
        try:
            length = wt.DWORD()
            self.a.GetTokenInformation(token, 25, None, 0, ctypes.byref(length))
            if not (0 < length.value <= 4096):
                return None
            data = ctypes.create_string_buffer(length.value)
            if not self.a.GetTokenInformation(token, 25, data, length, ctypes.byref(length)):
                return None
            sid = ctypes.cast(data, ctypes.POINTER(wt.LPVOID))[0]
            count = self.a.GetSidSubAuthorityCount(sid)[0]
            return self.a.GetSidSubAuthority(sid, count - 1)[0] if count else None
        finally:
            self.k.CloseHandle(token)

    def capture(self):
        hwnd = self.u.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wt.DWORD()
        thread = self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not thread or not pid.value or pid.value == os.getpid():
            return None
        info = _GUIThreadInfo(size=ctypes.sizeof(_GUIThreadInfo))
        if not self.u.GetGUIThreadInfo(thread, ctypes.byref(info)):
            return None
        if (info.active != hwnd or not info.focus or
                self.u.GetAncestor(info.focus, 2) != hwnd or info.flags & 0x1e):
            return None
        handle = self.k.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            times = [wt.FILETIME() for _ in range(4)]
            path = ctypes.create_unicode_buffer(32768)
            size = wt.DWORD(len(path))
            integrity = self.integrity_of(handle)
            if (integrity is None or self.integrity is None or
                    integrity > self.integrity or
                    not self.k.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)) or
                    not self.k.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))):
                return None
            exe = os.path.basename(path.value).lower()
            title = ctypes.create_unicode_buffer(1024)
            self.u.GetWindowTextW(hwnd, title, len(title))
            if (exe in {"roar.exe", "flowlocal.exe"} or
                    title.value in {"ROAR Settings", "ROAR Live Transcript"} or
                    self.u.GetForegroundWindow() != hwnd):
                return None
            if exe in _BROWSERS and not (0 < len(title.value) < len(title) - 1):
                return None
            started = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return Destination(hwnd, info.focus, pid.value, started, exe,
                               title.value, title.value if exe in _BROWSERS else "")
        finally:
            self.k.CloseHandle(handle)


class WindowsFocus:
    @cached_property
    def _identity(self):
        return _IdentityAPI()

    def destination(self):
        return self._identity.capture()

    def current_id(self):
        import ctypes.wintypes as wintypes
        u32 = ctypes.windll.user32
        u32.GetForegroundWindow.restype = wintypes.HWND
        return int(u32.GetForegroundWindow() or 0)

    def active_process(self):
        """Lowercased exe basename of the focused window, or '' on failure."""
        try:
            import os as _os
            import ctypes.wintypes as wintypes
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            # explicit signatures: default ctypes int types truncate 64-bit
            # handles/pointers on Win64
            u32.GetForegroundWindow.restype = wintypes.HWND
            u32.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [
                wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD)]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            hwnd = u32.GetForegroundWindow()
            pid = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = k32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFO
            if not h:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(260)
                size = wintypes.DWORD(260)
                k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
                return _os.path.basename(buf.value).lower()
            finally:
                k32.CloseHandle(h)
        except Exception:
            return ""

    def active_title(self):
        """Window title of the focused window, or '' on failure."""
        try:
            import ctypes.wintypes as wintypes
            u32 = ctypes.windll.user32
            u32.GetForegroundWindow.restype = wintypes.HWND
            u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            u32.GetWindowTextLengthW.restype = ctypes.c_int
            u32.GetWindowTextW.argtypes = [
                wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u32.GetWindowTextW.restype = ctypes.c_int
            hwnd = u32.GetForegroundWindow()
            if not hwnd:
                return ""
            length = u32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            u32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value
        except Exception:
            return ""
