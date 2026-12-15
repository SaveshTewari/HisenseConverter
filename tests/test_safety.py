"""Regression tests for original-file safety and atomic output handling."""
import hashlib
import os
import threading
import time
from pathlib import Path

import pytest

from src.ffmpeg_wrapper import FFmpegEngine
from src.queue_manager import QueueManager
from conftest import HAVE_FFMPEG, make_media, run_ffmpeg

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fail_engine_message(engine):
    result = engine.last_result
    return getattr(result, "message", "")


def assert_no_temp(directory):
    assert not list(Path(directory).glob(".hc-*")), "temporary encoding file left behind"


def test_existing_output_is_not_overwritten(tmp_path):
    source = make_media(tmp_path / "src.mp4", duration=1, profile="high", level=41)
    destination = tmp_path / "existing.mp4"
    sentinel = b"KEEP THIS EXISTING OUTPUT"
    destination.write_bytes(sentinel)

    engine = FFmpegEngine()
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), fail_engine_message(engine)
    assert destination.read_bytes() == sentinel
    output = Path(engine.last_result.output_path)
    assert output != destination
    assert output.is_file() and output.stat().st_size > 0
    assert_no_temp(tmp_path)


def test_output_target_equal_to_input_is_never_used(tmp_path):
    source = make_media(tmp_path / "clip.mp4", duration=1, profile="high", level=41)
    before = sha256(source)
    engine = FFmpegEngine()
    assert engine.encode(source, source, "Fast (Low CPU)"), fail_engine_message(engine)
    assert sha256(source) == before
    assert Path(engine.last_result.output_path) != Path(source)
    assert Path(engine.last_result.output_path).name == "clip_1.mp4"


def test_destination_symlink_is_not_followed(tmp_path):
    source = make_media(tmp_path / "src.mp4", duration=1, profile="high", level=41)
    victim = tmp_path / "victim.txt"
    sentinel = b"VICTIM MUST NOT BE MODIFIED"
    victim.write_bytes(sentinel)
    destination = tmp_path / "existing.mp4"
    destination.symlink_to(victim)

    engine = FFmpegEngine()
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), fail_engine_message(engine)
    assert victim.read_bytes() == sentinel
    assert destination.is_symlink()
    assert Path(engine.last_result.output_path) != destination
    assert Path(engine.last_result.output_path).is_file()
    assert_no_temp(tmp_path)


def test_input_hash_preserved_with_unusual_filename(tmp_path):
    marker_names = ("PWNED", "PWNED2")
    source = tmp_path / "clip ü 你好 ;$(touch PWNED) & 'q' [x].mp4"
    make_media(source, duration=1, profile="high", level=41)
    before = sha256(source)
    destination = tmp_path / "out ;$(touch PWNED2) ü.mp4"

    engine = FFmpegEngine()
    assert engine.encode(str(source), str(destination), "Fast (Low CPU)"), fail_engine_message(engine)
    assert sha256(source) == before
    assert Path(engine.last_result.output_path).is_file()
    for name in marker_names:
        assert not (tmp_path / name).exists()
        assert not (Path.cwd() / name).exists()
    assert_no_temp(tmp_path)


def test_batch_basename_collision_gets_unique_outputs(tmp_path):
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    first = make_media(first_dir / "clip.mp4", duration=1, profile="high", level=41)
    second = make_media(second_dir / "clip.mp4", duration=2, profile="high", level=41)
    first_hash, second_hash = sha256(first), sha256(second)
    destination = tmp_path / "collision.mp4"

    completed = []
    finished = threading.Event()
    manager = QueueManager(
        callback_completed=lambda task: completed.append(task),
        callback_finished=finished.set,
    )
    manager.add_task(first, str(destination), "Fast (Low CPU)")
    manager.add_task(second, str(destination), "Fast (Low CPU)")
    assert manager.start() is True
    assert finished.wait(90), "queue did not finish"
    assert len(completed) == 2
    assert all(task["status"] == "Completed" for task in completed), completed
    outputs = {task["output"] for task in completed}
    assert len(outputs) == 2
    assert all(Path(path).is_file() for path in outputs)
    assert sha256(first) == first_hash
    assert sha256(second) == second_hash
    assert_no_temp(tmp_path)


