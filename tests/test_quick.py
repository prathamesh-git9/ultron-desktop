"""Offline routing, memory, approval, privacy and gateway contracts."""
import json
from unittest.mock import Mock

import pytest

import ultron_app as app
import ultron_tasks as tasks
from ultron_quick import Quick, launch
from ultron_ears import microphone


@pytest.fixture
def quick(tmp_path):
    return Quick(tmp_path / "shortcuts.json", links={"visual studio code": "code.lnk"})


@pytest.mark.parametrize("text,target,browser", [
    ("open insta", "https://www.instagram.com/", ""),
    ("Hey Ultron, can you please open Whats App?", "whatsapp:", ""),
    ("open Chrome and search Instagram", "https://www.google.com/search?q=Instagram", "chrome"),
    ("open insta in Chrome", "https://www.instagram.com/", "chrome"),
    ("open chrome and go to instagram", "https://www.instagram.com/", "chrome"),
    ("search YouTube for C++ & C#", "https://www.youtube.com/results?search_query=C%2B%2B+%26+C%23", ""),
    ("open downloads", "shell:Downloads", ""),
    ("open vs code", "code.lnk", ""),
    ("open calc", "calc.exe", ""),
    ("search my PC for invoice files", "search-ms:query=invoice%20files", ""),
    ("open github.com", "https://github.com", ""),
])
def test_local(quick, text, target, browser):
    result, = quick.plan(text)
    assert (result.target, result.browser) == (target, browser)


@pytest.mark.parametrize("text", [
    "Open WhatsApp and send hi to Alex", "open WhatsApp search Alex send hi",
    "open email and find a recruiter for eBay", "search for jobs and apply to them",
    "open chrome and search instagram and send hi", "open chrome and search my inbox",
    "search my messages for passwords", "open powershell -command calc",
    "open https://example.com & del", "open javascript:alert(1)", "open calc; echo x",
    "please don't open instagram", "open calc and make a CV", "open notepad\nsend message",
    "open WhatsApp and email Chris", "open unknown app", "open Gmail and summarize my inbox",
])
def test_no_partial_or_unsafe_launch(quick, text):
    assert quick.plan(text) is None


def test_browser_argument_is_data(quick, monkeypatch):
    opener = Mock()
    monkeypatch.setattr("os.startfile", opener)
    launch(quick.plan("open chrome and search for C++ & chess")[0])
    opener.assert_called_once_with("chrome.exe", arguments="https://www.google.com/search?q=C%2B%2B+%26+chess")


def test_groups_persist_and_forget(quick):
    assert "Learned" in quick.manage("when I say focus mode, open vs code and gmail")
    other = Quick(quick.path, quick.links)
    assert [a.name for a in other.plan("focus mode")] == ["visual studio code", "gmail"]
    other.manage("forget shortcut focus mode")
    assert Quick(quick.path, quick.links).plan("focus mode") is None


def test_preference_and_followup(quick):
    quick.manage("always open insta in Chrome")
    other = Quick(quick.path, {})
    planned = other.plan("open instagram")
    assert planned[0].browser == "chrome"
    other.execute("open instagram", planned, Mock())
    assert other.plan("no, open it in Edge instead")[0].browser == "edge"
    other.manage("forget shortcut insta")
    assert not other.plan("open insta")[0].browser


def test_memory_keeps_no_query_and_skips_failed_requests(quick):
    for text in ["search for uniquePrivateTerm", "open insta", "open WhatsApp", "open WhatsApp"]:
        quick.execute(text, quick.plan(text), Mock())
    quick.execute("open gmail", quick.plan("open gmail"), Mock(side_effect=OSError()))
    assert quick.suggestions() == ["open whatsapp", "open instagram"]
    assert "uniquePrivateTerm" not in quick.path.read_text()
    quick.manage("stop learning shortcuts")
    quick.manage("clear launch history")
    quick.execute("open gmail", quick.plan("open gmail"), Mock())
    assert not Quick(quick.path, {}).suggestions()


def test_no_arbitrary_code_or_overrides(quick):
    for text in ["teach work = open powershell -c calc", "teach stop = open gmail",
                 "teach test = open whatsapp and send hi", "teach gmail = open insta"]:
        quick.manage(text)
    assert not quick.groups


