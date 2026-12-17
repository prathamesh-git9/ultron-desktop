"""Exercise the real hidden taskbar WebView without touching the live app or gateway."""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ultron_app as app


def main():
    api = app.Api()
    view = app.webview.create_window(app.BAR, str(ROOT / "ultron_app.html"), js_api=api,
                                     width=440, height=38, min_size=(120, 20),
                                     frameless=True, hidden=True, resizable=False)
    api._bar = view
    results = []

    def check():
        try:
            end = time.monotonic() + 15
            while not api._bar_ready and time.monotonic() < end:
                time.sleep(0.1)
            assert api._bar_ready, "webview did not start"
            if "--voice" in sys.argv:
                # Verify both .NET consumers in one process, without opening the real microphone.
                from ultron_listen import PhraseGate
                gate = PhraseGate()
                gate.engine.Dispose()
            js = view.evaluate_js
            api._note("Test receipt")
            assert js("document.getElementById('in').placeholder") == "Test receipt"
            assert js("document.getElementById('wrap').offsetHeight") == 0
            api._js("onApproval", "Check", "print(42)", "test")
            assert js("document.getElementById('review').hidden") is False
            assert not api._card_open
            api._expand(True)
            assert js("document.getElementById('wrap').offsetHeight") > 0
            api._js("clearApproval")
            api._expand(False)
            assert js("document.getElementById('review').hidden")
            assert js("document.querySelectorAll('.approve').length") == 0
            assert not app.user32.IsWindowVisible(app._hwnd(app.BAR))
            api._js("setView", "tasks")
            api._js("renderTasks", {"total": 3, "counts": {"Running": 1, "Pending": 1, "Completed": 1},
                "rows": [{"role": "Desktop", "state": state, "seconds": 2, "id": i,
                          "title": "A <b>safe</b> task", "result": "Answer" if i == 2 else ""}
                         for i, state in enumerate(["Running", "Pending", "Completed"])]})
            assert js("document.querySelectorAll('.job').length") == 3
            assert js("document.querySelectorAll('.job button').length") == 2
            assert js("document.querySelectorAll('#metrics button').length") == 6
            js("document.querySelector('[data-filter=Pending]').click()")
            assert js("document.querySelectorAll('.job').length") == 1
            assert js("document.querySelector('.job button').textContent") == "Remove"
            js("document.querySelector('[data-filter=Failed]').click()")
            assert js("document.querySelector('.noJobs').textContent").startswith("No failed")
            js("document.querySelector('[data-filter=Total]').click()")
            assert js("document.querySelectorAll('.job').length") == 3
            assert js("Array.from(document.querySelectorAll('#metrics button')).every(b=>b.scrollWidth<=b.clientWidth)")
            assert not js("document.querySelector('.jobTitle b') !== null")
            assert js("document.getElementById('tasksPanel').offsetHeight") > 0
            assert js("document.getElementById('bar').scrollWidth <= window.innerWidth")
            api._js("setView", "compact")
            assert js("document.getElementById('wrap').offsetHeight") == 0
            results.append(True)
        finally:
            view.destroy()

    app.webview.start(check, private_mode=True, storage_path=tempfile.mkdtemp(prefix="ultron-view-"))
    assert results, "taskbar smoke test failed"
    print("Taskbar WebView smoke passed")


if __name__ == "__main__":
    main()
