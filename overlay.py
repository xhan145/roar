"""Always-on-top dictation pill + movable mic fob.

Idle, the window collapses to a small round mic dot (the fob): tap it to
toggle hands-free dictation, drag it anywhere (position persists via the
on_move callback), right-click for quick actions. While dictating it expands
into the waveform pill, centred on wherever the fob sits.

Tk runs on its own thread; every Tk touch happens there (commands posted via
a queue, drained by a tick). The overlay is cosmetic-plus — every public
method and every mouse handler is exception-proof, and dictation never
depends on it. Clicking the fob must NEVER steal keyboard focus from the app
being dictated into: the toplevel gets WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW.
If that style cannot be applied, tap/menu are disabled (drag still works)
rather than risk typing into the wrong window.
"""
import threading
import time
from collections import deque

import fob
import platform_id

PILL = "#FFFFFF"
PILL_BORDER = "#E4DEF7"
BAR_ACTIVE = "#A78BFA"   # recording
BAR_IDLE = "#DDD6FE"     # transcribing / resting
TEXT = "#4C4568"
TRANS_KEY = "#010203"   # transparentcolor => rounded pill corners
W, H = 360, 44
DOT = 40                 # fob (idle) window size — matches fob.png
N_BARS = 12
BAR_AREA_H = 20
BAR_W, BAR_STEP = 4, 7
CLUSTER_W = N_BARS * BAR_STEP - (BAR_STEP - BAR_W)  # 81

_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOOLWINDOW = 0x00000080
_GWL_EXSTYLE = -20


def bar_heights(levels, n=N_BARS, h=BAR_AREA_H):
    vals = list(levels)[-n:]
    vals = [0.0] * (n - len(vals)) + vals
    return [max(2, int(v * h)) for v in vals]


def tail_text(text, max_chars=52):
    text = " ".join((text or "").split())
    if len(text) <= max_chars:
        return text
    return "…" + text[-(max_chars - 1):]


def bar_cluster_x(has_text, w=W):
    """Bars hug the left when text shares the row, center otherwise."""
    return 18 if has_text else (w - CLUSTER_W) // 2


def menu_actions(mode, retryable=False):
    """Fob menu entries. Retry is an explanation, not an insert: the menu
    itself can move focus off the destination."""
    items = [("Scratch that", "scratch"),
             ("Read selected text", "read_selected"),
             ("Live transcript", "transcript"),
             ("Open Settings", "settings"),
             ("Hide fob", "hide")]
    if mode in {"recording", "transcribing"}:
        items.insert(0, ("Cancel dictation (Esc)", "cancel"))
    if mode == "recovery":
        extra = [("Copy recovered text", "copy_recovery"),
                 ("Discard recovered text", "discard_recovery")]
        if retryable:
            extra.append(("How to retry (Ctrl+Alt+F10)", "retry_help"))
        items[0:0] = extra
    return items


def fit_tail(text, budget_px, measure):
    """Shave chars off the head until the text fits budget_px (measured in
    real font pixels) — char-count truncation alone overflows on wide glyphs."""
    while len(text) > 2 and measure(text) > budget_px:
        text = "…" + (text[2:] if text.startswith("…") else text[1:])
    return text


