"""Ultron's home in the taskbar: a small capsule docked inside the taskbar's left corner.

It is a real child window of the taskbar (Shell_TrayWnd), like TrafficMonitor, so it
moves and hides with the taskbar and never floats over full-screen apps. Drawn with
Pillow into a per-pixel-alpha layered window; it only animates while Ultron is active,
and sits still (no CPU) when idle. Left click opens the chat panel, right click a menu.
If Explorer restarts, the capsule docks itself again.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import threading
import time
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
                                   wt.HINSTANCE, wt.LPVOID]
user32.FindWindowW.restype = wt.HWND
user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.LoadCursorW.restype = ctypes.c_void_p
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.SetCursor.argtypes = [ctypes.c_void_p]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wt.HWND, ctypes.c_void_p]

WM_DESTROY, WM_TIMER, WM_MOUSEMOVE, WM_LBUTTONUP, WM_RBUTTONUP = 0x2, 0x113, 0x200, 0x202, 0x205
WM_MOUSELEAVE, WM_SETCURSOR, WM_NULL, WM_APP = 0x2A3, 0x20, 0x0, 0x8000
WS_CHILD, WS_VISIBLE, WS_CLIPSIBLINGS, WS_POPUP = 0x40000000, 0x10000000, 0x04000000, 0x80000000
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x80, 0x08000000
ANIM_TIMER, WATCH_TIMER = 1, 2

FONT_DIR = r"C:\Windows\Fonts"

LABELS = {"idle": "Ready", "listening": "Listening", "thinking": "Thinking", "working": "Working",
          "speaking": "Speaking", "paused": "Paused", "off": "Off", "starting": "Starting"}
ACTIVE = {"listening", "thinking", "working", "speaking", "starting"}


class _WNDCLASSEX(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", ctypes.c_void_p),
                ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


class _BIH(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("w", wt.LONG), ("h", wt.LONG), ("planes", wt.WORD),
                ("bits", wt.WORD), ("comp", wt.DWORD), ("img", wt.DWORD), ("xp", wt.LONG),
                ("yp", wt.LONG), ("used", wt.DWORD), ("imp", wt.DWORD)]


class _BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                ("fmt", ctypes.c_ubyte)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]


class _TME(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD), ("hwndTrack", wt.HWND),
                ("dwHoverTime", wt.DWORD)]


def taskbar() -> tuple[int, tuple[int, int, int, int]] | None:
    h = user32.FindWindowW("Shell_TrayWnd", None)
    if not h:
        return None
    r = wt.RECT()
    user32.GetWindowRect(h, ctypes.byref(r))
    return h, (r.left, r.top, r.right, r.bottom)


def taskbar_centered() -> bool:
    """Windows 11 default is centred icons, leaving the left corner free."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            return winreg.QueryValueEx(k, "TaskbarAl")[0] != 0
    except OSError:
        return True


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    for f in name.split("|"):
        try:
            return ImageFont.truetype(f"{FONT_DIR}\\{f}", size)
        except OSError:
            continue
    return ImageFont.load_default()


