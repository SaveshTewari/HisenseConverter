"""Automated tests for HisenseConverter (conversion, validation, queue, filters)."""
import json
import subprocess
import time

import pytest

from src.compatibility import HISENSE_SPECS, PRESETS
from src.ffmpeg_wrapper import FFmpegEngine
from src.media_filters import build_filter_graph, detect_hdr
from src.queue_manager import QueueManager
from src.validator import validate_output

from conftest import HAVE_FFMPEG


def _probe(path):
    data = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", path],
        stdout=subprocess.PIPE, text=True, check=True,
    ).stdout
    return json.loads(data)


def test_presets_defined():
    assert "Balanced (Recommended)" in PRESETS
    assert all("crf" in cfg and "preset" in cfg for cfg in PRESETS.values())


def test_build_command_contains_required_flags(tmp_media, output_path):
    engine = FFmpegEngine()
    cmd = engine.build_command(tmp_media, output_path, "Balanced (Recommended)", hdr=False)
    joined = " ".join(cmd)
    for token in ("libx264", "high", "yuv420p", "aac", "-threads", "2", "faststart"):
        assert token in joined


def test_filter_graph_sdr():
    vf = build_filter_graph(detect_hdr_flag=False)
    assert "format=yuv420p" in vf
    assert "scale=" in vf


def test_filter_graph_hdr():
    vf = build_filter_graph(detect_hdr_flag=True)
    assert "tonemap" in vf and "zscale" in vf and "format=yuv420p" in vf


def test_detect_hdr():
    assert detect_hdr({"streams": [{"codec_type": "video", "color_transfer": "smpte2084"}]})
    assert not detect_hdr({"streams": [{"codec_type": "video", "color_transfer": "bt709"}]})


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_end_to_end_conversion_and_validation(tmp_media, output_path):
    engine = FFmpegEngine()
    progress = []
    assert engine.encode(tmp_media, output_path, "Fast (Low CPU)",
                         progress_callback=lambda p, line: progress.append(p))
    ok, msg = validate_output(output_path)
    assert ok, msg
    assert progress, "progress callback was never invoked"

    data = _probe(output_path)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    a = next(s for s in data["streams"] if s["codec_type"] == "audio")
    assert v["codec_name"] == "h264"
    assert "high" in v["profile"].lower()
    assert v["level"] <= 41
    assert v["pix_fmt"] == "yuv420p"
    assert a["codec_name"] == "aac"
    assert a["channels"] == 2
    assert v["width"] <= 1920 and v["height"] <= 1080


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_queue_manager_processes_two_files(tmp_path):
    sources = []
    for name in ("a", "b"):
        src = str(tmp_path / f"{name}.mp4")
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=330:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-shortest", src,
        ], check=True)
        sources.append(src)

    completed = []
    qm = QueueManager(callback_completed=lambda t: completed.append(t))
    for i, src in enumerate(sources):
        qm.add_task(src, str(tmp_path / f"out{i}.mp4"), "Fast (Low CPU)")
    qm.start()
    deadline = time.time() + 90
    while len(completed) < 2 and time.time() < deadline:
        time.sleep(0.2)
    assert len(completed) == 2
    assert all(t["status"] == "Completed" for t in completed)
