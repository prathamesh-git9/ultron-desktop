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


def test_voice_status_leaves_running_task_alone(api):
    api._conversation = api._running = True
    api._say = Mock()
    api.send("What are you doing?", speak=True)
    assert api._running
    api._say.assert_called_once()
    api._request.assert_not_called()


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


def eventually(predicate):
    for _ in range(150):
        if predicate():
            return
        time.sleep(.015)
    assert predicate()


def test_agents_keep_desktop_running_when_woken(api):
    import threading
    block = threading.Event()
    entered = threading.Event()
    def task(text, speak):
        api._running = True
        entered.set()
        block.wait(3)
        api._running = False
    api._run = task
    api._wake_cue = Mock()
    api._voice_on = False
    api._team.respond = Mock(return_value="Paris")
    api.send("Open my calendar")
    assert entered.wait(1)
    try:
        api._ears.gate = Mock(detect=lambda x: "wake")
        api._ears._dispatch(np.ones(4000), "idle", api._ears.revision)
        assert api._ears.mode == "follow" and api._running
        api.send("What is the capital of France?", True)
        eventually(lambda: api.task_snapshot()["counts"]["Completed"] == 1)
        api.send("Open my calculator", True)
        counts = api.task_snapshot()["counts"]
        assert counts["Running"] == counts["Pending"] == 1 and api._running
        api.send("How many tasks are running?", True)
        assert "1 running, 1 pending" in api._task_summary()
        api.send("cancel task 3")
        assert api.task_snapshot()["counts"]["Cancelled"] == 1
        assert api._running and not api._cancel
    finally:
        block.set()
    eventually(lambda: not api._team.busy)


def test_separate_agent_lanes_and_cancelled_results(api):
    import threading
    release = threading.Event()
    api._team.respond = lambda *a: (release.wait(3), "result")[1]
    api._run = lambda *a: release.wait(3)
    try:
        for msg in ("Open my inbox", "Open calculator", "Research computing history",
                    "Write a haiku about clouds", "What is recursion?", "Explain algebra"):
            api.send(msg)
        snap = api.task_snapshot()
        assert snap["total"] == 6 and snap["counts"]["Running"] == 4 and snap["counts"]["Pending"] == 2
        assert set(row["role"] for row in snap["rows"]) == {"Desktop","Writer","Research","Conversation"}
        api.cancel_task(4)
    finally:
        release.set()
    eventually(lambda: not api._team.busy)
    snap = api.task_snapshot()
    assert snap["counts"]["Completed"] == 5 and snap["counts"]["Cancelled"] == 1
    assert not next(row["result"] for row in snap["rows"] if row["id"] == 4)


def test_agent_follow_up_is_scoped(api):
    api._team.respond = Mock(return_value="A draft")
    api.send("Write a poem about trains")
    eventually(lambda: not api._team.busy)
    api.send("Make it shorter")
    eventually(lambda: not api._team.busy)
    assert api._team.respond.call_args.args[0] == "Writer"
    assert api._team.respond.call_args.args[3][0]["content"] == "Write a poem about trains"
    api.send("What is a comet?")
    eventually(lambda: not api._team.busy)
    assert not api._team.respond.call_args.args[3]


def test_classifier_keeps_actions_in_desktop_lane():
    from ultron_team import classify
    assert classify("What is a black hole?") == "Conversation"
    assert classify("write a short essay") == "Writer"
    assert classify("Research the history of the internet") == "Research"
    for s in ("Open a new tab", "What is on my screen?", "write a note and send it",
              "research my private documents", "open WhatsApp and send hi to Alex"):
        assert not classify(s)


def test_failed_agent_keeps_own_error(api):
    api._team.respond = Mock(side_effect=RuntimeError())
    api.send("Research space travel")
    eventually(lambda: not api._team.busy)
    assert api.task_snapshot()["counts"]["Failed"] == 1


def test_writer_handoff_never_reuses_old_desktop_contact(api):
    api._team.respond = Mock(return_value="New fictional draft")
    api.send("Find a contact on WhatsApp named Alex James")
    eventually(lambda: not api._team.busy)
    api.send("Write a poem about cats")
    eventually(lambda: not api._team.busy)
    api.send("Open it in a document")
    eventually(lambda: not api._team.busy)
    history = payload(api)["conversation_history"]
    assert history[-1]["content"] == "New fictional draft"
    assert "Alex" not in str(history)


def test_old_desktop_context_is_not_replayed_when_a_new_job_is_pending(api):
    import threading
    block = threading.Event()
    api._team.respond = lambda *a: (block.wait(3), "Paris")[1]
    api.send("Find a contact on WhatsApp named Alex")
    eventually(lambda: not api._team.busy)
    api.send("What is the capital of France?")
    api.send("Send it")
    try:
        eventually(lambda: api._request.call_count == 2)
        assert not payload(api)["conversation_history"]
    finally:
        block.set()
    eventually(lambda: not api._team.busy)


def test_weak_stop_and_lookalikes_cannot_cancel_or_wake_agents():
    from ultron_listen import keyword
    assert keyword("hey ol tron stop", .46, [.46, .90, .0, .42]) is None
    assert keyword("ol tron stop", .87, [.99, .98, .23]) is None
    assert keyword("hey ol tron", .77, [.87, .34, .93]) is None
    assert keyword("hey ol tron ...", .85, [.55, .92, .98, 1]) is None
    assert keyword("hey Ultron", .93, [.91, .94]) == "wake"
    assert keyword("hey ol tron ...", .83, [1, .01, .98, 1]) == "command"
    assert keyword("Ultron stop", .92, [.98, .87]) == "stop"
