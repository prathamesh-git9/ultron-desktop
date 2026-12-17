"""End-to-end check of the real Ultron app, the gateway and the model. Costs ~10 cents.

    .venv\\Scripts\\python tests\\e2e_app.py

Restarts the app with a local test port, turns Ultron on, runs real requests through the
gateway (typed questions, Ultron's own commands, an interrupt, a permission request, a PC
task on Calculator, "exit"), then puts Ultron back in the power mode it was in. Opens
Calculator, so don't type while it runs.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import secrets
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parents[1]
PYW = HERE / ".venv" / "Scripts" / "pythonw.exe"
STATE = Path(os.environ["LOCALAPPDATA"]) / "hermes-control" / "state.json"
PREFS = Path(os.environ["LOCALAPPDATA"]) / "hermes-control" / "prefs.json"
PORT = 8651
KEY = secrets.token_urlsafe(32)
results: list[tuple[str, bool, str]] = []


def q(**req) -> dict:
    s = socket.create_connection(("127.0.0.1", PORT), timeout=60)
    s.sendall(json.dumps(dict(req, key=KEY)).encode())
    data = b""
    while chunk := s.recv(65536):
        data += chunk
    return json.loads(data)


def state() -> dict:
    return q(cmd="state")


def wait(pred, timeout: float, every: float = 0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = pred()
            if v:
                return v
        except (OSError, json.JSONDecodeError):
            pass
        time.sleep(every)
    return None


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)
    return bool(ok)


def procs(script: str) -> list[psutil.Process]:
    return [p for p in psutil.process_iter(["cmdline"])
            if any(a.endswith(script) for a in (p.info["cmdline"] or []))]


def core_up() -> bool:
    try:
        socket.create_connection(("127.0.0.1", 8642), timeout=0.5).close()
        return True
    except OSError:
        return False


def core_ready() -> bool:
    try:
        c = http.client.HTTPConnection("127.0.0.1", 8642, timeout=2)
        c.request("GET", "/health")
        ok = c.getresponse().status == 200
        c.close()
        return ok
    except OSError:
        return False


def calculator_open() -> bool:
    r = subprocess.run([str(HERE / ".venv" / "Scripts" / "python.exe"), str(HERE / "ultron_pc.py")],
                       input='{"action":"windows"}', capture_output=True, text=True, encoding="utf-8")
    return any(w.get("title") == "Calculator" for w in json.loads(r.stdout).get("windows", []))


def start_app(hidden: bool = True) -> None:
    env = dict(os.environ, ULTRON_TEST_PORT=str(PORT), ULTRON_TEST_INPUT="1", ULTRON_TEST_KEY=KEY)
    subprocess.Popen([str(PYW), str(HERE / "ultron_app.py")] + (["--hidden"] if hidden else []),
                     cwd=str(HERE), env=env, creationflags=0x00000008, close_fds=True)
    if not wait(lambda: state()["ok"], 30):
        raise SystemExit("app did not come up")
    time.sleep(2)


def last_reply() -> str:
    h = q(cmd="history")["history"]
    return h[-1]["content"] if h and h[-1]["role"] == "assistant" else ""


def ask(text: str, timeout: float = 240) -> tuple[str, float]:
    before = last_reply()
    t = time.time()
    q(cmd="type", text=text)
    wait(lambda: last_reply() != before and not state()["running"], timeout, 1)
    return last_reply(), time.time() - t


def main() -> None:
    original = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"mode": "on"}
    voice_was = json.loads(PREFS.read_text(encoding="utf-8")).get("voice", True) if PREFS.exists() else True
    if procs("ultron_app.py"):
        raise SystemExit("Close Ultron before running this disruptive test.")
    time.sleep(1)
    start_app()

    # -- Ultron's own commands, as if heard after "Hey Ultron"
    q(cmd="heard", text="Hey Ultron, turn on", wake=True)
    s = wait(lambda: state() if state()["mode"] == "on" else None, 5)
    check("'turn on' turns Ultron on", s is not None)
    check("the tray brings the core up within 60 s", wait(core_ready, 60) is not None)
    q(cmd="command", name="mute")  # keep the test quiet

    t0 = time.time()
    r = q(cmd="heard", text="Ultron, pause for 10 minutes.", wake=True)
    st = json.loads(STATE.read_text(encoding="utf-8"))
    check("'pause for 10 minutes' is parsed", r.get("parsed") == ["pause", {"minutes": 10.0}], str(r.get("parsed")))
    check("pause writes the state file", st["mode"] == "paused" and abs(st["until"] - (t0 + 600)) < 15)
    s = wait(lambda: state() if state()["pill"] == "paused" else None, 5)
    check("capsule shows Paused with the time", bool(s) and "until" in (s or {}).get("caption", ""),
          (s or {}).get("caption", ""))
    q(cmd="heard", text="ultron resume", wake=True)
    check("'resume' turns it back on", wait(lambda: state()["mode"] == "on", 5) is not None)
    t = time.time()
    check("the core is back after resume", wait(core_ready, 60) is not None, f"{time.time() - t:.0f}s")
    q(cmd="heard", text="unmute")
    check("'unmute' saves the voice setting",
          json.loads(PREFS.read_text(encoding="utf-8"))["voice"] is True)
    q(cmd="command", name="mute")
    r = q(cmd="heard", text="pause the music")
    check("'pause the music' is NOT a command (goes to the AI)", r.get("parsed") is None)

    # -- routine feedback remains inside the taskbar
    q(cmd="command", name="status")
    s = state()
    check("no confirmation window", not s["card_open"] and not s["card_visible"])

    # -- a real question through the gateway
    reply, secs = ask("Use no tools. What is 17 times 23? Reply with only the number.")
    check("typed question answered", "391" in reply, f"{secs:.1f}s, reply={reply[:60]!r}")

    # -- an interrupt while it works
    q(cmd="type", text="Write the numbers from 1 to 300, one per line, nothing else.")
    busy = wait(lambda: state()["running"], 30)
    t = time.time()
    q(cmd="control", name="stop")
    stopped = wait(lambda: not state()["running"], 10, 0.2)
    check("'Ultron stop' while working stops it", busy and stopped is not None, f"{time.time() - t:.1f}s")

    # -- an inline permission request can be denied
    q(cmd="type", text="Run this exact command in the terminal and tell me its output: "
                         'python -c "import uuid; print(uuid.uuid4())"')
    s = wait(lambda: state() if state()["approval"] else None, 120, 1)
    check("risky command requests inline review", bool(s) and not s["card_open"])
    if s:
        q(cmd="approve", choice="deny")
        wait(lambda: not state()["running"], 90, 1)
        reply = last_reply()
        ran = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}", reply)
        check("denied command did not run, and Ultron says so",
              not ran and re.search(r"den(y|ied)|block|not (run|allowed)|permission", reply, re.I) is not None,
              reply[:120])

    # -- a PC task
    reply, secs = ask("Open Calculator, use it to work out 25 times 4, tell me what it shows, then close it.", 300)
    check("PC task on Calculator", "100" in reply and not calculator_open(), f"{secs:.1f}s, reply={reply[:80]!r}")

    # -- exit closes everything, and login does not bring it back
    q(cmd="command", name="exit")
    gone = wait(lambda: not procs("ultron_app.py") and not procs("hermes_tray.py") and not core_up(), 40)
    check("'exit' closes app, tray and core", gone is not None,
          f"app={len(procs('ultron_app.py'))} tray={len(procs('hermes_tray.py'))} core={core_up()}")
    subprocess.run(["wscript.exe", str(HERE / "Hermes_Control.vbs")])
    time.sleep(6)
    check("login script keeps it closed after 'exit'", not procs("ultron_app.py") and not procs("hermes_tray.py"))

    # -- opening it by hand brings it back
    start_app(hidden=False)
    s = state()
    check("opening Ultron by hand turns it back on", s["mode"] == "on" and bool(procs("hermes_tray.py")))
    check("and opens the bar in the taskbar", wait(lambda: state()["bar_open"], 5) is not None)
    s = state()
    pr, br = s["pill_rect"], s["bar_rect"]
    check("the bar sits exactly over the capsule", br[0] == pr[0] and br[1] == pr[1] and br[3] == pr[3],
          f"capsule={pr} bar={br}")
    check("the bar has the keyboard", s["foreground"] == "bar")
    q(cmd="toggle_history")
    s = wait(lambda: state() if state()["card_open"] else None, 5) or state()
    cr = s["card_rect"]
    check("history expands upwards in the same window",
          bool(cr) and cr[0] == br[0] and cr[3] == br[3] and cr[1] < br[1], f"card={cr}")
    q(cmd="hide")
    s = wait(lambda: state() if not state()["bar_open"] and not state()["card_open"] else None, 5)
    check("Esc closes both and gives the keyboard back", bool(s) and s["foreground"] == "other")

    # -- put things back the way they were
    q(cmd="command", name="unmute" if voice_was else "mute")
    mode = original.get("mode", "on")
    if mode == "off":
        q(cmd="command", name="off")
    elif mode == "paused" and original.get("until", 0) > time.time():
        STATE.write_text(json.dumps({"mode": "paused", "until": original["until"]}), encoding="utf-8")
    print(f"\n{sum(ok for _, ok, _ in results)}/{len(results)} passed; Ultron left {mode}.")

    if not all(ok for _, ok, _ in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
