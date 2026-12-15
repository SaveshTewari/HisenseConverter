"""H.264 level conformance tests on generated streams."""

import pytest

from conftest import HAVE_FFMPEG, make_media, run_ffmpeg, stream_packets
from src.ffmpeg_wrapper import FFmpegEngine
from src.validator import validate_output


pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


@pytest.mark.parametrize("references, lossless", [(8, False), (4, True)])
def test_level_41_reference_frames_determine_copy_eligibility(tmp_path, references, lossless):
    source = make_media(tmp_path / "source.mp4", size="1920x1080", duration=0.6,
                        profile="high", level=41, preset="fast", movflags="+faststart",
                        video_args=["-refs", str(references)])
    valid, message = validate_output(source)
    assert valid == lossless, message
    if not valid:
        assert "decoder buffer" in message.lower()
    output = str(tmp_path / "out.mp4")
    engine = FFmpegEngine()
    assert engine.encode(source, output, "Fast (Low CPU)"), engine.last_result.message
    assert engine.last_result.mode.startswith("Remux") == lossless
    assert (stream_packets(output, "v:0") == stream_packets(source, "v:0")) == lossless
    assert stream_packets(output, "a:0") == stream_packets(source, "a:0")
    assert validate_output(output)[0]


def test_level_41_rejects_overstated_hrd_even_at_low_actual_bitrate(tmp_path):
    source = make_media(tmp_path / "source.mp4", duration=0.6, profile="high", level=51,
                        video_args=["-maxrate", "90000k", "-bufsize", "110000k",
                                    "-x264-params", "nal-hrd=vbr"])
    retagged = tmp_path / "retagged.mp4"
    run_ffmpeg("-i", source, "-c", "copy", "-bsf:v", "h264_metadata=level=4.1",
               "-movflags", "+faststart", retagged)
    valid, message = validate_output(str(retagged))
    assert not valid and "coded picture buffer" in message.lower(), message
