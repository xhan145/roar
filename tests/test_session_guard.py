"""Dictation side effects exercised through the real app with isolated I/O."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pyperclip
import pytest

import app
import injector
import inject_windows
import recorder
from session_guard import Delivery, Destination, RecoverySlot, Session
from tests.test_capture_integration import _loud_audio, _make_app


TARGET = Destination(20, 21, 22, 23, "chrome.exe", tab_title="Document")


@pytest.fixture
def harness(tmp_path, monkeypatch):
    tray = _make_app(tmp_path)
    focus = [TARGET]
    deliveries = []
    clipboard = []
    statuses = []
    monkeypatch.setattr(app.window_focus, "destination", lambda: focus[0])
    monkeypatch.setattr(app.status_mod, "write_status", lambda **fields: statuses.append(fields))
    monkeypatch.setattr(pyperclip, "copy", clipboard.append)
    monkeypatch.setattr(injector, "inject_guarded",
                        lambda text, paste, verify: deliveries.append(text) or Delivery.SENT)
    yield tray, focus, deliveries, clipboard, statuses
    tray.history.close()


def queued(tray):
    session = Session(TARGET, 1, stopped=2, phase="queued")
    tray._session = session
    tray.state = tray.TRANSCRIBING
    return session


@pytest.mark.parametrize("new", [None, replace(TARGET, window=999),
    replace(TARGET, pid=999), replace(TARGET, started=999),
    replace(TARGET, control=999), replace(TARGET, tab_title="Other tab")])
def test_focus_changes_recover_without_persisting_or_copying(harness, new):
    tray, focus, deliveries, clipboard, statuses = harness
    session = queued(tray)
    tray.cfg.update(history_enabled=False, paste_fallback=False, audio_retention_days=0)
    focus[0] = new
    tray._handle_transcription(_loud_audio(), session)
    assert tray._recovery.get().text == "Hello from the test"
    assert not deliveries and not clipboard and tray.history.list() == []
    assert all("Hello" not in repr(fields) for fields in statuses)
    tray._copy_recovery()
    assert clipboard == ["Hello from the test"]
    assert tray._recovery.get() is None


def test_cancelled_transcription_cannot_deliver_after_new_session(harness, monkeypatch):
    tray, _, deliveries, clipboard, _ = harness
    stale = queued(tray)
    newer = Session(TARGET, 3)
    calls = []
    monkeypatch.setattr(app.access, "can", lambda feature: True)
    monkeypatch.setattr(app.actions_mod, "execute", lambda *args: calls.append(args))
    tray.cfg["automation_rules"] = [
        {"phrase": "hello", "action": "copy", "enabled": True, "mode": "prefix"}]

    def decode(_):
        assert tray._cancel_dictation()
        tray._session = newer
        return "hello again"

    tray.transcriber.transcribe = decode
    tray._handle_transcription(_loud_audio(), stale)
    assert tray._session is newer
    assert not calls and not deliveries and not clipboard and not tray.history.list()


def test_final_result_is_consumed_once(harness):
    tray, _, deliveries, _, _ = harness
    session = queued(tray)
    tray._handle_transcription(_loud_audio(), session)
    tray._handle_transcription(_loud_audio(), session)
    assert deliveries == ["Hello from the test"]
    assert len(tray.history.list()) == 1


def test_partial_failure_is_copy_only(harness, monkeypatch):
    tray, _, deliveries, clipboard, _ = harness
    monkeypatch.setattr(injector, "inject_guarded", lambda *args: Delivery.UNCERTAIN)
    tray._handle_transcription(_loud_audio(), queued(tray))
    assert tray._recovery_available() and not tray._recovery_available(retry=True)
    tray._retry_recovery()
    assert not deliveries and not clipboard and tray.history.list() == []
    tray._discard_recovery()
    assert not tray._recovery_available()


def test_recovery_expiry_and_bound():
    clock = [100.0]
    slot = RecoverySlot(clock=lambda: clock[0])
    assert not slot.offer("x" * (slot.max_bytes + 1), Delivery.NOT_SENT)
    assert not slot.offer("delivered", Delivery.SENT)
    assert slot.offer("retained in memory", Delivery.NOT_SENT)
    clock[0] += slot.ttl
    assert slot.get() is None and slot.item is None


def test_retry_uses_new_destination_only_once_and_text_only(harness, monkeypatch):
    tray, focus, deliveries, clipboard, _ = harness
    focus[0] = replace(TARGET, window=33, tab_title="Selected target")
    tray._recovery.offer("recovered", Delivery.NOT_SENT)
    tray._routes["clipboard"] = True
    monkeypatch.setattr(app.threading, "Thread", lambda **kwargs:
                        SimpleNamespace(start=kwargs["target"]))

    def insert(text, paste, verify):
        assert verify()
        deliveries.append(text)
        return Delivery.SENT

    monkeypatch.setattr(injector, "inject_guarded", insert)
    tray._retry_recovery()
    tray._retry_recovery()
    assert deliveries == ["recovered"] and not clipboard and not tray.history.list()


def test_trial_expiry_during_decode_does_not_interrupt_core(harness, monkeypatch):
    tray, _, deliveries, _, _ = harness
    trial = [True]
    monkeypatch.setattr(app.access, "can", lambda _: trial[0])
    tray.cfg.update(snippets={"signature": "Private signature"}, snippet_keyword="snippet")

    def decode(_):
        trial[0] = False
        return "use snippet signature"

    tray.transcriber.transcribe = decode
    tray._handle_transcription(_loud_audio(), queued(tray))
    assert deliveries == ["Use snippet signature"]
    assert tray.cfg["snippets"]["signature"] == "Private signature"


def test_shutdown_discards_active_recording(harness):
    tray, _, deliveries, _, _ = harness
    stopped = []
    tray.recorder = SimpleNamespace(start=lambda: None,
        stop=lambda *, discard: stopped.append(discard) or np.zeros(10))
    tray._listen_session = tray._pointer_hook = tray._hotkeys = tray._capture_thread = None
    tray._stop_watch = app.threading.Event()
    tray._tts_command_server = SimpleNamespace(stop=lambda: None)
    tray.tts_service.shutdown = lambda: None
    tray.worker = SimpleNamespace(join=lambda timeout: None)
    tray.icon = SimpleNamespace(stop=lambda: None)
    tray._start_recording("toggle")
    tray._quit()
    assert stopped == [True] and tray.jobs.empty() and not deliveries


def test_rapid_start_stop_and_cancel_own_the_microphone(harness):
    tray, _, deliveries, _, _ = harness
    calls = []

    class Microphone:
        def start(self):
            calls.append("opened")

        def stop(self, *, discard):
            calls.append("discarded" if discard else "closed")
            return _loud_audio()

    tray.recorder = Microphone()
    tray._recovery.offer("previous", Delivery.NOT_SENT)
    tray._start_recording("toggle")
    session = tray._session
    for _ in range(20):
        tray._start_recording("toggle")
    assert calls == ["opened"] and tray._session is session
    assert tray._recovery.get() is None
    assert tray._cancel_dictation()
    assert not tray._cancel_dictation()
    assert calls == ["opened", "discarded"]
    assert tray.jobs.empty() and tray.state == tray.IDLE and not deliveries


def test_unplug_on_stop_leaves_tray_ready(harness):
    tray, _, deliveries, _, _ = harness

    class Microphone:
        def start(self):
            pass

        def stop(self, *, discard):
            raise OSError("device disconnected")

    tray.recorder = Microphone()
    tray._start_recording("toggle")
    tray._finish_recording()
    assert tray._session is None and tray.state == tray.IDLE and not deliveries


def test_native_rate_fallback_and_failed_stream_cleanup(monkeypatch):
    opened, closed = [], []

    class Stream:
        def __init__(self, **kwargs):
            self.rate = kwargs["samplerate"]
            self.callback = kwargs["callback"]
            opened.append(self.rate)

        def start(self):
            if self.rate == 16000:
                raise OSError("unsupported rate")
            self.callback(np.ones((4800, 1), dtype=np.float32), 4800, None, None)

        def stop(self):
            pass

        def close(self):
            closed.append(self.rate)

    monkeypatch.setattr(recorder.sd, "query_devices", lambda *args: {"default_samplerate": 48000})
    monkeypatch.setattr(recorder.sd, "InputStream", Stream)
    mic = recorder.Recorder()
    mic.start()
    audio = mic.stop()
    assert opened == closed == [16000, 48000]
    assert audio.shape == (1600,) and np.isfinite(audio).all()
    assert not mic.snapshot().size


def test_corrupt_capture_is_rejected_and_freed():
    mic = recorder.Recorder()
    mic._callback(np.full((640, 1), np.nan, dtype=np.float32), 640, None, None)
    assert "invalid audio" in mic.health()
    with pytest.raises(ValueError, match="invalid microphone audio"):
        mic.stop()
    assert mic.snapshot().size == 0


@pytest.mark.parametrize("first_count, second_count, expected", [
    (0, 0, Delivery.NOT_SENT),
    (4, 0, Delivery.UNCERTAIN),
    (64, 0, Delivery.UNCERTAIN),
    (64, 16, Delivery.SENT),
])
def test_windows_event_counts_determine_retry_safety(monkeypatch, first_count,
                                                    second_count, expected):
    responses = iter((first_count, second_count))
    monkeypatch.setattr(inject_windows, "_modifiers_released", lambda verify: True)
    monkeypatch.setattr(inject_windows, "_send", lambda events: next(responses))
    outcome = inject_windows.WindowsInjector().insert_guarded("x" * 40, False, lambda: True)
    assert outcome is expected


def test_windows_rechecks_focus_between_batches(monkeypatch):
    checks = iter((True, False))
    sends = []
    monkeypatch.setattr(inject_windows, "_modifiers_released", lambda verify: True)
    monkeypatch.setattr(inject_windows, "_send", lambda events: sends.append(events) or len(events))
    outcome = inject_windows.WindowsInjector().insert_guarded(
        "x" * 40, False, lambda: next(checks))
    assert outcome is Delivery.UNCERTAIN and len(sends) == 1


def test_open_after_session_cleared_stops_microphone(harness):
    tray = harness[0]
    stopped = []

    class Microphone:
        def start(self):
            tray._end_session(tray._session)

        def stop(self, *, discard):
            stopped.append(discard)
            return _loud_audio()

    tray.recorder = Microphone()
    tray._start_recording("toggle")
    assert stopped == [True]
    assert tray._session is None and tray.state == tray.IDLE


def test_full_queue_returns_tray_to_idle(harness):
    tray = harness[0]
    tray.jobs.put((object(), _loud_audio()))

    class Microphone:
        def start(self):
            pass

        def stop(self, *, discard):
            return _loud_audio()

    tray.recorder = Microphone()
    tray._start_recording("toggle")
    tray._finish_recording()
    assert tray.state == tray.IDLE and tray._session is None
    assert tray.jobs.qsize() == 1


def test_recovery_hint_matches_retry_safety(harness, monkeypatch):
    tray, focus, _, _, _ = harness
    shown = []
    tray.cfg["fob_enabled"] = True
    tray.overlay = SimpleNamespace(
        show_status=lambda *args, **kwargs: shown.append(kwargs),
        hide=lambda: None)
    monkeypatch.setattr(injector, "inject_guarded", lambda *args: Delivery.UNCERTAIN)
    tray._handle_transcription(_loud_audio(), queued(tray))
    assert shown[-1]["retryable"] is False

    shown.clear()
    focus[0] = None
    tray._handle_transcription(_loud_audio(), queued(tray))
    assert shown[-1]["retryable"] is True


def test_transcriber_failure_does_not_strand_worker(harness, monkeypatch):
    tray, _, deliveries, _, _ = harness
    session = queued(tray)
    tray.jobs.put((session, _loud_audio()))
    tray.model_ready = app.threading.Event()
    tray._stop_watch = app.threading.Event()
    tray._load_model = lambda: None

    def fail(_):
        tray._stop_watch.set()
        raise RuntimeError("decoder failed")

    tray.transcriber.transcribe = fail
    tray._worker()
    assert tray.model_ready.is_set() and tray.state == tray.IDLE
    assert not deliveries and not tray.history.list()
