import window_focus


def test_selects_backend_windows(monkeypatch):
    monkeypatch.setattr(window_focus.platform_id, "is_linux", lambda: False)
    assert window_focus._select().__class__.__name__ == "WindowsFocus"


def test_x11_active_process_parses_comm(monkeypatch):
    import focus_x11
    monkeypatch.setattr(focus_x11.subprocess, "check_output",
                        lambda *a, **k: b"1234\n")
    monkeypatch.setattr(focus_x11.os.path, "exists", lambda p: True)
    monkeypatch.setattr(focus_x11, "_read", lambda p: "gedit\n")
    assert focus_x11.X11Focus().active_process() == "gedit"


def _stub_x11_destination(monkeypatch, *, exe="gedit", titles=("Notes",),
                         windows=(b"100\n",), pid=b"55\n", self_pid=999,
                         fail=False):
    import focus_x11
    titles = iter(titles)
    windows = iter(windows)

    def check_output(argv, timeout=None):
        if fail:
            raise OSError("xdotool failed")
        cmd = argv[1]
        if cmd == "getactivewindow":
            return next(windows)
        if cmd == "getwindowpid":
            assert argv[2] == "100"
            return pid
        if cmd == "getwindowname":
            assert argv[2] == "100"
            return next(titles).encode()
        raise AssertionError(argv)

    def read(path):
        if path.endswith("/comm"):
            return exe + "\n"
        if path.endswith("/stat"):
            # comm contains ')' so the parser must use the final delimiter.
            return "55 (ge)dit) S " + " ".join(["0"] * 18) + " 4242\n"
        raise AssertionError(path)

    monkeypatch.setattr(focus_x11.subprocess, "check_output", check_output)
    monkeypatch.setattr(focus_x11.os, "getpid", lambda: self_pid)
    monkeypatch.setattr(focus_x11, "_read", read)
    return focus_x11.X11Focus()


def test_x11_non_browser_title_changes_keep_the_same_destination(monkeypatch):
    focus = _stub_x11_destination(
        monkeypatch, titles=("Notes", "Notes *"), windows=(b"100\n",) * 4)
    first = focus.destination()
    second = focus.destination()
    assert first == second
    assert first.exe == "gedit" and first.started == 4242
    assert first.tab_title == "" and second.title == "Notes *"


def test_x11_browser_tab_change_is_a_different_destination(monkeypatch):
    focus = _stub_x11_destination(
        monkeypatch, exe="firefox",
        titles=("Inbox - Mozilla Firefox", "Other - Mozilla Firefox"),
        windows=(b"100\n",) * 4)
    first, second = focus.destination(), focus.destination()
    assert first != second
    assert first.tab_title == "Inbox - Mozilla Firefox"
    assert second.tab_title == "Other - Mozilla Firefox"


def test_x11_destination_fails_closed(monkeypatch):
    import focus_x11
    assert _stub_x11_destination(
        monkeypatch, titles=("ROAR Settings",), windows=(b"100\n",) * 2).destination() is None
    assert _stub_x11_destination(
        monkeypatch, self_pid=55, windows=(b"100\n",)).destination() is None
    assert _stub_x11_destination(
        monkeypatch, exe="firefox", titles=("",), windows=(b"100\n",) * 2).destination() is None
    assert _stub_x11_destination(
        monkeypatch, windows=(b"100\n", b"200\n")).destination() is None
    assert _stub_x11_destination(monkeypatch, fail=True).destination() is None
    assert focus_x11._browser("firefox") and not focus_x11._browser("gedit")


def test_focus_guard_detects_change(monkeypatch):
    seq = iter([111, 222])
    class Fake:
        def current_id(self): return next(seq)
        def active_process(self): return ""
        def active_title(self): return ""
    monkeypatch.setattr(window_focus, "_BACKEND", Fake())
    a = window_focus.current_id(); b = window_focus.current_id()
    assert a != b
