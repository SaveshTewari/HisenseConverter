"""Compatibility, quality-path, validation and disclosure regressions."""
import math
import struct
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from src.compatibility import H264_LEVEL_LIMITS
from src.ffmpeg_wrapper import FFmpegEngine, choose_compatible_frame_rate
from src.media_filters import build_filter_graph, detect_hdr
from src.validator import validate_output
from conftest import (
    FFMPEG,
    HAVE_FFMPEG,
    make_media,
    probe_media,
    run_ffmpeg,
    stream_packets,
)

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


def video_stream(data):
    return next(stream for stream in data["streams"] if stream.get("codec_type") == "video")


def audio_stream(data):
    return next(stream for stream in data["streams"] if stream.get("codec_type") == "audio")


def display_aspect_ratio(stream):
    sample_aspect = (stream.get("sample_aspect_ratio") or "1:1").split(":")
    if len(sample_aspect) == 2:
        numerator, denominator = (int(value) for value in sample_aspect)
    else:
        numerator, denominator = 1, 1
    return (int(stream["width"]) * numerator) / (int(stream["height"]) * denominator)


def frame_rate(value):
    return Fraction(str(value))


def test_sample_aspect_ratio_is_not_forced_square():
    filters = build_filter_graph(fps=Fraction(30))
    assert "setsar=1" not in filters
    assert "force_divisible_by=2" in filters
    assert "fps=30" in filters


@pytest.mark.parametrize(
    ("source", "maximum", "expected"),
    [
        (Fraction(60), 30.0, Fraction(30)),
        (Fraction(50), 30.0, Fraction(25)),
        (Fraction(60000, 1001), 30.0, Fraction(30000, 1001)),
        (Fraction(120), 60.0, Fraction(60)),
    ],
)
def test_frame_rate_reduction_uses_sensible_standard_rates(source, maximum, expected):
    assert choose_compatible_frame_rate(source, maximum) == expected


def test_anamorphic_aspect_ratio_is_preserved(tmp_path):
    source = make_media(
        tmp_path / "anamorphic.mkv",
        size="720x576",
        rate=25,
        duration=1,
        preset="ultrafast",
        video_filter="setsar=16/15",
    )
    source_video = video_stream(probe_media(source))
    before = display_aspect_ratio(source_video)

    engine = FFmpegEngine()
    destination = tmp_path / "anamorphic_out.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), engine.last_result.message
    output_video = video_stream(probe_media(engine.last_result.output_path))
    after = display_aspect_ratio(output_video)
    assert abs(after - before) / before <= 0.01, f"DAR changed {before:.4f} -> {after:.4f}"
    assert validate_output(engine.last_result.output_path)[0]


def test_hdr_to_sdr_conversion(tmp_path):
    source = make_media(
        tmp_path / "hdr.mp4",
        duration=1,
        preset="ultrafast",
        pix_fmt="yuv420p10le",
        color_args=[
            "-color_primaries", "bt2020",
            "-color_trc", "smpte2084",
            "-colorspace", "bt2020nc",
        ],
    )
    source_probe = probe_media(source)
    assert detect_hdr(source_probe)

    engine = FFmpegEngine()
    destination = tmp_path / "hdr_out.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), engine.last_result.message
    output = probe_media(engine.last_result.output_path)
    assert not detect_hdr(output)
    output_video = video_stream(output)
    assert output_video.get("pix_fmt") == "yuv420p"
    assert str(output_video.get("color_transfer", "")).lower() == "bt709"
    assert validate_output(engine.last_result.output_path)[0]


def test_resolution_is_downscaled_and_never_upscaled(tmp_path):
    large = make_media(tmp_path / "large.mp4", size="2560x1440", rate=25, duration=1)
    engine = FFmpegEngine()
    large_out = tmp_path / "large_out.mp4"
    assert engine.encode(str(large), str(large_out), "Fast (Low CPU)"), engine.last_result.message
    large_video = video_stream(probe_media(engine.last_result.output_path))
    assert (int(large_video["width"]), int(large_video["height"])) == (1920, 1080)

    small = make_media(tmp_path / "small.mp4", duration=1, preset="ultrafast")
    small_out = tmp_path / "small_out.mp4"
    assert engine.encode(str(small), str(small_out), "Fast (Low CPU)"), engine.last_result.message
    small_video = video_stream(probe_media(engine.last_result.output_path))
    assert int(small_video["width"]) <= 640 and int(small_video["height"]) <= 360


def test_720p60_is_reduced_to_30fps_for_hisense_spec(tmp_path):
    source = make_media(tmp_path / "720p60.mp4", size="1280x720", rate=60,
                        duration=1, profile="high")
    engine = FFmpegEngine()
    destination = tmp_path / "720p60_out.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), engine.last_result.message
    video = video_stream(probe_media(engine.last_result.output_path))
    rate = float(frame_rate(video["avg_frame_rate"]))
    assert abs(rate - 30.0) < 0.1, rate
    assert validate_output(engine.last_result.output_path)[0]


