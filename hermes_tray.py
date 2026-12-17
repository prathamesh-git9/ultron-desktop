"""Hermes Control: a tray icon that keeps the Hermes gateway always on,
with Pause (for N minutes) and Turn off buttons to free the PC when needed.

Run with pythonw (no console window). State lives in %LOCALAPPDATA%\\hermes-control.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil
import pystray
from PIL import Image, ImageDraw

HERMES_HOME = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes"
VENV = HERMES_HOME / "hermes-agent" / "venv"
PYTHONW = VENV / "Scripts" / "pythonw.exe"
HERMES_EXE = VENV / "Scripts" / "hermes.exe"
STATE_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes-control"
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "tray.log"
CHECK_EVERY = 20  # seconds between watchdog checks

# Ultron's own browser: Edge with a separate profile, driven over CDP.
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
BROWSER_PROFILE = STATE_DIR / "ultron-browser"
CDP_PORT = 9333
HOME_PAGE = Path(__file__).with_name("ultron_home.html")

NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
DETACHED = 0x00000008  # DETACHED_PROCESS
NEW_GROUP = 0x00000200  # CREATE_NEW_PROCESS_GROUP

STATE_DIR.mkdir(parents=True, exist_ok=True)
_lock = threading.Lock()


def log(msg: str) -> None:
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


# ---------- state: mode is "on", "paused" (until a time) or "off" ----------
def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"mode": "on", "until": 0}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state), encoding="utf-8")


def effective_mode() -> str:
    s = load_state()
    if s.get("mode") == "paused" and time.time() >= s.get("until", 0):
        save_state({"mode": "on", "until": 0})
        log("pause expired -> resuming")
        return "on"
    return s.get("mode", "on")


# ---------- gateway process control ----------
def _gateway_command(args) -> bool:
    """Match actual interpreter arguments, never incidental text in a shell command."""
    if not args or Path(args[0]).name.lower() not in ("pythonw.exe", "python.exe"):
        return False
    if args[1:5] == ["-m", "hermes_cli.main", "gateway", "run"]:
        return True
    return (len(args) >= 4 and args[1].replace("/", "\\").lower().endswith("\\hermes_cli\\main.py")
            and args[2:4] == ["gateway", "run"])


def gateway_procs() -> list[psutil.Process]:
    """Only gateway processes from the installation managed by this tray."""
    found = []
    for p in psutil.process_iter(["cmdline"]):
        try:
            args = p.info["cmdline"] or []
            if _gateway_command(args) and (
                Path(args[0]).parent.resolve() == PYTHONW.parent.resolve()
                or Path(p.cwd()).resolve() == HERMES_HOME.resolve()
            ):
                found.append(p)
        except (psutil.Error, OSError, TypeError):
            continue
    return found


def gateway_running() -> bool:
    return bool(gateway_procs())


def start_gateway() -> None:
    if gateway_running():
        return
    env = dict(os.environ)
    env.update(
        HERMES_HOME=str(HERMES_HOME),
        PYTHONIOENCODING="utf-8",
        HERMES_GATEWAY_DETACHED="1",
        VIRTUAL_ENV=str(VENV),
    )
    subprocess.Popen(
        [str(PYTHONW), "-m", "hermes_cli.main", "gateway", "run"],
        cwd=str(HERMES_HOME),
        env=env,
        creationflags=NO_WINDOW | DETACHED | NEW_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    log("gateway started")


def stop_gateway() -> None:
    """Graceful stop via Hermes, then kill anything left (incl. child tools)."""
    try:
        subprocess.run(
            [str(HERMES_EXE), "gateway", "stop"],
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
        )
    except Exception as e:  # noqa: BLE001
        log(f"hermes gateway stop failed: {e}")
    for p in gateway_procs():
        try:
            for c in p.children(recursive=True):
                c.kill()
            p.kill()
        except psutil.Error:
            pass
    log("gateway stopped")


def browser_procs() -> list[psutil.Process]:
    tag = str(BROWSER_PROFILE).lower()
    out = []
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() == "msedge.exe" and tag in " ".join(
                p.info["cmdline"] or []
            ).lower():
                out.append(p)
        except (psutil.Error, TypeError):
            continue
    return out


def start_browser(show: bool = False) -> None:
    if not EDGE.exists():
        return
    running = bool(browser_procs())
    if running and not show:
        return
    args = [str(EDGE), f"--user-data-dir={BROWSER_PROFILE}",
            f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
            "--no-first-run", "--no-default-browser-check",
            # Lean mode: no news feed, extensions, sync, updaters or background chatter.
            "--disable-extensions", "--disable-background-networking",
            "--disable-component-update", "--disable-sync", "--disable-default-apps",
            "--disable-breakpad", "--disable-domain-reliability", "--no-pings",
            "--renderer-process-limit=3", "--process-per-site",
            "--disable-features=msEdgeSidebarV2,msHubApps,EdgeCollections,"
            "msShoppingExp,msEdgeShoppingUI,msUndersideButton,msWebAssistant,"
            "OptimizationHints,MediaRouter,Translate",
            "--enable-features=msEfficiencyMode", HOME_PAGE.as_uri()]
    if not running and not show:
        args.append("--start-minimized")
    subprocess.Popen(args, creationflags=DETACHED, close_fds=True)
    if not running:
        log("ultron browser started")


def stop_browser() -> None:
    for p in browser_procs():
        try:
            p.kill()
        except psutil.Error:
            pass


def apply_mode() -> None:
    with _lock:
        if effective_mode() == "on":
            start_gateway()  # no visible browser: web tasks use an invisible one on demand
        else:
            if gateway_running():
                stop_gateway()
            if browser_procs():
                stop_browser()
                log("ultron browser stopped")


# ---------- tray UI ----------
COLORS = {"on": (200, 30, 40), "paused": (219, 154, 4), "off": (130, 130, 130)}


_ICONS: dict = {}


def make_icon(mode: str) -> Image.Image:
    """Ultron's faceplate; eyes burn when on, go grey when off, plus a status dot."""
    if mode not in _ICONS:
        from ultron_logo import render

        img = render(64, glow=1.0 if mode == "on" else 0.4, dim=mode == "off")
        if mode != "on":
            d = ImageDraw.Draw(img)
            d.ellipse((42, 42, 63, 63), fill=(16, 16, 20, 255))
            d.ellipse((45, 45, 60, 60), fill=COLORS[mode])
        _ICONS[mode] = img
    return _ICONS[mode]