class Overlay:
    def __init__(self, on_tap=None, on_menu=None, on_move=None, appearance="light"):
        self.available = False
        self.interactive = False    # False until NOACTIVATE is confirmed
        self._on_tap = on_tap
        self._on_menu = on_menu
        self._on_move = on_move
        self._cmds = {}
        self._cmd_lock = threading.Lock()
        self._levels = deque(maxlen=N_BARS)
        self._thread = None
        self._mode = "hidden"       # hidden | dot | recording | transcribing
        self._partial = ""
        self._visible = False
        self._fob_enabled = False
        self._fob_pos = None        # (x, y) of the DOT window, persisted
        self._gesture = fob.GestureClassifier()
        self._drag_origin = None    # window (x, y) at press time
        self._message = ""
        self._expires = None
        self._last_draw = None
        self._last_geometry_check = 0.0
        self._appearance = appearance
        self._reduced_motion = False
        self._scale = 1.0
        self._retryable = False

    # -- thread-side ------------------------------------------------------
    def _run(self):
        try:
            import tkinter as tk
            if platform_id.is_windows():
                import ctypes
                try:
                    dpi_context = ctypes.windll.user32.SetThreadDpiAwarenessContext
                    dpi_context.argtypes = [ctypes.c_void_p]
                    dpi_context.restype = ctypes.c_void_p
                    dpi_context(ctypes.c_void_p(-4))  # per-monitor aware v2
                except (AttributeError, OSError):
                    pass
            root = tk.Tk()
            self._reduced_motion = self._animations_disabled()
            root.withdraw()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            try:
                root.attributes("-transparentcolor", TRANS_KEY)
            except Exception:
                pass
            self._bounds = self._screen_bounds(root)
            x, y = fob.default_pos(self._bounds, DOT, DOT)
            self._fob_pos = (x, y)
            root.geometry(f"{DOT}x{DOT}+{x}+{y}")
            canvas = tk.Canvas(root, width=W, height=H, bg=TRANS_KEY,
                               highlightthickness=0)
            canvas.pack()
            import tkinter.font as tkfont
            self._font = tkfont.Font(family="Segoe UI", size=10)
            self._root, self._canvas = root, canvas
            # The fob button artwork (pre-flattened onto the transparency key
            # so the window stays round). Missing/corrupt file => vector dot.
            self._fob_img = None
            try:
                import paths
                self._fob_img = tk.PhotoImage(
                    file=paths.resource_path("fob.png"))
            except Exception:
                pass
            self.interactive = self._make_noactivate(root)
            self._bind_mouse(canvas)
            self.available = True
            root.after(33, self._tick)
            root.mainloop()
        except Exception as e:
            self.available = False
            print(f"ROAR: overlay unavailable: {e}", flush=True)

    @staticmethod
    def _animations_disabled():
        if platform_id.is_windows():
            try:
                import ctypes
                enabled = ctypes.c_int()
                if ctypes.windll.user32.SystemParametersInfoW(
                        0x1042, 0, ctypes.byref(enabled), 0):
                    return not enabled.value
            except Exception:
                pass
        return False

    @staticmethod
    def _screen_bounds(root):
        """Virtual-screen bounds (left, top, right, bottom) — all monitors."""
        if platform_id.is_windows():
            try:
                import ctypes
                gm = ctypes.windll.user32.GetSystemMetrics
                left, top = gm(76), gm(77)          # SM_X/YVIRTUALSCREEN
                return (left, top, left + gm(78), top + gm(79))
            except Exception:
                pass
        return (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())

    def _work_area(self, x, y):
        if platform_id.is_windows():
            try:
                import ctypes
                from ctypes import wintypes as wt

                class MonitorInfo(ctypes.Structure):
                    _fields_ = [("size", wt.DWORD), ("monitor", wt.RECT),
                                ("work", wt.RECT), ("flags", wt.DWORD)]

                u32 = ctypes.windll.user32
                u32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
                u32.MonitorFromPoint.restype = wt.HANDLE
                u32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MonitorInfo)]
                monitor = u32.MonitorFromPoint(wt.POINT(x, y), 2)
                info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
                if u32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    return info.work.left, info.work.top, info.work.right, info.work.bottom
            except Exception:
                pass
        return self._bounds

    def _place(self, x, y, w, h):
        # Tk's negative offsets mean "from the right/bottom", not signed
        # virtual desktop coordinates. Use the native no-activate move.
        self._canvas.configure(width=w, height=h)
        self._root.geometry(f"{w}x{h}")
        if platform_id.is_windows():
            try:
                import ctypes
                from ctypes import wintypes as wt

                u32 = ctypes.windll.user32
                u32.GetParent.argtypes = [wt.HWND]
                u32.GetParent.restype = wt.HWND
                u32.SetWindowPos.argtypes = [
                    wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, ctypes.c_int, wt.UINT]
                hwnd = u32.GetParent(self._root.winfo_id()) or self._root.winfo_id()
                if u32.SetWindowPos(hwnd, None, x, y, w, h, 0x14):
                    return
            except Exception:
                pass
        self._root.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

    @staticmethod
    def _make_noactivate(root):
        """Apply WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW so clicks never move
        keyboard focus off the dictation target. Returns True when the fob may
        be interactive. Non-Windows: interactive without the style (the Linux
        port is experimental and X11 focus semantics differ)."""
        if not platform_id.is_windows():
            return True
        try:
            import ctypes
            from ctypes import wintypes as wt
            user32 = ctypes.windll.user32
            root.update_idletasks()
            user32.GetParent.argtypes = [wt.HWND]
            user32.GetParent.restype = wt.HWND
            hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
            get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            get_long.argtypes, get_long.restype = [wt.HWND, ctypes.c_int], ctypes.c_ssize_t
            set_long.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
            set_long.restype = ctypes.c_ssize_t
            style = get_long(hwnd, _GWL_EXSTYLE)
            set_long(hwnd, _GWL_EXSTYLE,
                     style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW)
            applied = get_long(hwnd, _GWL_EXSTYLE)
            if not (applied & _WS_EX_NOACTIVATE):
                raise OSError("style did not stick")
            return True
        except Exception as e:
            print(f"ROAR: fob is display-only (no-activate failed: {e})",
                  flush=True)
            return False

    def _bind_mouse(self, canvas):
        canvas.bind("<ButtonPress-1>", self._on_press)
        canvas.bind("<B1-Motion>", self._on_drag)
        canvas.bind("<ButtonRelease-1>", self._on_release)
        canvas.bind("<ButtonPress-3>", self._on_context)

    # mouse handlers run on the Tk thread; each is exception-proof so a
    # callback bug can degrade the fob but never kill the overlay
    def _on_press(self, ev):
        try:
            self._gesture.press(ev.x_root, ev.y_root)
            self._drag_origin = (self._root.winfo_x(), self._root.winfo_y())
        except Exception:
            pass

    def _on_drag(self, ev):
        try:
            offset = self._gesture.move(ev.x_root, ev.y_root)
            if offset is None or self._drag_origin is None:
                return
            w, h = self._win_size()
            x = self._drag_origin[0] + offset[0]
            y = self._drag_origin[1] + offset[1]
            x, y = fob.clamp_pos(x, y, w, h, self._work_area(ev.x_root, ev.y_root))
            self._place(x, y, w, h)
        except Exception:
            pass

    def _on_release(self, ev):
        try:
            gesture = self._gesture.release()
            if gesture == "drag":
                # persist the DOT-equivalent anchor: when released while the
                # pill is expanded, keep the pill's centre as the dot's centre
                x, y = self._root.winfo_x(), self._root.winfo_y()
                w, h = self._win_size()
                self._fob_pos = fob.clamp_pos(x + w // 2 - DOT // 2,
                                              y + h // 2 - DOT // 2,
                                              DOT, DOT, self._work_area(x, y))
                if self._on_move:
                    self._safe_callback(self._on_move, *self._fob_pos)
            elif gesture == "tap" and self.interactive and self._on_tap:
                self._safe_callback(self._on_tap)
        except Exception:
            pass
        finally:
            self._drag_origin = None

    def _on_context(self, ev):
        if not (self.interactive and self._on_menu):
            return
        try:
            import tkinter as tk
            menu = tk.Menu(self._root, tearoff=0)
            for label, action in menu_actions(self._mode, self._retryable):
                menu.add_command(
                    label=label,
                    command=lambda a=action: self._safe_callback(
                        self._on_menu, a))
            menu.tk_popup(ev.x_root, ev.y_root)
            menu.grab_release()
        except Exception:
            pass

    @staticmethod
    def _safe_callback(fn, *args):
        try:
            fn(*args)
        except Exception as e:
            print(f"ROAR: fob callback failed: {e}", flush=True)

    def _win_size(self):
        w, h = (DOT, DOT) if self._mode == "dot" else (W, H)
        return round(w * self._scale), round(h * self._scale)

    def _dpi_scale(self):
        if platform_id.is_windows():
            try:
                import ctypes
                from ctypes import wintypes as wt
                u32 = ctypes.windll.user32
                u32.GetDpiForWindow.argtypes = [wt.HWND]
                u32.GetDpiForWindow.restype = wt.UINT
                dpi = u32.GetDpiForWindow(
                    u32.GetParent(self._root.winfo_id()) or self._root.winfo_id())
                if dpi:
                    return min(3.0, max(1.0, dpi / 96))
            except (AttributeError, OSError):
                pass
        return 1.0

    def _apply_mode(self):
        """Size + place the window for the current mode (Tk thread only)."""
        if self._mode == "hidden":
            self._visible = False
            self._root.withdraw()
            return
        area = self._work_area(*self._fob_pos)
        dot = round(DOT * self._scale)
        self._fob_pos = fob.clamp_pos(*self._fob_pos, dot, dot, area)
        w, h = self._win_size()
        x, y = (self._fob_pos if self._mode == "dot" else
                fob.expand_anchor(*self._fob_pos, dot, w, h, area))
        self._place(x, y, w, h)
        self._visible = True
        self._root.deiconify()

    def _tick(self):
        with self._cmd_lock:
            commands, self._cmds = self._cmds, {}
        for callback in commands.values():
            try:
                callback()
            except Exception:
                pass
        if self._visible:
            try:
                now = time.monotonic()
                if self._expires is not None and now >= self._expires:
                    self._rest()
                if now - self._last_geometry_check >= 1 and self._drag_origin is None:
                    self._last_geometry_check = now
                    self._bounds = self._screen_bounds(self._root)
                    area = self._work_area(*self._fob_pos)
                    scale = self._dpi_scale()
                    dot = round(DOT * scale)
                    anchor = fob.clamp_pos(*self._fob_pos, dot, dot, area)
                    if anchor != self._fob_pos or scale != self._scale:
                        self._scale = scale
                        self._font.configure(size=-round(13 * scale))
                        self._apply_mode()
                levels = self._levels.copy() if self._mode == "recording" else ()
                signature = (self._mode, self._partial, self._message, tuple(levels),
                             self._appearance, self._scale)
                if signature != self._last_draw:
                    self._draw(levels)
                    self._last_draw = signature
            except Exception:
                pass
        try:
            # 30 fps only while the animated pill shows; the static dot and
            # the hidden state idle at 4 Hz.
            fast = self._visible and self._mode == "recording"
            self._root.after((125 if self._reduced_motion else 50) if fast else 125, self._tick)
        except Exception:
            pass

    def _draw(self, levels=()):
        if self._mode == "dot":
            self._draw_dot()
            return
        c = self._canvas
        c.delete("all")
        dark = self._appearance == "dark"
        pill, border, ink = ("#292434", "#514768", "#F3EDFF") if dark else (PILL, PILL_BORDER, TEXT)
        r = H // 2  # capsule: fully rounded ends
        c.create_polygon(
            r, 2, W - r, 2, W - 2, 2, W - 2, r, W - 2, H - r, W - 2, H - 2,
            W - r, H - 2, r, H - 2, 2, H - 2, 2, H - r, 2, r, 2, 2,
            smooth=True, fill=pill, outline=border)
        txt = self._message or self._partial or "Listening • Esc to cancel"
        mid = H // 2
        text_x = 19
        if self._mode == "recording":
            for i, bh in enumerate(bar_heights(levels)):
                x0 = 18 + i * BAR_STEP
                c.create_rectangle(x0, mid - bh // 2, x0 + BAR_W, mid + bh // 2,
                                   fill=BAR_ACTIVE, outline="")
            text_x += CLUSTER_W + 14
        else:
            marker = {"error": "#DB925C", "recovery": "#DB925C", "completed": "#71AA88"}
            c.create_oval(17, mid - 4, 25, mid + 4, fill=marker.get(self._mode, BAR_ACTIVE),
                          outline="")
            text_x = 36
        shown = fit_tail(txt, (W - text_x - 16) * self._scale, self._font.measure)
        c.create_text(text_x, mid, text=shown, fill=ink, font=self._font, anchor="w")
        c.scale("all", 0, 0, self._scale, self._scale)

    def _draw_dot(self):
        c = self._canvas
        c.delete("all")
        if self._fob_img is not None and self._scale == 1:
            c.create_image(0, 0, anchor="nw", image=self._fob_img)
            return
        d = DOT
        c.create_oval(2, 2, d - 2, d - 2, fill=PILL, outline=BAR_ACTIVE,
                      width=2)
        c.create_line(13, 28, 13, 12, 22, 12, 26, 15, 26, 19, 22, 21,
                      13, 21, fill=TEXT, width=2, joinstyle="round")
        c.create_line(20, 21, 27, 28, fill=TEXT, width=2)
        c.scale("all", 0, 0, self._scale, self._scale)

    # -- public, thread-safe, exception-proof ------------------------------
    def _post(self, name, fn):
        with self._cmd_lock:
            self._cmds.pop(name, None)
            self._cmds[name] = fn

    def start(self):
        try:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        except Exception as e:
            print(f"ROAR: overlay thread failed: {e}", flush=True)

    def set_fob(self, enabled, pos=None):
        """Show/hide the idle mic dot; `pos` is a persisted [x, y] or None."""
        def f():
            self._fob_enabled = bool(enabled)
            valid = fob.validate_pos(pos, DOT, DOT, self._bounds)
            if valid:
                self._fob_pos = valid
            if self._mode in ("hidden", "dot"):
                self._mode = "dot" if self._fob_enabled else "hidden"
                self._apply_mode()
        self._post("fob", f)

    def push_level(self, v):
        try:
            self._levels.append(float(v))
        except Exception:
            pass

    def set_appearance(self, appearance):
        self._post("theme", lambda: setattr(self, "_appearance", appearance))

    def show_recording(self):
        def f():
            self._levels.clear()
            self._mode = "recording"
            self._partial = ""
            self._message = ""
            self._expires = None
            self._retryable = False
            self._apply_mode()
        self._post("mode", f)

    def set_partial(self, text):
        def f():
            if self._mode == "recording":
                self._partial = tail_text(text)
        self._post("partial", f)

    def show_transcribing(self):
        self.show_status("transcribing", "Transcribing • Esc to cancel")

    def show_status(self, mode, message, seconds=None, retryable=False):
        def f():
            self._mode = mode
            self._message = message
            self._partial = ""
            self._retryable = bool(retryable) and mode == "recovery"
            self._expires = time.monotonic() + seconds if seconds is not None else None
            self._apply_mode()
        self._post("mode", f)

    def _rest(self):
        self._partial = self._message = ""
        self._expires = None
        self._retryable = False
        self._mode = "dot" if self._fob_enabled else "hidden"
        self._apply_mode()

    def hide(self):
        """Dictation finished: collapse back to the fob dot (or vanish when
        the fob is disabled — exactly the old behavior)."""
        self._post("mode", self._rest)

    def stop(self):
        def f():
            self._root.quit()
        self._post("stop", f)
