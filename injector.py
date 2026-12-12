"""Text injection: platform backend types into the focused app, with a
clipboard-paste fallback. Backend picked by platform_id + ROAR_INJECT_BACKEND."""
import os

import platform_id
from session_guard import Delivery

# Backstop: never fire a runaway injection into the focused app. Real
# dictations are a few hundred chars; snippets are capped at 2000 and the
# {clipboard} variable at 10k, so anything near this is a bug upstream.
MAX_PASTE = 100_000


def prepare(text):
    """Final injectable string (trailing space added), or None when empty.
    A bare newline (spoken 'new line' alone) is injectable."""
    if not text:
        return None
    if not text.strip():
        return text if "\n" in text else None
    return text if text.endswith("\n") else text + " "


def _select_backend():
    if platform_id.is_linux():
        from inject_x11 import X11Injector          # Task 6
        return X11Injector(os.environ.get("ROAR_INJECT_BACKEND", "pynput"))
    from inject_windows import WindowsInjector
    return WindowsInjector()


_BACKEND = _select_backend()


def inject_text(text, paste_fallback=False) -> bool:
    out = prepare(text)
    if out is None:
        return False
    if len(out) > MAX_PASTE:
        print(f"ROAR: injection refused — {len(out)} chars exceeds the "
              f"{MAX_PASTE} safety bound", flush=True)
        return False
    try:
        if paste_fallback:
            _BACKEND.paste_text(out)
        else:
            _BACKEND.type_text(out)
        return True
    except Exception as e:
        print(f"ROAR: injection failed ({e})", flush=True)
        return False


def inject_guarded(text, paste_fallback, verify):
    """Return delivery certainty. The platform backend owns the final check."""
    out = prepare(text)
    if out is None or len(out) > MAX_PASTE or not verify():
        return Delivery.NOT_SENT
    try:
        guarded = getattr(_BACKEND, "insert_guarded", None)
        if guarded is not None:
            return guarded(out, paste_fallback, verify)
        if paste_fallback:
            _BACKEND.paste_text(out)
        else:
            _BACKEND.type_text(out)
        return Delivery.SENT if verify() else Delivery.UNCERTAIN
    except Exception as exc:
        print(f"ROAR: guarded insertion failed ({type(exc).__name__})", flush=True)
        return Delivery.UNCERTAIN


def send_backspaces(n) -> bool:
    try:
        _BACKEND.send_backspaces(int(n))
        return True
    except Exception as e:
        print(f"ROAR: send_backspaces failed ({e})", flush=True)
        return False


def backspace_guarded(count, verify):
    if not verify():
        return False
    guarded = getattr(_BACKEND, "backspace_guarded", None)
    return guarded(count, verify) if guarded else send_backspaces(count) and verify()


def send_hotkey(keys) -> bool:
    """Send a key chord ('ctrl+shift+t') for Flow's hotkey action. Raises
    RuntimeError on platforms whose backend has no chord support — callers
    (actions.execute) isolate the failure."""
    backend_send = getattr(_BACKEND, "send_hotkey", None)
    if backend_send is None:
        raise RuntimeError("hotkey chords are not supported on this platform")
    backend_send(keys)
    return True
