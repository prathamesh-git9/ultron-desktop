"""Regressions for task switches, dropped streams, audio races and PC targeting."""
import json
import time
from unittest.mock import Mock, call

import numpy as np
import pytest

import ultron_app as app
import ultron_listen as listen
import ultron_pc as pc
import ultron_tasks as tasks
import ultron_youtube as youtube


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "STATE_DIR", tmp_path)
    monkeypatch.setattr(app, "PREFS_FILE", tmp_path / "prefs.json")
    monkeypatch.setattr(app, "power_status", lambda: ("on", ""))
    monkeypatch.setattr(app, "api_key", lambda: "test")
    monkeypatch.setattr(listen, "ultron_enabled", lambda: True)
    monkeypatch.setattr(app.ultron_whatsapp, "prepare", Mock(return_value=False))
    a = app.Api()
    a._quick.links = {}
    a._js = Mock()
    a._request = Mock(return_value=(Mock(), Mock(status=200, read=lambda: b'{"run_id":"run_a"}')))
    a.conn = Mock()
    monkeypatch.setattr(app.http.client, "HTTPConnection", lambda *args, **kw: a.conn)
    a.conn.getresponse.return_value = [b'data: {"event":"run.completed","output":"Done."}']
    return a


def payload(api):
    return api._request.call_args.args[2]


def test_task_switch_and_correction(api):
    api._run("Find a contact in WhatsApp named Alex James", False)
    first = payload(api)
    api._run("It's Alex Jones", False)
    correction = payload(api)
    assert correction["session_id"] != first["session_id"]
    assert correction["conversation_history"][0]["content"] == first["input"]
    assert api._topics == ("WhatsApp",)
    api._run("Find me a comedy movie and open it", False)
    movie = payload(api)
    assert not movie["conversation_history"] and not api._topics
    assert "WhatsApp" not in movie["instructions"]
    api._run("What was its name?", False)
    assert [x["content"] for x in payload(api)["conversation_history"]] == [movie["input"], "Done."]
    api._context_time -= 181
    api._run("Try again", False)
    assert not payload(api)["conversation_history"]


@pytest.mark.parametrize("text", ["Open up a new Brave tab and play jazz on YouTube",
                                  "Now find me a movie and open it", "check my email",
                                  "new task, tell me about that band", "open gmail and search for it"])
def test_new_destination_beats_pronoun(text):
    assert not tasks.continues(text, ("WhatsApp",))


def test_local_answer_replaces_previous_request(api):
    api._run("Draft an email about a meeting", False)
    api._run("12 times 12", False)
    api._run("How did you get that?", False)
    assert [x["content"] for x in payload(api)["conversation_history"]] == ["12 times 12", "144"]


def test_wrong_run_event_and_disconnect(api):
    api.conn.getresponse.return_value = [
        b'data: {"event":"run.completed","run_id":"other","output":"wrong"}',
        b'data: {"event":"message.delta","delta":"incomplete"}']
    api._run("Review my inbox", False)
    assert api._request.call_args.args[1] == "/v1/runs/run_a/stop"
    assert not api._context and not api._history and not api._running


def test_stop_blocks_delayed_answer_and_discards_history(api, monkeypatch):
    monkeypatch.setattr(app.threading, "Thread", Mock())
    def events():
        api._command("stop")
        yield b'data: {"event":"run.completed","output":"stale"}'
    api.conn.getresponse.side_effect = events
    api._run("Review my inbox", False)
    assert not api._context and not api._history and not api._running
    assert api._remote_stopping.is_set()
    assert call("onDone", "stale", False) not in api._js.call_args_list


def test_no_overlapping_actions_or_approval(api, monkeypatch):
    opener = Mock()
    monkeypatch.setattr("os.startfile", opener)
    with api._turn_lock:
        api._run("open insta", False)
        api._run("Review my email", False)
    opener.assert_not_called()
    api._request.assert_not_called()


def test_bound_whatsapp_retries(api):
    api.conn.getresponse.return_value = [b'data: {"event":"tool.started","tool":"pc"}'] * 11
    api._run("Find a contact on WhatsApp", False)
    assert api._request.call_args.args[1].endswith("/stop")
    assert not api._running and not api._context


def test_pc_errors_stop_without_retry(api):
    api.conn.getresponse.return_value = [b'data: {"event":"tool.completed","tool":"pc","error":true}'] * 3
    api._run("Read the title in my current window", False)
    assert api._request.call_args.args[1].endswith("/stop")


def test_end_of_playback_rearms_once_and_stop_wins(api):
    api._conversation = api._speaking = True
    api.audio_done(api._audio_id)
    assert api._ears.mode == "follow" and api._recording
    old = api._audio_id
    api._stop_all()
    api.audio_done(old)
    assert not api._recording and not api._conversation and api._ears.mode == "idle"


def test_delayed_speech_and_transcript_are_discarded(api, monkeypatch):
    def render(*args):
        api._command("stop")
        return b"mp3"
    monkeypatch.setattr(app.ultron_voice, "render", render)
    api._speak("A late answer")
    assert all(c.args[0] != "playAudio" for c in api._js.call_args_list)
    api.send = Mock()
    api._stt.transcribe = lambda audio: "Hey Ultron open WhatsApp"
    api._transcribe(np.zeros(800), api._capture_id - 1, True)
    api.send.assert_not_called()


