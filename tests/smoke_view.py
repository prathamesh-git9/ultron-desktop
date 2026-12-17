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
            results.append(True)
        finally:
            view.destroy()

    app.webview.start(check, private_mode=True, storage_path=tempfile.mkdtemp(prefix="ultron-view-"))
    assert results, "taskbar smoke test failed"
    print("Taskbar WebView smoke passed")


if __name__ == "__main__":
    main()
