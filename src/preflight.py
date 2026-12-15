"""Lightweight startup checks for the system tools the converter needs."""
from __future__ import annotations

import re
import shutil
from typing import Optional

from src.process_runner import Cancellation, ProcessError, run_capture


def _tool_names(text: str, line_pattern: str) -> set[str]:
    names: set[str] = set()
    for line in text.splitlines():
        match = re.match(line_pattern, line)
        if match:
            names.add(match.group(1))
    return names


def check_environment(
    ffmpeg_bin: str = "ffmpeg",
    ffprobe_bin: str = "ffprobe",
    timeout: float = 10.0,
    cancel: Optional[Cancellation] = None,
) -> tuple[list[str], list[str]]:
    """Return (fatal_errors, warnings) without starting a GUI or network use."""
    errors: list[str] = []
    warnings: list[str] = []

    for label, binary in (("ffmpeg", ffmpeg_bin), ("ffprobe", ffprobe_bin)):
        if shutil.which(binary) is None:
            errors.append(
                f"{label} was not found on PATH. Install FFmpeg or add it to PATH."
            )
    if errors:
        return errors, warnings

    try:
        rc, out, err = run_capture([ffprobe_bin, "-version"], cancel=cancel, timeout=timeout)
        if rc != 0:
            errors.append(f"ffprobe -version failed: {(out + err).strip()[:300]}")
    except ProcessError as exc:
        errors.append(f"Could not run ffprobe: {exc}")

    encoder_names: set[str] = set()
    filter_names: set[str] = set()
    try:
        rc, out, err = run_capture(
            [ffmpeg_bin, "-hide_banner", "-encoders"], cancel=cancel, timeout=timeout
        )
        if rc != 0:
            errors.append(f"ffmpeg -encoders failed: {(out + err).strip()[:300]}")
        else:
            encoder_names = _tool_names(out, r"^\s*[A-Z.]{6}\s+(\S+)")
    except ProcessError as exc:
        errors.append(f"Could not run ffmpeg: {exc}")

    try:
        rc, out, err = run_capture(
            [ffmpeg_bin, "-hide_banner", "-filters"], cancel=cancel, timeout=timeout
        )
        if rc != 0:
            errors.append(f"ffmpeg -filters failed: {(out + err).strip()[:300]}")
        else:
            filter_names = _tool_names(out, r"^\s*[.A-Za-z]{3}\s+(\S+)")
    except ProcessError as exc:
        errors.append(f"Could not inspect FFmpeg filters: {exc}")

    if encoder_names:
        if "libx264" not in encoder_names:
            errors.append("FFmpeg does not provide the required libx264 encoder.")
        if "aac" not in encoder_names:
            errors.append("FFmpeg does not provide the required aac encoder.")
    if filter_names:
        if "zscale" not in filter_names or "tonemap" not in filter_names:
            warnings.append(
                "HDR-to-SDR filters (zscale/tonemap) are unavailable; "
                "HDR sources will be rejected."
            )

    return errors, warnings