def test_stop_while_running_never_waits_for_network(api):
    api._running = True
    api._ears.gate = Mock(detect=lambda x: "stop")
    api._ears._dispatch(np.ones(1600), "idle", api._ears.revision)
    assert not api._running and not api._recording and not api._transcribing
    api._request.assert_not_called()


def test_wake_idle_and_false_positive(api):
    api._ears.gate = Mock(detect=lambda x: "wake")
    api._ears._dispatch(np.ones(1600), "idle", api._ears.revision)
    assert api._ears.mode == "follow"
    api._ears.cancel()
    api.send = Mock()
    api._stt.transcribe = lambda audio: "open WhatsApp"
    api._transcribe(np.zeros(800), api._capture_id, True)
    api.send.assert_not_called()
    assert not api._conversation


def test_cancel_video_before_dispatch(api, monkeypatch):
    opener = Mock()
    monkeypatch.setattr(app, "launch", opener)
    def lookup(query, cancelled):
        api._stop_all()
        assert cancelled()
        return "late", "https://www.youtube.com/"
    monkeypatch.setattr(youtube, "lookup", lookup)
    api._run("open up new Brave tab and play jazz on YouTube", False)
    opener.assert_not_called()
    api._request.assert_not_called()


def test_video_routing(monkeypatch):
    assert youtube.parse("play piano music on YouTube in Brave") == ("piano music", "brave")
    for s in ("play my saved mix on youtube", "play it on youtube", "play piano on youtube and send a link"):
        assert not youtube.parse(s)
    response = Mock()
    response.read.side_effect = [b'{"videoRenderer":{"videoId":"12345', b'6789ab"}}']
    manager = Mock()
    manager.__enter__ = Mock(return_value=response)
    manager.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(youtube, "urlopen", lambda *a, **k: manager)
    assert youtube.lookup("piano", lambda: False)[1].endswith("watch?v=123456789ab")
    monkeypatch.setattr(youtube, "urlopen", Mock(side_effect=TimeoutError()))
    assert youtube.lookup("a & b", lambda: False)[1].endswith("search_query=a+%26+b")


def test_key_aliases_without_live_input(monkeypatch):
    monkeypatch.setattr(pc, "_find", lambda w: {"title": w})
    monkeypatch.setattr(pc, "_front_must_be", Mock())
    press = Mock()
    monkeypatch.setattr(pc, "_press_combo", press)
    pc.run({"action": "keys", "app": "Demo", "key": "ArrowDown"})
    press.assert_called_once_with("ArrowDown")
    assert pc._vk("ArrowDown") == pc._vk("down")


def test_stale_pc_reference_never_falls_back_to_coordinates(tmp_path, monkeypatch):
    path = tmp_path / "refs.json"
    monkeypatch.setattr(pc, "REFS", path)
    path.write_text(json.dumps({"hwnd": 1, "at": time.time(), "items": {}}))
    monkeypatch.setattr(pc, "_find", lambda w: {"hwnd": 2})
    with pytest.raises(pc.Fail, match="another window"):
        pc.run({"action": "click", "window": "Other", "ref": 42})
    path.write_text(json.dumps({"at": 1}))
    with pytest.raises(pc.Fail, match="Expired"):
        pc.run({"action": "type", "ref": 42, "text": "should never be entered"})


@pytest.mark.parametrize("text,follow,name", [
    ("Open WhatsApp and send hi to Alex James", False, "Alex James"),
    ("Open WhatsApp search for Alex Jones then say hi", False, "Alex Jones"),
    ("Send hi to Alex on WhatsApp", False, "Alex"),
    ("It's Alex Jones", True, "Alex Jones"),
    ("It's Alex Jones", False, None),
    ("Open WhatsApp and send hi to Alex and Mike", False, None),
    ("Open WhatsApp and send hi to him", False, None),
    ("Don't send hi to Alex on WhatsApp", False, None),
])
def test_whatsapp_intent(text, follow, name):
    assert app.ultron_whatsapp.contact(text, follow) == name


def test_search_preparation_stops_before_agent(api):
    def cancel(name, cancelled):
        api._stop_all()
        assert cancelled()
        return True
    app.ultron_whatsapp.prepare.side_effect = cancel
    api._run("Open WhatsApp and send hi to Alex James", False)
    api._request.assert_not_called()


def test_never_use_chat_box_as_search():
    field = Mock(IsPassword=False, IsOffscreen=False, Name="Type a message", ControlTypeName="EditControl")
    field.GetParentControl.return_value = None
    assert not app.ultron_whatsapp.search_field(field)
    field.Name = "Search or start a new chat"
    assert app.ultron_whatsapp.search_field(field)
    field.IsPassword = True
    assert not app.ultron_whatsapp.search_field(field)


def test_tray_matches_only_real_gateway_invocations():
    from hermes_tray import _gateway_command
    assert _gateway_command(["pythonw.exe", "-m", "hermes_cli.main", "gateway", "run"])
    assert not _gateway_command(["powershell.exe", "-Command", "python -m hermes_cli.main gateway run"])
    assert not _gateway_command(["python.exe", "-c", "print('hermes_cli.main gateway run')"])
    assert not _gateway_command(["pythonw.exe", "-m", "hermes_cli.main", "gateway", "stop"])
