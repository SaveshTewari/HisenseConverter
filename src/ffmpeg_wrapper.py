"""
FFmpeg execution engine, conversion planning and progress parsing.

The engine encodes to a private temporary file, validates that file, and only
then publishes it with an atomic no-overwrite operation.  It never passes the
final destination path to FFmpeg, so FFmpeg cannot overwrite an existing file.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import time
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Optional

from src.compatibility import H264_LEVEL_LIMITS, HISENSE_SPECS, PRESETS
from src.file_safety import (
    create_temp_output,
    publish_no_replace,
    remove_owned_temp,
    unique_output_path,
)
from src.h264_level import inspect_h264_level, level_41_vbv_args, max_dpb_frames
from src.media_filters import (
    build_filter_graph,
    detect_hdr,
    display_dimensions,
    fit_output_dimensions,
    get_rotation,
)
from src.media_timing import StreamTiming, declared_timing, measure_audio_coverage, measure_decoded
from src.process_runner import (
    Cancellation,
    ProcessCancelled,
    ProcessError,
    run_capture,
    run_ffmpeg,
)
from src.reliability import available_bytes
from src.validator import validate_output

_MIB = 1024 * 1024
_DISK_FASTSTART_ALLOWANCE = 64 * _MIB
_DISK_SAFETY_MARGIN = 128 * _MIB
_DISK_MINIMUM = 256 * _MIB
_DISK_WATCH_FLOOR = 128 * _MIB
_PROBE_TIMEOUT = 30.0
_ENCODE_STALL_TIMEOUT = 180.0
_VALIDATE_STALL_TIMEOUT = 180.0
_PRESET_REFERENCES = {"veryfast": 1, "medium": 3, "slow": 5}

_COMMON_FRAME_RATES = (
    Fraction(60),
    Fraction(60000, 1001),
    Fraction(50),
    Fraction(30000, 1001),
    Fraction(30),
    Fraction(25),
    Fraction(24000, 1001),
    Fraction(24),
    Fraction(15),
    Fraction(12),
    Fraction(10),
)


@dataclass
class ConversionResult:
    success: bool = False
    output_path: Optional[str] = None
    mode: str = ""
    message: str = ""
    cancelled: bool = False
    notices: list[str] = field(default_factory=list)
    duration: float = 0.0


def _parse_rate(value) -> Optional[Fraction]:
    if value is None:
        return None
    try:
        rate = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None
    return rate if rate > 0 else None


def _is_variable_rate(average: Optional[Fraction], real: Optional[Fraction]) -> bool:
    if average is None or real is None:
        return False
    largest = max(float(average), float(real))
    if largest <= 0:
        return False
    return abs(float(average) - float(real)) / largest > 0.005


def choose_compatible_frame_rate(source_rate: Fraction, max_fps: float) -> Fraction:
    """Pick the highest standard rate that preserves cadence where practical."""
    available = [rate for rate in _COMMON_FRAME_RATES if float(rate) <= max_fps + 1e-6]

    if float(source_rate) > max_fps + 1e-6:
        for candidate in available:
            quotient = source_rate / candidate
            if quotient.denominator == 1 and quotient >= 2:
                return candidate
        if available:
            return available[0]
        return Fraction(max(1, int(max_fps))).limit_denominator(1001)

    if available:
        return min(available, key=lambda candidate: abs(float(candidate - source_rate)))
    return source_rate


def _frame_macroblocks(width: int, height: int) -> int:
    return math.ceil(width / 16.0) * math.ceil(height / 16.0)


def _fps_limit(width: int, height: int, level: int = 41) -> float:
    _, max_mbps = H264_LEVEL_LIMITS[level]
    macroblocks = _frame_macroblocks(width, height)
    if macroblocks <= 0:
        return 0.0
    return min(float(HISENSE_SPECS["max_fps"]), max_mbps / macroblocks)


def _summarize_error(text: str, limit: int = 700) -> str:
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return "no diagnostic output"
    summary = " | ".join(lines[-5:])
    return summary[-limit:]


def _format_bytes(value: float) -> str:
    return f"{value / _MIB:.1f} MiB"


class FFmpegEngine:
    def __init__(self, cancel_token: Optional[Cancellation] = None):
        self.cancel_token = cancel_token or Cancellation()
        self.last_result = ConversionResult()
        self.ffmpeg = "ffmpeg"
        self.ffprobe = "ffprobe"

    # ------------------------------------------------------------------ public API
    def reset_cancel(self) -> None:
        self.cancel_token.reset()

    def cancel(self) -> None:
        self.cancel_token.cancel()

    def probe(self, input_path: str) -> dict:
        """Return stream metadata for an input file, or {} on failure."""
        try:
            return self._probe_checked(input_path)
        except ProcessCancelled:
            return {}
        except ProcessError as exc:
            self._log_error(f"Failed to probe {input_path}: {exc} {_summarize_error(exc.stderr)}")
            return {}

    def get_duration(self, input_path: str) -> float:
        try:
            return self._duration_from_probe(self._probe_checked(input_path))
        except ProcessCancelled:
            return 0.0
        except ProcessError as exc:
            self._log_error(f"Failed to get duration for {input_path}: {exc}")
            return 0.0

    def build_command(
        self,
        input_path: str,
        output_path: str,
        preset_name: str,
        hdr=None,
        deinterlace: bool = False,
    ) -> list[str]:
        """Build a direct transcode command (kept for API compatibility/tests).

        The encoding pipeline itself uses planning to choose remux/hybrid/
        transcode plus temporary files.  This public helper still returns a
        complete transcode argument list.
        """
        preset_cfg = PRESETS.get(preset_name, PRESETS["Balanced (Recommended)"])
        color_transfer = None
        if hdr is None:
            probe_data = self.probe(input_path)
            hdr = detect_hdr(probe_data)
            video, _ = self._selected_streams(probe_data)
            if video is not None:
                color_transfer = video.get("color_transfer")
        vf = build_filter_graph(
            detect_hdr_flag=bool(hdr),
            scale_to_1080p=True,
            deinterlace=deinterlace,
            color_transfer=color_transfer,
        )
        return [
            self.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
            "-progress", "pipe:1", "-nostats",
            "-protocol_whitelist", "file,crypto,data", "-i", input_path,
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", HISENSE_SPECS["video_codec"],
            "-profile:v", HISENSE_SPECS["video_profile"],
            "-level", HISENSE_SPECS["video_level"],
            "-pix_fmt", HISENSE_SPECS["pixel_format"],
            "-crf", str(preset_cfg["crf"]),
            "-preset", preset_cfg["preset"],
            "-threads", "2",
            "-vf", vf,
            "-fps_mode", "cfr",
            "-c:a", HISENSE_SPECS["audio_codec"],
            "-b:a", HISENSE_SPECS["audio_bitrate"],
            "-ac", str(HISENSE_SPECS["audio_channels"]),
            "-ar", str(HISENSE_SPECS["audio_sample_rate"]),
            "-dn",
            "-write_tmcd", "0",
            "-movflags", "+faststart",
            "-max_muxing_queue_size", "1024",
            output_path,
        ]

    def encode(
        self,
        input_path: str,
        output_path: str,
        preset_name: str = "Balanced (Recommended)",
        progress_callback: Optional[Callable[[Optional[float], str], None]] = None,
        hdr=None,
        deinterlace: bool = False,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Convert, validate and atomically publish one output.

        Cancellation is sticky for the duration of a job; QueueManager resets it
        before starting a new batch.  A caller using the engine directly after a
        cancelled/failed job should call ``reset_cancel()`` before the next job.
        """
        result = ConversionResult()
        self.last_result = result
        temp_path: Optional[str] = None

        try:
            self._raise_if_cancelled()
            if not input_path or not os.path.isfile(input_path):
                raise ProcessError(f"Input media is not a readable local file: {input_path}")
            input_size = os.path.getsize(input_path)
            if input_size <= 0:
                raise ProcessError("Input media file is empty.")

            self._emit_status(status_callback, "Probing")
            probe_data = self._probe_checked(input_path)
            duration = self._duration_from_probe(probe_data)
            if duration <= 0 and progress_callback is not None:
                try:
                    progress_callback(None, "Measuring selected streams")
                except Exception:
                    pass
            plan = self._build_plan(
                input_path, probe_data, preset_name, hdr, deinterlace, duration
            )
            result.duration = duration
            result.mode = plan["mode"]
            result.notices = list(plan["notices"])

            destination = os.path.abspath(output_path)
            destination_dir = os.path.dirname(destination)
            if not os.path.isdir(destination_dir):
                raise ProcessError(f"Destination folder does not exist: {destination_dir}")

            final_candidate = unique_output_path(destination, input_path)
            required = self._required_disk_space(input_size, plan["remux"])
            free = available_bytes(destination_dir)
            if free < required:
                raise ProcessError(
                    f"Not enough free disk space: need {_format_bytes(required)}, "
                    f"have {_format_bytes(free)}."
                )

            temp_path = create_temp_output(final_candidate)
            command = self._build_plan_command(input_path, temp_path, plan)
            self._logger().info("Starting %s", plan["mode"])

            self._emit_status(status_callback, "Encoding")
            watchdog = self._make_disk_watchdog(destination_dir)
            returncode, stderr = run_ffmpeg(
                command,
                cancel=self.cancel_token,
                duration=duration,
                progress_callback=progress_callback,
                stall_timeout=_ENCODE_STALL_TIMEOUT,
                watchdog=watchdog,
                watchdog_interval=2.0,
            )
            if returncode != 0:
                raise ProcessError(
                    f"FFmpeg failed with exit code {returncode}: {_summarize_error(stderr)}",
                    stderr=stderr,
                )

            self._raise_if_cancelled()
            self._emit_status(status_callback, "Validating")
            valid, message = validate_output(
                temp_path,
                expected_streams=plan["expected_streams"],
                cancel_token=self.cancel_token,
                ffprobe_bin=self.ffprobe,
                ffmpeg_bin=self.ffmpeg,
                stall_timeout=_VALIDATE_STALL_TIMEOUT,
            )
            if not valid:
                raise ProcessError(f"Output validation failed: {message}")
            if result.mode.startswith("Remux"):
                self._logger().info("Validation passed for lossless remux output.")

            self._raise_if_cancelled()
            final_path = publish_no_replace(temp_path, final_candidate, input_path)
            temp_path = None
            result.success = True
            result.output_path = final_path
            result.message = plan["mode"]
            self._logger().info("Completed %s: %s", plan["mode"], final_path)
            return True
        except ProcessCancelled:
            result.cancelled = True
            result.message = "Cancelled."
            self._logger().info("Conversion cancelled.")
            return False
        except ProcessError as exc:
            result.message = str(exc)
            self._logger().error("Conversion failed: %s", result.message)
            return False
        except OSError as exc:
            result.message = f"File operation failed: {exc}"
            self._logger().error("Conversion failed: %s", result.message)
            return False
        except Exception as exc:  # keep the worker alive on unexpected errors
            result.message = f"Unexpected conversion error: {exc}"
            self._logger().error("Conversion failed: %s", result.message)
            return False
        finally:
            if temp_path:
                remove_owned_temp(temp_path)

    # ------------------------------------------------------------------ probing
    def _raise_if_cancelled(self) -> None:
        if self.cancel_token.is_set():
            raise ProcessCancelled("Operation cancelled.")

    def _probe_checked(self, input_path: str) -> dict:
        self._raise_if_cancelled()
        if not os.path.isfile(input_path):
            raise ProcessError(f"Input media is not a readable local file: {input_path}")
        command = [
            self.ffprobe,
            "-v", "error",
            "-print_format", "json",
            "-show_format", "-show_streams",
            "-protocol_whitelist", "file,crypto,data",
            input_path,
        ]
        returncode, stdout, stderr = run_capture(
            command, cancel=self.cancel_token, timeout=_PROBE_TIMEOUT
        )
        if returncode != 0 or stderr.strip():
            raise ProcessError(
                f"ffprobe failed with exit code {returncode}: {_summarize_error(stderr)}",
                stderr=stderr,
            )
        try:
            data = json.loads(stdout)
        except (TypeError, ValueError) as exc:
            raise ProcessError(f"ffprobe returned invalid metadata: {exc}") from exc
        if not isinstance(data, dict) or not data.get("streams"):
            raise ProcessError("ffprobe found no media streams; the input is unsupported or damaged.")
        return data

    @staticmethod
    def _selected_streams(data: dict) -> tuple[dict | None, dict | None]:
        streams = data.get("streams", [])
        video = next((stream for stream in streams if stream.get("codec_type") == "video"
                      and not stream.get("disposition", {}).get("attached_pic")), None)
        audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
        return video, audio

    def _duration_from_probe(self, data: dict) -> float:
        video, audio = self._selected_streams(data)
        timings = [declared_timing(stream) for stream in (video, audio) if stream is not None]
        if not timings or any(timing is None for timing in timings):
            return 0.0
        start = min(timing.start or 0.0 for timing in timings)
        return max((timing.start or 0.0) + timing.duration for timing in timings) - start

    # ------------------------------------------------------------------ planning
    def _build_plan(
        self,
        input_path: str,
        probe_data: dict,
        preset_name: str,
        hdr,
        deinterlace: bool,
        duration: float,
    ) -> dict:
        streams = probe_data.get("streams", [])
        video, audio = self._selected_streams(probe_data)
        if video is None:
            raise ProcessError("Input has no video stream.")
        audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
        subtitle_count = sum(1 for s in streams if s.get("codec_type") == "subtitle")

        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
        if width <= 0 or height <= 0:
            raise ProcessError("Input video has invalid dimensions.")

        hdr_detected = detect_hdr({"streams": [video]})
        if hdr is not None:
            hdr_detected = bool(hdr)

        average_rate = _parse_rate(video.get("avg_frame_rate"))
        real_rate = _parse_rate(video.get("r_frame_rate"))
        source_rate = average_rate or real_rate
        if source_rate is None:
            raise ProcessError("Could not determine the input frame rate.")
        variable_rate = _is_variable_rate(average_rate, real_rate)

        rotation = get_rotation(video)
        shown_width, shown_height = display_dimensions(video)
        output_width, output_height = fit_output_dimensions(
            shown_width, shown_height,
            HISENSE_SPECS["max_width"], HISENSE_SPECS["max_height"],
        )
        max_output_fps = _fps_limit(output_width, output_height, 41)

        target_fps: Optional[Fraction] = None
        if variable_rate or float(source_rate) > max_output_fps + 1e-6:
            target_fps = choose_compatible_frame_rate(source_rate, max_output_fps)

        expected_streams = {"video": declared_timing(video)}
        if audio is not None:
            expected_streams["audio"] = declared_timing(audio)
        if any(timing is None or timing.start is None for timing in expected_streams.values()):
            measured = measure_decoded(
                input_path, video, audio, ffmpeg=self.ffmpeg, cancel=self.cancel_token,
                stall_timeout=_VALIDATE_STALL_TIMEOUT,
            )
            for kind, timing in expected_streams.items():
                if timing is not None:
                    measured[kind].duration = timing.duration
            expected_streams = measured
        elif audio is not None:
            expected_streams["audio"].sample_seconds = measure_audio_coverage(
                input_path, audio, ffprobe=self.ffprobe, cancel=self.cancel_token,
                stall_timeout=_PROBE_TIMEOUT,
            )

        # Elementary video without timestamps must be encoded to create a timed MP4 track.
        copy_candidate = video.get("start_time") not in (None, "N/A") and self._can_copy_video(
            video, hdr_detected, deinterlace, variable_rate, float(source_rate),
            rotation, width, height,
        )
        copy_error = None
        preset = PRESETS.get(preset_name, PRESETS["Balanced (Recommended)"])
        if copy_candidate:
            copy_error = inspect_h264_level(
                input_path, video, ffmpeg=self.ffmpeg, cancel=self.cancel_token,
                stall_timeout=_ENCODE_STALL_TIMEOUT,
            )
            if copy_error:
                if "packet cadence" in copy_error:
                    target_fps = choose_compatible_frame_rate(source_rate, max_output_fps)
        video_copy = copy_candidate and copy_error is None
        if not video_copy and video.get("field_order") not in (None, "unknown", "progressive"):
            deinterlace = True

        audio_copy = self._can_copy_audio(audio) if audio is not None else False
        silent_audio = audio is None
        if silent_audio:
            silent_duration = expected_streams["video"].duration
            expected_streams["audio"] = StreamTiming(None, silent_duration, sample_seconds=silent_duration)

        if video_copy and audio_copy:
            mode = "Remux (lossless video and audio copy)"
        elif video_copy and silent_audio:
            mode = "Hybrid (video copied; silent audio added)"
        elif video_copy:
            mode = "Hybrid (video copied; audio re-encoded)"
        elif audio_copy:
            mode = "Hybrid (video re-encoded; audio copied)"
        elif silent_audio:
            mode = "Transcode (video re-encoded; silent audio added)"
        else:
            mode = "Transcode (video and audio re-encoded)"

        notices: list[str] = []
        if duration <= 0:
            notices.append("Source duration metadata was unavailable; completeness was checked by decoding the selected streams.")
        if copy_error:
            notices.append(f"Re-encoded video for H.264 Level 4.1 compatibility. {copy_error}")
        if hdr_detected:
            notices.append("HDR input was tone-mapped to SDR BT.709.")
        if target_fps is not None:
            notices.append(
                f"Frame rate was reduced to {float(target_fps):g} fps for Hisense TV / H.264 Level 4.1 compatibility."
            )
        if silent_audio:
            notices.append("No audio was present; silent stereo AAC was added.")
        elif len(audio_streams) > 1:
            notices.append("Additional audio tracks were removed.")
        if subtitle_count:
            notices.append("Subtitle tracks were removed.")

        return {
            "video": video,
            "audio": audio,
            "video_copy": video_copy,
            "audio_copy": audio_copy,
            "silent_audio": silent_audio,
            "hdr": hdr_detected,
            "deinterlace": bool(deinterlace),
            "fps": target_fps,
            "mode": mode,
            "notices": notices,
            "duration": duration,
            "expected_streams": expected_streams,
            "remux": video_copy and audio_copy,
            "rotation": rotation,
            "preset": preset,
            "references": min(_PRESET_REFERENCES[preset["preset"]],
                              max_dpb_frames(41, _frame_macroblocks(output_width, output_height))),
        }

    def _can_copy_video(
        self,
        video: dict,
        hdr: bool,
        deinterlace: bool,
        variable_rate: bool,
        source_rate: float,
        rotation: int,
        width: int,
        height: int,
    ) -> bool:
        if hdr or deinterlace or rotation:
            return False
        if video.get("codec_name") != "h264":
            return False
        if str(video.get("profile", "")).lower() != "high":
            return False
        if video.get("pix_fmt") != HISENSE_SPECS["pixel_format"]:
            return False
        if width > HISENSE_SPECS["max_width"] or height > HISENSE_SPECS["max_height"]:
            return False
        if variable_rate:
            return False
        level = int(video.get("level") or 0)
        limits = H264_LEVEL_LIMITS.get(level)
        if limits is None or level > 41:
            return False
        max_frame_size, max_mbps = limits
        macroblocks = _frame_macroblocks(width, height)
        if macroblocks > max_frame_size:
            return False
        if source_rate * macroblocks > max_mbps:
            return False
        if source_rate > HISENSE_SPECS["max_fps"] + 1e-6:
            return False
        return True

    def _can_copy_audio(self, audio: Optional[dict]) -> bool:
        if audio is None:
            return False
        if audio.get("codec_name") != HISENSE_SPECS["audio_codec"]:
            return False
        if str(audio.get("profile", "")).lower() != "lc":
            return False
        if int(audio.get("channels") or 0) != HISENSE_SPECS["audio_channels"]:
            return False
        if int(audio.get("sample_rate") or 0) != HISENSE_SPECS["audio_sample_rate"]:
            return False
        # AAC-LC stereo 48 kHz is compatible regardless of its nominal bitrate.
        # Copying it avoids a lossy generation; FFmpeg's encoder target remains
        # 192 kbit/s whenever re-encoding is actually required.
        return True

    # ------------------------------------------------------------------ command building
    def _progress_prefix(self) -> list[str]:
        return [
            self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
            "-progress", "pipe:1", "-nostats", "-y",
        ]

    def _input_args(self, input_path: str) -> list[str]:
        return ["-err_detect", "explode", "-protocol_whitelist", "file,crypto,data", "-i", input_path]

    def _build_plan_command(self, input_path: str, temp_path: str, plan: dict) -> list[str]:
        command = self._progress_prefix()
        command.extend(self._input_args(input_path))
        if plan["silent_audio"]:
            command.extend([
                "-f", "lavfi", "-t", f"{plan['expected_streams']['video'].duration:.6f}", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
            ])

        command.extend(["-map", f"0:{plan['video']['index']}"])
        if plan["silent_audio"]:
            command.extend(["-map", "1:a:0"])
        elif plan["audio"] is not None:
            command.extend(["-map", f"0:{plan['audio']['index']}"])

        if plan["video_copy"]:
            command.extend(["-c:v", "copy"])
        else:
            preset_cfg = plan["preset"]
            fps = plan.get("fps")
            video_filter = build_filter_graph(
                detect_hdr_flag=plan["hdr"],
                scale_to_1080p=True,
                deinterlace=plan["deinterlace"],
                fps=fps if fps is not None else 0,
                color_transfer=plan["video"].get("color_transfer"),
            )
            command.extend([
                "-c:v", HISENSE_SPECS["video_codec"],
                "-profile:v", HISENSE_SPECS["video_profile"],
                "-level", HISENSE_SPECS["video_level"],
                "-pix_fmt", HISENSE_SPECS["pixel_format"],
                "-crf", str(preset_cfg["crf"]),
                "-preset", preset_cfg["preset"],
                "-refs", str(plan["references"]),
                *level_41_vbv_args(),
                "-threads", "2",
                "-vf", video_filter, "-fps_mode", "cfr",
            ])

        if plan["audio_copy"]:
            command.extend(["-c:a", "copy"])
        else:
            command.extend([
                "-c:a", HISENSE_SPECS["audio_codec"],
                "-b:a", HISENSE_SPECS["audio_bitrate"],
                "-ac", str(HISENSE_SPECS["audio_channels"]),
                "-ar", str(HISENSE_SPECS["audio_sample_rate"]),
            ])
        command.extend([
            "-dn",
            "-write_tmcd", "0",
            "-map_chapters", "-1",
            "-max_muxing_queue_size", "1024",
            "-movflags", "+faststart",
            "-f", "mp4",
            temp_path,
        ])
        return command

    # ------------------------------------------------------------------ disks/helpers
    def _required_disk_space(self, input_size: int, remux: bool) -> int:
        # Conservative practical estimates: temp output + a faststart allowance
        # + a safety reserve.  During encoding free space is monitored separately.
        estimate = input_size * (1.05 if remux else 2.0)
        with_overhead = max(_DISK_MINIMUM, estimate + _DISK_FASTSTART_ALLOWANCE)
        return int(with_overhead + _DISK_SAFETY_MARGIN)

    def _make_disk_watchdog(self, destination_dir: str):
        def watchdog() -> Optional[str]:
            try:
                free = shutil.disk_usage(destination_dir).free
            except OSError as exc:
                return f"Could not check free disk space during conversion: {exc}"
            if free < _DISK_WATCH_FLOOR:
                return (
                    "Free disk space fell below "
                    f"{_format_bytes(_DISK_WATCH_FLOOR)}; stopping to protect the output."
                )
            return None

        return watchdog

    def _emit_status(self, callback, message: str) -> None:
        if callback is None:
            return
        try:
            callback(message)
        except Exception:
            pass

    def _logger(self):
        from src.reliability import logger

        return logger

    def _log_error(self, message: str) -> None:
        self._logger().error(message)
