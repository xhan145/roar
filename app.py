"""ROAR — local voice-to-text tray app. Entry point."""
import argparse
import ctypes
import os
import queue
import subprocess
import sys
import threading
import time

import tray_compat

pystray = tray_compat.import_pystray()
from pystray import Menu, MenuItem as Item

import access
import actions as actions_mod
import automations
import commands
import corrections
import config as config_mod
import context
import editing
import gestures
import hotkey_listener
import milestones
import history as history_mod
import injector
import ipc_commands as ipc_cmd
import paths
from performance import FIELDS as TIMING_FIELDS, Timings
import recorder as recorder_mod
import routing
from session_guard import Delivery, RecoverySlot, Session
import single_instance
import status as status_mod
import tray_icons
import window_focus
from hotkeys import MODIFIER_ALIASES, parse_chord
from transcriber import Transcriber

__version__ = paths.APP_VERSION

MODEL_CHOICES = ["auto", "tiny.en", "base.en", "small.en", "medium.en", "distil-large-v3"]


def record_history(hist, cfg, text, model=None, audio=None, duration_s=None):
    """Failure-isolated history write — never breaks dictation.
    Returns the new row id (or None) so scratch-that can roll it back."""
    if not cfg.get("history_enabled", True):
        return None
    try:
        retention = cfg.get("audio_retention_days", 0)
        return hist.record(text, model=model,
                           audio=(audio if retention > 0 else None),
                           retention_days=retention, duration_s=duration_s)
    except Exception as e:
        print(f"ROAR: history write failed: {e}", flush=True)
        return None


def send_backspaces(n):
    """Undo helper: one backspace per typed char (module-level, test-patchable)."""
    return injector.send_backspaces(n)


def diff_config(old: dict, new: dict):
    """Map a config-file change to the actions the running app must take.
    Instant keys (tones, thresholds, paste_fallback, replacements) are read
    at use time and need no action."""
    actions = []
    if (old["hotkey_ptt"] != new["hotkey_ptt"]
            or old["hotkey_toggle"] != new["hotkey_toggle"]):
        actions.append(("rehook", None))
    if (old["model"] != new["model"]
            or old["language"] != new["language"]  # policy forks by language
            or old.get("acceleration_mode") != new.get("acceleration_mode")
            or old.get("compute_type") != new.get("compute_type")
            or old.get("performance_preset") != new.get("performance_preset")
            or old.get("gpu_device_index") != new.get("gpu_device_index")
            or old.get("max_vram_mode") != new.get("max_vram_mode")
            or old.get("cpu_threads") != new.get("cpu_threads")
            or old.get("backend") != new.get("backend")
            # translate mode can force a multilingual model
            or old.get("translate_to_english") != new.get("translate_to_english")):
        actions.append(("reload_model", new["model"]))
    if old["input_device"] != new["input_device"]:
        actions.append(("set_device", new["input_device"]))
    if (old["custom_vocabulary"] != new["custom_vocabulary"]
            or old["auto_vocabulary"] != new["auto_vocabulary"]
            # a new correction adds its intended word as a hotword
            or old.get("corrections") != new.get("corrections")):
        actions.append(("rebuild_hotwords", None))
    if any(old.get(key) != new.get(key)
           for key in set(old) | set(new) if key.startswith("tts_")):
        actions.append(("reload_tts_config", None))
    if (old.get("fob_enabled") != new.get("fob_enabled")
            or old.get("fob_pos") != new.get("fob_pos")
            or old.get("appearance") != new.get("appearance")):
        actions.append(("set_fob", None))
    if old.get("flow_notes_path") != new.get("flow_notes_path"):
        actions.append(("notes_path_changed", None))
    return actions


