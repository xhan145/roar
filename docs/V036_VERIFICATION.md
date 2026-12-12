# ROAR v0.36.0 verification

**Windows Stable publication was approved on 12 December 2026** with the full installation and upgrade matrix, live editor delivery, and NVIDIA validation still open. The v0.36.0 release asset was replaced later the same day with a rebuild from `main` at `6fe2c401da5c3bcbbe29c09ed3247b7fef3af2d2`. [GitHub release](https://github.com/xhan145/roar/releases/tag/v0.36.0)

That rebuild includes the Linux delivery and recovery fixes and the Supporter-tier removal. Its setup archive test passed. Install, upgrade, live-editor, and NVIDIA checks were not repeated for the replacement. The evidence table below records the earlier candidate.

## Tests and device evidence

| Check | Result |
|---|---|
| Windows test suite | PASS. 1,136 passed and 3 skipped in 108.72 seconds. Used the configured venv, candidate Pillow wheel, and Git Bash. |
| Main integration before Stable publication | PASS. 1,136 passed and 3 skipped in 118.46 seconds against the merged source and website tree. |
| Additional native input regressions | PASS. 33 focused session, microphone, native event and version tests, including six added cases for corrupt capture and partial event batches. |
| Skip details | Linux `fcntl` test on Windows. Kokoro verified pack was not configured. The Vulkan pytest fixture expects a separate tiny.en and JFK WAV fixture. |
| Source tray and Settings smoke | PASS in temporary Windows data directories with separate mutexes. Both the installed tray and its open Settings process were present. |
| Frozen transcript window | PASS. Built executable showed the transcript window, probed its UI and closed with exit code 0 in an isolated data directory. |
| Fulfillment tests | PASS. 32 Node tests using mocked providers. |
| Desktop version parity | PASS for `--fix` followed by `--check`. A second `--check` including the actual separate Android checkout reported its independent v0.8.4. |
| Published version parity | Before publication, `--check --github` reported source v0.36.0 and stable release v0.35.2. Stable publication brought both to v0.36.0. |
| Physical microphone | PASS for stream open, callbacks, stop and buffer release. The Windows default input opened at 16,000 Hz and returned 6,656 samples during a short capture. No speech was evaluated or persisted. |
| Live Vulkan | PASS on the local Intel Iris Xe host using the installed `small.en` assets and a 4.924-second synthetic utterance. The in-memory loopback backend returned the expected words in 1,748 ms. |
| Native window control | Windows returned a native foreground destination identity. The unattended test could not establish focus on a disposable edit window, so that run sent zero input. Controlled application delivery remains open. |
| Failure simulations | PASS for stop failure, corrupt or silent samples where exercised, unsupported sample rate, stale/duplicate results, wrong PID/start time/control/window/browser caption, cancellation, worker failure, recovery and current access gates. These use fakes. |
| Website | The pre-publication site returned HTTP 200 with v0.35.2 Windows Stable metadata and three PayPal checkout links. The Stable update regenerates the verified Windows download metadata from GitHub. |
| Remote checks at `9287180` | BLOCKED for GitHub Actions. Its billing annotation says the Linux job never started. Cloudflare Workers reported a failed build and exposed no failure detail in GitHub. Legacy Vercel blocked-account statuses are present on the baseline and candidate. |

Commands were `python -m pytest -q --tb=short -rs`, `npm.cmd test` in `fulfillment-service`, and `python scripts/roar_versions.py --fix` followed by `python scripts/roar_versions.py --check`. On Windows the test environment points `ROAR_TEST_BASH` to Git Bash, adds its `usr/bin` directory to `PATH`, and sets `PYTHONPATH` to the ignored candidate dependency folder containing Pillow 13.0.0. The isolated smoke helper routes the source tray and Settings subprocesses to temporary data paths.

## Performance

See [baseline audit](V036_BASELINE.md) for the first run and hardware. Each first-run leg performed 20 warm CPU inferences with `small.en`, CTranslate2 INT8, four threads, English and beam 1. The fixed synthetic clip produced the same text hash `b0d58ac93ffc1d1e202aac7df91e89149c7d878316e186d88fadf150c740722f` in both legs.

| Metric | Initial baseline median / p95 | Initial candidate median / p95 |
|---|---:|---:|
| Model initialization | 3,693.56 / 10,027.11 ms | 4,450.08 / 5,569.62 ms |
| Warm inference | 5,740.75 / 6,020.10 ms | 5,828.60 / 9,431.35 ms |
| Preview snapshot from two-minute capture | 10.451 / 13.397 ms | 0.203 / 0.635 ms |
| Inference process CPU, one core = 100% | 387.74 / 391.01% | 370.45 / 385.55% |
| Idle benchmark process CPU | 0 / 0% | 0 / 0% |

The snapshot removes the full cumulative audio allocation from each preview and preserves identical tail samples. The first candidate inference p95 was higher. The first runs shared the host with other workload and cannot isolate the cause. The app now records bounded hotkey-to-microphone, stop-to-text, decode, format, insert, stop-to-completion, and model-load timing. The table measures the decoder and the recorder snapshot, with live hotkey-to-delivery latency still open.

The repeat used 12 inferences per leg after the package build, with the source baseline run first and the candidate second. It sampled the Windows process working set. Transcription output hashes matched again.

| Metric | Repeat baseline median / p95 | Repeat candidate median / p95 |
|---|---:|---:|
| Model initialization | 3,544.66 / 5,919.90 ms | 1,801.04 / 3,399.53 ms |
| Warm inference | 4,428.57 / 6,609.90 ms | 5,760.20 / 6,572.74 ms |
| Preview snapshot from two-minute capture | 7.136 / 9.146 ms | 0.403 / 0.619 ms |
| Inference process CPU, one core = 100% | 370.67 / 394.44% | 379.25 / 395.49% |
| Working set | 419.36 / 419.39 MiB | 418.94 / 418.99 MiB |
| Idle benchmark process CPU | 0 / 0% | 0 / 0% |

Preview median fell about 94% in the repeat. Warm inference median rose about 30%, while p95 differed by less than 1%. The source change leaves the CPU decode path intact, and the separate legs show substantial host variation.

An interleaved CPU retest kept two warm models in the same process, loaded from the same cache with the same settings. It imported the baseline `transcriber.py` from the archived `d66a0bf` tree and alternated baseline-first and candidate-first order across eight pairs. Baseline inference was **4,287.94 ms median / 7,331.57 ms p95**. Candidate inference was **4,109.35 ms median / 5,723.77 ms p95**. Every transcript matched. The sequential median increase did not reproduce in that paired sample. The repeat supports the preview allocation improvement. Full editor delivery timing remains an open release check. This host provided no CUDA VRAM measurement.

Reproduce with `python scripts/benchmark_precision_flow.py --models-dir "<local ROAR models>" --iterations 20` using a cached English model. The benchmark refuses network model access.

## Windows package

The published replacement is `ROAR-Setup-0.36.0.exe`, 561,983,560 bytes, SHA-256 `35e2dc58b939e75d502acb5deb3d2a5dbe92cfde65a560fb6e693c624c914d4d`. The release `.exe.sha256` sidecar contains the same digest. It was built with `python -m PyInstaller roar.spec --noconfirm`, `bash scripts/build_msi.sh`, and `bash scripts/build_setup.sh`. `7za t` passed. The setup and application version resources report `0.36.0`. The bundled seed is the existing `small.en` cache, and the venv has no NVIDIA redistributable wheels. `7za x`, `msiexec /a`, and Authenticode were not re-run for this replacement.

The earlier candidate was 562,170,938 bytes, SHA-256 `681c7526347121919d90dd68d12b3bc145e360804543574b747baa1ce8da08da`, Authenticode status `NotSigned`. For that candidate, PE FileVersion `0.36.0.0` and ProductVersion `0.36.0` were on both the application and setup, and the MSI database reported ProductVersion `0.36.0`. Its SFX extraction matched the separate MSI and CAB hashes. `msiexec /a` returned 0, and seven files in the administrative image matched the PyInstaller application, runtime, model and UI hashes. The frozen payload contained the offline English `small.en` seed, Python 3.12, CTranslate2, ONNX Runtime, PortAudio, WebView assets, Settings and fob assets. Package inventory found no private key, developer or purchased license, trial file, history or user config. The license-notice directory contained only the Apache license text. That build had about 26.4 GB free at launch.

## Remaining manual checks

- Use an isolated Windows profile or VM for fresh installation, v0.35.2 upgrade, pending restart, uninstall and reinstall. Record MSI return codes and confirm the launch target and installed PE version.
- Start with seeded history, vocabulary, snippets, profiles, a valid license, an active or expired trial, and legacy grants. Compare stored data and resolved features after upgrade and uninstall/reinstall. Run Core offline with no license.
- Dictate, cancel and recover in native Windows editors, browsers including same-caption tabs, and elevated applications. Verify copy and discard, confirmed-zero retry, partial delivery and no duplicate Flow effects.
- Exercise unplug, default-input change, Bluetooth loss, permission denial, no device, sleep/resume and quit during inference. Check fob states, reduced motion, keyboard access, mixed-DPI monitors and monitor disconnect.
- Validate CUDA initialization and memory fallback on an NVIDIA system. The test host has Intel Iris Xe.
- Measure complete Windows hotkey-to-editor timing on a controlled desktop workload.

Known platform limits and commercial risks are in the [security and privacy review](V036_RED_TEAM.md).
