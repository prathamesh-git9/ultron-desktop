"""Ultron's hands on Windows: see and drive any desktop app through UI Automation.

One JSON request in (stdin or argv[1]), one JSON result out on stdout. Hermes calls this
through the `pc` tool (plugin ultron-pc), one short-lived process per action, so a hung
app can never hang Ultron itself.

Actions
  windows                               list open windows
  launch   app [args]                   start an app / file / folder / URI, wait for its window
  focus    window                       bring a window to the front
  read     window [depth, limit]        its controls as a numbered list: [12] Button "Save"
  click    ref | window+name[+control] | x,y [button, double, from_screenshot]
  type     window text [ref, replace, enter]   refuses if another window is in front
  keys     window keys                  shortcuts: "ctrl+s", "enter", "ctrl+a ctrl+c", "win+d"
  scroll   window amount [x, y]         positive = up
  screenshot [window]                   PNG for vision_analyze
  window_state window state             minimize | maximize | restore | close
  volume   level | change | mute        0-100 / +-N / true-false
  media    key                          play_pause | next | previous | stop
  clipboard [set]                       read the clipboard, or set its text
  lock                                  lock the PC
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # physical pixels, same as UIA rects
except Exception:  # noqa: BLE001
    pass

import psutil  # noqa: E402

STATE = Path(os.environ["LOCALAPPDATA"]) / "hermes-control"
REFS = STATE / "pc_refs.json"
SHOTS = STATE / "screens"
LAST_SHOT = STATE / "pc_last_shot.json"
OWN_TITLES = {"Ultron", "Ultron bar"}  # never drive Ultron's own windows

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32
dwmapi = ctypes.windll.dwmapi
user32.GetForegroundWindow.restype = wt.HWND
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)


class Fail(Exception):
    pass


# ---------------------------------------------------------------- windows
def _title(h) -> str:
    n = user32.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, b, n + 1)
    return b.value


def _pname(pid: int) -> str:
    try:
        return psutil.Process(pid).name()
    except psutil.Error:
        return "?"


def _windows() -> list[dict]:
    out: list[dict] = []
    fg = user32.GetForegroundWindow()

    @WNDENUMPROC
    def cb(h, _l):
        if not user32.IsWindowVisible(h):
            return True
        title = _title(h)
        if not title or title in OWN_TITLES:
            return True
        if user32.GetWindowLongW(h, -20) & 0x80:  # WS_EX_TOOLWINDOW
            return True
        cloaked = ctypes.c_int(0)
        dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)  # hidden UWP / other desktop
        if cloaked.value:
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        out.append({"hwnd": int(h), "title": title, "process": _pname(pid.value),
                    "minimized": bool(user32.IsIconic(h)), "foreground": h == fg})
        return True

    user32.EnumWindows(cb, 0)
    return out


def _find(spec) -> dict:
    if spec is None or str(spec).strip() == "":
        raise Fail("say which window (part of its title or app name)")
    wins = _windows()
    s = str(spec).strip()
    if s.isdigit():
        for w in wins:
            if w["hwnd"] == int(s):
                return w
    low = s.lower()
    hits = ([w for w in wins if w["title"].lower() == low]
            or [w for w in wins if low in w["title"].lower()]
            or [w for w in wins if low in w["process"].lower().removesuffix(".exe")])
    if not hits:
        names = ", ".join(f'"{w["title"][:40]}"' for w in wins[:20])
        raise Fail(f'no open window matches "{s}". Open windows: {names}')
    hits.sort(key=lambda w: not w["foreground"])  # front window first, then z-order
    return hits[0]


def _focus(hwnd: int) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.2)
    for step in range(4):
        if user32.GetForegroundWindow() == hwnd:
            return True
        if step == 0:
            user32.SetForegroundWindow(hwnd)
        elif step == 1:
            user32.SwitchToThisWindow(hwnd, True)
        elif step == 2:  # join the front window's input queue for a moment
            fg = user32.GetForegroundWindow()
            them = user32.GetWindowThreadProcessId(fg, None)
            me = kernel32.GetCurrentThreadId()
            user32.AttachThreadInput(me, them, True)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.AttachThreadInput(me, them, False)
        else:  # a synthetic key press lifts the foreground lock
            user32.keybd_event(0x87, 0, 0, 0)  # F24: does nothing in any app
            user32.keybd_event(0x87, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
        time.sleep(0.2)
    return user32.GetForegroundWindow() == hwnd


def _front_must_be(w: dict) -> None:
    if not _focus(w["hwnd"]):
        fg = user32.GetForegroundWindow()
        raise Fail(f'could not bring "{w["title"]}" to the front (front is "{_title(fg)}"); '
                   "not typing into the wrong window")


# ---------------------------------------------------------------- input
class _KI(ctypes.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("ki", _KI), ("pad", ctypes.c_ubyte * 8)]


def _send(events: list[tuple[int, int, int]]) -> None:
    arr = (_INPUT * len(events))(*[_INPUT(1, _KI(vk, sc, fl, 0, 0)) for vk, sc, fl in events])
    user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))


def _type_text(text: str) -> None:
    for ch in text:
        if ch == "\n":
            _send([(0x0D, 0, 0), (0x0D, 0, 2)])
        else:
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                cu = int.from_bytes(units[i:i + 2], "little")
                _send([(0, cu, 4), (0, cu, 4 | 2)])  # KEYEVENTF_UNICODE (+KEYUP)
        time.sleep(0.004)


VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
      "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
      "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
      "printscreen": 0x2C, "menu": 0x5D, "capslock": 0x14,
      "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD, "playpause": 0xB3,
      "nexttrack": 0xB0, "prevtrack": 0xB1, "stop": 0xB2}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}
MODS = {0x11, 0x10, 0x12, 0x5B}


def _vk(name: str) -> int:
    n = name.strip().lower()
    if n in ("arrowup", "arrowdown", "arrowright", "arrowleft"):
        n = n[5:]
    if n in VK:
        return VK[n]
    if len(n) == 1 and (n.isalnum()):
        return ord(n.upper())
    if n.startswith("f") and n[1:].isdigit() and 1 <= int(n[1:]) <= 24:
        return 0x6F + int(n[1:])
    punct = {";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
             "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}
    if n in punct:
        return punct[n]
    raise Fail(f'unknown key "{name}"')


def _press_combo(combo: str) -> None:
    parts = [p for p in combo.replace(" + ", "+").split("+") if p.strip()]
    vks = [_vk(p) for p in parts]
    low = {p.strip().lower() for p in parts}
    if {"alt", "f4"} <= low:
        raise Fail("use window_state close instead of Alt+F4 (it lets the app ask to save)")
    down = [(v, 0, 1 if v in EXTENDED else 0) for v in vks]
    up = [(v, 0, (1 if v in EXTENDED else 0) | 2) for v in reversed(vks)]
    _send(down)
    time.sleep(0.03)
    _send(up)
    time.sleep(0.06)


def _mouse(x: int, y: int, button: str = "left", double: bool = False) -> None:
    flags = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
    if button not in flags:
        raise Fail("button must be left, right or middle")
    d, u = flags[button]
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    for _ in range(2 if double else 1):
        user32.mouse_event(d, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(u, 0, 0, 0, 0)
        time.sleep(0.08)


def _cursor() -> tuple[int, int]:
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


# ---------------------------------------------------------------- UI Automation
INTERACTIVE = {"Button", "Edit", "CheckBox", "RadioButton", "ComboBox", "ListItem", "MenuItem",
               "TabItem", "Hyperlink", "TreeItem", "SplitButton", "Slider", "Spinner",
               "DataItem", "Document", "MenuBar", "ScrollBar"}


def _auto():
    import uiautomation as auto  # imported lazily: ~0.3 s

    return auto


def _clean(name) -> str:
    """Collapse whitespace and drop icon-font glyphs (private-use characters)."""
    return " ".join("".join(ch for ch in (name or "") if not 0xE000 <= ord(ch) <= 0xF8FF).split())


def _read(w: dict, depth: int = 18, limit: int = 250) -> dict:
    auto = _auto()
    root = auto.ControlFromHandle(w["hwnd"])
    items: dict[str, dict] = {}
    lines: list[str] = []
    seen_text: set[str] = set()
    # A new read in any task must invalidate every previous element number.
    base = (10000 + secrets.randbelow(90000)) * 10000
    t_end = time.time() + 12

    def visit(c, path: list[int], d: int) -> None:
        if len(items) >= limit or time.time() > t_end:
            return
        try:
            kind = c.ControlTypeName.replace("Control", "")
            if c.IsPassword:
                return  # do not expose a credential value, name or reference
            name = _clean(c.Name)
            r = c.BoundingRectangle
            visible = r.width() > 0 and r.height() > 0 and not c.IsOffscreen
        except Exception:  # noqa: BLE001  element vanished mid-walk
            return
        if visible and (kind in INTERACTIVE or name):
            extra = []
            if kind in ("Edit", "Document", "ComboBox"):
                try:
                    v = c.GetValuePattern().Value
                    if v:
                        extra.append(f'value="{" ".join(v.split())[:120]}"')
                except Exception:  # noqa: BLE001
                    pass
            if kind in ("CheckBox", "RadioButton"):
                try:
                    extra.append("checked" if c.GetTogglePattern().ToggleState == 1 else "unchecked")
                except Exception:  # noqa: BLE001
                    pass
            try:
                if not c.IsEnabled:
                    extra.append("disabled")
            except Exception:  # noqa: BLE001
                pass
            key = f"{kind}:{name}"
            if kind == "Text" and key in seen_text:
                pass  # the same label repeated by nested containers
            else:
                seen_text.add(key)
                ref = str(base + len(items) + 1)
                items[ref] = {"path": path, "name": name, "type": kind,
                              "rect": [r.left, r.top, r.right, r.bottom]}
                pad = "  " * min(d, 8)
                lines.append(f'{pad}[{ref}] {kind} "{name[:100]}"' + (f" ({', '.join(extra)})" if extra else ""))
        if d < depth:
            try:
                kids = c.GetChildren()
            except Exception:  # noqa: BLE001
                kids = []
            for i, k in enumerate(kids):
                visit(k, path + [i], d + 1)

    visit(root, [], 0)
    temp = REFS.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps({"hwnd": w["hwnd"], "title": w["title"], "items": items,
                                "at": time.time()}), encoding="utf-8")
    temp.replace(REFS)
    more = " (list cut short: pass a bigger limit or read a part)" if len(items) >= limit else ""
    return {"window": w["title"], "process": w["process"], "count": len(items),
            "controls": "\n".join(lines) + more,
            "hint": "click or type with ref=<number>; refs are valid until the next read"}


def _resolve(ref, expected=None) -> tuple:
    try:
        data = json.loads(REFS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        raise Fail("no controls read yet: use action read first")
    if time.time() - data.get("at", 0) > 180:
        raise Fail("Expired control. Read this window again.")
    if expected and _find(expected)["hwnd"] != data["hwnd"]:
        raise Fail("Control belongs to another window. Read the intended window again.")
    it = data["items"].get(str(ref))
    if not it:
        raise Fail(f"ref {ref} is not in the last read of \"{data['title']}\"")
    hwnd = data["hwnd"]
    if not user32.IsWindow(hwnd):
        raise Fail(f"\"{data['title']}\" has closed; read again")
    auto = _auto()
    c = auto.ControlFromHandle(hwnd)
    try:
        for i in it["path"]:
            kids = c.GetChildren()
            c = kids[i]
        if _clean(c.Name) != it["name"] or \
                c.ControlTypeName.replace("Control", "") != it["type"]:
            c = None
    except Exception:  # noqa: BLE001
        c = None
    if c is None or c.IsOffscreen or c.IsPassword:
        raise Fail("Control changed or disappeared. Read again before clicking or typing.")
    return c, it, {"hwnd": hwnd, "title": data["title"]}


def _by_name(w: dict, name: str, control: str | None):
    auto = _auto()
    root = auto.ControlFromHandle(w["hwnd"])
    want, kind = name.strip().lower(), (control or "").replace("Control", "").lower()
    best, t_end = None, time.time() + 10

    def visit(c, d):
        nonlocal best
        if best is not None or d > 25 or time.time() > t_end:
            return
        try:
            n = _clean(c.Name).lower()
            k = c.ControlTypeName.replace("Control", "").lower()
        except Exception:  # noqa: BLE001
            return
        if n == want and (not kind or k == kind):
            best = c
            return
        for ch in c.GetChildren():
            visit(ch, d + 1)

    visit(root, 0)
    if best is None:
        raise Fail(f'no control named "{name}" in "{w["title"]}"; use read to see what is there')
    return best


def _click_control(c, rect, win: dict, button: str, double: bool) -> str:
    auto = _auto()
    if c is not None and button == "left" and not double:
        try:
            p = c.GetPattern(auto.PatternId.InvokePattern)
            if p:
                p.Invoke()
                return "invoked"
        except Exception:  # noqa: BLE001
            pass
        try:
            p = c.GetPattern(auto.PatternId.TogglePattern)
            if p:
                p.Toggle()
                return "toggled"
        except Exception:  # noqa: BLE001
            pass
    if c is not None:
        r = c.BoundingRectangle
        rect = [r.left, r.top, r.right, r.bottom]
    x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    _front_must_be(win)
    back = _cursor()
    _mouse(x, y, button, double)
    user32.SetCursorPos(*back)
    return f"clicked at {x},{y}"


# ---------------------------------------------------------------- screenshots
class _BIH(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("w", wt.LONG), ("h", wt.LONG), ("planes", wt.WORD),
                ("bits", wt.WORD), ("comp", wt.DWORD), ("img", wt.DWORD), ("xp", wt.LONG),
                ("yp", wt.LONG), ("used", wt.DWORD), ("imp", wt.DWORD)]


def _print_window(hwnd: int):
    from PIL import Image

    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        return None, (r.left, r.top)
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    ok = user32.PrintWindow(hwnd, mem, 2)  # PW_RENDERFULLCONTENT: works behind other windows
    bih = _BIH(ctypes.sizeof(_BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bih), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    if not ok:
        return None, (r.left, r.top)
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    if img.getextrema() == ((0, 0), (0, 0), (0, 0)):  # some apps paint black off-screen
        return None, (r.left, r.top)
    return img, (r.left, r.top)


def _screenshot(window=None) -> dict:
    from PIL import ImageGrab

    SHOTS.mkdir(parents=True, exist_ok=True)
    if window:
        w = _find(window)
        img, origin = _print_window(w["hwnd"])
        if img is None:
            _focus(w["hwnd"])
            time.sleep(0.3)
            r = wt.RECT()
            user32.GetWindowRect(w["hwnd"], ctypes.byref(r))
            img, origin = ImageGrab.grab((r.left, r.top, r.right, r.bottom), all_screens=True), (r.left, r.top)
        label = w["title"]
    else:
        img = ImageGrab.grab(all_screens=True)
        origin = (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77))  # virtual-screen origin
        label = "whole screen"
    scale = min(1.0, 1600 / max(img.size))
    if scale < 1:
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    path = SHOTS / f"shot_{time.time_ns()}_{time.strftime('%Y%m%d_%H%M%S')}.png"
    img.save(path)
    for old in sorted(SHOTS.glob("shot_*.png"))[:-20]:
        old.unlink(missing_ok=True)
    LAST_SHOT.write_text(json.dumps({"origin": origin, "scale": scale, "at": time.time(),
                                     "hwnd": w["hwnd"] if window else None}), encoding="utf-8")
    return {"path": str(path), "of": label, "size": list(img.size),
            "hint": "look at it with vision_analyze(image_url=path); to click a point you see "
                    "in it, use click with x, y in image pixels and from_screenshot=true"}


# ---------------------------------------------------------------- clipboard
def _clip_get() -> str:
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        raise Fail("clipboard is busy")
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def _clip_set(text: str) -> None:
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [wt.UINT, ctypes.c_void_p]
    data = text.encode("utf-16-le") + b"\x00\x00"
    h = kernel32.GlobalAlloc(0x0042, len(data))  # GHND
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    if not user32.OpenClipboard(None):
        raise Fail("clipboard is busy")
    try:
        user32.EmptyClipboard()
        user32.SetClipboardData(13, h)
    finally:
        user32.CloseClipboard()


# ---------------------------------------------------------------- launching
ALIASES = {"calculator": "calc.exe", "calc": "calc.exe", "notepad": "notepad.exe",
           "paint": "mspaint.exe", "explorer": "explorer.exe", "file explorer": "explorer.exe",
           "files": "explorer.exe", "settings": "ms-settings:", "task manager": "taskmgr.exe",
           "cmd": "cmd.exe", "command prompt": "cmd.exe", "powershell": "powershell.exe",
           "terminal": "wt.exe", "whatsapp": "whatsapp:", "edge": "msedge.exe",
           "chrome": "chrome.exe", "spotify": "spotify:", "vscode": "code", "vs code": "code",
           "snipping tool": "ms-screenclip:", "camera": "microsoft.windows.camera:",
           "store": "ms-windows-store:", "mail": "outlook.exe", "word": "winword.exe",
           "excel": "excel.exe", "powerpoint": "powerpnt.exe"}


def _start_menu(name: str) -> dict | None:
    q = name.replace("'", "''")
    ps = ("Get-StartApps | Where-Object { $_.Name -like '*" + q + "*' } | "
          "Select-Object -First 1 Name, AppID | ConvertTo-Json -Compress")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                       text=True, timeout=20, creationflags=0x08000000)
    try:
        return json.loads(r.stdout) if r.stdout.strip() else None
    except json.JSONDecodeError:
        return None


def _launch(app: str, args: str = "") -> dict:
    if not app:
        raise Fail("say which app to launch")
    previous = _windows()
    before = {w["hwnd"] for w in previous}
    target = ALIASES.get(app.strip().lower(), app.strip())
    how = target
    try:
        if args:
            os.startfile(target, arguments=args)
        else:
            os.startfile(target)
    except OSError:
        found = _start_menu(app)
        if not found:
            raise Fail(f'can\'t find an app called "{app}" (not a program, file, URI or Start-menu app)')
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + found["AppID"]])
        how = f'Start menu: {found["Name"]}'
    expected = Path(target).stem.lower().rstrip(":")
    if target.startswith(("https://", "http://")):
        return {"launched": how, "window": None, "note": "URL dispatched. Check the browser to verify."}
    for _ in range(16):
        time.sleep(0.10)
        windows = _windows()
        for w in windows:
            if w["foreground"] and expected and (w["process"].lower().removesuffix(".exe") == expected
                                               or w["title"].lower() == app.lower()):
                return {"launched": how, "window": w["title"], "hwnd": w["hwnd"]}
        new = [w for w in windows if w["hwnd"] not in before and w["foreground"]
               and (app.lower() in w["title"].lower() or expected in w["process"].lower())]
        if new:
            return {"launched": how, "window": new[0]["title"], "hwnd": new[0]["hwnd"]}
    return {"launched": how, "window": None,
            "note": "no matching window within 1.6 s: it may have been open already (see windows), "
                    "or it runs in the background"}


# ---------------------------------------------------------------- dispatch
def run(req: dict) -> dict:
    a = (req.get("action") or "").strip().lower()
    if a in ("keys", "type", "read", "focus") and not req.get("window") and req.get("app"):
        req = dict(req, window=req["app"])
    if a == "keys":
        keys = req.get("keys") or req.get("key")
        if isinstance(keys, list):
            keys = " ".join(keys)
        if not isinstance(keys, str) or not keys.strip():
            raise Fail("Use window and keys, for example window=WhatsApp, keys=ctrl+f")
        req = dict(req, keys=keys)
    if a == "windows":
        return {"windows": [{k: w[k] for k in ("title", "process", "hwnd", "minimized", "foreground")}
                            for w in _windows()]}
    if a == "launch":
        return _launch(req.get("app", ""), req.get("args", ""))
    if a == "focus":
        w = _find(req.get("window"))
        if not _focus(w["hwnd"]):
            raise Fail(f'could not bring "{w["title"]}" to the front')
        return {"focused": w["title"]}
    if a == "read":
        w = _find(req.get("window"))
        depth = 36 if w["process"].lower().startswith("whatsapp") else 18
        return _read(w, int(req.get("depth", depth)), int(req.get("limit", 250)))
    if a == "click":
        button, double = req.get("button", "left"), bool(req.get("double", False))
        if req.get("ref") is not None:
            c, it, win = _resolve(req["ref"], req.get("window"))
            how = _click_control(c, it["rect"], win, button, double)
            return {"clicked": f'{it["type"]} "{it["name"]}"', "how": how, "in": win["title"]}
        if req.get("name"):
            w = _find(req.get("window"))
            c = _by_name(w, req["name"], req.get("control"))
            how = _click_control(c, None, w, button, double)
            return {"clicked": req["name"], "how": how, "in": w["title"]}
        if req.get("x") is not None and req.get("y") is not None:
            x, y = float(req["x"]), float(req["y"])
            if req.get("from_screenshot"):
                meta = json.loads(LAST_SHOT.read_text(encoding="utf-8"))
                if time.time() - meta.get("at", 0) > 90:
                    raise Fail("Screenshot expired. Take a new screenshot before clicking.")
                if meta.get("hwnd"):
                    target = _find(req.get("window") or str(meta["hwnd"]))
                    if target["hwnd"] != meta["hwnd"]:
                        raise Fail("Screenshot belongs to a different window.")
                    _front_must_be(target)
                    rect = wt.RECT()
                    user32.GetWindowRect(target["hwnd"], ctypes.byref(rect))
                    if list(meta["origin"]) != [rect.left, rect.top]:
                        raise Fail("Window moved. Take a new screenshot.")
                x = meta["origin"][0] + x / meta["scale"]
                y = meta["origin"][1] + y / meta["scale"]
            if req.get("window"):
                _front_must_be(_find(req["window"]))
            back = _cursor()
            _mouse(int(x), int(y), button, double)
            if not req.get("leave_cursor"):
                user32.SetCursorPos(*back)
            return {"clicked_at": [int(x), int(y)]}
        raise Fail("click needs ref, name, or x and y")
    if a == "type":
        text = req.get("text", "")
        if req.get("ref") is not None:
            c, it, win = _resolve(req["ref"], req.get("window"))
            w = _find(str(win["hwnd"]))
            if c is not None and c.IsPassword:
                raise Fail("Use vault autofill on the verified sign-in page.")
            if c is not None and req.get("replace"):
                try:
                    c.GetValuePattern().SetValue(text)
                    if req.get("enter"):
                        _front_must_be(w)
                        _press_combo("enter")
                    return {"set": it["name"] or it["type"], "chars": len(text)}
                except Exception:  # noqa: BLE001  not settable: type it instead
                    pass
            _front_must_be(w)
            if c is not None:
                try:
                    c.SetFocus()
                except Exception:  # noqa: BLE001
                    _click_control(c, it["rect"], w, "left", False)
            else:
                _click_control(None, it["rect"], w, "left", False)
            if req.get("replace"):
                _press_combo("ctrl+a")
        else:
            w = _find(req.get("window"))
            _front_must_be(w)
        focused = _auto().GetFocusedControl()
        if focused is not None and focused.IsPassword:
            raise Fail("Use vault autofill on the verified sign-in page.")
        _front_must_be(w)
        _type_text(text)
        if req.get("enter"):
            _press_combo("enter")
        return {"typed": len(text), "into": w["title"]}
    if a == "keys":
        w = _find(req.get("window"))
        _front_must_be(w)
        combos = str(req.get("keys", "")).split()
        if not combos:
            raise Fail("say which keys, e.g. ctrl+s")
        for combo in combos:
            _press_combo(combo)
        return {"pressed": combos, "in": w["title"]}
    if a == "scroll":
        w = _find(req.get("window"))
        _front_must_be(w)
        r = wt.RECT()
        user32.GetWindowRect(w["hwnd"], ctypes.byref(r))
        x = int(req.get("x", (r.left + r.right) // 2))
        y = int(req.get("y", (r.top + r.bottom) // 2))
        back = _cursor()
        user32.SetCursorPos(x, y)
        user32.mouse_event(0x0800, 0, 0, int(float(req.get("amount", -3)) * 120), 0)
        time.sleep(0.15)
        user32.SetCursorPos(*back)
        return {"scrolled": req.get("amount", -3), "in": w["title"]}
    if a == "screenshot":
        return _screenshot(req.get("window"))
    if a == "window_state":
        w = _find(req.get("window"))
        st = (req.get("state") or "").lower()
        if st == "close":
            user32.PostMessageW(w["hwnd"], 0x0010, 0, 0)  # WM_CLOSE: the app may ask to save
            return {"closing": w["title"], "note": "the app may show a save prompt; read it to check"}
        codes = {"minimize": 6, "maximize": 3, "restore": 9}
        if st not in codes:
            raise Fail("state must be minimize, maximize, restore or close")
        user32.ShowWindow(w["hwnd"], codes[st])
        return {st: w["title"]}
    if a == "volume":
        if "mute" in req:
            _press_combo("volumemute")
            return {"volume": "mute toggled"}
        if "level" in req:
            for _ in range(50):
                _send([(0xAE, 0, 0), (0xAE, 0, 2)])
            for _ in range(max(0, min(100, int(req["level"]))) // 2):
                _send([(0xAF, 0, 0), (0xAF, 0, 2)])
            return {"volume": int(req["level"])}
        ch = int(req.get("change", 10))
        vk = 0xAF if ch > 0 else 0xAE
        for _ in range(abs(ch) // 2):
            _send([(vk, 0, 0), (vk, 0, 2)])
        return {"volume_changed": ch}
    if a == "media":
        key = {"play_pause": 0xB3, "play": 0xB3, "pause": 0xB3, "next": 0xB0,
               "previous": 0xB1, "prev": 0xB1, "stop": 0xB2}.get(req.get("key", "play_pause"))
        if not key:
            raise Fail("key must be play_pause, next, previous or stop")
        _send([(key, 0, 0), (key, 0, 2)])
        return {"media": req.get("key", "play_pause")}
    if a == "clipboard":
        if "set" in req:
            _clip_set(str(req["set"]))
            return {"clipboard_set": len(str(req["set"]))}
        return {"clipboard": _clip_get()[:20000]}
    if a == "lock":
        user32.LockWorkStation()
        return {"locked": True}
    raise Fail(f'unknown action "{a}"')


def main() -> None:
    raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    try:
        out = {"ok": True, **run(json.loads(raw or "{}"))}
    except Fail as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
