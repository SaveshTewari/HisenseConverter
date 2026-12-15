"""Shared pytest fixtures for HisenseConverter tests."""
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
