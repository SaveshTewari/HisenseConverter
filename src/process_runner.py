"""Cancellable subprocess execution with bounded diagnostics.

The application avoids network protocols and launches only local ffmpeg/ffprobe
processes.  This module keeps cancellation, timeout handling and process-group
termination in one place so probing, encoding and validation behave consistently.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import deque
from typing import Callable, Optional


class ProcessError(RuntimeError):
    """A child process could not be started, completed or controlled."""

    def __init__(self, message: str, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


class ProcessCancelled(ProcessError):
    """The user cancelled the active operation."""


class ProcessTimeout(ProcessError):
    """A short bounded operation exceeded its time limit."""


class ProcessStalled(ProcessError):
    """No media-progress was observed for the configured interval."""


class ProcessAborted(ProcessError):
    """A watchdog asked for the process to stop."""


class Cancellation:
    """A resettable cancellation flag shared by an engine and its UI/queue."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def reset(self) -> None:
        self._event.clear()

    def cancel(self) -> None:
        self._event.set()

    def is_set(self) -> bool:
        return self._event.is_set()


def _terminate_process_group(proc: subprocess.Popen, grace: float = 3.0) -> None:
    """Stop the direct child and, where possible, its entire process group."""
    if proc.poll() is not None:
        return

    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass

    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass

    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass

    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def _join_readers(threads: list[threading.Thread], timeout: float = 2.0) -> None:
    for thread in threads:
        thread.join(timeout=timeout)


def run_capture(
    command: list[str],
    *,
    cancel: Optional[Cancellation] = None,
    timeout: Optional[float] = None,
    cwd: Optional[str] = None,
) -> tuple[int, str, str]:
    """Run a short command and return (returncode, stdout, stderr).

    Unlike ``subprocess.run`` this can be cancelled promptly and keeps a total
    timeout for metadata probes and startup capability checks.
    """
    if cancel is not None and cancel.is_set():
        raise ProcessCancelled("Operation cancelled.")

    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
            start_new_session=True,
        )
    except OSError as exc:
        raise ProcessError(f"Could not start {command[0]}: {exc}") from exc

    started = time.monotonic()
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise ProcessCancelled("Operation cancelled.")
            if timeout is not None and time.monotonic() - started > timeout:
                raise ProcessTimeout(f"{command[0]} did not finish within {timeout:g} seconds.")
            try:
                stdout, stderr = proc.communicate(timeout=0.2)
                return proc.returncode, stdout, stderr
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        if proc.poll() is None:
            _terminate_process_group(proc)
        try:
            proc.communicate(timeout=1.0)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise


def run_ffmpeg(
    command: list[str],
    *,
    cancel: Optional[Cancellation],
    duration: float = 0.0,
    progress_callback: Optional[Callable[[Optional[float], str], None]] = None,
    stall_timeout: Optional[float] = 180.0,
    watchdog: Optional[Callable[[], Optional[str]]] = None,
    watchdog_interval: float = 2.0,
    max_stderr_lines: int = 200,
    stderr_observer: Optional[Callable[[str], bool]] = None,
    stdout_observer: Optional[Callable[[str], bool]] = None,
) -> tuple[int, str]:
    """Run an FFmpeg command while parsing ``-progress pipe:1`` output.

    For an FFmpeg progress stream, include ``-progress pipe:1 -nostats``. A data
    observer can also report advancement. Progress advances when the reported
    output timestamp changes, so a repeatedly printed unchanged timestamp does
    not defeat inactivity detection.  There is no total duration limit for
    legitimate long encodes; only a lack of progress triggers a stall abort.
    """
    if cancel is not None and cancel.is_set():
        raise ProcessCancelled("Operation cancelled.")

    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        raise ProcessError(f"Could not start {command[0]}: {exc}") from exc

    stderr_tail: deque[str] = deque(maxlen=max_stderr_lines)
    state = {
        "last_advance": time.monotonic(),
        "last_timestamp_us": None,
    }
    threads: list[threading.Thread] = []

    def read_stdout() -> None:
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.strip()
                if stdout_observer is not None and stdout_observer(line):
                    state["last_advance"] = time.monotonic()
                if not line.startswith("out_time_us="):
                    continue
                try:
                    timestamp_us = int(line.split("=", 1)[1].strip())
                except (TypeError, ValueError):
                    continue
                if timestamp_us < 0:
                    continue

                previous = state["last_timestamp_us"]
                if previous is None or timestamp_us != previous:
                    state["last_timestamp_us"] = timestamp_us
                    state["last_advance"] = time.monotonic()

                progress = None
                if duration and duration > 0:
                    progress = min(1.0, max(0.0, timestamp_us / 1_000_000.0 / duration))
                if progress_callback is not None:
                    try:
                        progress_callback(progress, f"{timestamp_us / 1_000_000.0:.2f}s")
                    except Exception:
                        # A display/callback failure must not leave a child running.
                        pass
        except (OSError, ValueError):
            pass

    def read_stderr() -> None:
        try:
            assert proc.stderr is not None
            for raw in proc.stderr:
                line = raw.rstrip("\r\n")
                if stderr_observer is None or stderr_observer(line):
                    stderr_tail.append(line)
        except (OSError, ValueError):
            pass

    for target in (read_stdout, read_stderr):
        thread = threading.Thread(target=target, name=f"hc-{target.__name__}", daemon=True)
        thread.start()
        threads.append(thread)

    try:
        started = time.monotonic()
        next_watchdog = started
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                raise ProcessCancelled("Operation cancelled.")
            now = time.monotonic()
            if stall_timeout is not None and now - state["last_advance"] > stall_timeout:
                raise ProcessStalled(
                    f"No media progress for {stall_timeout:g} seconds; stopping FFmpeg."
                )
            if watchdog is not None and now >= next_watchdog:
                next_watchdog = now + watchdog_interval
                try:
                    message = watchdog()
                except Exception as exc:  # watchdog failures must stop the encode safely
                    raise ProcessAborted(f"Resource watchdog failed: {exc}") from exc
                if message:
                    raise ProcessAborted(message)
            time.sleep(0.15)

        returncode = proc.wait()
        _join_readers(threads)
        if cancel is not None and cancel.is_set():
            raise ProcessCancelled("Operation cancelled.")
        return returncode, "\n".join(stderr_tail)
    except ProcessError as exc:
        if proc.poll() is None:
            _terminate_process_group(proc)
        _join_readers(threads)
        if not exc.stderr:
            exc.stderr = "\n".join(stderr_tail)
        raise
    except BaseException:
        if proc.poll() is None:
            _terminate_process_group(proc)
        _join_readers(threads)
        raise
    finally:
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
