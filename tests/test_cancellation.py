"""Cancellation, timeout, inactivity and child-process termination regressions."""
import hashlib
import os
import shlex
import shutil
import threading
import time
from pathlib import Path

import pytest

from src.ffmpeg_wrapper import FFmpegEngine
from conftest import HAVE_FFMPEG, make_media

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def wait_for_path(path, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if Path(path).exists():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {path}")


def write_wrapper(path, body):
    Path(path).write_text("#!/bin/sh\n" + body, encoding="utf-8")
    Path(path).chmod(0o700)
    return str(path)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def process_exists(pid):
    return Path(f"/proc/{pid}").exists()


def assert_no_artifacts(directory, output):
    assert not Path(output).exists()
    assert not list(Path(directory).glob(".hc-*"))


def test_cancel_before_probe_is_honored(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=1, profile="high", level=41)
    destination = tmp_path / "out.mp4"
    engine = FFmpegEngine()
    engine.cancel()
    assert engine.encode(source, str(destination), "Fast (Low CPU)") is False
    assert engine.last_result.cancelled is True
    assert_no_artifacts(tmp_path, destination)


def test_cancel_during_probe_stops_probe_process(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=1, profile="high", level=41)
    real_ffprobe = shutil.which("ffprobe")
    marker = tmp_path / "probe.pid"
    wrapper = write_wrapper(
        tmp_path / "probe_wrapper.sh",
        f"echo $$ > {shlex.quote(str(marker))}\nsleep 30\n"
        f"exec {shlex.quote(real_ffprobe)} \"$@\"\n",
    )
    engine = FFmpegEngine()
    engine.ffprobe = wrapper
    destination = tmp_path / "out.mp4"
    result = {}

    def worker():
        result["ok"] = engine.encode(source, str(destination), "Fast (Low CPU)")

    thread = threading.Thread(target=worker)
    thread.start()
    wait_for_path(marker)
    pid = int(marker.read_text().strip())
    engine.cancel()
    thread.join(10)
    assert not thread.is_alive(), "probe worker did not stop"
    assert result["ok"] is False
    assert engine.last_result.cancelled is True
    time.sleep(0.2)
    assert not process_exists(pid)
    assert_no_artifacts(tmp_path, destination)


def test_cancel_during_encoding_terminates_child_group(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=1, profile="high", level=41)
    marker = tmp_path / "encode.pid"
    wrapper = write_wrapper(
        tmp_path / "encode_wrapper.sh",
        f"echo $$ > {shlex.quote(str(marker))}\nsleep 30\n",
    )
    engine = FFmpegEngine()
    engine.ffmpeg = wrapper
    destination = tmp_path / "out.mp4"
    result = {}

    def worker():
        result["ok"] = engine.encode(source, str(destination), "Fast (Low CPU)")

    thread = threading.Thread(target=worker)
    thread.start()
    wait_for_path(marker)
    pid = int(marker.read_text().strip())
    engine.cancel()
    thread.join(10)
    assert not thread.is_alive(), "encoding worker did not stop"
    assert result["ok"] is False
    assert engine.last_result.cancelled is True
    time.sleep(0.2)
    assert not process_exists(pid)
    assert_no_artifacts(tmp_path, destination)


def test_cancel_during_validation_terminates_child_group(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=1, profile="high", level=41)
    real_ffmpeg = shutil.which("ffmpeg")
    marker = tmp_path / "validation.pid"
    wrapper = write_wrapper(
        tmp_path / "validate_wrapper.sh",
        "case \" $* \" in\n"
        f"  *\" -f null \"*) echo $$ > {shlex.quote(str(marker))}; sleep 30 ;;\n"
        f"  *) exec {shlex.quote(real_ffmpeg)} \"$@\" ;;\n"
        "esac\n",
    )
    engine = FFmpegEngine()
    engine.ffmpeg = wrapper
    destination = tmp_path / "out.mp4"
    result = {}

    def worker():
        result["ok"] = engine.encode(source, str(destination), "Fast (Low CPU)")

    thread = threading.Thread(target=worker)
    thread.start()
    wait_for_path(marker, timeout=30)
    pid = int(marker.read_text().strip())
    engine.cancel()
    thread.join(10)
    assert not thread.is_alive(), "validation worker did not stop"
    assert result["ok"] is False
    assert engine.last_result.cancelled is True
    time.sleep(0.2)
    assert not process_exists(pid)
    assert_no_artifacts(tmp_path, destination)


def test_real_active_encoding_cancellation_cleans_output(tmp_path):
    source = make_media(tmp_path / "long.mp4", duration=10, preset="ultrafast")
    destination = tmp_path / "out.mp4"
    engine = FFmpegEngine()
    fired = threading.Event()

    def progress(value, _line):
        if value > 0.05:
            fired.set()
            engine.cancel()

    assert engine.encode(source, str(destination), "High Quality",
                         progress_callback=progress) is False
    assert fired.is_set()
    assert engine.last_result.cancelled is True
    assert_no_artifacts(tmp_path, destination)


def test_probe_timeout_is_bounded(tmp_path, monkeypatch):
    source = make_media(tmp_path / "source.mp4", duration=1, profile="high", level=41)
    real_ffprobe = shutil.which("ffprobe")
    marker = tmp_path / "timeout_probe.pid"
    wrapper = write_wrapper(
        tmp_path / "probe_timeout_wrapper.sh",
        f"echo $$ > {shlex.quote(str(marker))}\nsleep 30\n"
        f"exec {shlex.quote(real_ffprobe)} \"$@\"\n",
    )
    from src import ffmpeg_wrapper

    monkeypatch.setattr(ffmpeg_wrapper, "_PROBE_TIMEOUT", 0.3)
    engine = FFmpegEngine()
    engine.ffprobe = wrapper
    destination = tmp_path / "out.mp4"
    started = time.monotonic()
    assert engine.encode(source, str(destination), "Fast (Low CPU)") is False
    elapsed = time.monotonic() - started
    assert elapsed < 5.0, f"probe timeout took {elapsed:.1f}s"
    assert "did not finish" in engine.last_result.message
    if marker.exists():
        time.sleep(0.2)
        assert not process_exists(int(marker.read_text().strip()))
    assert_no_artifacts(tmp_path, destination)


def test_inactivity_aborts_stalled_encoding(tmp_path, monkeypatch):
    source = make_media(tmp_path / "source.mp4", duration=1, profile="high", level=41)
    marker = tmp_path / "stall.pid"
    wrapper = write_wrapper(
        tmp_path / "stall_wrapper.sh",
        f"echo $$ > {shlex.quote(str(marker))}\nsleep 30\n",
    )
    from src import ffmpeg_wrapper

    monkeypatch.setattr(ffmpeg_wrapper, "_ENCODE_STALL_TIMEOUT", 0.4)
    engine = FFmpegEngine()
    engine.ffmpeg = wrapper
    destination = tmp_path / "out.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)") is False
    assert "No media progress" in engine.last_result.message
    time.sleep(0.2)
    assert not process_exists(int(marker.read_text().strip()))
    assert_no_artifacts(tmp_path, destination)


def test_original_input_is_unchanged_after_cancelled_jobs(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=2, preset="ultrafast")
    before = sha256(source)
    destination = tmp_path / "out.mp4"
    engine = FFmpegEngine()
    engine.cancel()
    assert engine.encode(source, str(destination), "Fast (Low CPU)") is False
    assert sha256(source) == before
