import json
import os
from pathlib import Path

import pytest

from settings_ui import SettingsAPI
from tts.kokoro_engine import KokoroEngine
from tts.types import TTSConfig


def make_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    return path


def test_tts_settings_validation_and_core_availability(tmp_path, monkeypatch):
    path = make_config(tmp_path)
    api = SettingsAPI(str(path))
    monkeypatch.setattr(
        "tts.playback.list_output_devices",
        lambda: [("default", "System default"), (4, "Speakers")])
    result = api.tts_apply({
        "tts_enabled": True,
        "tts_voice": "af_heart",
        "tts_language": "en-us",
        "tts_speed": 1.25,
        "tts_volume": 0.8,
        "tts_output_device": "4",
        "tts_readback_mode": "after",
        "tts_unload_after_idle_minutes": 5,
    })
    assert result == {"ok": True}
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["tts_enabled"] is True
    assert saved["tts_readback_mode"] == "after"


def test_tts_hotkeys_reject_dictation_and_internal_collisions(tmp_path):
    api = SettingsAPI(str(make_config(tmp_path)))
    assert "conflicts" in api.tts_apply_hotkeys({
        "tts_hotkey_stop": "ctrl+windows",
    })["error"]
    assert "conflicts" in api.tts_apply_hotkeys({
        "tts_hotkey_stop": "ctrl+shift+x",
        "tts_hotkey_repeat": "shift+ctrl+x",
    })["error"]


def test_tts_settings_reject_invalid_ranges(tmp_path, monkeypatch):
    api = SettingsAPI(str(make_config(tmp_path)))
    monkeypatch.setattr(
        "tts.playback.list_output_devices",
        lambda: [("default", "System default")])
    assert "between" in api.tts_apply({"tts_speed": 3})["error"]
    assert "not supported" in api.tts_apply({"license": "pro"})["error"]


def test_tts_runtime_state_is_content_free(tmp_path, monkeypatch):
    api = SettingsAPI(str(make_config(tmp_path)))
    monkeypatch.setattr("status.read_status", lambda: {
        "tts_state": "loading",
        "tts_engine_version": "0.9.4",
        "text": "private",
        "updated_at": __import__("time").time(),
    })
    assert api.tts_runtime_state() == {
        "state": "loading",
        "error_category": "",
        "engine_version": "0.9.4",
        "model_version": "",
    }


def _pack_status(path, **overrides):
    status = {
        "installed": False,
        "valid": False,
        "status": "not_installed",
        "error_category": "missing_pack",
        "model": "Kokoro-82M",
        "model_version": "1.0",
        "package_version": "1.0-roar.1",
        "sample_rate": 24000,
        "disk_bytes": 0,
        "path": path,
    }
    status.update(overrides)
    return status


def test_tts_state_and_engine_share_configured_pack_dir(tmp_path, monkeypatch):
    custom = tmp_path / "custom-kokoro"
    custom.mkdir()
    path = make_config(tmp_path)
    cfg = {"tts_model_path": str(custom)}
    path.write_text(json.dumps(cfg), encoding="utf-8")
    calls = []
    real = __import__("tts.model_manager", fromlist=["configured_pack_dir"]).configured_pack_dir

    def spy(config=None):
        calls.append(dict(config or {}))
        return real(config)

    monkeypatch.setattr("tts.model_manager.configured_pack_dir", spy)
    monkeypatch.setattr(
        "tts.model_manager.inspect_pack",
        lambda pack, **kwargs: _pack_status(pack))
    monkeypatch.setattr(
        "tts.model_manager.kokoro_runtime_status",
        lambda: {
            "ready": False,
            "source": "",
            "expected": r"%LOCALAPPDATA%\ROAR\tts\runtime\Scripts\python.exe or py -3.12",
        })
    monkeypatch.setattr("tts.voices.catalog", lambda pack: [])
    monkeypatch.setattr(
        "tts.playback.list_output_devices",
        lambda: [("default", "System default")])
    monkeypatch.setattr("status.read_status", lambda: {})

    state = SettingsAPI(str(path)).tts_state()
    assert calls[-1]["tts_model_path"] == str(custom)
    assert state["pack"]["valid"] is False
    assert state["runtime"]["ready"] is False
    assert "python.exe" in state["runtime"]["expected"]
    assert "py -3.12" in state["runtime"]["expected"]
    assert "path" not in state["pack"]

    engine = KokoroEngine()
    engine.set_pack_config(cfg)
    assert engine.is_available() is False
    assert calls[-1]["tts_model_path"] == str(custom)

    def verify(pack_dir, **kwargs):
        calls.append({"verified": os.path.abspath(pack_dir),
                      "hashes": kwargs.get("verify_hashes")})
        raise __import__("tts.model_manager", fromlist=["ModelPackMissing"]).ModelPackMissing("stop")

    monkeypatch.setattr("tts.model_manager.verify_pack", verify)
    with pytest.raises(Exception, match="stop"):
        engine.load(TTSConfig(model_path=str(custom)))
    assert calls[-1]["verified"] == os.path.abspath(str(custom))
    assert calls[-1]["hashes"] is True


def test_voice_pack_and_runtime_status_are_independent(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime" / "bin" / "python"
    runtime.parent.mkdir(parents=True)
    runtime.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr("paths.tts_runtime_python", lambda: str(runtime))
    from tts import model_manager as mm
    runtime_status = mm.kokoro_runtime_status()
    assert runtime_status["ready"] is True
    assert runtime_status["source"] == "isolated"
    pack = mm.inspect_pack(str(tmp_path / "missing-pack"))
    assert pack["valid"] is False
    assert runtime_status["ready"] is True


def test_import_error_names_expected_voice_pack_formats(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()

    class Window:
        def create_file_dialog(self, kind, **kwargs):
            return [str(empty)]

    monkeypatch.setattr("settings_ui._WINDOW", Window())
    monkeypatch.setattr(SettingsAPI, "tts_command", lambda self, *args, **kwargs: {"ok": True})
    result = SettingsAPI(str(make_config(tmp_path))).tts_import_pack()
    assert "manifest.json" in result["error"]
    assert "kokoro-v1_0.pth" in result["error"]
    assert "config.json" in result["error"]
    assert "docs/TTS_TROUBLESHOOTING.md" in result["error"]
    assert "manifest.json is missing" not in result["error"]


def test_zip_import_uses_a_zip_file_dialog(tmp_path, monkeypatch):
    import webview
    seen = {}

    class Window:
        def create_file_dialog(self, kind, **kwargs):
            seen["kind"] = kind
            seen["kwargs"] = kwargs
            return None

    monkeypatch.setattr("settings_ui._WINDOW", Window())
    assert SettingsAPI(str(make_config(tmp_path))).tts_import_zip() == {"cancelled": True}
    assert seen["kind"] == webview.OPEN_DIALOG
    assert "zip" in str(seen["kwargs"].get("file_types", "")).lower()


def test_read_aloud_panel_separates_runtime_from_voice_pack():
    html = Path("settings.html").read_text(encoding="utf-8")
    assert 'id="tts-runtime"' in html
    assert 'id="tts-import-zip"' in html
    assert "tts_import_zip" in html
    assert "py -3.12" in html
    assert r"%LOCALAPPDATA%\ROAR\tts\runtime\Scripts\python.exe" in html
