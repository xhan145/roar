# ROAR v0.36.0 completion report

Branch `cursor/finish-v036-precision-711a`, based on `main` (`a910a34`), which already contains `codex/v0.36.0-precision-flow` (`b111ed3`) plus the Windows Stable republish. Version convention remains `0.36.0` (`paths.APP_VERSION`). This report records what was recovered, what was changed, and what was actually run.

**Release recommendation: RC ONLY.**

## 1. Original Codex work recovered

`codex/v0.36.0-precision-flow` at `b111ed359520b71589aa75858e86c4367d9a8f2e` (2026-12-11 14:06 America/New_York) is an ancestor of `main`. `codex/v0.36.0-release-prep` (`c69464a`) is contained in that history. The working tree at start was clean. No reset, clean, or force-push was used.

Codex's Precision & Flow commits, after the release-prep merge, are:

- `218224e` session owner, at-most-once commit, recovery slot, destination checks, bounded capture
- `b7f3707` literal protection for URLs, paths, quotes, and technical identifiers
- `775d13d` Windows setup version stamp and bundled-license restriction
- `b87749d` corrupt-capture and partial Windows input tests
- `0663929`, `dcd1d7c`, `9287180`, `b111ed3` baseline, verification, benchmark, and Cloudflare notes

`main` then added only the republish:

- `d9cc548` list v0.36.0-rc.1 in Downloads
- `efebe9d` merge Precision & Flow
- `a910a34` make v0.36.0 the Windows Stable download

Those three commits are on this branch. The pull request targets `main`.

The Android port is not in this repository. It was not cloned. `python scripts/roar_versions.py --check` reports ROAR Android missing. Codex's verification note says a separate checkout was v0.8.4.

## 2. Incomplete implementations discovered

- Linux `X11Focus.destination` stored the window title in the compared tab field for every application. A title change (dirty flag, document name) failed destination equality and blocked insertion. Windows only compares browser tab titles.
- Linux destination read the title with a second `getactivewindow` call instead of the captured window id.
- `X11Injector` had no `insert_guarded` or `backspace_guarded`. The shared injector typed or pasted the whole string, then checked focus once.
- If the microphone opened after its session had already been cleared, `_open_microphone` returned without stopping the stream.
- A full final-job queue (`maxsize=1`) raised `queue.Full` on the capture thread and could leave the tray in `transcribing`.
- The tray item "Retry after focusing destination" was visible and disabled, with no action. The fob had a `retry_help` handler that no menu entry called.
- The microphone-open error told every platform to check Windows microphone access.

Codex's own verification still lists these as open, and they were not closed by the Stable republish: fresh install, upgrade, uninstall, reinstall, live editor delivery, sleep/resume, device changes, NVIDIA/CUDA, and hotkey-to-editor timing.

## 3. Implementations completed

- Linux destination identity now matches the Windows rule: browser tab titles are compared; other titles are not. The title is read from the captured window. Empty browser titles, ROAR's own process, ROAR Settings, ROAR Live Transcript, and a focus change during the query fail closed. `/proc` start time is still parsed after the final `)` in `comm`.
- X11 insertion and backspace re-check the destination every 32 characters. A focus loss before the first chunk is `NOT_SENT`. A focus loss after a chunk is `UNCERTAIN`. Guarded paste restores the previous clipboard only when it still contains the text ROAR copied.
- A microphone that becomes ready after its session is gone, or during shutdown, is stopped and discarded.
- `queue.Full` ends that dictation and returns the tray to idle instead of leaving the capture thread to die.
- Recovery UI: confirmed non-delivery offers "How to retry (Ctrl+Alt+F10)" on the fob and a tray item that explains the hotkey. Neither path inserts text, because opening the menu can move focus. Uncertain delivery does not offer retry. Ctrl+Alt+F10 remains the only insert.
- Microphone-open copy no longer names Windows.

## 4. Bugs and regressions resolved

- False "destination changed" on Linux when a non-browser window title changed during dictation.
- Unguarded X11 typing that could continue into a newly focused window and still report success if focus returned.
- Stuck input device when open completed after the session was cleared.
- Tray stuck transcribing when the single final-job slot was already full.
- Dead retry menu item.

No dictation-pipeline behavior on Windows was intentionally changed except the microphone-open sentence and the recovery menu. Windows `insert_guarded` was left as Codex wrote it.

## 5. Security and privacy findings

Reviewed, not weakened:

