"""Shared pytest fixtures for HisenseConverter tests."""
import json
import os
import subprocess
import tempfile

import pytest

from src.compatibility import HISENSE_SPECS

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"


def _have(tool):
    try:
        subprocess.run([tool, "-version"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
        return True
    except FileNotFoundError:
        return False


HAVE_FFMPEG = _have(FFMPEG) and _have(FFPROBE)


@pytest.fixture
def tmp_media(tmp_path):
    """Create a short 640x360 synthetic HDR-free test video with stereo audio."""
    src = str(tmp_path / "sample.mp4")
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest", src,
    ]
    if HAVE_FFMPEG:
        subprocess.run(cmd, check=True)
    return src


@pytest.fixture
def output_path(tmp_path):
    return str(tmp_path / "sample_hisense.mp4")


def run_ffmpeg(*args, check=True, timeout=240):
    """Run the synthetic-media ffmpeg helper and return the completed process."""
    command = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *map(str, args)]
    result = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout
    )
    if check and result.returncode != 0:
        raise AssertionError(f"ffmpeg failed ({result.returncode}): {result.stderr}")
    return result


def probe_media(path):
    result = subprocess.run(
        [
            FFPROBE, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
        timeout=60,
    )
    return json.loads(result.stdout)


def make_media(
    path,
    *,
    size="640x360",
    rate=25,
    duration=2,
    audio=True,
    preset="veryfast",
    profile=None,
    level=None,
    pix_fmt="yuv420p",
    video_filter=None,
    video_args=None,
    audio_args=None,
    color_args=None,
    movflags=None,
):
    """Create a small synthetic source; all tests use test-pattern media only."""
    command = [
        "-f", "lavfi", "-i",
        f"testsrc2=size={size}:rate={rate}:duration={duration}",
    ]
    if audio:
        command.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"])
    if video_filter:
        command.extend(["-vf", video_filter])
    command.extend(["-c:v", "libx264", "-preset", preset, "-pix_fmt", pix_fmt])
    if profile:
        command.extend(["-profile:v", profile])
    if level is not None:
        command.extend(["-level", str(level)])
    command.extend(video_args or [])
    if audio:
        command.extend(["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "192k"])
        command.extend(audio_args or [])
    command.extend(color_args or [])
    if movflags:
        command.extend(["-movflags", movflags])
    if audio:
        command.append("-shortest")
    command.append(str(path))
    run_ffmpeg(*command)
    return str(path)


def stream_packets(path, stream_selector):
    """Return (size, data_hash) tuples for packets, independent of container."""
    result = subprocess.run(
        [
            FFPROBE, "-v", "error", "-select_streams", stream_selector,
            "-show_entries", "packet=size,data_hash", "-show_data_hash", "md5",
            "-of", "json", str(path),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True,
        timeout=60,
    )
    data = json.loads(result.stdout)
    return [(packet.get("size"), packet.get("data_hash")) for packet in data.get("packets", [])]