def status_text(_item=None) -> str:
    mode = effective_mode()
    if mode == "paused":
        until = datetime.fromtimestamp(load_state()["until"])
        return f"Paused until {until:%H:%M}"
    if mode == "off":
        return "Turned off"
    return "Running" if gateway_running() else "Starting..."


def refresh(icon: pystray.Icon) -> None:
    mode = effective_mode()
    icon.icon = make_icon(mode)
    icon.title = f"Ultron: {status_text()}"
    icon.update_menu()


def pause_for(minutes: int):
    def _do(icon, _item):
        save_state({"mode": "paused", "until": time.time() + minutes * 60})
        log(f"paused for {minutes} min")
        threading.Thread(target=lambda: (apply_mode(), refresh(icon)), daemon=True).start()
        refresh(icon)

    return _do


def resume(icon, _item):
    save_state({"mode": "on", "until": 0})
    log("resumed")
    threading.Thread(target=lambda: (apply_mode(), refresh(icon)), daemon=True).start()


def turn_off(icon, _item):
    save_state({"mode": "off", "until": 0})
    log("turned off")
    threading.Thread(target=lambda: (apply_mode(), refresh(icon)), daemon=True).start()
    refresh(icon)


def open_chat(_icon, _item):
    """Pop up the Ultron app (it is single-instance and starts hidden at login)."""
    app = Path(__file__).with_name("ultron_app.py")
    pyw = Path(__file__).with_name(".venv") / "Scripts" / "pythonw.exe"
    subprocess.Popen([str(pyw), str(app)], creationflags=DETACHED, close_fds=True)


def show_browser(_icon, _item):
    start_browser(show=True)


def open_logs(_icon, _item):
    os.startfile(str(HERMES_HOME / "logs"))


def quit_tray(icon, _item):
    log("tray quit (gateway left as-is)")
    icon.stop()


def exit_everything(icon, _item=None):
    """Same as saying "Ultron exit": core, browser, app and tray all close, and nothing
    starts again (not even at login) until Ultron is opened from the desktop."""
    save_state({"mode": "off", "until": 0, "exited": True})
    log("exit everything")
    for p in psutil.process_iter(["cmdline"]):
        if any(a.endswith("ultron_app.py") for a in (p.info["cmdline"] or [])):
            try:
                p.kill()
            except psutil.Error:
                pass
    apply_mode()
    icon.stop()


def watchdog(icon: pystray.Icon) -> None:
    """Checks every second whether the state file changed (the app's voice commands write
    it), and does a full check every CHECK_EVERY seconds."""
    last_mtime, last_full = None, 0.0
    while True:
        try:
            mtime = STATE_FILE.stat().st_mtime if STATE_FILE.exists() else None
            if mtime != last_mtime or time.time() - last_full >= CHECK_EVERY:
                last_mtime, last_full = mtime, time.time()
                apply_mode()
                refresh(icon)
                if load_state().get("exited"):
                    log("exit requested -> tray closing")
                    icon.stop()
                    return
        except Exception as e:  # noqa: BLE001
            log(f"watchdog error: {e}")
        time.sleep(1)


def main() -> None:
    if "--status" in sys.argv:
        print(effective_mode(), gateway_running())
        return
    if load_state().get("exited"):
        return  # "Ultron exit": stays closed until the app is opened by hand

    # Single instance: bail out if another tray is already running.
    me = os.getpid()
    for p in psutil.process_iter(["pid", "cmdline"]):
        args = p.info["cmdline"] or []
        is_tray = len(args) >= 2 and args[1].endswith("hermes_tray.py")
        if p.info["pid"] != me and is_tray and "--status" not in args:
            if p.info["pid"] not in {pp.pid for pp in psutil.Process(me).parents()}:
                return

    menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Pause 15 min", pause_for(15)),
        pystray.MenuItem("Pause 30 min", pause_for(30)),
        pystray.MenuItem("Pause 1 hour", pause_for(60)),
        pystray.MenuItem("Pause 2 hours", pause_for(120)),
        pystray.MenuItem("Resume now", resume, default=True),
        pystray.MenuItem("Turn off (until I turn it on)", turn_off),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Talk to Ultron", open_chat),
        pystray.MenuItem("Open logs folder", open_logs),
        pystray.MenuItem("Quit tray icon", quit_tray),
        pystray.MenuItem("Exit Ultron (close everything)", exit_everything),
    )
    icon = pystray.Icon("hermes-control", make_icon(effective_mode()), "Ultron", menu)
    log("tray started")
    threading.Thread(target=watchdog, args=(icon,), daemon=True).start()
    icon.run()


if __name__ == "__main__":
    main()