def test_rotated_phone_video_is_downscaled_upright(tmp_path):
    landscape = make_media(tmp_path / "landscape.mp4", size="1920x1080", rate=30,
                           duration=1, profile="high")
    rotated = tmp_path / "rotated.mp4"
    run_ffmpeg("-display_rotation", "90", "-i", landscape, "-c", "copy", rotated)
    source_video = video_stream(probe_media(rotated))
    assert source_video.get("side_data_list"), "rotation metadata was not written"

    engine = FFmpegEngine()
    destination = tmp_path / "rotated_out.mp4"
    assert engine.encode(str(rotated), str(destination), "Fast (Low CPU)"), engine.last_result.message
    output_video = video_stream(probe_media(engine.last_result.output_path))
    assert (int(output_video["width"]), int(output_video["height"])) == (608, 1080)
    assert not output_video.get("side_data_list")
    assert validate_output(engine.last_result.output_path)[0]


def test_1080p60_is_reduced_and_level_compliant(tmp_path):
    source = make_media(
        tmp_path / "hd60.mp4",
        size="1920x1080",
        rate=60,
        duration=1.2,
        profile="high",
    )
    assert float(frame_rate(video_stream(probe_media(source))["avg_frame_rate"])) > 50

    engine = FFmpegEngine()
    destination = tmp_path / "hd60_out.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), engine.last_result.message
    output = probe_media(engine.last_result.output_path)
    video = video_stream(output)
    observed = max(
        float(frame_rate(video["avg_frame_rate"])),
        float(frame_rate(video["r_frame_rate"])),
    )
    macroblocks = math.ceil(int(video["width"]) / 16) * math.ceil(int(video["height"]) / 16)
    level = int(video["level"])
    max_frame_size, max_mbps = H264_LEVEL_LIMITS[level]
    assert level <= 41
    assert observed <= 30.1 or math.isclose(observed, 30000 / 1001, rel_tol=1e-3)
    assert macroblocks <= max_frame_size
    assert observed * macroblocks <= max_mbps
    assert validate_output(engine.last_result.output_path)[0]


def test_compatible_source_is_lossless_remux(tmp_path):
    source = make_media(
        tmp_path / "source.mp4",
        duration=2,
        profile="high",
        level=41,
        preset="veryfast",
        movflags="+faststart",
    )
    source_video = stream_packets(source, "v:0")
    source_audio = stream_packets(source, "a:0")
    assert source_video and source_audio

    engine = FFmpegEngine()
    destination = tmp_path / "remuxed.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), engine.last_result.message
    assert engine.last_result.mode.startswith("Remux"), engine.last_result.mode
    output = engine.last_result.output_path
    assert stream_packets(output, "v:0") == source_video
    assert stream_packets(output, "a:0") == source_audio
    assert validate_output(output)[0]


def test_no_audio_source_gets_compatible_silent_audio(tmp_path):
    source = make_media(
        tmp_path / "silent.mp4",
        duration=1,
        audio=False,
        profile="high",
        level=41,
        preset="veryfast",
    )
    source_packets = stream_packets(source, "v:0")

    engine = FFmpegEngine()
    destination = tmp_path / "silent_out.mp4"
    assert engine.encode(source, str(destination), "Fast (Low CPU)"), engine.last_result.message
    assert "silent audio added" in engine.last_result.mode, engine.last_result.mode
    assert any("silent stereo AAC" in notice for notice in engine.last_result.notices)
    output = probe_media(engine.last_result.output_path)
    audio = audio_stream(output)
    assert audio["codec_name"] == "aac"
    assert audio.get("profile") == "LC"
    assert int(audio["channels"]) == 2
    assert int(audio["sample_rate"]) == 48000
    assert stream_packets(engine.last_result.output_path, "v:0") == source_packets
    assert validate_output(engine.last_result.output_path)[0]


def test_subtitle_and_extra_audio_removal_is_disclosed(tmp_path):
    base = make_media(tmp_path / "base.mp4", duration=1, profile="high", level=41)
    subtitle = tmp_path / "subtitle.srt"
    subtitle.write_text("1\n00:00:00,000 --> 00:00:00,800\nHello\n", encoding="utf-8")
    source = tmp_path / "multi.mkv"
    run_ffmpeg(
        "-i", base,
        "-f", "lavfi", "-i", "sine=frequency=660:duration=1",
        "-f", "srt", "-i", subtitle,
        "-map", "0:v:0", "-map", "0:a:0", "-map", "1:0", "-map", "2:0",
        "-c:v", "copy", "-c:a:0", "copy", "-c:a:1", "aac", "-c:s", "srt",
        "-shortest", source,
    )
    engine = FFmpegEngine()
    assert engine.encode(str(source), str(tmp_path / "multi_out.mp4"),
                         "Fast (Low CPU)"), engine.last_result.message
    assert any("Additional audio tracks" in notice for notice in engine.last_result.notices)
    assert any("Subtitle tracks were removed" in notice for notice in engine.last_result.notices)
    assert validate_output(engine.last_result.output_path)[0]


