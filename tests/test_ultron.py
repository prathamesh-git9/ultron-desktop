"""Ultron's tests.  From the hermes-control folder:

    .venv\\Scripts\\python -m pytest tests -q                 everything
    .venv\\Scripts\\python -m pytest tests -q -m "not online"  offline only (free)

`online` tests call the real speech-to-text and Google search services (about 5 cents in
all). `desktop` tests open and drive Calculator, so don't type while they run.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
HERMES_HOME = Path(os.environ["LOCALAPPDATA"]) / "hermes"
HERMES_PY = HERMES_HOME / "hermes-agent" / "venv" / "Scripts" / "python.exe"
VENV_PY = HERE / ".venv" / "Scripts" / "python.exe"

from ultron_commands import parse, parse_busy  # noqa: E402
from ultron_ears import find_wake  # noqa: E402


# ---------------------------------------------------------------- voice commands
@pytest.mark.parametrize("text,expected", [
    ("Ultron stop", ("stop", {})),
    ("ultron, stop!", ("stop", {})),
    ("Hey Ultron stop talking", ("stop", {})),
    ("Ultron, please stop.", ("stop", {})),
    ("cancel that", ("stop", {})),
    ("never mind", ("stop", {})),
    ("Ultron exit", ("exit", {})),
    ("close everything", ("exit", {})),
    ("shut down", ("exit", {})),
    ("ultron pause", ("pause", {"minutes": 30.0})),
    ("pause for 20 minutes", ("pause", {"minutes": 20.0})),
    ("Ultron, pause for an hour", ("pause", {"minutes": 60.0})),
    ("pause for half an hour", ("pause", {"minutes": 30.0})),
    ("take a break for 2 hours", ("pause", {"minutes": 120.0})),
    ("sleep for fifteen minutes", ("pause", {"minutes": 15.0})),
    ("resume", ("resume", {})),
    ("wake up", ("resume", {})),
    ("turn off", ("off", {})),
    ("go offline", ("off", {})),
    ("mute", ("mute", {})),
    ("unmute", ("unmute", {})),
    ("voice on", ("unmute", {})),
    ("new chat", ("new_chat", {})),
    ("start over", ("new_chat", {})),
    ("hide", ("hide", {})),
    ("show yourself", ("show", {})),
    ("stop listening", ("wake_off", {})),
    ("start listening", ("wake_on", {})),
    ("what can you do", ("help", {})),
    ("status", ("status", {})),
])
def test_command(text, expected):
    assert parse(text) == expected


@pytest.mark.parametrize("text", [
    "pause the music", "stop the download", "show me my emails", "close notepad",
    "help me write an email", "open WhatsApp and send hi to Alex",
    "turn off the lights in the hall", "exit vim for me please",
    "what's the status of my order", "", "   ",
    "can you stop by the shop and pick up some milk on the way home",
])
def test_normal_requests_are_not_commands(text):
    assert parse(text) is None


@pytest.mark.parametrize("heard,speaking,expected", [
    ("ultron stop", "Here are three jobs in Dublin.", ("stop", {})),
    ("hey ultron, stop!", "", ("stop", {})),
    ("ultron shut up", "", ("stop", {})),
    ("altron stop", "", ("stop", {})),
    ("ultron pause for 10 minutes", "", ("pause", {"minutes": 10.0})),
    ("ultron exit", "", ("exit", {})),
    ("ultron turn off", "", ("off", {})),
    ("ultron mute", "", ("mute", {})),
    # a real interrupt still counts when Ultron happens to say the same word
    ("ultron stop", "I'll stop the download now.", ("stop", {})),
    # no wake word: could be anyone in the room
    ("stop", "", None),
    ("I told him to stop", "", None),
    # Ultron's own voice coming back through the speakers
    ("ultron stop", "I am Ultron. Stop me if you can.", None),
    # only control words interrupt; questions wait
    ("ultron what's the weather", "", None),
])
def test_interrupt_while_busy(heard, speaking, expected):
    assert parse_busy(heard, speaking) == expected


@pytest.mark.parametrize("text,expected", [
    ("Hey Ultron, open YouTube.", "open YouTube"),
    ("Hey Ultron", ""),
    ("Ultron, check my email", "check my email"),
    ("hey ultra open calculator", "open calculator"),
    ("Okay Ultron, what's the time?", "what's the time"),
    ("Hey Altron send hi to Alex", "send hi to Alex"),
    ("open youtube", None),
    ("I watched an Avengers film last night", None),
])
def test_wake_word(text, expected):
    assert find_wake(text) == expected


# ---------------------------------------------------------------- logo
def test_logo_renders_at_every_icon_size():
    from ultron_logo import ICO_SIZES, render, svg

    for n in ICO_SIZES:
        img = render(n)
        assert img.size == (n, n) and img.mode == "RGBA"
        a = np.asarray(img)
        assert a[..., 3].max() == 255 and a[..., 3].min() == 0  # opaque face, clear corners
        red = (a[..., 0] > 200) & (a[..., 1] < 90) & (a[..., 3] > 200)
        assert red.sum() >= 2, f"no red eyes at {n}px"
    dim = np.asarray(render(48, dim=True))
    assert not ((dim[..., 0] > 200) & (dim[..., 1] < 90)).any(), "paused logo should have grey eyes"
    assert svg().startswith("<svg") and 'class="eyes"' in svg()


def test_pages_have_the_logo():
    for page in ("ultron_app.html",):
        html = (HERE / page).read_text(encoding="utf-8")
        a, b = html.index("<!--LOGO-->"), html.index("<!--/LOGO-->")
        assert "<svg" in html[a:b], page


# ---------------------------------------------------------------- speech to text (online)
def _speech(text: str, voice: str = "en-IN-PrabhatNeural") -> np.ndarray:
    import edge_tts

    mp3 = Path(os.environ.get("TEMP", ".")) / "ultron_test_speech.mp3"
    asyncio.run(edge_tts.Communicate(text, voice).save(str(mp3)))
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(mp3), "-f", "f32le", "-ac", "1",
                          "-ar", "16000", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


@pytest.mark.online
@pytest.mark.parametrize("said,must", [
    ("Hey Ultron, open WhatsApp and send hi to Alex.", ["whatsapp", "alex"]),
    ("Search Google for DevOps jobs in Dublin posted this week.", ["devops", "dublin"]),
])
def test_stt_hears_indian_english(said, must):
    from ultron_stt import STT

    stt = STT()
    out = stt.transcribe(_speech(said)).lower()
    assert stt.last_engine == "scribe", stt.last_error
    for w in must:
        assert w in out, out


@pytest.mark.online
def test_stt_falls_back_when_the_first_service_fails(monkeypatch):
    import ultron_stt as u

    real = u._post

    def flaky(url, model, audio, key, timeout):
        if model == u.ENGINES[0][2]:
            raise TimeoutError("scribe is down")
        return real(url, model, audio, key, timeout)

    monkeypatch.setattr(u, "_post", flaky)
    stt = u.STT()
    out = stt.transcribe(_speech("Ultron, check my email."))
    assert stt.last_engine == u.ENGINES[1][0] and "email" in out.lower(), (stt.last_engine, out)


def test_stt_reports_when_every_service_fails(monkeypatch):
    import ultron_stt as u

    def down(*_a, **_k):
        raise OSError("no internet")

    monkeypatch.setattr(u, "_post", down)
    stt = u.STT()
    assert stt.transcribe(np.zeros(16000, dtype=np.float32)) == ""
    assert "no internet" in stt.last_error and stt.last_engine == ""


# ---------------------------------------------------------------- Google search plugin (online)
def _hermes(code: str) -> dict:
    """Run a snippet inside Hermes's own Python, where the web plugin lives, with the keys
    Hermes itself loads from its .env (the gateway does the same at startup)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for line in (HERMES_HOME / ".env").read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        if k.strip() in ("VENICE_API_KEY", "SERPER_API_KEY") and v.strip():
            env[k.strip()] = v.strip()
    r = subprocess.run([str(HERMES_PY), "-c", code], capture_output=True, text=True, encoding="utf-8",
                       timeout=120, env=env, cwd=str(HERMES_HOME / "hermes-agent"))
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout.strip().splitlines()[-1])


