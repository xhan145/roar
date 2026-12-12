# tests/test_inject_x11.py
import sys, types
import pytest

from session_guard import Delivery

def _stub_pynput(monkeypatch, recorder):
    kb = types.ModuleType("pynput.keyboard")
    class Key:
        ctrl = "CTRL"
        backspace = "backspace"
    class Controller:
        def type(self, t): recorder.append(("type", t))
        def press(self, k): recorder.append(("press", k))
        def release(self, k): recorder.append(("release", k))
    kb.Key = Key; kb.Controller = Controller
    root = types.ModuleType("pynput"); root.keyboard = kb
    monkeypatch.setitem(sys.modules, "pynput", root)
    monkeypatch.setitem(sys.modules, "pynput.keyboard", kb)

def test_pynput_type(monkeypatch):
    rec = []
    _stub_pynput(monkeypatch, rec)
    import importlib, inject_x11; importlib.reload(inject_x11)
    inject_x11.X11Injector("pynput").type_text("héllo")
    assert ("type", "héllo") in rec

def test_xdotool_type(monkeypatch):
    calls = {}
    import inject_x11
    monkeypatch.setattr(inject_x11.subprocess, "run",
                        lambda *a, **k: calls.setdefault("argv", a[0]))
    inject_x11.X11Injector("xdotool").type_text("hi")
    assert calls["argv"][:3] == ["xdotool", "type", "--clearmodifiers"]


def _injector(monkeypatch, rec):
    import importlib
    import inject_x11
    _stub_pynput(monkeypatch, rec)
    return importlib.reload(inject_x11)


def test_guarded_type_stops_when_focus_changes(monkeypatch):
    rec = []
    inject_x11 = _injector(monkeypatch, rec)
    checks = iter((True, True, False))
    outcome = inject_x11.X11Injector("pynput").insert_guarded(
        "a" * 40, False, lambda: next(checks))
    assert outcome is Delivery.UNCERTAIN
    assert rec == [("type", "a" * 32)]


def test_guarded_type_sends_nothing_when_focus_is_already_gone(monkeypatch):
    rec = []
    inject_x11 = _injector(monkeypatch, rec)
    outcome = inject_x11.X11Injector("pynput").insert_guarded("hi", False, lambda: False)
    assert outcome is Delivery.NOT_SENT and rec == []


def test_guarded_backspace_stops_between_batches(monkeypatch):
    rec = []
    inject_x11 = _injector(monkeypatch, rec)
    checks = iter((True, True, False))
    assert inject_x11.X11Injector("pynput").backspace_guarded(
        40, lambda: next(checks)) is False
    assert [item for item in rec if item[0] == "press"] == [("press", "backspace")] * 32


def test_guarded_paste_restores_our_clipboard_and_keeps_a_newer_one(monkeypatch):
    import pyperclip
    inject_x11 = _injector(monkeypatch, [])
    board = {"value": "old"}
    monkeypatch.setattr(inject_x11.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(pyperclip, "paste", lambda: board["value"])
    monkeypatch.setattr(pyperclip, "copy", lambda text: board.__setitem__("value", text))
    injector = inject_x11.X11Injector("pynput")
    monkeypatch.setattr(injector, "_paste_chord", lambda: None)
    assert injector.insert_guarded("hello ", True, lambda: True) is Delivery.SENT
    assert board["value"] == "old"

    board["value"] = "old"
    monkeypatch.setattr(injector, "_paste_chord",
                        lambda: board.__setitem__("value", "replaced by the editor"))
    assert injector.insert_guarded("hello ", True, lambda: True) is Delivery.SENT
    assert board["value"] == "replaced by the editor"

    board["value"] = "old"
    checks = iter((True, False))
    assert injector.insert_guarded("hello ", True, lambda: next(checks)) is Delivery.NOT_SENT
    assert board["value"] == "old"