def _flash_time(path):
    result = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-an", "-sn",
         "-vf", "scale=16:9,format=gray", "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    )
    frame_size = 16 * 9
    frames = len(result.stdout) // frame_size
    means = [sum(result.stdout[i * frame_size:(i + 1) * frame_size]) / frame_size
             for i in range(frames)]
    index = max(range(frames), key=lambda i: means[i])
    fps = frame_rate(video_stream(probe_media(path))["avg_frame_rate"])
    return index / float(fps)


def _beep_time(path):
    result = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", "48000", "-f", "f32le", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    )
    count = len(result.stdout) // 4
    values = struct.unpack(f"<{count}f", result.stdout[: count * 4])
    for index in range(int(0.5 * 48000), count):
        if abs(values[index]) > 0.3:
            return index / 48000.0
    raise AssertionError("sync beep was not found")


def test_audio_video_sync_is_preserved(tmp_path):
    source = tmp_path / "sync.mp4"
    run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=black:s=640x360:r=25:d=3",
        "-f", "lavfi", "-i",
        "aevalsrc=exprs='if(between(t,1.0,1.08),0.9*sin(2*PI*1000*t),0.05*sin(2*PI*440*t))':s=48000:d=3",
        "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='eq(n,25)'",
        "-ac", "2", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", source,
    )
    input_flash = _flash_time(source)
    input_beep = _beep_time(source)
    engine = FFmpegEngine()
    destination = tmp_path / "sync_out.mp4"
    assert engine.encode(str(source), str(destination), "Fast (Low CPU)"), engine.last_result.message
    output = engine.last_result.output_path
    output_flash = _flash_time(output)
    output_beep = _beep_time(output)
    input_delta = input_beep - input_flash
    output_delta = output_beep - output_flash
    assert abs(output_delta - input_delta) <= 0.05, (
        f"A/V drift {abs(output_delta - input_delta) * 1000:.1f} ms"
    )


def test_validator_accepts_valid_output(tmp_path):
    good = make_media(tmp_path / "good.mp4", duration=1, profile="high",
                      level=41, preset="veryfast", movflags="+faststart")
    ok, message = validate_output(good)
    assert ok, message


def test_validator_rejects_non_high_profile(tmp_path):
    bad = make_media(tmp_path / "bad_profile.mp4", duration=1, preset="ultrafast",
                     movflags="+faststart")
    ok, message = validate_output(bad)
    assert not ok, message


def test_validator_rejects_missing_audio(tmp_path):
    bad = make_media(tmp_path / "bad_no_audio.mp4", duration=1, audio=False,
                     profile="high", level=41, movflags="+faststart")
    ok, message = validate_output(bad)
    assert not ok, message


def test_validator_rejects_wrong_audio_properties(tmp_path):
    good = make_media(tmp_path / "good.mp4", duration=1, profile="high",
                      level=41, movflags="+faststart")
    bad = tmp_path / "bad_audio.mp4"
    run_ffmpeg(
        "-i", good, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
        "-c:a", "aac", "-ac", "1", "-ar", "44100", "-b:a", "96k",
        "-movflags", "+faststart", bad,
    )
    ok, message = validate_output(str(bad))
    assert not ok, message


def test_validator_rejects_non_mp4_container(tmp_path):
    good = make_media(tmp_path / "good.mp4", duration=1, profile="high",
                      level=41, movflags="+faststart")
    bad = tmp_path / "bad_container.mkv"
    run_ffmpeg("-i", good, "-map", "0", "-c", "copy", bad)
    ok, message = validate_output(str(bad))
    assert not ok, message


def test_validator_rejects_missing_faststart(tmp_path):
    good = make_media(tmp_path / "good.mp4", duration=1, profile="high",
                      level=41, movflags="+faststart")
    bad = tmp_path / "no_faststart.mp4"
    run_ffmpeg("-i", good, "-map", "0", "-c", "copy", bad)
    ok, message = validate_output(str(bad))
    assert not ok, message


def test_validator_rejects_1080p60_level_violation(tmp_path):
    bad = make_media(tmp_path / "bad_1080p60.mp4", size="1920x1080", rate=60,
                     duration=1, profile="high", level=41, movflags="+faststart")
    ok, message = validate_output(str(bad))
    assert not ok, message


def test_validator_rejects_oversize_frame(tmp_path):
    bad = make_media(tmp_path / "bad_tall.mp4", size="1920x1088", rate=25,
                     duration=1, profile="high", level=41, movflags="+faststart")
    ok, message = validate_output(str(bad))
    assert not ok, message


def test_validator_accepts_measurable_aac_below_encoder_target(tmp_path):
    """Native AAC can undershoot 192k on simple/silent content; it is still valid TV audio."""
    good = make_media(tmp_path / "good.mp4", duration=1, profile="high",
                      level=41, movflags="+faststart")
    compatible = tmp_path / "lower_bitrate.mp4"
    run_ffmpeg(
        "-i", good, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
        "-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "96k",
        "-movflags", "+faststart", compatible,
    )
    ok, message = validate_output(str(compatible))
    assert ok, message


def test_validator_rejects_duration_mismatch(tmp_path):
    good = make_media(tmp_path / "good.mp4", duration=1, profile="high",
                      level=41, movflags="+faststart")
    ok, message = validate_output(good, expected_duration=8.0)
    assert not ok, message