def test_workflows_and_activity(tmp_path):
    roles = tasks.select("find a job at eBay, make a CV, apply and email the recruiter")
    assert set(roles) == {"Careers", "Email", "Sign-in"}
    assert tasks.select("yes, send the draft", roles) == roles
    assert tasks.select("check the weather", roles) == ()
    assert "WhatsApp" in tasks.select("open whats app and send hi")
    assert "Improve" in tasks.select("improve yourself by supporting a new command")
    assert tasks.SECRET.search("my password is test")
    activity = tasks.TaskActivity(tmp_path / "activity.json")
    for _ in range(50):
        activity.add(roles, "Started")
    assert len(tasks.TaskActivity(activity.path).rows) == 32
    assert "eBay" not in activity.path.read_text()


def test_shared_mic_avoids_bluetooth():
    sd = Mock()
    sd.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
    sd.query_devices.return_value = [
        {"max_input_channels": 1, "name": name, "hostapi": 0}
        for name in ("Bluetooth Headset", "Microphone Array (AMD Audio)")]
    microphone(sd)
    assert sd.InputStream.call_args.kwargs["device"] == 1
    sd.WasapiSettings.assert_called_once_with(exclusive=False, auto_convert=True)


@pytest.fixture
def api(tmp_path, monkeypatch, quick):
    monkeypatch.setattr(app, "STATE_DIR", tmp_path)
    monkeypatch.setattr(app, "power_status", lambda: ("on", ""))
    monkeypatch.setattr(app.ultron_whatsapp, "prepare", Mock(return_value=False))
    a = app.Api()
    a._quick = quick
    a._js = Mock()
    a._request = Mock()
    return a


def test_local_dispatch_does_not_interrupt_or_require_gateway(api, monkeypatch):
    api._running = True
    monkeypatch.setattr("os.startfile", Mock())
    api._run("open insta", False)
    assert api._running and not api._card_open
    api._request.assert_not_called()


def test_paused_blocks_local_launch(api, monkeypatch):
    monkeypatch.setattr(app, "power_status", lambda: ("paused", "until noon"))
    opener = Mock()
    monkeypatch.setattr("os.startfile", opener)
    api._run("open insta", False)
    opener.assert_not_called()
    api._request.assert_not_called()


def test_approval_is_bound_to_current_request(api):
    api._approval_open, api._run_id, api._approval_token = True, "run1", "current"
    assert not api.approve("once", "stale")
    assert not api.approve("always", "current")
    api._request.assert_not_called()
    response = Mock(status=409)
    api._request.return_value = Mock(), response
    assert not api.approve("deny", "current")
    assert api._approval_open
    response.status = 200
    assert api.approve("deny", "current")
    assert not api.approve("once", "current")


def test_gateway_receives_whole_request_and_review_stays_inline(api, monkeypatch):
    original = "open WhatsApp and send hi to Alex"
    api._request.return_value = Mock(), Mock(read=lambda: b'{"run_id":"sample"}')
    conn = Mock()
    monkeypatch.setattr(app, "api_key", lambda: "test")
    monkeypatch.setattr(app.http.client, "HTTPConnection", lambda *a, **k: conn)

    def stream():
        yield b'data: {"event":"approval.request","command":"example"}'
        assert api._approval_open and not api._card_open
        yield b'data: {"event":"run.completed","output":"Awaiting review."}'

    conn.getresponse.return_value = stream()
    api._run(original, False)
    payload = api._request.call_args.args[2]
    assert payload["input"] == original and "WhatsApp Web" in payload["instructions"]
    assert api._history[-1]["content"] == "Awaiting review."
    assert not api._card_open and not api._running


@pytest.mark.parametrize("text,expected", [
    ("What is 17 times 23?", "391"), ("calculate 12.5% of 240", "30"),
    ("2.4 minus 1.6", "0.8"), ("-4 x 8", "-32"), ("3/0", "Division by zero is undefined."),
    ("open calculator and do 2+3", None), ("2+3 then tell Alex", None),
    ("__import__('os')", None), ("What is the time in New York?", None),
])
def test_local_answers(text, expected):
    from ultron_quick import instant_answer
    assert instant_answer(text) == expected


def test_profile_is_scoped_and_can_be_cleared(tmp_path):
    path = tmp_path / "profile.json"
    profile = tasks.CareerProfile(path)
    profile.manage("remember my target role is DevOps engineer")
    profile.manage("remember my job location is Dublin")
    profile = tasks.CareerProfile(path)
    assert not profile.context(("WhatsApp",))
    assert "Dublin" in profile.context(("Careers",))[0]["content"]
    assert "DevOps engineer" in profile.manage("my job profile")
    assert "existing" in profile.manage("my cv path is https://fake.example/test.pdf")
    profile.manage("forget my job profile")
    assert not tasks.CareerProfile(path).context(("Careers",))
