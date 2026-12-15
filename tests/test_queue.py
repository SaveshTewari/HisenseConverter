"""Deterministic queue, pending-job and duplicate-Start regressions."""
import threading
import time

from src.ffmpeg_wrapper import ConversionResult
from src.queue_manager import QueueManager


class FakeEngine:
    """Small controllable engine used to test queue state transitions quickly."""

    def __init__(self, *, blocking=False, fail_names=()):
        self.blocking = blocking
        self.fail_names = set(fail_names)
        self.calls = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel_event = threading.Event()
        self.last_result = ConversionResult()

    def reset_cancel(self):
        self.cancel_event.clear()

    def cancel(self):
        self.cancel_event.set()

    def encode(self, input_path, output_path, preset_name, progress_callback=None,
               status_callback=None, **_kwargs):
        self.calls.append(input_path)
        self.started.set()
        if self.blocking and not self.release.is_set():
            while not self.cancel_event.is_set() and not self.release.is_set():
                time.sleep(0.01)
        if self.cancel_event.is_set():
            self.last_result = ConversionResult(cancelled=True, message="Cancelled.")
            return False
        if input_path in self.fail_names:
            self.last_result = ConversionResult(success=False, message="simulated failure")
            return False
        self.last_result = ConversionResult(
            success=True, output_path=output_path, mode="Test", duration=1.0
        )
        return True


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition did not become true in time")


def make_manager(engine, finished):
    manager = QueueManager(
        callback_completed=lambda _task: None,
        callback_finished=finished.set,
    )
    manager.engine = engine
    return manager


def test_duplicate_start_is_rejected_and_new_tasks_blocked(tmp_path):
    engine = FakeEngine(blocking=True)
    finished = threading.Event()
    manager = make_manager(engine, finished)
    assert manager.add_task("one", str(tmp_path / "one.mp4"), "Fast (Low CPU)")
    assert manager.start() is True
    assert engine.started.wait(5)
    assert manager.start() is False
    assert manager.add_task("two", str(tmp_path / "two.mp4"), "Fast (Low CPU)") is False
    manager.stop()
    assert finished.wait(5)
    assert engine.calls == ["one"]


def test_stop_cancels_active_and_drops_pending_jobs(tmp_path):
    engine = FakeEngine(blocking=True)
    finished = threading.Event()
    completed = []
    manager = QueueManager(
        callback_completed=completed.append,
        callback_finished=finished.set,
    )
    manager.engine = engine
    for name in ("one", "two", "three"):
        assert manager.add_task(name, str(tmp_path / f"{name}.mp4"), "Fast (Low CPU)")
    assert manager.start() is True
    assert engine.started.wait(5)
    assert manager.pending_count() == 2
    manager.stop()
    assert finished.wait(5)
    assert len(completed) == 3
    assert all(task["status"] == "Cancelled" for task in completed), completed
    assert engine.calls == ["one"]
    assert manager.is_running is False


def test_clear_pending_does_not_stop_active_job(tmp_path):
    engine = FakeEngine(blocking=True)
    finished = threading.Event()
    completed = []
    manager = QueueManager(
        callback_completed=completed.append,
        callback_finished=finished.set,
    )
    manager.engine = engine
    for name in ("one", "two", "three"):
        assert manager.add_task(name, str(tmp_path / f"{name}.mp4"), "Fast (Low CPU)")
    assert manager.start() is True
    assert engine.started.wait(5)
    cleared = manager.clear_pending()
    assert {task["input"] for task in cleared} == {"two", "three"}
    engine.release.set()
    assert finished.wait(5)
    statuses = sorted(task["status"] for task in completed)
    assert statuses == ["Cancelled", "Cancelled", "Completed"], completed
    assert engine.calls == ["one"]


def test_failed_job_does_not_stop_remaining_jobs(tmp_path):
    engine = FakeEngine(fail_names={"bad"})
    finished = threading.Event()
    completed = []
    manager = QueueManager(
        callback_completed=completed.append,
        callback_finished=finished.set,
    )
    manager.engine = engine
    manager.add_task("bad", str(tmp_path / "bad.mp4"), "Fast (Low CPU)")
    manager.add_task("good", str(tmp_path / "good.mp4"), "Fast (Low CPU)")
    assert manager.start() is True
    assert finished.wait(5)
    assert [task["status"] for task in completed] == ["Failed", "Completed"]
    assert engine.calls == ["bad", "good"]


def test_natural_finish_allows_a_new_batch(tmp_path):
    engine = FakeEngine()
    finished = threading.Event()
    manager = make_manager(engine, finished)
    manager.add_task("one", str(tmp_path / "one.mp4"), "Fast (Low CPU)")
    assert manager.start() is True
    assert finished.wait(5)
    assert manager.is_running is False

    finished.clear()
    manager.add_task("two", str(tmp_path / "two.mp4"), "Fast (Low CPU)")
    assert manager.start() is True
    assert finished.wait(5)
    assert engine.calls == ["one", "two"]
