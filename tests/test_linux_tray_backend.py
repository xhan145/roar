"""The tray import must survive a missing DBus GI namespace.

pystray's Linux selector only catches ImportError. gi.require_version raises
ValueError, which used to abort app.py before any window on Fedora.
"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_tray_import_does_not_raise_when_dbus_namespace_missing():
    script = textwrap.dedent(
        r'''
        import os
        import sys

        os.environ.pop("PYSTRAY_BACKEND", None)
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)

        # X11 is unavailable in this process. The only successful path is the
        # headless fallback, which must not raise ValueError.
        sys.modules["Xlib"] = None

        def install_fake_gi():
            import types
            gi = types.ModuleType("gi")
            repository = types.ModuleType("gi.repository")

            def require_version(namespace, version):
                if namespace == "DBus":
                    raise ValueError("Namespace DBus not available")
                allowed = {
                    "Gtk": "3.0",
                    "Gdk": "3.0",
                    "GLib": "2.0",
                    "GObject": "2.0",
                    "Gio": "2.0",
                    "AppIndicator3": "0.1",
                    "AyatanaAppIndicator3": "0.1",
                }
                if allowed.get(namespace) != version:
                    raise ValueError("Namespace %s not available" % namespace)

            gi.require_version = require_version
            gi.repository = repository

            class Gtk:
                @staticmethod
                def init_check():
                    return (True,)

            repository.Gtk = Gtk
            repository.Gdk = object()
            repository.GLib = object()
            repository.GObject = object()
            repository.Gio = object()
            repository.AppIndicator3 = object()
            repository.AyatanaAppIndicator3 = object()
            sys.modules["gi"] = gi
            sys.modules["gi.repository"] = repository

        def drop_pystray():
            for name in list(sys.modules):
                if name == "pystray" or name.startswith("pystray."):
                    del sys.modules[name]

        install_fake_gi()
        try:
            import pystray
        except ValueError as exc:
            message = str(exc)
        else:
            raise SystemExit("naive pystray import did not raise ValueError")
        if "Namespace DBus not available" not in message:
            raise SystemExit("unexpected pystray error: %s" % message)

        drop_pystray()
        install_fake_gi()
        import tray_compat
        module = tray_compat.import_pystray()

        def setup(icon):
            icon.visible = True
            icon.notify("still running")
            icon.update_menu()
            icon.icon = icon.icon
            icon.stop()

        icon = module.Icon("ROAR", None, "ROAR", menu=module.Menu())
        icon.run(setup=setup)
        assert tray_compat.selected_backend() == "headless"
        assert tray_compat.startup_message().startswith("tray backend: headless")
        print("TRAY_IMPORT_OK")
        '''
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("PYSTRAY_BACKEND", None)
    env.pop("DISPLAY", None)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "TRAY_IMPORT_OK" in result.stdout
    assert "Traceback" not in result.stderr
    assert "ValueError" not in result.stderr
