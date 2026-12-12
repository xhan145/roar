"""One running ROAR per user. Windows: named mutex. Linux: flock pidfile.
The held handle lives for the process lifetime (module-global)."""
import os

import platform_id

_HANDLE = None  # keep the mutex/file handle alive for the whole process


def _lock_path():
    base = os.environ.get("XDG_RUNTIME_DIR") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "share"), "ROAR")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "roar.lock")


def _acquire_linux(fresh=False):
    import fcntl
    global _HANDLE
    fh = open(_lock_path(), "w")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return False
    if not fresh:
        _HANDLE = fh
        fh.write(str(os.getpid()))
        fh.flush()
    return True


def _acquire_windows(name="Global\\ROARSingleton"):
    import ctypes
    from ctypes import wintypes as wt
    global _HANDLE
    ERROR_ALREADY_EXISTS = 183
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    kernel.CreateMutexW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    h = kernel.CreateMutexW(None, False, name)
    if not h:
        return False
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(h)
        return False
    _HANDLE = h
    return True


def acquire() -> bool:
    if platform_id.is_linux():
        return _acquire_linux()
    return _acquire_windows()
