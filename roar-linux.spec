# PyInstaller spec for the Linux AppImage build.
# Build through linux/build_appimage.sh so output paths and verification remain
# isolated from the Windows roar.spec build.
import os

from PyInstaller.utils.hooks import collect_all


# pystray requires the DBus-1.0 typelib via gi.require_version without importing
# gi.repository.DBus, so PyInstaller's GI hooks never see it. Fedora then dies
# in app.py with "Namespace DBus not available". Collect that typelib, the
# StatusNotifier typelibs (legacy AppIndicator3 and Ayatana), and their
# dependencies explicitly. Missing namespaces are skipped so an Ubuntu builder
# without Ayatana still produces an AppImage.
_TRAY_GI = (
    ("Gtk", "3.0"),
    ("Gdk", "3.0"),
    ("Gio", "2.0"),
    ("GLib", "2.0"),
    ("GObject", "2.0"),
    ("DBus", "1.0"),
    ("AppIndicator3", "0.1"),
    ("AyatanaAppIndicator3", "0.1"),
)


def _collect_tray_gi(datas, binaries, hiddenimports):
    for name, _version in _TRAY_GI:
        hiddenimports.append("gi.repository." + name)
    try:
        from PyInstaller.utils.hooks.gi import GiModuleInfo
    except Exception:
        return

    seen = set()

    def collect(name, version):
        key = (name, version)
        if key in seen:
            return
        seen.add(key)
        try:
            info = GiModuleInfo(name, version)
            if not info.available:
                return
            extra_binaries, extra_datas, extra_hidden = info.collect_typelib_data()
        except Exception:
            return
        binaries.extend(extra_binaries)
        datas.extend(extra_datas)
        hiddenimports.extend(extra_hidden)
        hiddenimports.append("gi.repository." + name)
        for dep in info.dependencies or []:
            if "-" not in dep:
                continue
            dep_name, dep_version = dep.rsplit("-", 1)
            collect(dep_name, dep_version)

    for name, version in _TRAY_GI:
        collect(name, version)


def _collect_x11_tray(hiddenimports):
    # python-xlib is the X11 tray fallback. Importing pystray._xorg opens a
    # display, so the module itself is added from source after Analysis.
    fallback = [
        "Xlib",
        "Xlib.display",
        "Xlib.threaded",
        "Xlib.XK",
        "Xlib.X",
        "Xlib.Xutil",
        "Xlib.error",
    ]
    try:
        from PyInstaller.utils.hooks import collect_submodules
        hiddenimports.extend(collect_submodules("Xlib"))
    except Exception:
        hiddenimports.extend(fallback)


def _bundle_pystray_sources(pure):
    """Add pystray backends that Analysis does not import.

    find_spec('pystray._xorg') would execute pystray/__init__.py and connect
    to X. Locate the package from the top-level spec, which does not run it.
    """
    try:
        import importlib.util
        package = importlib.util.find_spec("pystray")
    except Exception:
        return
    if package is None or not package.origin:
        return
    directory = os.path.dirname(package.origin)
    present = set()
    for entry in pure:
        if entry:
            present.add(entry[0])
    for module_name, filename in (
        ("pystray._appindicator", "_appindicator.py"),
        ("pystray._gtk", "_gtk.py"),
        ("pystray._xorg", "_xorg.py"),
        ("pystray._dummy", "_dummy.py"),
        ("pystray._util", os.path.join("_util", "__init__.py")),
        ("pystray._util.gtk", os.path.join("_util", "gtk.py")),
        ("pystray._util.notify_dbus", os.path.join("_util", "notify_dbus.py")),
    ):
        path = os.path.join(directory, filename)
        if module_name in present or not os.path.isfile(path):
            continue
        pure.append((module_name, path, "PYMODULE"))
        present.add(module_name)


datas, binaries, hiddenimports = [], [], []
for pkg in (
    "faster_whisper",
    "ctranslate2",
    "av",
    "onnxruntime",
    "webview",
):
    package_datas, package_binaries, package_hiddenimports = collect_all(pkg)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

hiddenimports += [
    "webview.platforms.gtk",
    "gi",
    "pynput.keyboard._xorg",
    "pynput.mouse._xorg",
]
_collect_tray_gi(datas, binaries, hiddenimports)
_collect_x11_tray(hiddenimports)

datas += [
    ("settings.html", "."),
    ("transcript.html", "."),
    ("fob.png", "."),
    ("assets", "assets"),
    ("licenses", "licenses"),
    ("THIRD_PARTY_NOTICES.md", "."),
    ("tts/worker.py", "tts"),
    ("tts/assets/kokoro-model-manifest.json", "tts/assets"),
]

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=[
        "pytest",
        "uiautomation",
        "comtypes",
        "PyAudioWPatch",
        "backends.onnx_directml_spike",
        "whispercpp_assets",
        "backends.whispercpp_vulkan",
    ],
    noarchive=False,
)
_bundle_pystray_sources(a.pure)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ROAR-linux",
    console=False,
    upx=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ROAR-linux",
)
