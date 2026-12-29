"""
Independent output validation using FFprobe plus a full decode pass.

The encoder's settings are not trusted.  Every published output is checked for
container, stream layout, codec/profile/level, frame-size and macroblock
throughput limits, pixel format, audio parameters, SDR colour, duration,
faststart placement and actual decodability.
"""
from __future__ import annotations

import json
import math
import os
from fractions import Fraction
from typing import Optional

from src.compatibility import H264_LEVEL_LIMITS, HISENSE_SPECS
from src.h264_level import inspect_h264_level
from src.media_filters import detect_hdr, display_dimensions, get_rotation
from src.media_timing import StreamTiming, declared_timing, measure_decoded
from src.process_runner import (
    Cancellation,
    ProcessCancelled,
    ProcessError,
    run_capture,
)


def _summarize_error(text: str, limit: int = 700) -> str:
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return "no diagnostic output"
    return (" | ".join(lines[-5:]))[-limit:]


def _rate(value) -> Optional[Fraction]:
    try:
        rate = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None
    return rate if rate > 0 else None


def _number(value) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    return result if math.isfinite(result) else 0.0


_MP4_BRANDS = {b"isom", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV"}
_MP4_BRANDS.update(f"iso{version}".encode() for version in range(2, 10))


def _mp4_structure(path: str) -> tuple[list[str], bytes | None]:
    atoms: list[str] = []
    major_brand = None
    file_size = os.path.getsize(path)
    with open(path, "rb") as handle:
        while handle.tell() + 8 <= file_size:
            header = handle.read(8)
            if len(header) < 8:
                break
            size = int.from_bytes(header[:4], "big")
            atom_type = header[4:8].decode("latin1")
            header_size = 8
            if size == 1:
                extended = handle.read(8)
                if len(extended) < 8:
                    break
                size = int.from_bytes(extended, "big")
                header_size = 16
            elif size == 0:
                size = file_size - handle.tell() + 8
            if size < header_size or handle.tell() + (size - header_size) > file_size:
                return [], None
            atoms.append(atom_type)
            end = handle.tell() + size - header_size
            if atom_type == "ftyp":
                if major_brand is not None or size < header_size + 8:
                    return [], None
                major_brand = handle.read(4)
            handle.seek(end)
        if handle.tell() != file_size:
            return [], None
    return atoms, major_brand


def _duration_tolerance(expected_duration: float) -> float:
    return max(1.0, expected_duration * 0.02)


def _sample_tolerance(expected_seconds: float) -> float:
    return max(0.25, min(_duration_tolerance(expected_seconds), expected_seconds * 0.25))


def _timing_error(kind: str, actual: StreamTiming, expected: StreamTiming,
                  preserve_video_count: bool = False) -> str | None:
    tolerance = _duration_tolerance(expected.duration)
    if abs(actual.duration - expected.duration) > tolerance:
        return (f"{kind.title()} duration {actual.duration:.3f}s differs from expected "
                f"{expected.duration:.3f}s by more than {tolerance:.3f}s.")
    if expected.sample_seconds is not None and actual.sample_seconds is not None:
        sample_tolerance = _sample_tolerance(expected.sample_seconds)
        if abs(actual.sample_seconds - expected.sample_seconds) > sample_tolerance:
            return "Audio decoded sample coverage differs from the source."
    return None


def validate_output(
    file_path: str,
    expected_duration: Optional[float] = None,
    cancel_token: Optional[Cancellation] = None,
    ffprobe_bin: str = "ffprobe",
    ffmpeg_bin: str = "ffmpeg",
    stall_timeout: float = 180.0,
    *,
    expected_streams: dict[str, StreamTiming] | None = None,
    preserve_video_count: bool = True,
) -> tuple[bool, str]:
    """Validate a candidate output; raise only when the user cancels."""
    if not os.path.isfile(file_path) or os.path.getsize(file_path) <= 0:
        return False, "Output file is missing or empty."

    if cancel_token is not None and cancel_token.is_set():
        raise ProcessCancelled("Operation cancelled.")

    probe_command = [
        ffprobe_bin,
        "-v", "error",
        "-print_format", "json",
        "-show_format", "-show_streams",
        "-protocol_whitelist", "file,crypto,data",
        file_path,
    ]
    try:
        returncode, stdout, stderr = run_capture(
            probe_command, cancel=cancel_token, timeout=30.0
        )
    except ProcessCancelled:
        raise
    except ProcessError as exc:
        return False, f"FFprobe could not inspect the output: {exc}"

    if returncode != 0 or stderr.strip():
        return False, f"FFprobe rejected the output: {_summarize_error(stderr)}"
    try:
        data = json.loads(stdout)
    except (TypeError, ValueError) as exc:
        return False, f"FFprobe returned malformed metadata: {exc}"

    streams = data.get("streams", [])
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    other_streams = [stream for stream in streams if stream.get("codec_type") not in ("video", "audio")]
    if len(video_streams) != 1:
        return False, f"Expected exactly one video stream; found {len(video_streams)}."
    if len(audio_streams) != 1:
        return False, f"Expected exactly one audio stream; found {len(audio_streams)}."
    if other_streams:
        return False, "Output contains unexpected subtitle/data streams."

    video = video_streams[0]
    audio = audio_streams[0]
    format_info = data.get("format", {})

    format_name = str(format_info.get("format_name", ""))
    if "mp4" not in format_name.split(","):
        return False, f"Invalid container: {format_name or 'unknown'} (expected MP4)."

    atoms, brand = _mp4_structure(file_path)
    if brand not in _MP4_BRANDS:
        return False, "Expected an MP4 file type brand."
    if "moov" not in atoms or "mdat" not in atoms:
        return False, "MP4 structure is incomplete (missing moov or mdat)."
    if atoms.index("moov") > atoms.index("mdat"):
        return False, "MP4 moov atom is not at the front (+faststart missing)."

    duration = _number(format_info.get("duration"))
    if duration <= 0:
        return False, "Output duration could not be determined."

    if video.get("codec_name") != "h264":
        return False, f"Invalid video codec: {video.get('codec_name')} (expected h264)."
    if str(video.get("profile", "")).lower() != "high":
        return False, f"Invalid H.264 profile: {video.get('profile')} (expected High)."
    if video.get("pix_fmt") != HISENSE_SPECS["pixel_format"]:
        return False, f"Invalid pixel format: {video.get('pix_fmt')} (expected yuv420p)."

    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        return False, f"Invalid video dimensions: {width}x{height}."
    if width > HISENSE_SPECS["max_width"] or height > HISENSE_SPECS["max_height"]:
        return False, f"Video dimensions {width}x{height} exceed the 1920x1080 target."
    shown_width, shown_height = display_dimensions(video)
    if shown_width > HISENSE_SPECS["max_width"] or shown_height > HISENSE_SPECS["max_height"]:
        return False, f"Displayed video dimensions {shown_width}x{shown_height} exceed the target."

    level = int(video.get("level") or 0)
    level_limits = H264_LEVEL_LIMITS.get(level)
    if level_limits is None or level > 41:
        return False, f"Unsupported or excessive H.264 level: {level} (expected <= 41)."

    average_rate = _rate(video.get("avg_frame_rate"))
    real_rate = _rate(video.get("r_frame_rate"))
    observed_rate = max(
        (rate for rate in (average_rate, real_rate) if rate is not None),
        key=float,
        default=None,
    )
    if observed_rate is None:
        return False, "Output frame rate could not be determined."
    if float(observed_rate) > HISENSE_SPECS["max_fps"] + 1e-6:
        return False, (
            f"Frame rate {float(observed_rate):.2f} fps exceeds the "
            f"{HISENSE_SPECS['max_fps']} fps target."
        )

    macroblocks = math.ceil(width / 16.0) * math.ceil(height / 16.0)
    max_frame_size, max_mbps = level_limits
    if macroblocks > max_frame_size:
        return (
            False,
            f"Frame size {width}x{height} exceeds H.264 level {level} limits.",
        )
    if float(observed_rate) * macroblocks > max_mbps + 1e-6:
        return (
            False,
            f"H.264 level {level} throughput exceeded: "
            f"{float(observed_rate) * macroblocks:.0f} macroblocks/s "
            f"(limit {max_mbps}).",
        )

    if detect_hdr(data):
        return False, "Output still carries HDR signalling; expected SDR BT.709."

    if audio.get("codec_name") != HISENSE_SPECS["audio_codec"]:
        return False, f"Invalid audio codec: {audio.get('codec_name')} (expected aac)."
    if str(audio.get("profile", "")).lower() != "lc":
        return False, f"Invalid AAC profile: {audio.get('profile')} (expected LC)."
    if int(audio.get("channels") or 0) != HISENSE_SPECS["audio_channels"]:
        return False, f"Invalid audio channel count: {audio.get('channels')} (expected 2)."
    if int(audio.get("sample_rate") or 0) != HISENSE_SPECS["audio_sample_rate"]:
        return False, f"Invalid audio sample rate: {audio.get('sample_rate')} (expected 48000)."

    # 192 kbit/s is an FFmpeg encoder target, not a reliable stream property:
    # native AAC undershoots substantially on silence and simple passages.
    # Compatibility is determined by profile/channels/sample-rate, while the
    # bitrate still has to be present and measurable.
    audio_bitrate = _number(audio.get("bit_rate"))
    if audio_bitrate <= 0:
        return False, "Audio bitrate could not be determined."

    level_error = inspect_h264_level(
        file_path, video, ffmpeg=ffmpeg_bin, cancel=cancel_token, stall_timeout=stall_timeout,
    )
    if level_error:
        return False, level_error

    try:
        decoded = measure_decoded(
            file_path, video, audio, ffmpeg=ffmpeg_bin, cancel=cancel_token, stall_timeout=stall_timeout,
        )
    except ProcessCancelled:
        raise
    except ProcessError as exc:
        return False, f"Output could not be fully decoded: {exc}"
    for kind, stream in (("video", video), ("audio", audio)):
        declared = declared_timing(stream)
        if declared is None:
            return False, f"Output {kind} duration is missing."
        error = _timing_error(kind, decoded[kind], declared, False)
        if error:
            return False, error
        if expected_streams is not None:
            expected = expected_streams[kind]
        elif expected_duration is not None and expected_duration > 0:
            expected = StreamTiming(None, expected_duration,
                                    sample_seconds=expected_duration if kind == "audio" else None)
        else:
            continue
        error = _timing_error(kind, decoded[kind], expected, preserve_video_count)
        if error:
            return False, error

    if expected_streams is not None:
        video_start = expected_streams["video"].start
        audio_start = expected_streams["audio"].start
        if video_start is not None and audio_start is not None:
            output_offset = decoded["audio"].start - decoded["video"].start
            if abs(output_offset - (audio_start - video_start)) > 1.0:
                return False, "Output audio/video start offset differs from the source."

    return True, "Validation passed successfully."
