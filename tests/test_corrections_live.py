"""End-to-end: a taught correction actually changes what gets TYPED.

Drives the real ROARApp._handle_transcription path (the same code a live
dictation runs) with the model/injection stubbed, so this proves the wiring —
not just that corrections.apply() works in isolation.
"""
import injector
from session_guard import Delivery
from tests.test_capture_integration import _loud_audio, _make_app as build_app, finalize
from tests.test_capture_integration import stub_destination  # noqa: F401 (pytest fixture)


def _make_app(tmp_path, heard_text, corrections=None):
    a = build_app(tmp_path, {"corrections": corrections or {}})
    a.transcriber.transcribe = lambda audio: heard_text
    return a


def test_taught_correction_changes_the_typed_text(tmp_path, monkeypatch):
    typed = {}
    monkeypatch.setattr(injector, "inject_guarded",
                        lambda text, paste_fallback, verify:
                        typed.update(text=text) or Delivery.SENT)
    a = _make_app(tmp_path, "I use pie plot every day",
                  corrections={"pie plot": "PyPlot"})
    finalize(a, _loud_audio())
    assert typed["text"] == "I use PyPlot every day"
    a.history.close()


def test_without_the_correction_the_mistake_survives(tmp_path, monkeypatch):
    """Control: proves the fix above came from the correction, not the pipeline."""
    typed = {}
    monkeypatch.setattr(injector, "inject_guarded",
                        lambda text, paste_fallback, verify:
                        typed.update(text=text) or Delivery.SENT)
    a = _make_app(tmp_path, "I use pie plot every day", corrections={})
    finalize(a, _loud_audio())
    assert typed["text"] == "I use pie plot every day"
    a.history.close()


def test_correction_does_not_eat_sentence_punctuation(tmp_path, monkeypatch):
    typed = {}
    monkeypatch.setattr(injector, "inject_guarded",
                        lambda text, paste_fallback, verify:
                        typed.update(text=text) or Delivery.SENT)
    a = _make_app(tmp_path, "call cuber netes, then stop.",
                  corrections={"cuber netes": "Kubernetes"})
    finalize(a, _loud_audio())
    assert typed["text"] == "Call Kubernetes, then stop."
    a.history.close()


def test_history_stores_the_corrected_text(tmp_path, monkeypatch):
    monkeypatch.setattr(injector, "inject_guarded",
                        lambda text, paste_fallback, verify: Delivery.SENT)
    a = _make_app(tmp_path, "ship it to bob",
                  corrections={"bob": "Bob"})
    finalize(a, _loud_audio())
    assert a.history.list()[0]["text"] == "Ship it to Bob"
    a.history.close()


def test_intended_words_reach_the_recognizer_as_hotwords(tmp_path):
    """The 'prevent' half: what you meant is fed to the model as a hotword."""
    import access
    a = _make_app(tmp_path, "unused",
                  corrections={"pie plot": "PyPlot", "cuber netes": "Kubernetes"})
    a.cfg["custom_vocabulary"] = ["ScratchEdge"]
    a.cfg["auto_vocabulary"] = False
    a._rebuild_hotwords()
    words = a.transcriber.hotwords or ""
    assert "PyPlot" in words and "Kubernetes" in words
    assert "ScratchEdge" in words          # existing vocabulary is preserved
    a.history.close()