class ROARApp:
    IDLE, LOADING, RECORDING, TRANSCRIBING = "idle", "loading", "recording", "transcribing"

    def __init__(self, cfg, smoke=False):
        self.cfg = cfg
        self.smoke = smoke
        self.state = self.LOADING
        self.session_mode = None  # "ptt" | "toggle"
        self.pressed = set()
        self._hotkeys = None
        self.state_lock = threading.RLock()
        self.jobs = queue.Queue(maxsize=1)
        self._reload_requested = threading.Event()
        self._session = None
        self._recovery = RecoverySlot()
        self._timings = Timings()
        self._reported_device = None
        self._capture_thread = None
        self.last_transcript = ""
        self.ptt_chord = parse_chord(cfg["hotkey_ptt"])
        self.recorder = recorder_mod.Recorder(device=cfg["input_device"],
                                              on_level=self._on_level)
        self.overlay = None
        self.history = history_mod.History()
        self._purge_ticks = 0
        self._last_cmd_ts = 0.0  # Home-dashboard remote controls (flagged)
        self._dictation_count = 0
        self._inject_stack = editing.InjectionStack()
        # ROAR Flow: session-only output routes (never persisted — they always
        # start off, so a forgotten notes-log can't survive a restart).
        self._routes = {"clipboard": False, "notes": False, "speak": False}
        self._notes_broken = False   # notes route paused after a write failure
        self._listen_session = None  # Flow meeting capture (loopback)
        self._detector = gestures.TapToggleDetector(
            double_tap_s=cfg.get("double_tap_ms", 400) / 1000)
        self._gesture_lock = threading.Lock()
        self._defer_timer = None
        self._gesture_session = None
        self._tts_active_commands = set()
        self.transcriber = self._build_transcriber(cfg)
        self.model_ready = threading.Event()
        self._stop_watch = threading.Event()
        # serializes self.cfg mutation+save between menu handlers (tray
        # thread) and the config watcher (its own thread)
        self.cfg_lock = threading.RLock()
        self.icon = pystray.Icon("ROAR", tray_icons.make_icon(self.LOADING),
                                 "ROAR", menu=self._build_menu())
        tray_message = tray_compat.startup_message()
        if tray_message:
            self.log(tray_message)
        self.worker = threading.Thread(target=self._worker, daemon=True)
        self._shutting_down = False
        self._pointer_hook = None  # Point & Speak (Ctrl+Right-click); lazy
        self.tts_service = self._build_tts_service(cfg)
        from tts.ipc import TTSCommandServer
        self._tts_command_server = TTSCommandServer(self._handle_tts_command)

    # -- logging / notifications ------------------------------------------
    def log(self, msg):
        print(f"ROAR: {msg}", flush=True)

    def notify(self, msg):
        self.log(msg)
        try:
            self.icon.notify(msg, "ROAR")
        except Exception:
            pass

    @staticmethod
    def _tts_mapping(cfg):
        """Config for the TTS service, with one runtime override.

        Point & Speak is an instant gesture: a cold voice load takes tens of
        seconds (115s was measured on a loaded machine), which reads as "nothing
        happened". So when the gesture is on, the voice preloads and stays warm
        regardless of a stale `tts_preload_model: false` left in an existing
        config by an older version — those users would otherwise never pick up
        the newer default, because the key is already present.
        """
        mapping = dict(cfg)
        if mapping.get("tts_pointer_gesture_enabled"):
            mapping["tts_preload_model"] = True
        return mapping

    def _build_tts_service(self, cfg):
        from tts.kokoro_engine import KokoroEngine
        from tts.service import TTSService
        from tts.types import TTSConfig
        return TTSService(
            KokoroEngine(), TTSConfig.from_mapping(self._tts_mapping(cfg)),
            listener=self._on_tts_state, logger=self._tts_log)

    def _tts_log(self, event, fields):
        safe = " ".join(
            f"{key}={value}" for key, value in sorted(fields.items())
            if key in {
                "character_count", "chunk_count", "audio_duration_ms",
                "elapsed_ms", "first_audio_ms", "real_time_factor",
                "error_category",
            })
        self.log(f"{event}" + (f" {safe}" if safe else ""))

    def _on_tts_state(self, state, fields):
        payload = {
            "tts_state": state.value,
            "tts_engine": "kokoro",
            "tts_voice": self.cfg.get("tts_voice", "af_heart"),
            "tts_language": self.cfg.get("tts_language", "en-us"),
            "tts_sample_rate": 24000,
            "tts_error_category": fields.get("error_category", ""),
        }
        metrics = getattr(getattr(self, "tts_service", None), "engine", None)
        metrics = getattr(metrics, "metrics", {}) or {}
        if metrics.get("engine_version"):
            payload["tts_engine_version"] = metrics["engine_version"]
        if metrics.get("model_version"):
            payload["tts_model_version"] = metrics["model_version"]
        if metrics.get("backend"):
            payload["tts_device"] = metrics["backend"]
        for source, target in (
                ("elapsed_ms", "tts_last_elapsed_ms"),
                ("audio_duration_ms", "tts_last_audio_duration_ms"),
                ("first_audio_ms", "tts_last_first_audio_ms"),
                ("real_time_factor", "tts_last_real_time_factor")):
            if metrics.get(source) is not None:
                payload[target] = metrics[source]
        status_mod.write_status(**payload)
        if state.value == "error":
            self.notify(
                "Read Aloud could not complete that request. "
                "Dictation is unaffected.")

    # -- state ------------------------------------------------------------
    def _set_state(self, state):
        with self.state_lock:
            self.state = state
        try:
            self.icon.icon = tray_icons.make_icon(state)
            self.icon.update_menu()
        except Exception:
            pass
        # Best-effort live status for the Home dashboard (separate process).
        # Operational only — no transcript. Never affects dictation.
        status_mod.write_status(state=state)
        # The one-time trial-ended notice waits for an idle moment: expiry
        # never interrupts an active recording or transcription.
        if state == self.IDLE:
            self._maybe_trial_ended_notice()

    def _maybe_trial_ended_notice(self):
        """A single calm notification when the Full-Feature Trial has ended.
        Fires at most once ever (the record remembers), never while licensed,
        and never during recording — Core keeps working regardless.

        The in-process latch is checked FIRST: if the record can't be written
        (read-only profile, roaming glitch), the worst case is one notice per
        app run rather than one after every single dictation.
        """
        try:
            if getattr(self, "_trial_notice_shown", False):
                return
            if not self.cfg.get("trial_expiry_notice_enabled", True):
                return
            import access
            import trial as trial_mod
            status = access.trial_status()
            if (status.state != trial_mod.EXPIRED
                    or status.expired_notice_seen
                    or access.edition() != "core"):
                return
            self._trial_notice_shown = True
            access.mark_trial_notice_seen()
            self.notify(
                "Your ROAR trial has ended. ROAR Core is still yours to use "
                "for free, and everything you saved is preserved. Open "
                "Settings for one-time upgrade options.")
        except Exception:
            pass

    # -- hotkeys ----------------------------------------------------------
    def _matches(self, key_name, chord_key):
        return key_name in MODIFIER_ALIASES.get(chord_key, {chord_key})

    def _chord_down(self):
        return all(any(self._matches(p, ck) for p in self.pressed) for ck in self.ptt_chord)

    def _on_key_event(self, event):
        name = (event.name or "").lower()
        if name == "esc" and event.event_type == "down" and name not in self.pressed:
            self._cancel_dictation()
        if (name == "f10" and event.event_type == "up" and name in self.pressed
                and all(any(self._matches(p, key) for p in self.pressed)
                        for key in ("ctrl", "alt"))):
            self._retry_recovery()
        before = self._chord_down()
        if event.event_type == "down":
            self.pressed.add(name)
        else:
            self.pressed.discard(name)
        after = self._chord_down()
        if after and not before:
            self._gesture("down")
        elif before and not after:
            self._gesture("up")
        self._check_tts_hotkeys()

    def _check_tts_hotkeys(self):
        commands = {
            "read_selected": self.cfg.get("tts_hotkey_read_selected", ""),
            "read_clipboard": self.cfg.get("tts_hotkey_read_clipboard", ""),
            "pause_resume": self.cfg.get("tts_hotkey_pause_resume", ""),
            "stop": self.cfg.get("tts_hotkey_stop", ""),
            "repeat": self.cfg.get("tts_hotkey_repeat", ""),
        }
        now = set()
        for command, chord in commands.items():
            parts = parse_chord(chord)
            if parts and all(any(self._matches(p, part) for p in self.pressed)
                             for part in parts):
                now.add(command)
                if command not in self._tts_active_commands:
                    if command == "stop":
                        self.tts_service.stop()
                    else:
                        threading.Thread(
                            target=self._dispatch_tts_command,
                            args=({"command": command},),
                            name=f"ROAR-TTS-hotkey-{command}",
                            daemon=True,
                        ).start()
        self._tts_active_commands = now

    def _gesture(self, kind):
        with self._gesture_lock:
            if self._gesture_session is not self._session:
                self._detector.reset()
                self._cancel_defer()
            self._apply_gesture(self._detector.feed(kind, time.monotonic()))
            self._gesture_session = self._session

    def _apply_gesture(self, action):
        if action == gestures.START:
            self._start_recording("ptt")
        elif action in (gestures.FINISH, gestures.STOP):
            self._cancel_defer()
            self._finish_recording()
        elif action == gestures.DEFER:
            self._cancel_defer()
            self._defer_timer = threading.Timer(
                self._detector.double_tap_s, self._deferred_finish, args=(self._session,))
            self._defer_timer.daemon = True
            self._defer_timer.start()
        elif action == gestures.HANDSFREE:
            self._cancel_defer()
            with self.state_lock:
                if self._session is not None and self._session.phase in {"starting", "listening"}:
                    self.session_mode = "toggle"
            self.notify("Hands-free dictation on — tap to stop")

    def _cancel_defer(self):
        if self._defer_timer is not None:
            self._defer_timer.cancel()
            self._defer_timer = None

    def _deferred_finish(self, session):
        with self._gesture_lock:
            with self.state_lock:
                if (self._session is session
                        and self._detector.on_defer_timeout(time.monotonic()) == gestures.FINISH):
                    self._finish_recording()

    def _dispatch_command(self, cmd):
        """Act on a Home-dashboard remote command (flagged). Mirrors the hotkey
        paths exactly; trusts only the fixed command name, nothing else."""
        if cmd == "toggle":
            self._on_toggle()
        elif cmd == "scratch":
            self._scratch()

    def _on_toggle(self):
        with self.state_lock:
            session = self._session
            if session is not None and session.phase in {"starting", "listening"}:
                if self.session_mode == "ptt":
                    self.session_mode = "toggle"  # upgrade held PTT into a toggle session
                    self.notify("Toggle dictation on — press the toggle hotkey to stop")
                else:
                    self._finish_recording()
            else:
                self._start_recording("toggle")

    def _register_hotkeys(self):
        # rebuilt (not just restarted) each call so a live-edited hotkey_toggle
        # is honored on rehook — the backend captures its chord at construction
        self._hotkeys = hotkey_listener.HotkeyListener(
            self._on_key_event, self._on_toggle, self.cfg["hotkey_toggle"])
        self._hotkeys.start()
        self.log("hotkeys registered")

    # -- record / transcribe flow ------------------------------------------
    def _start_recording(self, mode):
        began = time.monotonic()
        with self.state_lock:
            if self.state != self.IDLE or self._shutting_down:
                return
            # Capture the destination before starting the microphone or showing UI.
            session = Session(window_focus.destination(), began, phase="starting")
            self._session = session
            self._recovery.clear()
            self.session_mode = mode
            self._set_state(self.LOADING)
            if self.overlay is not None and self.cfg.get("overlay_enabled", True):
                self.overlay.show_status("transcribing", "Opening microphone • Esc to cancel")
            elif self.overlay is not None:
                self.overlay.hide()
            self._launch_capture(self._open_microphone, session)

    def _launch_capture(self, callback, *args):
        self._capture_thread = threading.Thread(
            target=callback, args=args, name="ROAR-microphone", daemon=True)
        self._capture_thread.start()

    def _open_microphone(self, session):
        try:
            if (self.cfg.get("tts_stop_when_dictation_starts", True)
                    and self.tts_service.active):
                self.tts_service.stop()
            self.recorder.start()
        except Exception as exc:
            self.log(f"microphone open failed ({type(exc).__name__})")
            self._end_session(session, message=(
                "Microphone unavailable. Check microphone permission or select another input."))
            return
        with self.state_lock:
            if self._session is not session or self._shutting_down:
                # Open finished after cancel, quit, or a cleared session.
                # Always release the device; do not resume a dead dictation.
                discard = True
            elif session.advance("starting", "listening"):
                self._timings.add("record_start", time.monotonic() - session.began)
                session.preview_at = time.monotonic() + .7
                self._set_state(self.RECORDING)
                if self.overlay is not None and self.cfg.get("overlay_enabled", True):
                    self.overlay.show_recording()
                recorder_mod.play_tone("start", self.cfg["tones_enabled"])
                return
            else:
                discard = session.phase == "cancel_capture"
        self._close_microphone(session, discard)

    def _finish_recording(self):
        with self.state_lock:
            session = self._session
            if session is None:
                return
            starting = session.advance("starting", "stopping")
            if not starting and not session.advance("listening", "stopping"):
                return
            session.stopped = time.monotonic()
            self.session_mode = None
            if self.overlay is not None and self.cfg.get("overlay_enabled", True):
                self.overlay.show_transcribing()
            self._set_state(self.TRANSCRIBING)
            if not starting:
                self._launch_capture(self._close_microphone, session, False)

    def _close_microphone(self, session, discard):
        try:
            audio = self.recorder.stop(discard=discard)
        except Exception as exc:
            self.log(f"microphone close failed ({type(exc).__name__})")
            self._end_session(session, message=(
                "Microphone capture was interrupted. Reconnect it and try again."))
            return
        with self.state_lock:
            if self._session is not session:
                return
            if discard or self._shutting_down or session.phase == "cancel_capture":
                self._end_session(session)
                return
            if not session.advance("stopping", "queued"):
                return
            recorder_mod.play_tone("stop", self.cfg["tones_enabled"])
            try:
                self.jobs.put_nowait((session, audio))
            except queue.Full:
                self._end_session(session, message=(
                    "Dictation is still finishing. Try again in a moment."))

    def _cancel_dictation(self):
        with self.state_lock:
            session = self._session
            if session is None or session.phase in {"committed", "cancel_capture"}:
                return False
            past = session.phase
            session.phase = "cancel_capture" if past in {
                "starting", "listening", "stopping"} else "cancelled"
            self.session_mode = None
            if self.overlay is not None:
                self.overlay.hide()
            if past == "listening":
                self._set_state(self.TRANSCRIBING)
                self._launch_capture(self._close_microphone, session, True)
            elif past not in {"starting", "stopping"}:
                if past == "queued":
                    try:
                        self.jobs.get_nowait()
                    except queue.Empty:
                        pass
                self._end_session(session)
                if past in {"preview", "review"}:
                    threading.Thread(target=self.tts_service.stop,
                                     name="ROAR-cancel-preview", daemon=True).start()
            return True

    def _end_session(self, session, message=None, recovery=False, completed=False,
                     retryable=False):
        with self.state_lock:
            if session is not self._session:
                return
            cancelled = session.phase in {"cancelled", "cancel_capture"}
            self._session = None
            self.session_mode = None
            if self._shutting_down:
                return
            if session.stopped and not cancelled:
                self._timings.add("stop_to_finish", time.monotonic() - session.stopped)
            if self.overlay is not None:
                if recovery and self.cfg.get("fob_enabled", True):
                    self.overlay.show_status(
                        "recovery", "Dictation ready • right-click for actions",
                        retryable=retryable)
                elif message and not cancelled and self.cfg.get("overlay_enabled", True):
                    self.overlay.show_status("error", message, seconds=3)
                elif completed and self.cfg.get("overlay_enabled", True):
                    self.overlay.show_status("completed", "Inserted", seconds=1.1)
                else:
                    self.overlay.hide()
            if message and not cancelled:
                self.notify(message)
            self._set_state(self.IDLE)
            status_mod.write_status(**self._timings.summary())

    def _on_level(self, v):
        ov = self.overlay
        if ov is not None and self.state == self.RECORDING:
            ov.push_level(v)

    def _handle_partial(self, session):
        with self.state_lock:
            if (session is not self._session or session.phase != "listening"
                    or not self.cfg.get("streaming_preview", True)):
                return
        audio = self.recorder.snapshot_tail()
        if not recorder_mod.passes_gate(audio, self.cfg["silence_rms_threshold"], .6):
            return
        try:
            text = self.transcriber.transcribe(audio)
        except Exception as exc:
            self.log(f"preview failed ({type(exc).__name__})")
            return
        with self.state_lock:
            if (session is self._session and session.phase == "listening"
                    and self.overlay is not None):
                self.overlay.set_partial(text)

    def _worker_tick(self):
        with self.state_lock:
            if self._recovery.item is not None and self._recovery.get() is None:
                if self._session is None and self.overlay is not None:
                    self.overlay.hide()
            reload_model = self._reload_requested.is_set() and self.state == self.IDLE
            if reload_model:
                self._reload_requested.clear()
                self._set_state(self.LOADING)
            session = self._session
            if (session is None or session.phase != "listening" or
                    not self.cfg.get("overlay_enabled", True) or
                    self.overlay is None or time.monotonic() < session.preview_at):
                session = None
            if session is not None:
                session.preview_at = time.monotonic() + 1.2
        if reload_model:
            self._load_model(reload=True)
        elif session is not None:
            self._handle_partial(session)
            session.preview_at = max(session.preview_at, time.monotonic() + .7)

    def _load_model(self, reload=False):
        started = time.monotonic()
        old = self.transcriber
        try:
            if reload:
                self.transcriber = self._build_transcriber(dict(self.cfg))
            self._load_with_fallback(allow_download=reload)
            if not reload:
                # Pay the one-time inference startup cost outside dictation.
                import numpy as np
                self.transcriber.transcribe(np.zeros(8000, dtype=np.float32))
            self.log(f"model loaded: {self.transcriber.description()}")
            self._write_accel_status()
            self._rebuild_hotwords()
        except Exception as exc:
            self.log(f"model load failed ({type(exc).__name__})")
            if reload:
                failed, self.transcriber = self.transcriber, old
                self._close_engine(failed, keep=old)
            self.notify("Model unavailable. Choose a local model or check acceleration in Settings.")
        else:
            self._close_engine(old, keep=self.transcriber)
        finally:
            self._timings.add("model_load", time.monotonic() - started)
            with self.state_lock:
                if not self._shutting_down:
                    self._set_state(self.IDLE)
                    status_mod.write_status(**self._timings.summary())

    @staticmethod
    def _close_engine(engine, keep=None):
        if engine is not keep and hasattr(engine, "close"):
            try:
                engine.close()
            except Exception:
                pass

    def _worker(self):
        try:
            self._load_model()
            self.model_ready.set()
            while not self._stop_watch.is_set():
                try:
                    session, audio = self.jobs.get(timeout=.2)
                except queue.Empty:
                    try:
                        self._worker_tick()
                    except Exception as exc:
                        self.log(f"dictation housekeeping failed ({type(exc).__name__})")
                    continue
                try:
                    self._handle_transcription(audio, session)
                except Exception as exc:
                    self.log(f"transcription failed ({type(exc).__name__})")
                    self._end_session(session, message=(
                        "Transcription failed. Try again or check the model in Settings."))
                finally:
                    # Do not pin audio in the idle worker or into the next job.
                    del audio
        finally:
            self._close_engine(self.transcriber)

    def _build_transcriber(self, cfg):
        """Pick the transcription backend. The whisper.cpp Vulkan GPU backend is
        used ONLY when the user explicitly opted in (backend=whispercpp_vulkan)
        AND a Vulkan runtime is present; otherwise the CTranslate2 engine
        (CUDA/CPU). A Vulkan load() failure falls back to CTranslate2 in the
        worker, so this never leaves the app without a working engine."""
        import hardware_accel
        if hardware_accel.choose_best_backend(cfg, {}) == "whispercpp_vulkan":
            from backends.whispercpp_vulkan import WhisperCppVulkanBackend
            return WhisperCppVulkanBackend(
                model_name=cfg["model"], language=cfg["language"],
                models_dir=paths.models_dir(), log=self.log, accel=dict(cfg))
        return Transcriber(model_name=cfg["model"], language=cfg["language"],
                           models_dir=paths.models_dir(), log=self.log, accel=dict(cfg))

    def _load_with_fallback(self, *, allow_download=False):
        """Load the current transcriber; if the Vulkan GPU backend can't start,
        transparently rebuild on CTranslate2 (CPU/CUDA) and load that."""
        self.transcriber.allow_download = allow_download
        try:
            self.transcriber.load()
        except Exception as e:
            if getattr(self.transcriber, "backend", None) == "whispercpp_vulkan":
                self.log(f"Vulkan GPU backend unavailable ({type(e).__name__}); using CPU/CUDA")
                try:
                    self.transcriber.close()
                except Exception:
                    pass
                self.transcriber = Transcriber(
                    model_name=self.cfg["model"], language=self.cfg["language"],
                    models_dir=paths.models_dir(), log=self.log, accel=dict(self.cfg),
                    allow_download=False)
                self.transcriber.load()
            else:
                raise

    def _effective_formatting(self):
        """Resolve the user's saved formatting settings DOWN to what this
        install is entitled to.

        Paid CONFIG is never rewritten — only the BEHAVIOR is withheld — so a
        user who drops to Core keeps `format_mode: "code"`, their snippets and
        their app profiles on disk, and restoring a license reactivates them
        with no reconfiguration. Resolving down (code -> clean) rather than
        raising also means a gate can never break plain dictation.
        """
        import access
        mode = self.cfg.get("format_mode", "clean")
        if mode == "code" and not access.can("code.mode"):
            mode = "clean"          # config keeps "code"; behavior steps down
        return {
            "mode": mode,
            "snippets": (self.cfg.get("snippets")
                         if access.can("snippets.packs") else {}),
            "discourse": access.can("cleanup.advanced"),
            "profiles": (self.cfg.get("context_aware", True)
                         and access.can("profiles.apps")),
        }

    def _accel_fallback_reason(self):
        """Honest one-liner for diagnostics when the engine is NOT on the accel
        the user asked for. Empty string when there's nothing to report.
        getattr-defensive so a stub transcriber (tests) never crashes it."""
        t = self.transcriber
        if (getattr(t, "device", None) == "cpu" and getattr(t, "cuda_detected", False)
                and self.cfg.get("acceleration_mode", "auto") in ("auto", "gpu")):
            return "GPU present but the model loaded on CPU (see log)."
        if (self.cfg.get("backend") == "onnx_directml"
                and getattr(t, "backend", None) != "onnx_directml"):
            return "AMD/DirectML acceleration unavailable (experimental) — using CUDA/CPU."
        if (self.cfg.get("backend") == "whispercpp_vulkan"
                and getattr(t, "backend", None) != "whispercpp_vulkan"):
            return "Vulkan GPU acceleration unavailable — using CUDA/CPU."
        return ""

    def _write_accel_status(self):
        """Push the CURRENT engine acceleration facts to status.json (called
        after load + reload so diagnostics never show a stale fallback reason)."""
        dev = getattr(self.transcriber, "device", None)
        self._reported_device = dev
        if dev == "cuda":
            device_label = "CUDA (GPU)"
        elif getattr(self.transcriber, "backend", None) == "whispercpp_vulkan":
            device_label = "Vulkan (GPU)"
        else:
            device_label = "CPU"
        status_mod.write_status(
            device=device_label,
            active_model=getattr(self.transcriber, "active_model", None),
            backend=getattr(self.transcriber, "backend", None),
            compute_type=getattr(self.transcriber, "compute_type", None),
            cpu_threads=getattr(self.transcriber, "cpu_threads", None),
            fallback_reason=self._accel_fallback_reason())

    def _commit_session(self, session, expected):
        """Commit once. Cancel can win until this point, before any side effect."""
        with self.state_lock:
            return (not self._shutting_down and self._session is session
                    and session.advance(expected, "committed"))

    def _verify_destination(self, target):
        return (not self._shutting_down and target is not None
                and window_focus.destination() == target)

    def _handle_transcription(self, audio, session):
        with self.state_lock:
            if self._session is not session or not session.advance("queued", "decoding"):
                return
        if not recorder_mod.passes_gate(audio, self.cfg["silence_rms_threshold"],
                                        self.cfg["min_duration_s"]):
            self._end_session(session, message="No speech detected. Check your microphone level.")
            return
        start = time.monotonic()
        try:
            raw = self.transcriber.transcribe(audio)
        except Exception:
            if getattr(self.transcriber, "backend", None) != "whispercpp_vulkan":
                raise
            with self.state_lock:
                if self._session is not session or self._shutting_down:
                    return
            failed = self.transcriber
            self._close_engine(failed)
            self.transcriber = Transcriber(
                model_name=self.cfg["model"], language=self.cfg["language"],
                models_dir=paths.models_dir(), log=self.log, accel=dict(self.cfg),
                force_device="cpu", allow_download=False)
            self.transcriber.load()
            self._rebuild_hotwords()
            raw = self.transcriber.transcribe(audio)
        decoded = time.monotonic()
        tr_ms = (decoded - start) * 1000
        with self.state_lock:
            if self._session is not session or not session.advance("decoding", "processing"):
                return
            self._timings.add("transcribe", decoded - start)
            self._timings.add("stop_to_text", decoded - session.stopped)
        if getattr(self.transcriber, "device", None) != self._reported_device:
            self._write_accel_status()
            self.notify("GPU acceleration became unavailable. ROAR is using the CPU.")

        target = session.target
        eff = self._effective_formatting()
        profile = (context.profile_for(target.exe, target.title, self.cfg.get("app_profiles"))
                   if eff["profiles"] and target else {})
        text = commands.process(
            raw, self.cfg["replacements"], eff["snippets"],
            self.cfg.get("snippet_keyword", "snippet"),
            cleanup=profile.get("cleanup", self.cfg.get("cleanup_enabled", True)),
            discourse_fillers=(profile.get("discourse_fillers",
                self.cfg.get("remove_discourse_fillers", False)) if eff["discourse"] else False),
            capitalize=profile.get("capitalize", True), mode=eff["mode"])
        text = corrections.apply(text, self.cfg.get("corrections"))
        with self.state_lock:
            if self._session is not session:
                return
            self._timings.add("format", time.monotonic() - decoded)
        if not text:
            self._end_session(session)
            return
        destination_valid = self._verify_destination(target)
        if not destination_valid:
            self._recover_dictation(session, text, Delivery.NOT_SENT, destination_changed=True)
            return

        route_cmd = routing.parse_route_command(raw)
        scratch = editing.is_scratch(raw)
        speak_last = (self.cfg.get("tts_readback_mode") == "on_command"
                      and raw.strip().lower().rstrip(".!?") in {
                          "read that back", "read it back", "repeat that"})
        matched = (automations.match(text, self.cfg.get("automation_rules") or [])
                   if access.can("automations.rules") else None)
        if scratch or speak_last or route_cmd is not None or (matched and matched.actions):
            if not self._commit_session(session, "processing"):
                return
            if not self._verify_destination(target):
                self._recover_dictation(session, text, Delivery.NOT_SENT, destination_changed=True)
                return
            if scratch:
                self._scratch()
            elif speak_last:
                if self.last_transcript:
                    self.tts_service.speak(
                        self.last_transcript, source="dictation_command", remember=False)
                else:
                    self.notify("There is no previous dictation to read.")
            elif route_cmd is not None:
                self._apply_route_command(route_cmd)
            else:
                deps = actions_mod.build_deps(self, verify=lambda: self._verify_destination(target))
                for action in matched.actions:
                    if not self._verify_destination(target) or not access.can("automations.rules"):
                        break
                    result = actions_mod.execute(action, deps)
                    self.log(f"flow action: {result.split(':', 1)[0]}")
                if matched.remaining_text:
                    self._complete_delivery(session, matched.remaining_text, audio, tr_ms)
                    return
            self._end_session(session)
            return
        if (self.cfg.get("tts_enabled", False)
                and self.cfg.get("tts_readback_mode") == "before"):
            self._preview_before_insert(text, audio, tr_ms, session)
        elif self._commit_session(session, "processing"):
            self._complete_delivery(session, text, audio, tr_ms)

    def _complete_delivery(self, session, text, audio, tr_ms, *, routes=True):
        target = session.target
        if not self._verify_destination(target):
            self._recover_dictation(session, text, Delivery.NOT_SENT, destination_changed=True)
            return
        try:
            outcome = (self._deliver(text, audio, tr_ms, target) if routes else
                       self._inject_final(text, audio, tr_ms, target))
        except Exception as exc:
            self.log(f"delivery failed ({type(exc).__name__})")
            outcome = Delivery.UNCERTAIN
        if outcome is Delivery.SENT:
            self._end_session(session, completed=True)
        else:
            self._recover_dictation(session, text, outcome)

    def _recover_dictation(self, session, text, outcome, destination_changed=False):
        with self.state_lock:
            if (self._shutting_down or self._session is not session or
                    session.phase not in {"processing", "committed"}):
                return
            offered = self._recovery.offer(text, outcome)
            status_mod.write_status(last_injection_status=outcome.value)
            if not offered:
                message = "Dictation could not be inserted. Try a shorter dictation."
            elif destination_changed:
                message = "Dictation ready — destination changed."
            elif outcome is Delivery.UNCERTAIN:
                message = "Insertion may be incomplete. Copy the dictation from the ROAR menu."
            else:
                message = "Dictation ready — insertion was blocked."
            self._end_session(
                session, message=message, recovery=offered,
                retryable=offered and outcome is Delivery.NOT_SENT)

    def _recovery_available(self, retry=False):
        with self.state_lock:
            return self._recovery.available() and (
                not retry or self._recovery.item.outcome is Delivery.NOT_SENT)

    def _clear_recovery(self):
        self._recovery.clear()
        if self.overlay is not None and self._session is None:
            self.overlay.hide()
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def _discard_recovery(self):
        with self.state_lock:
            self._clear_recovery()

    def _copy_recovery(self):
        import pyperclip

        with self.state_lock:
            item = self._recovery.get()
            if item is None:
                return
            try:
                pyperclip.copy(item.text)
            except Exception:
                self.notify("Clipboard is busy. Try Copy recovered text again.")
            else:
                self._clear_recovery()
                self.notify("Recovered dictation copied.")

    def _retry_recovery(self):
        """Only the recovery hotkey can select the currently focused destination."""
        with self.state_lock:
            item = self._recovery.get()
            if (item is None or item.outcome is not Delivery.NOT_SENT
                    or self.state != self.IDLE or self._shutting_down):
                return
            target = window_focus.destination()
            if target is None:
                self.notify("Focus an editable destination before retrying.")
                return
            session = Session(target, time.monotonic(), phase="committed")
            self._session = session
            self._clear_recovery()
            self._set_state(self.TRANSCRIBING)
        # Text only. Recovery cannot replay Flow, speech, history or retention.
        def insert():
            outcome = injector.inject_guarded(
                item.text, self.cfg["paste_fallback"], lambda: self._verify_destination(target))
            if outcome is Delivery.SENT:
                status_mod.write_status(last_injection_status=outcome.value)
                self._end_session(session, completed=True)
            else:
                self._recover_dictation(session, item.text, outcome)

        threading.Thread(target=insert, name="ROAR-recovery", daemon=True).start()

    # -- ROAR Flow: multi-channel delivery ---------------------------------

    def _notes_path(self):
        p = (self.cfg.get("flow_notes_path") or "").strip()
        return p or os.path.join(os.path.expanduser("~"), "Documents",
                                 "ROAR Notes.md")

    def _apply_route_command(self, route_cmd):
        """Handle a spoken 'roar route …' toggle (session state only)."""
        if not access.can("routing.multi"):
            self.notify("Multi-output routing is part of ROAR Pro.")
            return
        if route_cmd == "all_off":
            self._routes = {k: False for k in self._routes}
            self.notify("Flow: all extra routes off.")
            return
        name, on = route_cmd
        self._routes[name] = on
        if name == "notes" and on:
            self._notes_broken = False   # deliberate retry clears the pause
        if name == "notes" and on:
            self.notify(f"Flow: notes route on → {self._notes_path()}")
        else:
            self.notify(f"Flow: {name} route {'on' if on else 'off'}.")

    def _deliver(self, text, audio, tr_ms, target):
        """Deliver configured extra routes only after confirmed insertion."""
        outcome = self._inject_final(text, audio, tr_ms, target)
        if outcome is not Delivery.SENT or not access.can("routing.multi"):
            return outcome
        routes = dict(self._routes)
        if access.can("routing.per_app"):
            routes = routing.effective_routes(
                routes, self.cfg.get("route_profiles") or {}, target.exe)
        if self._notes_broken:
            routes["notes"] = False
        if not any(routes.values()):
            return outcome
        import datetime
        import pyperclip

        handlers = {
            "clipboard": pyperclip.copy,
            "notes": lambda t: routing.append_notes(
                self._notes_path(), routing.notes_line(t, datetime.datetime.now())),
            "speak": lambda t: self.tts_service.speak(t, source="flow_route", remember=False),
        }
        for name, enabled in routes.items():
            if not enabled or self._shutting_down:
                continue
            try:
                handlers[name](text)
            except Exception as exc:
                self.log(f"{name} route failed ({type(exc).__name__})")
                if name == "notes":
                    self._routes["notes"] = False
                    self._notes_broken = True
                    self.notify("Notes route paused. Fix the path in Settings → Flow or turn it on again.")
        return outcome

    def _inject_final(self, text, audio, tr_ms, target):
        started = time.monotonic()
        outcome = injector.inject_guarded(
            text, self.cfg["paste_fallback"], lambda: self._verify_destination(target))
        elapsed = time.monotonic() - started
        self._timings.add("insert", elapsed)
        if outcome is not Delivery.SENT:
            if outcome is Delivery.UNCERTAIN:
                self._inject_stack.clear()
            return outcome
        self.last_transcript = text
        status_mod.write_status(
            last_injection_status=outcome.value,
            last_record_duration_ms=round(len(audio) / recorder_mod.SAMPLE_RATE * 1000),
            last_transcription_duration_ms=round(tr_ms),
            last_injection_duration_ms=round(elapsed * 1000),
            last_latency_seconds=round(tr_ms / 1000, 2))
        rid = record_history(self.history, self.cfg, text,
                             model=self.transcriber.active_model, audio=audio,
                             duration_s=len(audio) / recorder_mod.SAMPLE_RATE)
        self._inject_stack.push(injector.prepare(text), target, rid)
        self._check_milestones(text, rid)
        self._dictation_count += 1
        if self._dictation_count % 25 == 0:
            self._rebuild_hotwords()
        if self.cfg.get("tts_enabled", False) and not self._shutting_down:
            try:
                if self.cfg.get("tts_readback_mode") == "after":
                    self.tts_service.speak(text, source="dictation_readback", remember=False)
                elif self.cfg.get("tts_spoken_status_enabled", False):
                    self.tts_service.speak("Dictation complete.", source="status", remember=False)
            except Exception:
                self.notify("Dictation was inserted. Read-back is unavailable.")
        return outcome

    def _preview_before_insert(self, text, audio, tr_ms, session, expected="processing"):
        token = object()
        with self.state_lock:
            if self._session is not session or not session.advance(expected, "preview"):
                return
            session.preview_token = token
            if self.overlay is not None and self.cfg.get("overlay_enabled", True):
                self.overlay.show_status("transcribing", "Read-back • Esc to cancel")

        def decide(outcome):
            with self.state_lock:
                if (self._session is not session or session.preview_token is not token
                        or not session.advance("preview", "review")):
                    return
            if outcome == "completed":
                result = self._readback_decision(
                    "Preview complete.\n\nYes: Accept and insert\nNo: Repeat\nCancel: Cancel")
            elif outcome == "unavailable":
                result = self._readback_decision(
                    "Local read-back is unavailable.\n\nYes: Accept and insert\nCancel: Cancel")
            else:
                result = 0
            if result == 6 and self._commit_session(session, "review"):
                self._complete_delivery(session, text, audio, tr_ms, routes=False)
            elif result == 7 and outcome == "completed":
                self._preview_before_insert(text, audio, tr_ms, session, expected="review")
            else:
                self._end_session(session)

        try:
            if self.tts_service.speak(text, source="dictation_preview", remember=False,
                                      on_complete=decide):
                return
        except Exception:
            pass
        decide("unavailable")

    @staticmethod
    def _readback_decision(message):
        if os.name != "nt":
            return 2
        # MB_YESNOCANCEL | MB_ICONINFORMATION | MB_SETFOREGROUND
        return ctypes.windll.user32.MessageBoxW(
            None, message, "ROAR Read Aloud", 0x00000003 | 0x40 | 0x10000)

    def _handle_tts_command(self, message):
        command = message.get("command")
        try:
            if (self.state == self.RECORDING
                    and command in {
                        "speak", "preview", "read_clipboard",
                        "read_selected", "repeat", "preload",
                    }):
                return {"ok": False,
                        "error": "Stop dictation before starting Read Aloud."}
            if command in ("speak", "preview"):
                self.tts_service.speak(
                    message["text"],
                    source="preview" if command == "preview" else "typed",
                    voice=message.get("voice"),
                    speed=message.get("speed"),
                )
            elif command == "read_clipboard":
                from tts.text_sources import read_clipboard_explicit
                self.tts_service.speak(
                    read_clipboard_explicit(), source="clipboard")
            elif command == "read_selected":
                from tts.text_sources import read_selected_text
                # Point & Speak is itself an explicit opt-in to "read whatever I
                # click on, anywhere", so its gesture uses the Ctrl+C fallback
                # even when the global fallback toggle is off — that fallback is
                # the only thing that works in apps (browsers, PDFs) whose
                # focused control exposes no UIA selection.
                use_fallback = (
                    self.cfg.get("tts_clipboard_fallback_enabled", False)
                    or bool(message.get("force_fallback")))
                self.tts_service.speak(
                    read_selected_text(clipboard_fallback=use_fallback),
                    source="selected")
            elif command == "pause_resume":
                if not self.tts_service.pause_resume():
                    return {"ok": False, "error": "No speech is playing."}
            elif command == "stop":
                self.tts_service.stop()
            elif command == "repeat":
                if not self.tts_service.repeat_last():
                    return {"ok": False, "error": "Nothing has been read aloud yet."}
            elif command == "preload":
                if not self.tts_service.preload():
                    return {"ok": False, "error": "Read Aloud is disabled."}
            elif command == "unload":
                self.tts_service.unload()
            else:
                return {"ok": False, "error": "Unknown Read Aloud command."}
            return {"ok": True}
        except Exception as exc:
            category = type(exc).__name__
            self.log(f"tts.command.failed error_category={category}")
            return {"ok": False, "error": str(exc)}

    def _dispatch_tts_command(self, message):
        """Tray/hotkey adapter that surfaces calm failures to the user."""
        result = self._handle_tts_command(message)
        if not result.get("ok"):
            self.notify(result.get(
                "error", "Read Aloud is unavailable. Dictation is unaffected."))
        return result

    # -- Point & Speak (Ctrl+Right-click) ---------------------------------
    def _sync_pointer_gesture(self):
        """Install/remove the global mouse hook to match config. The hook runs
        only while BOTH Read Aloud and the gesture toggle are on."""
        want = bool(self.cfg.get("tts_pointer_gesture_enabled")
                    and self.cfg.get("tts_enabled"))
        if want and self._pointer_hook is None:
            import mouse_hook
            self._pointer_hook = mouse_hook.PointerGestureHook(
                self._on_pointer_gesture, on_error=self.notify)
            self._pointer_hook.start()
            self.log("Point & Speak on (Ctrl+Right-click)")
        elif not want and self._pointer_hook is not None:
            hook, self._pointer_hook = self._pointer_hook, None
            hook.stop()
            self.log("Point & Speak off")

    def _on_pointer_gesture(self):
        """Called from the hook callback — must stay cheap. Hands off to a
        thread; gesture during speech stops it, otherwise reads the selection."""
        if self.tts_service.active:
            message = {"command": "stop"}
        else:
            # the gesture reads arbitrary selections, so force the Ctrl+C
            # fallback that works in apps with no exposed UIA selection
            message = {"command": "read_selected", "force_fallback": True}
        threading.Thread(
            target=self._dispatch_tts_command, args=(message,),
            name="ROAR-pointer-speak", daemon=True).start()

    @staticmethod
    def _foreground_hwnd():
        return window_focus.current_id()

    @staticmethod
    def _foreground_exe():
        """Lowercased exe basename of the focused window, or '' on failure."""
        return window_focus.active_process()

    @staticmethod
    def _foreground_title():
        """Window title of the focused window, or '' on failure."""
        return window_focus.active_title()

    def _check_milestones(self, text, rid):
        """Persist + notify any word-count milestones this dictation crossed.
        Failure-isolated: milestones must never affect dictation."""
        if rid is None or not self.cfg.get("milestones_enabled", True):
            return
        try:
            new_total = self.history.total_words()
            old_total = new_total - len(text.split())
            earned = self.history.unlocks()  # already-unlocked, sticky
            for t in milestones.newly_crossed(old_total, new_total):
                if t in earned:
                    continue  # e.g. re-crossed after a history clear — never re-notify
                self.history.record_unlock(t, time.time())
                if self.cfg.get("milestone_notifications", True):
                    self.notify(f"Milestone unlocked: {milestones.name_for(t)}"
                                f" — {t:,} words")
        except Exception as e:
            self.log(f"milestone check failed: {e}")

    def _scratch(self):
        """Undo only in the same validated destination as the last injection."""
        target = window_focus.destination()
        entry = self._inject_stack.pop_if(target) if self._verify_destination(target) else None
        if entry is None:
            recorder_mod.play_tone("error", self.cfg["tones_enabled"])
            self.log("scratch refused — nothing typed here to undo")
            return
        n = editing.keystroke_len(entry.typed)
        if not injector.backspace_guarded(n, lambda: self._verify_destination(target)):
            recorder_mod.play_tone("error", self.cfg["tones_enabled"])
            self.log(f"scratch failed — backspaces did not land; keeping history")
            return
        if entry.history_id is not None:
            try:
                self.history.delete(entry.history_id)
            except Exception:
                pass
        recorder_mod.play_tone("stop", self.cfg["tones_enabled"])
        self.log(f"scratched {n} chars")

    # -- tray menu -----------------------------------------------------------
    def _status_text(self):
        return f"{self.state.capitalize()} — {self.transcriber.description()}"

    def _build_menu(self):
        def model_item(name):
            return Item(name, lambda: self._set_model(name),
                        checked=lambda item, n=name: self.cfg["model"] == n, radio=True)

        def device_items():
            def make_action(i):
                return lambda: self._set_device(i)

            def make_checked(i):
                return lambda item: self.cfg["input_device"] == i

            for idx, dev_name in recorder_mod.list_input_devices():
                yield Item(dev_name, make_action(idx), checked=make_checked(idx),
                           radio=True)

        return Menu(
            Item(lambda item: self._status_text(), None, enabled=False),
            Item("Copy last transcript", self._copy_last),
            Item("Cancel dictation (Esc)", self._cancel_dictation,
                 enabled=lambda item: self._session is not None and
                 self._session.phase != "committed"),
            Item("Copy recovered text", self._copy_recovery,
                 visible=lambda item: self._recovery_available()),
            Item("Discard recovered text", self._discard_recovery,
                 visible=lambda item: self._recovery_available()),
            Item("How to retry recovered text", self._explain_retry,
                 visible=lambda item: self._recovery_available(retry=True)),
            Item("Model", Menu(*[model_item(m) for m in MODEL_CHOICES])),
            Item("Input device", Menu(device_items)),
            Item("Fallback paste mode", self._toggle_paste,
                 checked=lambda item: self.cfg["paste_fallback"]),
            Item("Read Aloud", Menu(
                Item("Read selected text",
                     lambda: self._dispatch_tts_command({"command": "read_selected"})),
                Item("Read clipboard",
                     lambda: self._dispatch_tts_command({"command": "read_clipboard"})),
                Item("Pause or resume",
                     lambda: self._dispatch_tts_command({"command": "pause_resume"})),
                Item("Repeat last",
                     lambda: self._dispatch_tts_command({"command": "repeat"})),
                Item("Stop speech",
                     lambda: self._dispatch_tts_command({"command": "stop"})),
            )),
            Item("Show mic fob",
                 lambda: self._set_fob_enabled(
                     not self.cfg.get("fob_enabled", True)),
                 checked=lambda item: self.cfg.get("fob_enabled", True)),
            Item("Meeting capture (system audio)", self._toggle_listen,
                 checked=lambda item: self._listen_session is not None),
            Item("Live transcript…", self._open_transcript),
            Item("Flow routes", Menu(
                Item("Also copy to clipboard",
                     lambda: self._toggle_route("clipboard"),
                     checked=lambda item: self._routes["clipboard"]),
                Item("Also append to notes file",
                     lambda: self._toggle_route("notes"),
                     checked=lambda item: self._routes["notes"]),
                Item("Also speak it back",
                     lambda: self._toggle_route("speak"),
                     checked=lambda item: self._routes["speak"]),
            )),
            Item("Settings…", self._open_settings),
            Item("Open config", self._open_config),
            Menu.SEPARATOR,
            Item("Quit", self._quit),
        )

    def _open_settings(self):
        if paths.is_frozen():
            subprocess.Popen([sys.executable, "--settings"])
        else:
            app_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "app.py")
            subprocess.Popen([sys.executable, app_path, "--settings"])

    def _open_transcript(self):
        if paths.is_frozen():
            subprocess.Popen([sys.executable, "--transcript"])
        else:
            app_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "app.py")
            subprocess.Popen([sys.executable, app_path, "--transcript"])

    def _toggle_route(self, name):
        self._apply_route_command((name, not self._routes[name]))

    # -- the movable mic fob ----------------------------------------------

    def _explain_retry(self):
        """Tell the user how to retry. Do not insert here: opening a menu can
        move focus off the editor the text was meant for."""
        self.notify("Focus the destination, then press Ctrl+Alt+F10 to retry once.")

    def _on_fob_menu(self, action):
        """Right-click menu on the fob (called from the overlay's Tk thread;
        every branch is thread-safe or hops threads itself)."""
        if action == "cancel":
            self._cancel_dictation()
            return
        if action == "copy_recovery":
            self._copy_recovery()
            return
        if action == "discard_recovery":
            self._discard_recovery()
            return
        if action == "retry_help":
            self._explain_retry()
            return
        if action == "scratch":
            self._scratch()
        elif action == "read_selected":
            self._dispatch_tts_command({"command": "read_selected"})
        elif action == "transcript":
            self._open_transcript()
        elif action == "settings":
            self._open_settings()
        elif action == "hide":
            self._set_fob_enabled(False)
            self.notify("Fob hidden — re-enable it in Settings → Voice & Mic "
                        "or the tray menu.")

    def _on_fob_moved(self, x, y):
        """Drag finished: persist the dot position."""
        with self.cfg_lock:
            self.cfg["fob_pos"] = [int(x), int(y)]
            config_mod.save(self.cfg)

    def _set_fob_enabled(self, enabled):
        with self.cfg_lock:
            self.cfg["fob_enabled"] = bool(enabled)
            config_mod.save(self.cfg)
        if self.overlay is not None:
            self.overlay.set_fob(enabled, self.cfg.get("fob_pos"))

    # -- ROAR Flow: meeting capture (system-audio loopback) ----------------

    def _toggle_listen(self):
        if self._listen_session is not None:
            session, self._listen_session = self._listen_session, None
            threading.Thread(target=session.stop, daemon=True).start()
            self.notify("Meeting capture off.")
            return
        if not access.can("capture.system_audio"):
            self.notify("Meeting capture is part of ROAR Pro.")
            return
        if not self.model_ready.is_set():
            self.notify("The model is still loading — try again in a moment.")
            return
        import listen_mode

        def on_text(text):
            self.history.record(text, model=listen_mode.MODEL_TAG)
            if self._routes.get("notes"):
                try:
                    import datetime
                    routing.append_notes(
                        self._notes_path(),
                        routing.notes_line(text, datetime.datetime.now()))
                except OSError as exc:
                    self.log(f"listen notes append failed: {exc}")

        try:
            session = listen_mode.ListenSession(
                transcribe=lambda chunk: self.transcriber.transcribe(chunk),
                on_text=on_text,
                threshold=self.cfg["silence_rms_threshold"],
                log=self.log)
            session.start()
        except Exception as exc:
            self.log(f"listen: could not start loopback capture: {exc}")
            self.notify("Meeting capture couldn't start — no WASAPI loopback "
                        "device was available.")
            return
        self._listen_session = session
        self.notify("Meeting capture on — transcribing what this PC plays "
                    "into History (Live view). Recording people may require "
                    "their consent.")

    def _copy_last(self):
        import pyperclip
        if self.last_transcript:
            pyperclip.copy(self.last_transcript)
            self.notify("Last transcript copied to clipboard")
        else:
            self.notify("No transcript yet — hold the hotkey and speak first")

    def _set_model(self, name):
        with self.cfg_lock:
            self.cfg["model"] = name
            config_mod.save(self.cfg)
        self._reload_requested.set()

    def _set_device(self, idx):
        with self.cfg_lock:
            self.cfg["input_device"] = idx
            self.recorder.device = idx
            config_mod.save(self.cfg)

    def _toggle_paste(self):
        with self.cfg_lock:
            self.cfg["paste_fallback"] = not self.cfg["paste_fallback"]
            config_mod.save(self.cfg)

    def _open_config(self):
        subprocess.Popen(["notepad.exe", config_mod.PATH])

    def _rebuild_hotwords(self):
        """Merge custom + auto signature words into the transcriber. Never
        raises; on failure the previous hotwords stay in effect."""
        import access
        import vocabulary
        try:
            signature = []
            # auto signature-word hotwords are the Pro "vocabulary suggestions"
            # feature; the user's manual custom_vocabulary stays free (Core).
            if (self.cfg.get("auto_vocabulary", True)
                    and self.cfg.get("history_enabled", True)
                    and access.can("vocabulary.suggestions")):
                from insights import compute_insights
                signature = compute_insights(
                    self.history.list(limit=5000))["signature_words"]
            # What the user MEANT in each correction is also a hotword: biasing
            # the recognizer toward it attacks the cause, not just the symptom.
            # Free in every edition, like custom_vocabulary.
            intended = [str(v) for v in
                        (self.cfg.get("corrections") or {}).values() if v]
            self.transcriber.hotwords = vocabulary.merge_hotwords(
                list(self.cfg.get("custom_vocabulary", [])) + intended,
                signature)
        except Exception as e:
            self.log(f"hotwords rebuild failed: {e}")

    def _watch_config(self):
        """Hot-apply external edits to config.json (settings process or hand
        edits). Compares file CONTENT, not mtime — this filesystem's mtime
        granularity (~10ms) can swallow back-to-back writes. cfg_lock
        serializes against menu handlers, whose own writes diff to no-ops."""
        import hashlib
        last = None
        while not self._stop_watch.is_set():
            try:
                with open(config_mod.PATH, "rb") as f:
                    digest = hashlib.sha1(f.read()).hexdigest()
                if last is None:
                    last = digest
                elif digest != last:
                    last = digest
                    with self.cfg_lock:
                        new_cfg = config_mod.load()
                        actions = diff_config(self.cfg, new_cfg)
                        self.cfg.update(new_cfg)
                        # keep the tap window live without a full rehook
                        self._detector.double_tap_s = (
                            self.cfg.get("double_tap_ms", 400) / 1000)
                    for action, arg in actions:
                        if action == "rehook":
                            self._hotkeys.stop()
                            self.pressed.clear()
                            self.ptt_chord = parse_chord(self.cfg["hotkey_ptt"])
                            self._register_hotkeys()
                            self.notify("Hotkeys updated")
                        elif action == "reload_model":
                            self._reload_requested.set()
                        elif action == "set_device":
                            self.recorder.device = arg
                        elif action == "rebuild_hotwords":
                            self._rebuild_hotwords()
                        elif action == "set_fob":
                            if self.overlay is not None:
                                self.overlay.set_fob(
                                    self.cfg.get("fob_enabled", True),
                                    self.cfg.get("fob_pos"))
                                self.overlay.set_appearance(self.cfg.get("appearance", "dark"))
                        elif action == "notes_path_changed":
                            self._notes_broken = False  # new path: retry notes
                        elif action == "reload_tts_config":
                            from tts.types import TTSConfig
                            self.tts_service.update_config(
                                TTSConfig.from_mapping(
                                    self._tts_mapping(self.cfg)))
                            try:
                                self._sync_pointer_gesture()
                            except Exception as e:
                                self.log(f"Point & Speak sync failed: {e}")
            except OSError:
                pass  # config briefly missing/locked — retry next tick
            with self.state_lock:
                if self._recovery.item is not None and self._recovery.get() is None:
                    self._clear_recovery()
                session = self._session
                listening = session is not None and session.phase == "listening"
            if listening:
                problem = self.recorder.health()
                if problem:
                    with self.state_lock:
                        if self._session is session and session.phase == "listening":
                            if problem == recorder_mod.RECORD_LIMIT_MESSAGE:
                                self._finish_recording()
                            else:
                                self._cancel_dictation()
                            self.notify(problem)
            # Home-dashboard remote controls (flagged off by default). Only
            # fixed command names cross; never user data.
            if self.cfg.get("dashboard_controls", False):
                try:
                    cmd, self._last_cmd_ts = ipc_cmd.take_command(self._last_cmd_ts)
                    if cmd:
                        self._dispatch_command(cmd)
                except Exception as e:
                    self.log(f"dashboard command failed: {e}")
            self._purge_ticks += 1
            if self._purge_ticks % 5 == 0:
                with self.state_lock:
                    if not self._shutting_down:
                        status_mod.write_status(state=self.state)
            if self._purge_ticks == 1 or self._purge_ticks % 1800 == 0:  # first + ~hourly
                try:
                    self.history.purge_expired(self.cfg.get("audio_retention_days", 0))
                except Exception as e:
                    self.log(f"purge failed: {e}")
            self._stop_watch.wait(2.0)

    # -- lifecycle -------------------------------------------------------------
    def _quit(self):
        with self.state_lock:
            if self._shutting_down:
                return
            self._shutting_down = True
            self._stop_watch.set()
            self._cancel_dictation()
            self._clear_recovery()
            self.last_transcript = ""
            self._inject_stack.clear()
        if self._listen_session is not None:
            try:
                self._listen_session.stop()
            except Exception:
                pass
            self._listen_session = None
        if self._pointer_hook is not None:
            try:
                self._pointer_hook.stop()
            except Exception:
                pass
        try:
            self._tts_command_server.stop()
        except Exception:
            pass
        try:
            self.tts_service.shutdown()
        except Exception:
            pass
        try:
            if self._hotkeys is not None:
                self._hotkeys.stop()
        except Exception:
            pass
        if self.overlay is not None:
            self.overlay.stop()
        if self._capture_thread is not None:
            self._capture_thread.join(timeout=1)
        if getattr(self.transcriber, "backend", None) == "whispercpp_vulkan":
            self._close_engine(self.transcriber)
        self.worker.join(timeout=5)
        status_mod.write_status(state="offline", session_started_at=0)
        try:
            self.history.close()
        except Exception:
            pass
        self.icon.stop()

    def _on_tray_ready(self, icon):
        icon.visible = True
        self.log("tray ready")
        try:
            self._sync_pointer_gesture()
        except Exception as e:
            self.log(f"Point & Speak unavailable: {e}")
        if self.smoke:
            def stop_after_load():
                self.model_ready.wait(timeout=240)
                self._quit()
            threading.Thread(target=stop_after_load, daemon=True).start()

    def _run_tray(self):
        try:
            self.icon.run(setup=self._on_tray_ready)
        except Exception as exc:
            if not self._shutting_down:
                raise
            self.log(f"tray shutdown cleanup warning: {exc}")
        self.log("clean exit")

    def run(self):
        # Seed the Home-dashboard status file for this run (session start).
        status_mod.write_status(state=self.state, session_started_at=time.time(),
                                session_word_count=0, **dict.fromkeys(TIMING_FIELDS, 0))
        # Ignore any command file left over from a previous run.
        self._last_cmd_ts = time.time()
        import overlay as overlay_mod
        self.overlay = overlay_mod.Overlay(
            on_tap=self._on_toggle,
            on_menu=self._on_fob_menu,
            on_move=self._on_fob_moved,
            appearance=self.cfg.get("appearance", "dark"))
        self.overlay.start()
        self.overlay.set_fob(self.cfg.get("fob_enabled", True),
                             self.cfg.get("fob_pos"))
        self.worker.start()
        try:
            self._tts_command_server.start()
        except Exception as exc:
            # Read Aloud IPC is optional. A local pipe failure must not take
            # down dictation or the tray process.
            self.log(
                "tts.ipc.unavailable "
                f"error_category={type(exc).__name__}")
        self._register_hotkeys()
        threading.Thread(target=self._watch_config, daemon=True).start()
        self._run_tray()