class TaskbarPill:
    def __init__(self, on_click: Callable[[], None], on_menu: Callable[[int], None],
                 menu_state: Callable[[], dict]) -> None:
        self.on_click, self.on_menu, self.menu_state = on_click, on_menu, menu_state
        self.state, self.caption, self.level = "idle", "", 0.0
        self.hover = False
        self.hwnd = None
        self.owner = None
        self.parent = None
        self.dpi = 96
        self.size = (0, 0)
        self._anim = False
        self._t0 = time.time()
        self._wndproc = WNDPROC(self._proc)  # keep a reference: ctypes callbacks die if collected
        self._ready = threading.Event()
        self._fonts: dict = {}
        threading.Thread(target=self._thread, daemon=True, name="ultron-pill").start()

    # ---------------- public (any thread) ----------------
    def set_state(self, state: str, caption: str | None = None) -> None:
        self.state = state
        if caption is not None:
            self.caption = " ".join(caption.split())
        elif state in ("idle", "paused", "off"):
            self.caption = ""
        self._poke()

    def set_level(self, level: float) -> None:
        self.level = max(0.0, min(1.0, level))

    def rect(self) -> tuple[int, int, int, int] | None:
        if not self.hwnd:
            return None
        r = wt.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def _poke(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP + 1, 0, 0)

    # ---------------- window thread ----------------
    def _thread(self) -> None:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2, like Explorer
        hinst = kernel32.GetModuleHandleW(None)
        wc = _WNDCLASSEX()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEX)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32649))  # hand
        wc.lpszClassName = "UltronPill"
        user32.RegisterClassExW(ctypes.byref(wc))
        self.owner = user32.CreateWindowExW(WS_EX_TOOLWINDOW, "UltronPill", "UltronPillOwner",
                                            WS_POPUP, 0, 0, 0, 0, None, None, hinst, None)
        self._dock(hinst)
        user32.SetTimer(self.owner, WATCH_TIMER, 2000, None)
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _dock(self, hinst=None) -> None:
        tb = taskbar()
        if not tb:
            return
        self.parent, _ = tb
        hinst = hinst or kernel32.GetModuleHandleW(None)
        self.hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, "UltronPill", "UltronPill",
            WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS, 0, 0, 10, 10, self.parent, None, hinst, None)
        if not self.hwnd:
            return
        self.dpi = user32.GetDpiForWindow(self.parent) or 96
        self._raise()
        self._render()

    def _raise(self) -> None:
        """Sit above the taskbar's own XAML content, or it paints over us."""
        user32.GetWindow.restype = wt.HWND
        if self.hwnd and user32.GetWindow(self.parent, 5) != self.hwnd:  # GW_CHILD = top child
            user32.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def _scale(self) -> float:
        return self.dpi / 96.0

    def _placement(self, w: int, h: int) -> tuple[int, int]:
        tb = taskbar()
        if not tb:
            return 0, 0
        _, (l, t, r, b) = tb
        th = b - t
        y = (th - h) // 2
        if taskbar_centered():
            return int(10 * self._scale()), y
        tray = user32.FindWindowExW(self.parent, None, "TrayNotifyWnd", None)
        tr = wt.RECT()
        if tray and user32.GetWindowRect(tray, ctypes.byref(tr)):
            return tr.left - l - w - int(8 * self._scale()), y
        return (r - l) - w - int(260 * self._scale()), y

    # ---------------- drawing ----------------
    def _f(self, key: str, name: str, size: int):
        k = (key, size)
        if k not in self._fonts:
            self._fonts[k] = _font(name, size)
        return self._fonts[k]

    def _mark(self, size: int, glow: float, dim: bool) -> Image.Image:
        """The logo, cached at 9 glow levels so animating costs a paste, not a redraw."""
        key = ("mark", size, round(glow * 8), dim)
        if key not in self._fonts:
            from ultron_logo import render

            self._fonts[key] = render(size, glow=round(glow * 8) / 8, dim=dim)
        return self._fonts[key]

    def _image(self) -> Image.Image:
        scale = self._scale()
        tb = taskbar()
        th = (tb[1][3] - tb[1][1]) if tb else int(48 * scale)
        h = max(24, min(round(38 * scale), th - round(8 * scale)))
        active = self.state in ACTIVE
        dim = self.state in ("off", "paused")
        listening = self.state == "listening"
        caption = self.caption
        label = LABELS.get(self.state, "Ready")
        if listening:
            caption = ""
        if self.state == "idle" and caption:
            label, caption = "Ultron", caption
        elif self.state == "idle":
            label = "Ultron"
        title = self._f("title", "seguisb.ttf|segoeuib.ttf", max(11, round(h * (.35 if caption else .38))))
        detail = self._f("detail", "segoeui.ttf", max(10, round(h * .29)))
        inset = round(6 * scale)
        left = h + round(5 * scale)
        tail = round((43 if active else 27) * scale)
        limit = round(320 * scale) - left - tail
        if detail.getlength(caption) > limit:
            while caption and detail.getlength(caption + "\u2026") > limit:
                caption = caption[:-1]
            caption += "\u2026"
        w = round(left + max(title.getlength(label), detail.getlength(caption)) + tail)
        ticks = time.monotonic()
        # Cache the anti-aliased capsule, including the fine gradient border.
        key = (w, h, self.hover, active, dim)
        if key != getattr(self, "_surface_key", None):
            factor = 3
            width, height = w * factor, h * factor
            img = Image.new("RGBA", (width, height))
            draw = ImageDraw.Draw(img)
            rim = (65, 107, 145) if active or self.hover else (55, 68, 96)
            fill = (18, 34, 57, 252) if self.hover else (10, 18, 35, 249)
            draw.rounded_rectangle((0, 0, width - 1, height - 1), height / 2, fill, rim, factor)
            self._surface = img.resize((w, h), Image.Resampling.LANCZOS)
            self._surface_key = key
        img = self._surface.copy()
        d = ImageDraw.Draw(img)
        size = h - round(5 * scale)
        glow = .3 if dim else .85 if not active else .7 + .3 * math.sin(ticks * 5)
        img.alpha_composite(self._mark(size, glow, dim), (inset, (h - size) // 2))
        color = (157, 170, 192) if dim else (235, 243, 255)
        d.text((left, h * (.31 if caption else .47)), label, fill=color, font=title, anchor="lm")
        if caption:
            d.text((left, h * .71), caption, fill=(163, 187, 217), font=detail, anchor="lm")
        cy = h // 2
        if active:
            for i in range(7):
                v = (.5 + .5 * math.sin(ticks * 7 - i * 1.4))
                amount = (.14 + self.level * .86) if listening else .46 + .50 * self.level
                length = max(2, round(h * (.09 + .5 * amount * v)))
                x = w - tail + round((6 + 4 * i) * scale)
                d.rounded_rectangle((x, cy - length // 2, x + max(1, round(2.4 * scale) - 1),
                                     cy + length // 2), 2, fill=(87 + i * 13, 233 - i * 15, 250))
        else:
            x, r = w - round(14 * scale), max(2, round(2.5 * scale))
            enabled = self.menu_state().get("wake", False)
            color = (97, 234, 210) if enabled and not dim else (119, 133, 154)
            d.ellipse((x - r, cy - r, x + r, cy + r), fill=color)
        return img

    def _render(self) -> None:
        if not self.hwnd:
            return
        img = self._image()
        w, h = img.size
        a = np.asarray(img, dtype=np.uint16)
        alpha = a[..., 3:4]
        rgb = (a[..., :3] * alpha + 127) // 255
        bgra = np.dstack([rgb[..., 2], rgb[..., 1], rgb[..., 0], alpha[..., 0]]).astype(np.uint8)
        x, y = self._placement(w, h)
        if (w, h) != self.size or (x, y) != getattr(self, "_pos", None):
            user32.SetWindowPos(self.hwnd, None, x, y, w, h, 0x0010)  # NOACTIVATE, to the top
            self.size, self._pos = (w, h), (x, y)
        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        bits = ctypes.c_void_p()
        bih = _BIH(ctypes.sizeof(_BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bmp = gdi32.CreateDIBSection(mem, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(mem, bmp)
        ctypes.memmove(bits, bgra.tobytes(), w * h * 4)
        size = _SIZE(w, h)
        src = wt.POINT(0, 0)
        blend = _BLEND(0, 0, 255, 1)
        user32.UpdateLayeredWindow(self.hwnd, screen, None, ctypes.byref(size), mem,
                                   ctypes.byref(src), 0, ctypes.byref(blend), 2)
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)
        want_anim = self.state in ACTIVE
        if want_anim != self._anim:
            self._anim = want_anim
            if want_anim:
                user32.SetTimer(self.hwnd, ANIM_TIMER, 66, None)  # ~15 fps, only while active
            else:
                user32.KillTimer(self.hwnd, ANIM_TIMER)

    # ---------------- menu ----------------
    def _menu(self) -> None:
        st = self.menu_state()
        m = user32.CreatePopupMenu()
        GRAY, CHECK, SEP = 0x1, 0x8, 0x800
        user32.AppendMenuW(m, 0, 1, "Open Ultron\tCtrl, Ctrl")
        user32.AppendMenuW(m, 0, 13, "Tasks and agents")
        user32.AppendMenuW(m, 0, 10, "Microphone\tCtrl+Alt+M")
        user32.AppendMenuW(m, SEP, 0, None)
        mode = st.get("mode", "on")
        user32.AppendMenuW(m, 0, 2, "Pause 15 minutes")
        user32.AppendMenuW(m, 0, 3, "Pause 30 minutes")
        user32.AppendMenuW(m, 0, 4, "Pause 1 hour")
        user32.AppendMenuW(m, 0 if mode != "on" else GRAY, 5, "Resume" if mode == "paused" else "Turn on")
        user32.AppendMenuW(m, 0 if mode != "off" else GRAY, 6, "Turn off")
        user32.AppendMenuW(m, SEP, 0, None)
        user32.AppendMenuW(m, CHECK if st.get("voice") else 0, 7, "Spoken replies")
        user32.AppendMenuW(m, CHECK if st.get("wake") else 0, 11, "Listen for Hey Ultron")
        user32.AppendMenuW(m, CHECK if st.get("auto_allow") else 0, 12, "Auto-approve Ultron commands")
        user32.AppendMenuW(m, CHECK if st.get("space") else 0, 8, "Hold Space to talk")
        user32.AppendMenuW(m, SEP, 0, None)
        user32.AppendMenuW(m, 0, 9, "Exit Ultron (close everything)")
        r = self.rect() or (0, 0, 0, 0)
        user32.SetForegroundWindow(self.owner)
        cmd = user32.TrackPopupMenu(m, 0x0100 | 0x0020 | 0x0080, r[0], r[1], 0, self.owner, None)
        user32.PostMessageW(self.owner, WM_NULL, 0, 0)
        user32.DestroyMenu(m)
        if cmd:
            threading.Thread(target=self.on_menu, args=(cmd,), daemon=True).start()

    # ---------------- messages ----------------
    def _proc(self, hwnd, msg, wp, lp):
        try:
            if hwnd == self.owner:
                if msg == WM_TIMER and wp == WATCH_TIMER:
                    self._watch()
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
            if msg == WM_TIMER and wp == ANIM_TIMER:
                self._render()
                return 0
            if msg == WM_APP + 1:
                self._render()
                return 0
            if msg == WM_APP + 2:  # close an open menu (used by the tests and on exit)
                user32.EndMenu()
                return 0
            if msg == WM_MOUSEMOVE:
                if not self.hover:
                    self.hover = True
                    tme = _TME(ctypes.sizeof(_TME), 0x2, hwnd, 0)  # TME_LEAVE
                    user32.TrackMouseEvent(ctypes.byref(tme))
                    self._render()
                return 0
            if msg == WM_MOUSELEAVE:
                self.hover = False
                self._render()
                return 0
            if msg == WM_LBUTTONUP:
                threading.Thread(target=self.on_click, daemon=True).start()
                return 0
            if msg == WM_RBUTTONUP:
                self._menu()
                return 0
            if msg == WM_DESTROY and hwnd == self.hwnd:
                self.hwnd = None  # Explorer restarted: the watch timer docks us again
                self._anim = False
                return 0
        except Exception:  # noqa: BLE001  never let a Python error unwind into Explorer
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _watch(self) -> None:
        """Every 2 s: re-dock after an Explorer restart, follow taskbar moves and DPI."""
        tb = taskbar()
        if not tb:
            return
        if not self.hwnd or not user32.IsWindow(self.hwnd) or tb[0] != self.parent:
            if self.hwnd and user32.IsWindow(self.hwnd):
                user32.DestroyWindow(self.hwnd)
            self.hwnd = None
            self._dock()
            return
        dpi = user32.GetDpiForWindow(self.parent) or 96
        layout = (tb[1], dpi, taskbar_centered())
        changed = layout != getattr(self, "_layout", None)
        self._layout = layout
        if dpi != self.dpi:
            self.dpi = dpi
            self._fonts.clear()
        self._raise()
        if changed and not self._anim:
            self._render()
