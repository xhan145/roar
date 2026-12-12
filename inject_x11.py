"""X11 text injection. pynput Unicode typing by default; xdotool alternative;
clipboard-paste fallback. Verified on Ubuntu 24.04 / Xorg."""
import subprocess
import time

from session_guard import Delivery


_CHUNK = 32


class X11Injector:
    def __init__(self, mode="pynput"):
        self.mode = "xdotool" if mode == "xdotool" else "pynput"
        self._kb = None

    def _controller(self):
        if self._kb is None:
            from pynput import keyboard
            self._kb = keyboard.Controller()
        return self._kb

    def type_text(self, text):
        if self.mode == "xdotool":
            subprocess.run(["xdotool", "type", "--clearmodifiers", "--", text],
                           check=False)
            return
        self._controller().type(text)

    def _paste_chord(self):
        if self.mode == "xdotool":
            subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+v"],
                           check=False)
            return
        from pynput import keyboard
        kb = self._controller()
        kb.press(keyboard.Key.ctrl)
        kb.press("v")
        kb.release("v")
        kb.release(keyboard.Key.ctrl)

    def paste_text(self, text):
        import pyperclip
        old = None
        try:
            old = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        self._paste_chord()
        time.sleep(0.8)
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass

    def insert_guarded(self, text, paste, verify):
        """Stop between chunks when the destination changes. A partial send is
        uncertain, so the caller must not retry it automatically."""
        if not verify():
            return Delivery.NOT_SENT
        if paste:
            return self._paste_guarded(text, verify)
        sent_any = False
        for offset in range(0, len(text), _CHUNK):
            if not verify():
                return Delivery.UNCERTAIN if sent_any else Delivery.NOT_SENT
            self.type_text(text[offset:offset + _CHUNK])
            sent_any = True
        return Delivery.SENT if verify() else Delivery.UNCERTAIN

    def _paste_guarded(self, text, verify):
        import pyperclip
        try:
            old = pyperclip.paste()
        except Exception:
            return Delivery.NOT_SENT
        if not verify():
            return Delivery.NOT_SENT
        try:
            pyperclip.copy(text)
        except Exception:
            return Delivery.NOT_SENT
        try:
            if not verify():
                return Delivery.NOT_SENT
            self._paste_chord()
            time.sleep(0.8)
            if verify():
                return Delivery.SENT
            return Delivery.UNCERTAIN
        finally:
            try:
                if pyperclip.paste() == text:
                    pyperclip.copy(old)
            except Exception:
                pass

    def send_backspaces(self, n):
        if self.mode == "xdotool":
            for _ in range(n):
                subprocess.run(["xdotool", "key", "--clearmodifiers", "BackSpace"],
                               check=False)
            return
        from pynput import keyboard
        kb = self._controller()
        for _ in range(n):
            kb.press(keyboard.Key.backspace)
            kb.release(keyboard.Key.backspace)

    def backspace_guarded(self, count, verify):
        if count <= 0 or not verify():
            return False
        for start in range(0, count, _CHUNK):
            if not verify():
                return False
            self.send_backspaces(min(_CHUNK, count - start))
        return bool(verify())
