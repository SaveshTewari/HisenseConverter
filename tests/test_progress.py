"""Progress-reporting regression."""
from src.ffmpeg_wrapper import FFmpegEngine
from src.validator import validate_output
from conftest import HAVE_FFMPEG, make_media

import pytest

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def test_progress_is_bounded_monotonic_and_near_completion(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=3, preset="ultrafast")
    destination = tmp_path / "out.mp4"
    updates = []
    engine = FFmpegEngine()
    assert engine.encode(
        source,
        str(destination),
        "Fast (Low CPU)",
        progress_callback=lambda value, _line: updates.append(value),
    ), engine.last_result.message

    assert updates, "no progress updates were reported"
    assert all(0.0 <= value <= 1.0 for value in updates), updates
    assert all(later >= earlier for earlier, later in zip(updates, updates[1:])), updates
    assert updates[-1] >= 0.9, updates[-1]
    assert validate_output(engine.last_result.output_path)[0]