PLUGIN = (HERMES_HOME / "plugins" / "web" / "google" / "__init__.py").as_posix()
LOAD = ("import importlib.util, json, time\n"
        f"spec = importlib.util.spec_from_file_location('g', {PLUGIN!r}); g = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(g); p = g.GoogleProvider()\n")


@pytest.mark.online
def test_google_search_returns_real_results_and_caches():
    out = _hermes(LOAD + (
        "t = time.time(); a = p.search('NousResearch hermes-agent github releases', 5); t1 = time.time() - t\n"
        "t = time.time(); b = p.search('NousResearch hermes-agent github releases', 5); t2 = time.time() - t\n"
        "web = a.get('data', {}).get('web', [])\n"
        "print(json.dumps({'avail': p.is_available(), 'ok': a.get('success'), 'engine': a.get('engine'),"
        " 'error': a.get('error'), 'note': a.get('note'),"
        " 'n': len(web), 'urls': [r.get('url') for r in web], 'same': a == b, 't1': t1, 't2': t2}))"))
    assert out["avail"] and out["ok"] and out["n"] >= 3, out
    assert out["engine"] == "google (venice)", out["engine"]
    assert any("github.com" in (u or "") for u in out["urls"]), out["urls"]
    assert out["same"] and out["t2"] < 0.05 < out["t1"], "second identical search should be cached"