def test_destination_created_during_encode_is_not_overwritten(tmp_path):
    source = make_media(tmp_path / "src.mp4", duration=2, preset="ultrafast",
                        audio=False)
    destination = tmp_path / "race.mp4"
    sentinel = b"CREATED WHILE ENCODING"
    raced = {"done": False}

    def progress(_value, _line):
        if not raced["done"]:
            destination.write_bytes(sentinel)
            raced["done"] = True

    engine = FFmpegEngine()
    assert engine.encode(source, str(destination), "Fast (Low CPU)",
                         progress_callback=progress), fail_engine_message(engine)
    assert destination.read_bytes() == sentinel
    assert Path(engine.last_result.output_path) != destination
    assert Path(engine.last_result.output_path).is_file()
    assert_no_temp(tmp_path)


def test_truncated_source_is_rejected_and_temp_cleaned(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=3, profile="high",
                        level=41, movflags="+faststart")
    before = sha256(source)
    truncated = tmp_path / "truncated.mp4"
    raw = Path(source).read_bytes()
    truncated.write_bytes(raw[: int(len(raw) * 0.6)])
    truncated_hash = sha256(truncated)
    destination_dir = tmp_path / "dest"
    destination_dir.mkdir()
    destination = destination_dir / "result.mp4"

    engine = FFmpegEngine()
    assert engine.encode(str(truncated), str(destination), "Fast (Low CPU)") is False
    assert engine.last_result.success is False
    assert destination.exists() is False
    assert not list(destination_dir.iterdir())
    assert sha256(source) == before
    assert sha256(truncated) == truncated_hash


def test_corrupt_input_is_rejected_without_output(tmp_path):
    source = tmp_path / "corrupt.mp4"
    source.write_bytes(os.urandom(4096))
    destination_dir = tmp_path / "dest"
    destination_dir.mkdir()
    destination = destination_dir / "result.mp4"

    engine = FFmpegEngine()
    assert engine.encode(str(source), str(destination), "Fast (Low CPU)") is False
    assert not destination.exists()
    assert not list(destination_dir.iterdir())


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory write permissions")
def test_unwritable_destination_is_reported(tmp_path):
    source = make_media(tmp_path / "src.mp4", duration=1, profile="high", level=41)
    destination_dir = tmp_path / "readonly"
    destination_dir.mkdir()
    destination_dir.chmod(0o500)
    try:
        engine = FFmpegEngine()
        try:
            assert engine.encode(source, str(destination_dir / "result.mp4"),
                                 "Fast (Low CPU)") is False
        finally:
            destination_dir.chmod(0o700)
        assert not list(destination_dir.iterdir())
    finally:
        destination_dir.chmod(0o700)


def test_low_disk_is_rejected_before_encoding(tmp_path, monkeypatch):
    source = make_media(tmp_path / "src.mp4", duration=1, profile="high", level=41)
    destination = tmp_path / "result.mp4"
    from src import ffmpeg_wrapper

    monkeypatch.setattr(ffmpeg_wrapper, "available_bytes", lambda _path: 1024)
    engine = FFmpegEngine()
    assert engine.encode(source, str(destination), "Fast (Low CPU)") is False
    assert "Not enough free disk space" in engine.last_result.message
    assert not destination.exists()
    assert_no_temp(tmp_path)


def test_disk_watchdog_reports_low_space(tmp_path, monkeypatch):
    from collections import namedtuple
    from src import ffmpeg_wrapper

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(ffmpeg_wrapper.shutil, "disk_usage", lambda _path: usage(100, 99, 1))
    watchdog = FFmpegEngine()._make_disk_watchdog(str(tmp_path))
    assert "below" in watchdog()