- Recovery text stays in the in-memory slot (`RecoverySlot`, two minutes, 400_000 bytes). Status receives `last_injection_status` only, not the transcript.
- Linux guarded paste does not overwrite a clipboard that changed after ROAR's copy.
- Destination queries that fail, hit ROAR's own windows, or lose focus return no destination.
- Licensing, trial storage, and diagnostics allowlists were not modified. `performance.FIELDS` remain numeric.
- No private signing key, dev license, or new network call was added. User-configured Flow webhooks are unchanged and still run only after a committed, entitled rule.
- The published installer is unsigned, as `CHANGELOG.md` and `docs/V036_VERIFICATION.md` already say.
- Dependency audit was not repeated. Codex's Pillow 13.0.0 note and the filelock/setuptools notes in `docs/V036_RED_TEAM.md` still stand.

## 6. Performance measurements

No new benchmark was run. `scripts/benchmark_precision_flow.py` needs a local cached model and refuses network access. This checkout has no model cache, and no model was downloaded.

Codex's recorded interleaved CPU sample, from `docs/V036_VERIFICATION.md`, is prior evidence, not a result from this environment: baseline inference 4,287.94 ms median / 7,331.57 ms p95, candidate 4,109.35 ms median / 5,723.77 ms p95, same transcript hash, preview snapshot median down about 94% in the earlier paired run. Hotkey-to-editor timing was still open in that record and was not measured here.

## 7. UI/UX improvements

- Fob recovery menu and tray item explain Ctrl+Alt+F10 when retry is safe, and do not present a disabled control.
- Uncertain insertion does not offer retry.
- Microphone errors no longer tell a Linux user to check Windows privacy settings.
- No visual redesign. Material tokens, fob geometry, and Home layout were not changed.

## 8. Platform compatibility status

- Windows remains the release platform. The guarded SendInput path, setup stamp, and Codex's Windows suite result were not re-executed here. This machine is Linux and has no WiX, no Windows interpreter, and no NVIDIA GPU.
- Linux source behavior covered by the new unit tests: destination identity, chunked insert, chunked backspace, guarded paste clipboard restore. Not covered here: a physical X11 desktop, Wayland, real pynput delivery, or an AppImage rebuild.
- Android was not in scope. It lives in a separate repository and was not cloned.

## 9. Test results with exact commands

Environment: Python 3.12.3 venv at `/tmp/roar-venv` with pytest 9.1.1, numpy, Pillow, pyperclip, cryptography, sounddevice, pystray, faster-whisper 1.2.1, and ctranslate2 4.8.0. `python3-tk` was installed after the first overlay smoke failed on a missing `tkinter`.

```text
/tmp/roar-venv/bin/python -m pytest -q --tb=line -rs
```

First full run: **13 failed, 1130 passed, 6 skipped, 1 error** in 5.87s.

Skips: Kokoro Windows process-tree, Kokoro pack unset, DPAPI, registry, PyInstaller version resource, Vulkan live fixture.

Failures and the one error are pre-existing environment or platform limits. None of those test files were edited:

| Test | Why it failed here |
|---|---|
| `test_autostart.py::test_default_command_points_at_app` | Linux default command is `~/.local/bin/roar`, not `pythonw` + `app.py` |
| `test_diagnostics.py::test_paths_are_redacted` | `D:\weird\place\roar.log` is not a path on Linux, so `basename` does not strip `weird` |
| `test_paths.py::test_source_paths_are_project_local` | Linux source paths are XDG, not the repo directory |
| `test_injector.py` SendInput and paste tests | `keyboard` is not installed; those tests type into a real Tk window |
| `test_settings_bridge.py` snippet import/export | `webview` is not installed |
| `test_settings_smoke.py`, `test_transcript_smoke.py` | `ctypes.windll` does not exist on Linux |
| `test_smoke.py` | `pynput` is not installed; a passing run would also need a local `small.en` and would not download one (`allow_download=False`) |
| `test_text_sources_everywhere.py` clipboard backup tests | explicit `Clipboard selection fallback is Windows-only` |
| `test_transcriber.py::test_transcribes_real_speech` | setup error: `powershell` is not installed |
| `test_tts_service.py::test_service_loads_once_and_returns_to_ready` | failed once with empty playback chunks, then passed alone in 0.09s. Treated as a pre-existing race. TTS code was not modified |

Overlay smoke after `python3-tk`:

```text
/tmp/roar-venv/bin/python -m pytest -q --tb=line tests/test_overlay.py::test_overlay_lifecycle_smoke tests/test_overlay.py::test_recovery_menu_explains_retry_only_when_it_is_safe
```

2 passed.

Version check:

```text
/tmp/roar-venv/bin/python scripts/roar_versions.py --check
```

