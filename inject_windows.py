"""Windows input, including checked SendInput for session-bound delivery."""
import ctypes
from ctypes import wintypes as wt
import time

from session_guard import Delivery


_ULONG_PTR = ctypes.c_size_t


class _Key(ctypes.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", _ULONG_PTR)]


class _Mouse(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", _ULONG_PTR)]


class _InputValue(ctypes.Union):
    _fields_ = [("key", _Key), ("mouse", _Mouse)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("value", _InputValue)]


def _events(vk, scan=0, flags=0):
    return [_Input(1, _InputValue(key=_Key(vk, scan, flags | up, 0, 0)))
            for up in (0, 2)]


def _text_events(text):
    events = []
    for char in text:
        if char in "\n\r\t":
            events.extend(_events(9 if char == "\t" else 13))
            continue
        units = char.encode("utf-16-le")
        for offset in range(0, len(units), 2):
            events.extend(_events(0, int.from_bytes(units[offset:offset + 2], "little"), 4))
    return events


def _send(events):
    send = ctypes.windll.user32.SendInput
    send.argtypes = [wt.UINT, ctypes.POINTER(_Input), ctypes.c_int]
    send.restype = wt.UINT
    return send(len(events), (_Input * len(events))(*events), ctypes.sizeof(_Input))


def _modifiers_released(verify):
    pressed = ctypes.windll.user32.GetAsyncKeyState
    deadline = time.monotonic() + 0.5
    while verify():
        if not any(pressed(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5b, 0x5c)):
            return True
        if time.monotonic() >= deadline:
            break
        time.sleep(.02)
    return False


class WindowsInjector:
    def insert_guarded(self, text, paste, verify):
        if not _modifiers_released(verify):
            return Delivery.NOT_SENT
        if paste:
            return self._paste_guarded(text, verify)
        sent_any = False
        for offset in range(0, len(text), 32):
            events = _text_events(text[offset:offset + 32])
            if not verify():
                return Delivery.UNCERTAIN if sent_any else Delivery.NOT_SENT
            sent = _send(events)
            if sent != len(events):
                return Delivery.UNCERTAIN if sent_any or sent else Delivery.NOT_SENT
            sent_any = True
        return Delivery.SENT if verify() else Delivery.UNCERTAIN

    def backspace_guarded(self, count, verify):
        if not _modifiers_released(verify):
            return False
        for start in range(0, count, 32):
            events = _events(0x08) * min(32, count - start)
            if not verify() or _send(events) != len(events):
                return False
        return verify()

    def _paste_guarded(self, text, verify):
        import pyperclip

        user32 = ctypes.windll.user32
        sequence = user32.GetClipboardSequenceNumber
        sequence.restype = wt.DWORD
        before = sequence()
        # Do not overwrite a clipboard that contains only non-text data.
        if user32.CountClipboardFormats() and not user32.IsClipboardFormatAvailable(13):
            return Delivery.NOT_SENT
        try:
            old = pyperclip.paste()
        except Exception:
            return Delivery.NOT_SENT
        if sequence() != before or not verify():
            return Delivery.NOT_SENT
        pyperclip.copy(text)
        ours = sequence()
        try:
            if not verify() or sequence() != ours:
                return Delivery.NOT_SENT
            ctrl_down, ctrl_up = _events(0x11)
            events = [ctrl_down, *_events(0x56), ctrl_up]
            sent = _send(events)
            if sent and sent < len(events):
                _send([ctrl_up])
            if sent:
                time.sleep(0.8)  # allow the receiving app to read the clipboard
            if sent == len(events) and verify():
                return Delivery.SENT
            return Delivery.UNCERTAIN if sent else Delivery.NOT_SENT
        finally:
            # Respect clipboard changes made by the user or receiving app.
            if sequence() == ours:
                try:
                    pyperclip.copy(old)
                except Exception:
                    pass

    def type_text(self, text):
        import keyboard
        keyboard.write(text, delay=0)

    def paste_text(self, text):
        import keyboard, pyperclip
        old = None
        try:
            old = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        keyboard.send("ctrl+v")
        time.sleep(0.8)
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass

    def send_backspaces(self, n):
        import keyboard
        for _ in range(n):
            keyboard.send("backspace")

    def send_hotkey(self, keys):
        """Send a chord like 'ctrl+shift+t' (Flow hotkey action)."""
        import keyboard
        keyboard.send(keys)