def _apply_legacy_grant(cfg, config_existed):
    """One-time grandfathering: an install that predates commercial gating keeps
    the paid-target features that shipped free, then the config is stamped so
    this never runs again. A fresh install gets nothing and is gated normally.

    Never raises and never blocks startup — if anything goes wrong the user is
    simply ungranted (and Core, privacy and dictation are unaffected either way).
    """
    try:
        import legacy_grant
        source = cfg if config_existed else {}
        if not legacy_grant.is_legacy_install(source):
            # Still stamp fresh installs so the marker exists going forward.
            if int(cfg.get(legacy_grant.SCHEMA_KEY, 0) or 0) < legacy_grant.SCHEMA_VERSION:
                cfg[legacy_grant.SCHEMA_KEY] = legacy_grant.SCHEMA_VERSION
                config_mod.save(cfg)
            return
        legacy_grant.ensure_grant(source, log=lambda m: print(f"ROAR: {m}", flush=True))
        cfg[legacy_grant.SCHEMA_KEY] = legacy_grant.SCHEMA_VERSION
        config_mod.save(cfg)
    except Exception as e:  # never let commercial plumbing break startup
        print(f"ROAR: legacy grant skipped ({e})", flush=True)


def main():
    parser = argparse.ArgumentParser(description="ROAR — local voice-to-text")
    parser.add_argument("--smoke", action="store_true",
                        help="start, load model, then exit (self-test)")
    parser.add_argument("--settings", action="store_true",
                        help="open the settings window instead of the tray app")
    parser.add_argument("--transcript", action="store_true",
                        help="open the live transcript window")
    args = parser.parse_args()

    # Migration MUST precede redirect_output_when_frozen: opening the log
    # file creates %LOCALAPPDATA%\ROAR, which would make migration see
    # "both dirs exist" and refuse to move the legacy data. Migrate first
    # (silently — windowed exes have no stdout yet), then log what moved.
    migration_lines = paths.migrate_legacy_data()
    paths.redirect_output_when_frozen()
    for line in migration_lines:
        print(f"ROAR: {line}", flush=True)

    if args.settings:
        import settings_ui
        sys.exit(settings_ui.run_settings(smoke=args.smoke))
    if args.transcript:
        import transcript_ui
        sys.exit(transcript_ui.run_transcript(smoke=args.smoke))

    if not single_instance.acquire():
        print("ROAR: already running — exiting", flush=True)
        sys.exit(1)

    if not paths.is_frozen():
        os.chdir(os.path.dirname(os.path.abspath(__file__)))

    # Self-heal a stale autostart entry (e.g. MSI reinstalled to a new path,
    # or the old entry survived an uninstall — WiX can't remove single
    # per-user Run values). If autostart is on, point it at THIS binary.
    try:
        import autostart
        current = autostart.get(paths.APP_NAME)
        desired = autostart.default_command()
        if current is not None and current != desired:
            autostart.set_enabled(paths.APP_NAME, desired, True)
    except OSError:
        pass

    # Grandfathering must be decided from whether a config EXISTED before this
    # run: config_mod.load() creates one from defaults on a fresh install, which
    # would otherwise look like a pre-gating user.
    config_existed = os.path.exists(paths.config_path())
    cfg = config_mod.load()
    _apply_legacy_grant(cfg, config_existed)
    if args.smoke:  # deterministic, small, CPU-only for the self-test
        cfg["model"] = "small.en"
    app = ROARApp(cfg, smoke=args.smoke)
    if args.smoke:
        app.transcriber.force_device = "cpu"
    app.run()
    # Native thread pools (ctranslate2 / onnxruntime / PortAudio) intermittently
    # crash with an access violation while the interpreter finalizes (observed
    # 0xC000041D in ~1/3 of runs, native thread, no Python frame). Everything
    # we own is already closed and flushed by _quit — exit without running
    # interpreter finalization at all.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
