"""Selected-stream timing from metadata or a strict, streaming decode pass."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction

from src.process_runner import Cancellation, ProcessError, run_ffmpeg


def number(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


@dataclass
class StreamTiming:
    start: float | None
    duration: float
    frames: int | None = None
    sample_seconds: float | None = None


def declared_timing(stream: dict) -> StreamTiming | None:
    duration = number(stream.get("duration"))
    if duration is None or duration <= 0:
        return None
    frames = str(stream.get("nb_frames", ""))
    frame_count = int(frames) if stream["codec_type"] == "video" and frames.isdecimal() else None
    return StreamTiming(number(stream.get("start_time")), duration, frame_count or None)


def measure_audio_coverage(
    path: str, audio: dict, *, ffprobe: str, cancel: Cancellation, stall_timeout: float,
) -> float:
    """Count decoded audio samples even when stream timestamps span gaps."""
    rate = number(audio.get("sample_rate"))
    if rate is None or rate <= 0:
        raise ProcessError("Could not establish the source audio sample rate.")
    samples = 0

    def observe(line: str) -> bool:
        key, _, value = line.partition("=")
        if key != "nb_samples" or not value.isdecimal():
            return False
        nonlocal samples
        samples += int(value)
        return True

    command = [
        ffprobe, "-v", "error", "-err_detect", "explode", "-select_streams", str(audio["index"]),
        "-show_frames", "-show_entries", "frame=nb_samples", "-of", "default=nw=1",
        "-protocol_whitelist", "file,crypto,data", path,
    ]
    code, errors = run_ffmpeg(command, cancel=cancel, stall_timeout=stall_timeout, stdout_observer=observe)
    if code or errors or samples <= 0:
        details = " | ".join(errors.splitlines()[-5:])[-700:]
        raise ProcessError(f"Could not establish decoded source audio coverage: {details or 'no usable samples'}")
    return samples / rate


class _DecodedTiming:
    def __init__(self, stream: dict):
        self.start = math.inf
        self.end = -math.inf
        self.frames = 0
        self.audio_seconds = 0.0
        self.audio = stream["codec_type"] == "audio"
        self.frame_period = 0.0
        if not self.audio:
            for field in ("avg_frame_rate", "r_frame_rate"):
                try:
                    rate = Fraction(str(stream.get(field)))
                except (ValueError, ZeroDivisionError):
                    continue
                if rate > 0:
                    self.frame_period = float(1 / rate)
                    break

    def add(self, line: str) -> None:
        timestamp = re.search(r"\bpts_time:(\S+)", line)
        if not timestamp:
            return
        self.frames += 1
        start = number(timestamp[1])
        if self.audio:
            samples = re.search(r"\brate:(\d+) nb_samples:(\d+)", line)
            duration = int(samples[2]) / int(samples[1]) if samples and int(samples[1]) else 0.0
            self.audio_seconds += duration
        else:
            reported = re.search(r"\bduration_time:(\S+)", line)
            duration = (number(reported[1]) if reported else None) or self.frame_period
        if start is not None:
            self.start = min(self.start, start)
            self.end = max(self.end, start + duration)

    def finish(self) -> StreamTiming:
        span = self.end - self.start
        if not self.frames or not math.isfinite(span) or span <= 0:
            raise ProcessError("Could not establish decoded stream length.")
        return StreamTiming(
            self.start, span, self.frames if not self.audio else None,
            self.audio_seconds if self.audio else None,
        )


def measure_decoded(
    path: str, video: dict, audio: dict | None, *, ffmpeg: str,
    cancel: Cancellation | None, stall_timeout: float,
) -> dict[str, StreamTiming]:
    """Decode selected tracks to EOF and measure frames and timestamps without buffering logs."""
    measurements = {"video": _DecodedTiming(video)}
    command = [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "repeat+level+info", "-xerror",
        "-err_detect", "explode", "-progress", "pipe:1", "-nostats", "-copyts",
        "-protocol_whitelist", "file,crypto,data", "-i", path,
        "-map", f"0:{video['index']}", "-vf", "showinfo=checksum=0", "-fps_mode", "passthrough",
    ]
    if audio is not None:
        measurements["audio"] = _DecodedTiming(audio)
        command.extend(["-map", f"0:{audio['index']}", "-af", "ashowinfo"])
    command.extend(["-f", "null", "-"])

    def observe(line: str) -> bool:
        if line.startswith("[Parsed_showinfo_"):
            measurements["video"].add(line)
        elif line.startswith("[Parsed_ashowinfo_"):
            measurements["audio"].add(line)
        return any(f"[{level}]" in line for level in ("error", "fatal", "panic"))

    code, errors = run_ffmpeg(
        command, cancel=cancel, stall_timeout=stall_timeout, stderr_observer=observe,
    )
    if code or errors:
        details = " | ".join(errors.splitlines()[-5:])[-700:]
        raise ProcessError(f"Media decode failed: {details or f'FFmpeg exit code {code}'}")
    return {kind: measurement.finish() for kind, measurement in measurements.items()}
