"""Choose a Linux tray backend before pystray's import-time selector runs.

pystray 0.19.5 tries AppIndicator, then GTK, then X11, but it only catches
ImportError. ``gi.require_version`` raises ValueError when a typelib is
missing (``Namespace DBus not available``). Both the AppIndicator and GTK
backends import ``pystray._util.notify_dbus``, which requires that namespace,
so the ValueError kills the process before X11 or any other fallback is tried.
Fedora AppImages hit this when the bundle ships AppIndicator typelibs and omits
DBus-1.0.typelib.

The order here is StatusNotifier (AppIndicator3, then AyatanaAppIndicator3),
GTK StatusIcon, then the X11 tray. If none of those import, a headless icon
keeps dictation running without a tray.
"""
import os
import sys
import threading

import platform_id

_GI_STACK = (
    ("Gtk", "3.0"),
    ("GLib", "2.0"),
    ("GObject", "2.0"),
    ("Gio", "2.0"),
    ("DBus", "1.0"),
)
_LINUX_ORDER = ("appindicator", "gtk", "xorg")

_selected = None
_message = ""


class HeadlessIcon:
    """Tray stand-in that keeps the app loop alive when no backend imports."""

    HAS_NOTIFICATION = False
    HAS_MENU = False

    def __init__(self, name, icon=None, title=None, menu=None, **kwargs):
        self.name = name
        self._icon = icon
        self.title = title or ""
        self.menu = menu
        self.visible = False
        self._stopped = threading.Event()

    @property
    def icon(self):
        return self._icon

    @icon.setter
    def icon(self, value):
        self._icon = value

    def update_menu(self):
        return None

    def notify(self, message, title=None):
        return None

    def remove_notification(self):
        return None

    def stop(self):
        self._stopped.set()

    def run(self, setup=None):
        if setup is not None:
            setup(self)
        self._stopped.wait()


def selected_backend():
    """Backend chosen for this process, or None when selection did not run."""
    return _selected


def startup_message():
    """One line for the ROAR log. Empty when this is not a Linux tray start."""
    return _message


def import_pystray():
    """Import pystray, or a headless stand-in when every Linux backend fails.

    A pystray module already in ``sys.modules`` is returned as-is so tests can
    stub the tray before importing the app.
    """
    existing = sys.modules.get("pystray")
    if existing is not None:
        return existing
    if not platform_id.is_linux():
        import pystray
        return pystray

    backend = _choose_linux_backend()
    if backend is None:
        return _activate_headless(
            "no StatusNotifier, GTK, or X11 tray is available")
    try:
        module = _load_backend(backend)
    except ModuleNotFoundError as exc:
        # The pystray distribution itself is missing. A missing backend
        # module (pystray._xorg, Xlib, ...) still falls back.
        if exc.name == "pystray":
            raise
        return _activate_headless(str(exc))
    except Exception as exc:
        # ValueError from a missing GI namespace, ImportError from pystray's
        # selector, and X display errors must not kill app.py.
        if isinstance(exc, ValueError) and not _missing_gi_namespace(exc):
            raise
        return _activate_headless(str(exc))
    _remember(backend, f"tray backend: {backend}")
    return module


def _choose_linux_backend():
    requested = os.environ.get("PYSTRAY_BACKEND")
    order = []
    if requested and requested not in order:
        order.append(requested)
    for name in _LINUX_ORDER:
        if name not in order:
            order.append(name)
    for name in order:
        if name == "dummy":
            continue
        if _backend_available(name):
            return name
    return None


def _backend_available(name):
    try:
        if name == "appindicator":
            return _appindicator_available()
        if name == "gtk":
            return _gtk_available()
        if name == "xorg":
            return _xorg_available()
    except Exception:
        return False
    return False


def _gi_stack_ready():
    import gi
    repository = __import__("gi.repository", fromlist=["Gtk"])
    for namespace, version in _GI_STACK:
        gi.require_version(namespace, version)
        getattr(repository, namespace)
    return bool(repository.Gtk.init_check()[0])


def _appindicator_available():
    if not _gi_stack_ready():
        return False
    import gi
    repository = __import__("gi.repository", fromlist=["AppIndicator3"])
    try:
        gi.require_version("AppIndicator3", "0.1")
        getattr(repository, "AppIndicator3")
    except ValueError:
        gi.require_version("AyatanaAppIndicator3", "0.1")
        getattr(repository, "AyatanaAppIndicator3")
    return True


def _gtk_available():
    return _gi_stack_ready()


def _xorg_available():
    if not os.environ.get("DISPLAY"):
        return False
    import Xlib.display
    display = Xlib.display.Display()
    display.close()
    return True


def _missing_gi_namespace(exc):
    text = str(exc)
    return "Namespace" in text and "not available" in text


def _load_backend(backend):
    os.environ["PYSTRAY_BACKEND"] = backend
    _drop_pystray_modules()
    import pystray
    return pystray


def _activate_headless(reason):
    module = _load_backend("dummy")
    module.Icon = HeadlessIcon
    detail = " ".join(str(reason).split())
    _remember(
        "headless",
        "tray backend: headless. "
        f"{detail}. Dictation continues without a tray icon.",
    )
    return module


def _remember(backend, message):
    global _selected, _message
    _selected = backend
    _message = message
    print(f"ROAR: {message}", flush=True)


def _drop_pystray_modules():
    for name in list(sys.modules):
        if name == "pystray" or name.startswith("pystray."):
            del sys.modules[name]
