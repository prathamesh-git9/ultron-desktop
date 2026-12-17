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
    api._render_speech("A late answer", api._audio_id)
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
    api._wake_cue = Mock()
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


def test_repeat_wake_rearms_locally_without_transcription(api):
    api._wake_cue = Mock()
    api._ears.gate = Mock(detect=lambda x: "wake")
    api._conversation = True
    api._ears.begin(follow=True)
    api._ears._dispatch(np.ones(1600), "follow", api._ears.revision)
    assert api._ears.mode == "follow" and not api._transcribing
    api._wake_cue.assert_called_once()
    assert app.parse_command("Can you open up?") == ("show", {})
    assert app.parse_command("Can you open up Chrome?") is None


def test_realtime_queue_discards_old_audio():
    stream = listen.MicFrames()
    frame = np.zeros((800, 1))
    for i in range(30):
        frame.fill(i)
        stream.callback(frame, 800, None, False)
    assert stream.drops == 6 and stream.read(800)[0][0, 0] == 6


def test_quiet_voice_reaches_detector_and_silence_does_not(api):
    api._ears.gate = Mock()
    api._ears.gate.detect.return_value = None
    samples = [0.] * 20 + [.0006] * 8 + [0.] * 16
    stream = Mock()
    stream.read.side_effect = [(np.full(800, value), False) for value in samples]
    with pytest.raises(StopIteration):
        api._ears._capture(stream)
    api._ears.gate.detect.assert_called_once()
    clip = api._ears.gate.detect.call_args.args[0]
    assert .1 < max(listen.level_audio(clip)) < 1.
    assert listen.level_audio(np.zeros(800)).max() == 0.


@pytest.mark.parametrize("running,speaking", [(True, False), (False, True)])
def test_speech_can_interrupt_an_active_conversation(api, running, speaking):
    api._running, api._speaking = running, speaking
    api._conversation = True
    api._speaking_text = "Here is the first result." if speaking else ""
    api._submit_audio = Mock()
    api._ears.gate = Mock(detect=lambda x: None)
    api._ears._dispatch(np.ones(4000), "idle", api._ears.revision)
    api._submit_audio.assert_called_once()
    assert api._submit_audio.call_args.args[1:] == (False, api._speaking_text)


def test_typed_work_does_not_stream_room_audio(api):
    api._running = True
    api._submit_audio = Mock()
    api._ears.gate = Mock(detect=lambda x: None)
    api._ears._dispatch(np.ones(4000), "idle", api._ears.revision)
    api._submit_audio.assert_not_called()


def test_echo_is_not_a_command(api):
    api.send = Mock()
    api._stt.transcribe = lambda audio: "Open Chrome and search."
    api._transcribe(np.ones(800), api._capture_id, False, "You asked me to open Chrome and search for coffee.")
    api.send.assert_not_called()
    assert not tasks.is_echo("No I meant the blue one", "The first one is green")


def test_voice_correction_keeps_only_relevant_task(api):
    api._conversation = api._running = True
    api._voice_on = False
    api._active_text = "Find a contact on WhatsApp named Alex James"
    api._topics = ("WhatsApp",)
    api._redirect("No, I meant Alex Jones")
    assert payload(api)["conversation_history"][0]["content"] == "Find a contact on WhatsApp named Alex James"
    assert "Interrupted" in payload(api)["conversation_history"][1]["content"]


def test_new_spoken_task_starts_clean(api):
    api._conversation = api._running = True
    api._voice_on = False
    api._active_text = "Find my dentist"
    api._redirect("Find a film about space")
    assert not payload(api)["conversation_history"]


def test_voice_status_leaves_running_task_alone(api):
    api._conversation = api._running = True
    api._say = Mock()
    api.send("What are you doing?", speak=True)
    assert api._running
    api._say.assert_called_once()
    api._request.assert_not_called()


def test_side_question_does_not_replace_desktop_task(api, monkeypatch):
    api._running = api._conversation = True
    api._active_text = "Find a movie"
    api._say = Mock()
    monkeypatch.setattr(app.ultron_talk, "answer", lambda text: "Paris")
    api._aside("What is the capital of France?", api._generation, api._aside_id)
    api._say.assert_called_once_with("Paris")
    assert api._running and api._active_text == "Find a movie"
    api._aside("What is the capital of Spain?", api._generation - 1, api._aside_id)
    assert api._say.call_count == 1
    api._request.assert_not_called()


def test_side_question_router():
    assert app.ultron_talk.is_question("What is a black hole?")
    assert not app.ultron_talk.is_question("Open a new tab")
    assert not app.ultron_talk.is_question("What is on my screen?")


def test_second_interruption_does_not_block_audio_worker(api, monkeypatch):
    import threading
    worker = threading.Event()
    release = threading.Event()
    def redirect(text, expected):
        worker.set()
        release.wait(2)
    api._running = True
    monkeypatch.setattr(api, "_redirect", redirect)
    api.send("No, I meant blue", speak=True)
    assert worker.wait(1)
    release.set()


def test_personal_approval_preference_is_per_run_only(api):
    assert not api._auto_allow
    api.pill_menu(12)
    assert app.Api()._auto_allow
    api._request.side_effect = [(Mock(), Mock(read=lambda: b'{"run_id":"run_a"}')),
                                (Mock(), Mock(status=200))]
    api.conn.getresponse.return_value = [
        b'data: {"event":"approval.request","run_id":"stale","choices":["once"]}',
        b'data: {"event":"approval.request","run_id":"run_a","choices":["once","always"]}',
        b'data: {"event":"run.completed","run_id":"run_a","output":"Done."}']
    api._run("Read the test document", False)
    assert api._request.call_count == 2
    assert api._request.call_args.args == ("POST", "/v1/runs/run_a/approval", {"choice":"once"})
    assert not api._approval_open
    api.pill_menu(12)
    assert not app.Api()._auto_allow


def test_timers_run_alongside_desktop_task(api):
    api._running = True
    api.send("Set a two minute timer")
    api.send("start a timer for 10 seconds")
    assert len(api._timers.pending) == 2 and api._running
    assert "10 seconds" in api._timers.handle("time left on my timer")
    api.send("cancel all timers")
    assert not api._timers.pending and api._running
    api._request.assert_not_called()


def test_timer_fires_once():
    import threading
    event = threading.Event()
    alert = Mock(side_effect=lambda message: event.set())
    timers = app.Countdowns(alert)
    assert timers.handle("start a timer for one second") == "Timer set for 1 second."
    assert event.wait(3)
    alert.assert_called_once()
    assert not timers.pending
