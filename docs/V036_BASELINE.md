# ROAR v0.36.0 baseline

The Windows source baseline is `d66a0bf`. [PR #7](https://github.com/xhan145/roar/pull/7) had already merged source version 0.36.0 and the official pricing URL. Its eight-file change did not modify dictation. GitHub and the Cloudflare manifest both offered v0.35.2 Windows Stable, 908,794,228 bytes, SHA-256 `ed7180f00bd4a3c923c97eeb8b84c43f263b0fced9aa38d903489eed4ad768e3`. Linux remained Preview and Android was independently versioned. [Published release](https://github.com/xhan145/roar/releases/tag/v0.35.2) · [Cloudflare manifest](https://getroar.tech/data/releases.json)

| Area audited | Observed baseline | Implementation direction |
|---|---|---|
| App, focus and injection | One tray state, separate partial generation, mutable target fields, and no final-result identity. The final path allowed unverified target queries, checked only a foreground handle, ignored an injector failure, and could record success and arm Scratch That. Read-back callbacks outlived their original session. | Keep one session owner, capture immutable destination identity, add an at-most-once commit, and return delivery certainty. |
| Gesture, hotkey and fob | The global PTT hook already filtered chord edges. Windows toggle used the keyboard package default down trigger. A deferred timer did not own a session. Tk used a nonactivating fob and waveform, but the overlay had an unbounded command queue and redrew static frames. Virtual bounds could include unreachable points between displays. | Retain the fob and hotkey architecture. Bind deferred work to a session, edge-trigger toggle, coalesce updates, place within a display work area, and give each outcome clear feedback. |
| Recorder and transcriber | One warm model normally handled all dictations. Preview concatenated and copied the complete capture before trimming to 15 seconds. Each preview scheduled another timer. The recorder opened only 16 kHz, could retain previous buffers after stop, and did not expose stream health. Tests and the installed checkout are distinct from a physical microphone check. | Materialize the preview tail directly, keep one final job, bound capture, negotiate nominal input rate, and isolate device open/close from input callbacks. |
| Formatter, profiles, corrections and Flow | Existing pure modules cover commands, snippets, correction pairs and license-gated profiles. Profiles consulted the app focused at decode time. Replacement phrases could match inside technical literals. Trusted scripted actions already required an explicit rule and entitlement. No baseline test moved focus inside insertion or cancelled a pending result. | Use the recording-time app profile, protect literal spans, keep access gates at delivery time, and exercise cancellation, stale callbacks, partial delivery and local recovery. |
| Settings, status, diagnostics and history | The existing separate Settings process uses a small status file. Several fields were allowlisted, but simultaneous writers used the same temporary name and the Home live badge aged out during a long idle. History and audio retention already have separate controls. | Keep Settings lightweight. Add numeric summaries and active engine/model facts, serialize status writes, and keep recovery out of history, retained audio and logs. |
| Licensing, paths and packaging | Canonical desktop version lives in `paths.py`. Pricing and signed offline license/trial/grant paths already exist. WiX and SFX tooling were available. The existing checkout held an older locally built 0.36.0 file whose filename is insufficient evidence. | Reuse production keys and entitlements. Build from the candidate in the isolated checkout and verify the PE, MSI, CAB and SFX. |

The initial full command was `venv/Scripts/python.exe -m pytest -q` with the configured Windows virtual environment. It produced **1,082 passed, 3 skipped, 3 failed, 13 setup errors**. The purchase test still asserted the GitHub Pages host. Two smoke subprocesses collided with the installed tray and open Settings mutexes. Linux shell fixtures found the WSL alias without a usable Bash. The 17 Linux packaging tests passed separately using the existing Git Bash and its utilities. Those tests exercise shell fixtures and assets, with physical Linux validation outside this release.

## Initial measurements

Windows 11 Home build 26300, Intel Core i7-1255U, 16 GB RAM, Intel Iris Xe. The local benchmark synthesized a 4.924-second English utterance with Windows System.Speech and ran cached `small.en` in CTranslate2 CPU INT8, four threads, beam 1. It used 20 timed inferences, five model loads, 500 simulated two-minute capture snapshots and three idle CPU samples. Times use monotonic clocks, and p95 is the nearest rank. The first baseline run shared the host with the full test suite.

| Stage | Median | p95 |
|---|---:|---:|
| Model initialization | 3,693.56 ms | 10,027.11 ms |
| Warm inference | 5,740.75 ms | 6,020.10 ms |
| Preview snapshot | 10.451 ms | 13.397 ms |
| Inference process CPU, one core = 100% | 387.74% | 391.01% |
| Idle benchmark process CPU | 0% | 0% |

These timings cover offline inference and a simulated recorder buffer. Hotkey-to-recording, stop-to-result, cleanup, insertion, completion and live app resource usage need instrumentation or a controlled desktop workload. See [candidate verification](V036_VERIFICATION.md) for the release evidence.
