"""Global shortcuts and shared-mode microphone selection."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable



HOLD_SECONDS = 0.35
VK_SPACE = 0x20
INJECTED = 0x10  # LLKHF_INJECTED
MARK = 0xFEA8    # dwExtraInfo on our own synthetic spaces
TEST_MARK = 0xFEA9  # with ULTRON_TEST_INPUT=1, injected keys carrying this act as real ones
TEST_INPUT = bool(os.environ.get("ULTRON_TEST_INPUT"))
STATE_FILE = Path(os.environ["LOCALAPPDATA"]) / "hermes-control" / "state.json"

user32 = ctypes.windll.user32
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]


class KBD(ctypes.Structure):
    _fields_ = [("vk", wt.DWORD), ("scan", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ctypes.c_size_t)]


class _KI(ctypes.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("ki", _KI), ("pad", ctypes.c_ubyte * 8)]


def tap_space() -> None:
    seq = (_INPUT * 2)(_INPUT(1, _KI(VK_SPACE, 0, 0, 0, MARK)),
                       _INPUT(1, _KI(VK_SPACE, 0, 2, 0, MARK)))
    user32.SendInput(2, seq, ctypes.sizeof(_INPUT))


def modifiers_down() -> bool:
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C))


def ultron_enabled() -> bool:
    """Follows the tray: paused or turned off means deaf."""
    try:
        s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if s.get("mode") == "off":
            return False
        if s.get("mode") == "paused" and time.time() < s.get("until", 0):
            return False
    except Exception:  # noqa: BLE001
        pass
    return True


DOUBLE_TAP_S = 0.40  # second Ctrl tap must come within this
TAP_MAX_S = 0.30     # a tap, not a held Ctrl


class Shortcuts:
    """Double-tap Ctrl for text. Optional hold-to-talk is off by default.
    Install from a thread that pumps messages (the hotkey thread does)."""

    def __init__(self, on_start: Callable[[], None], on_end: Callable[[], None],
                 on_double_ctrl: Callable[[], None] | None = None,
                 space_enabled: Callable[[], bool] = lambda: False) -> None:
        self.on_start, self.on_end = on_start, on_end
        self.on_double_ctrl = on_double_ctrl
        self.space_enabled = space_enabled
        self._ctrl_down = self._ctrl_dirty = False
        self._ctrl_t = self._last_tap = 0.0
        self.down = self.active = self.flushed = self.passthru = False
        self.timer: threading.Timer | None = None
        self._proc = HOOKPROC(self._hook)
        self.hook = user32.SetWindowsHookExW(13, self._proc, None, 0)

    def _cancel_timer(self) -> None:
        if self.timer:
            self.timer.cancel()
            self.timer = None

    def _fire(self) -> None:
        self.timer = None
        if self.down and not self.flushed and not modifiers_down() and ultron_enabled():
            self.active = True
            threading.Thread(target=self.on_start, daemon=True).start()
        elif self.down and not self.flushed:
            self.flushed = True
            tap_space()

    def _hook(self, code: int, wparam: int, lparam: int) -> int:
        if code >= 0:
            k = KBD.from_address(lparam)
            if not (k.flags & INJECTED) or (TEST_INPUT and k.extra == TEST_MARK):
                is_down = wparam in (0x100, 0x104)
                is_up = wparam in (0x101, 0x105)
                if k.vk in (0xA2, 0xA3, 0x11):  # either Ctrl: watch for a quick double tap
                    if is_down and not self._ctrl_down:
                        self._ctrl_down, self._ctrl_dirty = True, False
                        self._ctrl_t = time.time()
                    elif is_up and self._ctrl_down:
                        self._ctrl_down = False
                        now = time.time()
                        if not self._ctrl_dirty and now - self._ctrl_t < TAP_MAX_S:
                            if now - self._last_tap < DOUBLE_TAP_S and self.on_double_ctrl:
                                self._last_tap = 0.0
                                threading.Thread(target=self.on_double_ctrl, daemon=True).start()
                            else:
                                self._last_tap = now
                        else:
                            self._last_tap = 0.0
                    return user32.CallNextHookEx(self.hook, code, wparam, lparam)
                if is_down:  # any other key means Ctrl was part of a shortcut, not a tap
                    self._ctrl_dirty = True
                    self._last_tap = 0.0
                if k.vk == VK_SPACE and (self.down or self.passthru or self.space_enabled()):
                    if self.passthru:
                        if is_up:
                            self.passthru = False
                        return user32.CallNextHookEx(self.hook, code, wparam, lparam)
                    if is_down and not self.down:
                        if modifiers_down():
                            self.passthru = True
                            return user32.CallNextHookEx(self.hook, code, wparam, lparam)
                        self.down, self.flushed, self.active = True, False, False
                        self.timer = threading.Timer(HOLD_SECONDS, self._fire)
                        self.timer.start()
                        return 1
                    if is_up and self.down:
                        self._cancel_timer()
                        self.down = False
                        if self.active:
                            self.active = False
                            threading.Thread(target=self.on_end, daemon=True).start()
                        elif not self.flushed:
                            tap_space()
                        return 1
                    if self.down:
                        return 1  # swallow auto-repeat while held
                elif is_down and self.down and not self.active and not self.flushed:
                    # typing on: emit the space now so the order stays "a b", not "ab "
                    self._cancel_timer()
                    self.flushed = True
                    tap_space()
        return user32.CallNextHookEx(self.hook, code, wparam, lparam)


# ---------------- wake word ----------------
WAKE = re.compile(
    r"\b(?:hey|hi|hay|hello|okay|ok|yo|a)[\s,.!-]*"
    r"((?:u|a|o|e)l+[\s-]?t+r+(?:o|a|u|e|oh)n+|ultra|all\s?tron|alt\s?run|ultran|ultrone)\b",
    re.I)
LEAD = re.compile(r"^\W*((?:u|a)l+[\s-]?tr(?:o|a|u)n)\b", re.I)


def find_wake(text: str) -> str | None:
    """Return the command after the wake word ('' if none), or None if no wake word."""
    m = WAKE.search(text) or LEAD.search(text)
    if not m:
        return None
    return text[m.end():].strip(" ,.!?-").strip()


def microphone(sd, rate=16000, **stream_options):
    """Use the laptop array in shared mode so Bluetooth stays in stereo playback."""
    try:
        hosts = sd.query_hostapis()
        for i, d in enumerate(sd.query_devices()):
            if (d["max_input_channels"] and hosts[d["hostapi"]]["name"] == "Windows WASAPI"
                    and "microphone array" in d["name"].lower()):
                return sd.InputStream(device=i, samplerate=rate, channels=1, dtype="float32",
                                      extra_settings=sd.WasapiSettings(exclusive=False, auto_convert=True),
                                      **stream_options)
    except (sd.PortAudioError, ValueError):
        pass
    return sd.InputStream(samplerate=rate, channels=1, dtype="float32", **stream_options)
