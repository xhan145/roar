# Read Aloud troubleshooting

## “Local Voice Pack is not installed”

The normal ROAR installer intentionally omits the model. Obtain the reviewed
offline pack from the project release channel and import it from
Settings -> Read Aloud. ROAR verifies the pinned manifest, file sizes, SHA-256
values, paths, and regular-file type before an atomic install. It will not
download a replacement.

Voice pack readiness and TTS runtime readiness are separate. A missing pack
does not mean the Python 3.12 runtime is missing, and the other way around.

### Supported import formats

Settings accepts either a folder or a `.zip`. Nothing is downloaded.

- **ROAR voice-pack .zip.** Use Import voice-pack .zip. The archive may contain
  `manifest.json` at its root, or one folder level down (for example
  `kokoro/manifest.json`).
- **Extracted folder.** Use Import voice-pack folder. `manifest.json` may sit
  in the folder you select, or in exactly one immediate subdirectory. A wrapper
  such as `%LOCALAPPDATA%\ROAR\tts` works when the only pack inside it is
  `kokoro\manifest.json`. A folder that contains more than one pack is rejected.
- **Raw Kokoro-82M folder.** A folder from hexgrad/Kokoro-82M with no
  `manifest.json` is accepted only when `config.json`, `kokoro-v1_0.pth`, and
  every voice `.pt` file listed in `tts/assets/kokoro-model-manifest.json` are
  present and every file's SHA-256 matches that manifest. ROAR then writes the
  verified `manifest.json` under `%LOCALAPPDATA%\ROAR\tts\kokoro`. A mismatched
  hash is rejected.

Zip import rejects path traversal (`../`), absolute paths, symlinks, and
Windows reparse points before anything is installed.

If import fails because the selection is not one of those formats, the message
names what was expected and points here.

### Build a release zip

On a connected machine, prepare the pack and a distributable archive. This
script is an operator tool. It is not part of the app and the app never runs it.

```powershell
py -3.12 scripts\prepare_kokoro_voice_pack.py --download --destination C:\staging\roar-kokoro --zip
```

`--zip` writes `C:\staging\roar-kokoro-voice-pack.zip` and
`C:\staging\roar-kokoro-voice-pack.zip.sha256` next to `--destination`. To pack
an offline copy instead of downloading:

```powershell
py -3.12 scripts\prepare_kokoro_voice_pack.py --source C:\upstream\Kokoro-82M --destination C:\staging\roar-kokoro --zip
```

## “Kokoro Python 3.12 runtime is not installed”

Kokoro 0.9.4 does not support ROAR's main Python 3.14 process. For development,
install Python 3.12 and run:

```powershell
py -3.12 scripts\prepare_kokoro_runtime.py --yes
```

The isolated runtime is placed under
`%LOCALAPPDATA%\ROAR\tts\runtime\Scripts\python.exe`. Settings also treats
`py -3.12` as a local runtime candidate. The Read Aloud panel reports this
runtime separately from the voice pack. `ROAR_TTS_PYTHON` is a developer-only
override for testing another interpreter. Do not point it at an untrusted
executable.

## Slow first speech

The model loads lazily. On the validated CPU system cold load was about
22.2 seconds; warm synthesis was faster than real time. Enable preload only if
you accept the startup memory/load cost. The configured idle timeout unloads
the worker.

## No selection is read

Keep text selected and invoke Read Selected Text while the target application
still has focus. Some applications do not expose a UI Automation selection.
ROAR intentionally refuses password/protected/unknown fields. The separately
opt-in Ctrl+C fallback cannot preserve image/file/custom clipboard payloads, so
it refuses them rather than destroying them.

## No audio or wrong output

Choose System default or an available output device in Settings and press Save,
then use an editable voice preview. Device changes affect the next request. A
device removed after saving produces a calm error; select another device.

## Recovery

Press Stop, then retry. Stop is idempotent. A crashed worker is unloaded and
can be started on the next request. If verification fails, re-import a trusted
pack; partial staging directories are removed and never become active.

Safe Diagnostics may contain engine version, model status/version, voice ID,
language, output-device ID, sample rate, latency, and error category. It never
contains text, phonemes, clipboard/selection content, generated audio, or a
full private model path.

## Point & Speak (Ctrl + Right-click)

Enable it in Settings -> Read Aloud. Highlight text anywhere and
Ctrl + Right-click to hear it; the same gesture stops playback. Ctrl+Right-click is consumed by ROAR (no context menu appears) so the capture
can reach the page; plain right-click is untouched everywhere. Windows does not allow reading selections from
administrator-elevated windows (UIPI) or secure surfaces; those produce the
normal calm "no selection" notice. If the gesture stops responding, toggle it
off and on in Settings.

To work in every app — including browsers and PDF viewers that don't expose a
selection to accessibility tools — Point & Speak copies the selection with
Ctrl+C (only after your gesture) and restores your clipboard afterward,
including images and copied files. If nothing is selected, nothing is copied
and you get the calm "no selection" notice.