Exit 0. Desktop v0.36.0. Android missing.

New tests that passed inside the full run: Linux destination equality and fail-closed cases, X11 guarded type, backspace, and paste, microphone release after a cleared session, full-queue idle recovery, recovery hint versus retry safety, fob retry explanation.

Not run: Windows pytest, Node fulfillment tests, PyInstaller, MSI, 7-Zip setup, installer install/upgrade, physical microphone speech, Vulkan, CUDA.

## 10. Files modified

- `app.py`
- `focus_x11.py`
- `inject_x11.py`
- `overlay.py`
- `CHANGELOG.md`
- `docs/V036_VERIFICATION.md`
- `tests/test_fob_wiring.py`
- `tests/test_inject_x11.py`
- `tests/test_overlay.py`
- `tests/test_session_guard.py`
- `tests/test_window_focus.py`
- `CURSOR_COMPLETION_REPORT.md`

`main`'s republish of `CHANGELOG.md`, `README.md`, `VERSIONS.md`, `docs/V036_VERIFICATION.md`, `site/data/releases.json`, and `site/index.html` is preserved. `site/data/releases.json` was not edited again.

## 11. Build artifacts and checksums

No installer, MSI, or AppImage was built in this environment. The Windows toolchain (PyInstaller on Windows, WiX, 7-Zip SFX) is not available here, and the Linux package was not rebuilt.

The published asset recorded in `site/data/releases.json` and `docs/V036_VERIFICATION.md` is:

- `ROAR-Setup-0.36.0.exe`
- 562,170,938 bytes
- SHA-256 `681c7526347121919d90dd68d12b3bc145e360804543574b747baa1ce8da08da`
- GitHub release `v0.36.0`

That digest was not recomputed here. The file was not downloaded. It does not contain the source fixes in this branch.

## 12. Versioning changes

None. `paths.APP_VERSION` stays `0.36.0`. `scripts/roar_versions.py --check` passed. The changelog section remains `v0.36.0 — 2026-12-12 — Precision & Flow`, with bullets for the fixes above. No tag was created.

## 13. Remaining blockers

- The published Windows installer predates these fixes. Shipping the fixes requires a new build on Windows.
- Install, upgrade, pending-restart, uninstall, and reinstall were not run.
- Live insertion into Windows editors and browsers was not run. Codex's unattended focus test sent zero input.
- NVIDIA/CUDA fallback was not measured.
- Physical speech accuracy was not evaluated. Codex's microphone check opened a stream and did not score speech.
- Linux X11/Wayland delivery was not exercised on a desktop.
- GitHub Actions billing and the Cloudflare Workers build were already blocked in Codex's record. They were not re-run.

No new P0 was found. The Linux false-destination and stuck-microphone cases were P1 on the platforms they affect and are fixed in source, covered by unit tests, and absent from the published executable.

## 14. Manual verification still required

- Isolated Windows profile: fresh install, upgrade from v0.35.2, restart-required install, uninstall, reinstall. Record MSI codes and the installed PE version.
- Seeded history, vocabulary, snippets, profiles, a valid license, an active or expired trial, and legacy grants survive upgrade. Core runs with no license.
- Dictate, cancel, and recover in native editors, browsers (including same-caption tabs), and elevated apps. Confirm copy, discard, Ctrl+Alt+F10 once, and no duplicate Flow actions.
- Unplug, default-input change, Bluetooth loss, permission denial, sleep/resume, and quit during inference.
- Fob states, reduced motion, keyboard access, mixed DPI, monitor disconnect.
- CUDA init and CPU fallback on an NVIDIA machine.
- Hotkey-to-editor timing on a controlled Windows desktop.
- Linux: X11 typing and paste into a real editor, browser tab change, and a non-browser title change during dictation.

## 15. Release recommendation

**RC ONLY.**

The Precision & Flow source on `main` is real and the gaps above are fixed in this branch with regression tests. That is not enough to call the shipping product done.

Exact reasons:

1. `ROAR-Setup-0.36.0.exe` (SHA-256 `681c7526347121919d90dd68d12b3bc145e360804543574b747baa1ce8da08da`) does not contain these fixes, and no replacement artifact was built.
2. Install, upgrade, and live editor delivery remain untested.
3. NVIDIA/CUDA was not validated.
4. Speech accuracy was not measured.
5. `docs/V036_VERIFICATION.md` still records those gates as open. The Stable download entry on `main` points at the older installer and was left in place.

Do not publish another GitHub release or replace the website download from this branch until a Windows build includes these fixes and the install and editor checks have results.
