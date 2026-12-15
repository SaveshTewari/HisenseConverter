"""Synthetic regressions for the recovery findings at 769bd0a."""

import pytest

from conftest import HAVE_FFMPEG, make_media, probe_media, run_ffmpeg, stream_packets
from src.ffmpeg_wrapper import FFmpegEngine
from src.validator import validate_output


pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def compatible_source(path, **options):
    return make_media(path, profile="high", level=41, movflags="+faststart", **options)


def convert(source, destination, **options):
    engine = FFmpegEngine()
    assert engine.encode(str(source), str(destination), "Fast (Low CPU)", **options), (
        engine.last_result.message
    )
    return engine.last_result


def test_chapters_do_not_create_mp4_data_track(tmp_path):
    source = compatible_source(tmp_path / "source.mp4")
    chapters = tmp_path / "chapters.txt"
    chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=750\ntitle=Test\n")
    mkv = tmp_path / "chaptered.mkv"
    run_ffmpeg("-i", source, "-f", "ffmetadata", "-i", chapters,
               "-map", "0", "-map_chapters", "1", "-c", "copy", mkv)
    result = convert(mkv, tmp_path / "out.mp4")
    assert [s["codec_type"] for s in probe_media(result.output_path)["streams"]] == ["video", "audio"]
    for stream in ("v:0", "a:0"):
        assert stream_packets(result.output_path, stream) == stream_packets(mkv, stream)


def test_discarded_subtitle_does_not_extend_expected_duration(tmp_path):
    source = compatible_source(tmp_path / "source.mp4", duration=1)
    subtitle = tmp_path / "long.srt"
    subtitle.write_text("1\n00:00:01,500 --> 00:00:04,000\nTest subtitle\n")
    mkv = tmp_path / "subtitled.mkv"
    run_ffmpeg("-i", source, "-i", subtitle, "-map", "0", "-map", "1", "-c", "copy", mkv)
    output = convert(mkv, tmp_path / "out.mp4").output_path
    assert float(probe_media(output)["format"]["duration"]) == pytest.approx(1, abs=0.1)
    for stream in ("v:0", "a:0"):
        assert stream_packets(output, stream) == stream_packets(mkv, stream)


def test_raw_h264_converts_with_indeterminate_progress(tmp_path):
    source = compatible_source(tmp_path / "source.mp4", duration=1)
    raw = tmp_path / "raw.h264"
    run_ffmpeg("-i", source, "-map", "0:v", "-c", "copy", raw)
    updates = []
    result = convert(raw, tmp_path / "out.mp4", progress_callback=lambda value, _: updates.append(value))
    assert updates and all(value is None for value in updates)
    assert float(probe_media(result.output_path)["format"]["duration"]) == pytest.approx(1, abs=0.1)
    assert len(stream_packets(result.output_path, "v:0")) == len(stream_packets(raw, "v:0"))


def test_raw_h264_detectable_truncation_is_rejected(tmp_path):
    source = compatible_source(tmp_path / "source.mp4")
    raw = tmp_path / "raw.h264"
    run_ffmpeg("-i", source, "-map", "0:v", "-c", "copy", raw)
    raw.write_bytes(raw.read_bytes()[: int(raw.stat().st_size * 0.53)])
    output = tmp_path / "out.mp4"
    engine = FFmpegEngine()
    assert not engine.encode(str(raw), str(output), "Fast (Low CPU)")
    assert not output.exists()
    assert not list(tmp_path.glob(".hc-*"))


def test_quicktime_disguised_as_mp4_is_rejected(tmp_path):
    source = compatible_source(tmp_path / "source.mp4")
    disguised = tmp_path / "disguised.mp4"
    run_ffmpeg("-i", source, "-c", "copy", "-movflags", "+faststart", "-f", "mov", disguised)
    assert validate_output(source)[0]
    valid, message = validate_output(str(disguised))
    assert not valid and "MP4" in message


@pytest.mark.parametrize("short_stream", ["audio", "video"])
def test_validator_detects_short_stream_with_complete_container(tmp_path, short_stream):
    source = compatible_source(tmp_path / "source.mp4", duration=2)
    short = compatible_source(tmp_path / "short.mp4", duration=0.25)
    output = tmp_path / "out.mp4"
    mapping = ["0:v", "1:a"] if short_stream == "audio" else ["1:v", "0:a"]
    run_ffmpeg("-i", source, "-i", short, "-map", mapping[0], "-map", mapping[1],
               "-c", "copy", "-movflags", "+faststart", output)
    valid, message = validate_output(str(output), expected_duration=2)
    assert not valid and short_stream in message.lower(), message


def test_conversion_preserves_intentionally_short_delayed_audio(tmp_path):
    source = compatible_source(tmp_path / "source.mp4", duration=2)
    short = compatible_source(tmp_path / "short.mp4", duration=0.5)
    mkv = tmp_path / "delayed.mkv"
    run_ffmpeg("-i", source, "-itsoffset", "0.45", "-i", short,
               "-map", "0:v", "-map", "1:a", "-c", "copy", mkv)
    output = convert(mkv, tmp_path / "out.mp4").output_path
    audio = probe_media(output)["streams"][1]
    assert float(audio["duration"]) == pytest.approx(0.5, abs=0.1)
    assert float(audio["start_time"]) == pytest.approx(0.45, abs=0.1)
    assert stream_packets(output, "a:0") == stream_packets(mkv, "a:0")


def test_audio_gap_is_accepted_only_when_it_matches_the_source(tmp_path):
    source = compatible_source(tmp_path / "source.mp4", duration=2)
    gapped = tmp_path / "gapped.mp4"
    run_ffmpeg("-i", source, "-c:v", "copy", "-af", r"aselect=not(between(t\,0.5\,1.5))",
               "-c:a", "aac", "-movflags", "+faststart", gapped)
    audio = probe_media(gapped)["streams"][1]
    assert float(audio["duration"]) == pytest.approx(2, abs=0.1)
    valid, message = validate_output(str(gapped), expected_duration=2)
    assert not valid and "audio" in message.lower(), message
    output = convert(gapped, tmp_path / "out.mp4").output_path
    assert stream_packets(output, "a:0") == stream_packets(gapped, "a:0")