@pytest.mark.online
def test_search_still_works_with_no_keys_at_all():
    """If Venice is down or out of credit, the free fallback must still find things."""
    out = _hermes(LOAD + (
        "import os; os.environ.pop('VENICE_API_KEY', None); os.environ.pop('SERPER_API_KEY', None)\n"
        "a = g.search('NousResearch hermes-agent github', 5)\n"
        "print(json.dumps({'ok': a.get('success'), 'engine': a.get('engine'), 'error': a.get('error'),"
        " 'urls': [r.get('url') for r in a.get('data', {}).get('web', [])]}))"))
    assert out["ok"] and out["engine"] == "free (ddgs)", out
    assert any("github.com" in u for u in out["urls"]), out["urls"]


@pytest.mark.online
def test_page_reader():
    out = _hermes(LOAD + (
        "r = p.extract(['https://example.com'])\n"
        "print(json.dumps({'n': len(r), 'title': r[0].get('title'), 'via': r[0]['metadata'].get('via'),"
        " 'text': (r[0].get('content') or '')[:400]}))"))
    assert out["n"] == 1 and out["title"] == "Example Domain" and out["via"] == "http", out
    assert "documentation examples" in out["text"], out["text"]


def test_link_text_is_kept_when_cleaning_pages():
    out = _hermes(LOAD + "print(json.dumps({'s': g._snippet('See [the docs](https://x.y/z) and ![img](a.png) here.')}))")
    assert out["s"] == "See the docs and here." or out["s"].startswith("See the docs and"), out["s"]


# ---------------------------------------------------------------- PC control (desktop)
def pc(**req) -> dict:
    r = subprocess.run([str(VENV_PY), str(HERE / "ultron_pc.py")], input=json.dumps(req),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    return json.loads(r.stdout)


def test_pc_lists_windows():
    out = pc(action="windows")
    assert out["ok"] and isinstance(out.get("windows"), list)
    assert not any(w.get("title") in {"Ultron", "Ultron bar"} for w in out["windows"])


def test_pc_refuses_alt_f4_and_unknown_actions():
    assert pc(action="keys", keys="alt+f4")["ok"] is False
    assert pc(action="definitely_not_an_action")["ok"] is False


@pytest.mark.desktop
def test_pc_drives_calculator():
    start = time.time()
    out = pc(action="launch", app="calculator")
    assert out["ok"], out
    try:
        for name in ("One", "Plus", "Two", "Equals"):
            r = pc(action="click", window="Calculator", name=name)
            assert r["ok"], r
        shown = json.dumps(pc(action="read", window="Calculator", limit=120))
        assert "Display is 3" in shown, shown[:800]
        assert pc(action="type", window="Calculator", text="12+30=")["ok"]
        shown = json.dumps(pc(action="read", window="Calculator", limit=120))
        assert "Display is 42" in shown, shown[:800]
        shot = pc(action="screenshot", window="Calculator")
        assert shot["ok"] and Path(shot["path"]).stat().st_size > 2000
    finally:
        pc(action="window_state", window="Calculator", state="close")
    time.sleep(1)
    assert not any(w.get("title") == "Calculator" for w in pc(action="windows")["windows"])
    assert time.time() - start < 40
