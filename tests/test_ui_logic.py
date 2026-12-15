"""Display-independent checks for the GUI fallback, log bound and event bridge."""
import queue

from src import ui


def test_tk_fallback_button_does_not_pass_ctk_only_options(monkeypatch):
    captured = {}

    class FakeButton:
        def __init__(self, parent, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(ui, "HAS_CTK", False)
    monkeypatch.setattr(ui.tk, "Button", FakeButton)
    app = object.__new__(ui.HisenseConverterApp)
    app._button(None, "Start", lambda: None, accent="green")
    assert "fg_color" not in captured
    assert captured["text"] == "Start"
    assert captured["bg"] == "green"


def test_worker_callbacks_only_enqueue_events():
    app = object.__new__(ui.HisenseConverterApp)
    app._events = queue.Queue()
    app.on_progress(0.5, "1.00s")
    app.on_status("Converting: x")
    app.on_completed({"status": "Completed", "output": "x.mp4"})
    app.on_finished()
    assert app._events.qsize() == 4
    event = app._events.get_nowait()
    assert event == ("progress", 0.5, "1.00s")


def test_log_output_is_bounded():
    class FakeText:
        def __init__(self):
            self.text = ""
            self.deletes = 0

        def insert(self, _index, text):
            self.text += text

        def see(self, _index):
            pass

        def index(self, _index):
            return f"{self.text.count(chr(10)) + 1}.0"

        def delete(self, start, end):
            self.deletes += 1
            start_line = int(start.split(".", 1)[0])
            end_line = int(end.split(".", 1)[0])
            lines = self.text.splitlines(keepends=True)
            del lines[start_line - 1:end_line - 1]
            self.text = "".join(lines)

    app = object.__new__(ui.HisenseConverterApp)
    app.log = FakeText()
    app.MAX_LOG_LINES = 3
    for index in range(40):
        app._append_log(f"line {index}")
    assert app.log.deletes > 0
    assert len(app.log.text.splitlines()) < 10
