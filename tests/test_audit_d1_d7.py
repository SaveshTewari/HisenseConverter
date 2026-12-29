"""Regression tests for audit defects D1–D7 (Hisense 43A6000F)."""
from __future__ import annotations

import ctypes
import errno
import os
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import HAVE_FFMPEG, make_media, probe_media, run_ffmpeg
from src import file_safety
from src.compatibility import HISENSE_SPECS, PRESETS
from src.ffmpeg_wrapper import FFmpegEngine
from src.media_filters import build_filter_graph, detect_hdr
from src.validator import _duration_tolerance, validate_output


def _video_stream(data: dict) -> dict:
    return next(s for s in data["streams"] if s.get("codec_type") == "video")


# --------------------------------------------------------------------------- D1
@pytest.mark.parametrize("rename_errno", [errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP])
@pytest.mark.parametrize("link_errno", [errno.EPERM, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)])
def test_d1_fat32_exfat_publish_fallback_and_collision_safety(
    tmp_path, monkeypatch, rename_errno, link_errno
):
    """FAT32/exFAT lacks renameat2(NOREPLACE) and hardlinks; fallback must publish safely."""
    def fake_renameat2(*_args):
        ctypes.set_errno(rename_errno)
        return -1

    def fake_link(_src, _dst):
        raise OSError(link_errno, os.strerror(link_errno))

    monkeypatch.setattr(file_safety, "_RENAMEAT2", fake_renameat2)
    monkeypatch.setattr(file_safety.os, "link", fake_link)

    # 1. Fresh destination succeeds via safe os.replace fallback.
    temp1 = tmp_path / ".hc-one.part.mp4"
    temp1.write_bytes(b"video-one")
    dest = tmp_path / "movie.mp4"
    published = file_safety.publish_no_replace(str(temp1), str(dest))
    assert Path(published) == dest
    assert dest.read_bytes() == b"video-one"
    assert not temp1.exists()

    # 2. Existing destination must NOT be overwritten; collision suffix is used.
    temp2 = tmp_path / ".hc-two.part.mp4"
    temp2.write_bytes(b"video-two")
    published2 = file_safety.publish_no_replace(str(temp2), str(dest))
    assert Path(published2) == tmp_path / "movie_1.mp4"
    assert dest.read_bytes() == b"video-one"
    assert Path(published2).read_bytes() == b"video-two"
    assert not temp2.exists()

    # 3. Dangling symlink at destination must NOT be overwritten/followed.
    dangling = tmp_path / "movie_2.mp4"
    dangling.symlink_to(tmp_path / "nonexistent_target.mp4")
    temp3 = tmp_path / ".hc-three.part.mp4"
    temp3.write_bytes(b"video-three")
    published3 = file_safety.publish_no_replace(str(temp3), str(dangling))
    assert Path(published3) == tmp_path / "movie_2_1.mp4"
    assert dangling.is_symlink()
    assert not (tmp_path / "nonexistent_target.mp4").exists()


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d1_encode_end_to_end_on_simulated_fat32(tmp_path, monkeypatch):
    def fake_renameat2(*_args):
        ctypes.set_errno(errno.EINVAL)
        return -1

    def fake_link(_src, _dst):
        raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))

    monkeypatch.setattr(file_safety, "_RENAMEAT2", fake_renameat2)
    monkeypatch.setattr(file_safety.os, "link", fake_link)

    source = make_media(tmp_path / "src.mp4", size="320x180", duration=1, profile="high", level=41)
    dest = tmp_path / "out.mp4"
    engine = FFmpegEngine()
    assert engine.encode(source, str(dest), "Fast (Low CPU)"), engine.last_result.message
    assert Path(engine.last_result.output_path) == dest
    assert dest.is_file() and dest.stat().st_size > 0


# --------------------------------------------------------------------------- D2
@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
@pytest.mark.parametrize("rate", ["24000/1001", "24"])
def test_d2_23976_and_24fps_mkv_aac_transcode_succeeds(tmp_path, rate):
    """23.976/24 fps MKV+AAC must not abort with Non-monotonic DTS."""
    mkv = tmp_path / f"clip_{rate.replace('/', '_')}.mkv"
    run_ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={rate}:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ac", "2", "-ar", "48000", "-shortest", mkv,
    )
    engine = FFmpegEngine()
    probe_data = engine._probe_checked(str(mkv))
    plan = engine._build_plan(
        str(mkv), probe_data, "Fast (Low CPU)", None, False, engine._duration_from_probe(probe_data)
    )
    cmd = engine._build_plan_command(str(mkv), str(tmp_path / "tmp.mp4"), plan)
    assert "-xerror" not in cmd
    fps_mode_idx = cmd.index("-fps_mode")
    assert cmd[fps_mode_idx + 1] == "cfr"

    dest = tmp_path / "out.mp4"
    assert engine.encode(str(mkv), str(dest), "Fast (Low CPU)"), engine.last_result.message
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


# --------------------------------------------------------------------------- D3
def test_d3_duration_tolerance_uses_realistic_bounds():
    """Duration tolerance must be at least 1.0s and scale to 2% for long media."""
    assert _duration_tolerance(2.0) >= 1.0
    assert _duration_tolerance(120.0) >= 2.4


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d3_avi_container_passes_validation(tmp_path):
    avi = tmp_path / "sample.avi"
    run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "mpeg4", "-c:a", "libmp3lame", "-ac", "2", "-ar", "44100",
        "-shortest", avi,
    )
    engine = FFmpegEngine()
    assert engine.encode(str(avi), str(tmp_path / "avi_out.mp4"), "Fast (Low CPU)"), (
        engine.last_result.message
    )
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d3_edit_list_mp4_passes_validation(tmp_path):
    base = tmp_path / "base.mp4"
    run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ac", "2", "-ar", "48000", "-shortest", base,
    )
    elst = tmp_path / "elst.mp4"
    run_ffmpeg("-ss", "0.4", "-i", base, "-c", "copy", "-use_editlist", "1", elst)
    engine = FFmpegEngine()
    assert engine.encode(str(elst), str(tmp_path / "elst_out.mp4"), "Fast (Low CPU)"), (
        engine.last_result.message
    )
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d3_mpegts_container_passes_validation(tmp_path):
    ts = tmp_path / "broadcast.ts"
    run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=2",
        "-f", "lavfi", "-itsoffset", "0.3", "-i", "sine=frequency=440:duration=2",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ac", "2", "-ar", "48000", "-mpegts_copyts", "1", "-shortest", ts,
    )
    engine = FFmpegEngine()
    assert engine.encode(str(ts), str(tmp_path / "ts_out.mp4"), "Fast (Low CPU)"), (
        engine.last_result.message
    )
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


# --------------------------------------------------------------------------- D4
@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d4_timecode_tag_does_not_create_tmcd_stream(tmp_path):
    src = tmp_path / "camera.mov"
    run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-c:v", "libx264", "-profile:v", "high", "-level", "41",
        "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ac", "2", "-ar", "48000",
        "-timecode", "01:00:00:00", "-shortest", src,
    )
    engine = FFmpegEngine()
    probe_data = engine._probe_checked(str(src))
    plan = engine._build_plan(
        str(src), probe_data, "Fast (Low CPU)", None, False, engine._duration_from_probe(probe_data)
    )
    cmd = engine._build_plan_command(str(src), str(tmp_path / "tmp.mp4"), plan)
    assert "-dn" in cmd
    assert "-write_tmcd" in cmd and cmd[cmd.index("-write_tmcd") + 1] == "0"

    dest = tmp_path / "out.mp4"
    assert engine.encode(str(src), str(dest), "Fast (Low CPU)"), engine.last_result.message
    streams = probe_media(engine.last_result.output_path)["streams"]
    assert [s["codec_type"] for s in streams] == ["video", "audio"]
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


# --------------------------------------------------------------------------- D5
@pytest.mark.parametrize(
    ("transfer", "expected_tin"),
    [
        ("smpte2084", "tin=smpte2084"),
        ("arib-std-b67", "tin=arib-std-b67"),
    ],
)
def test_d5_filter_graph_includes_explicit_input_color_fallbacks(transfer, expected_tin):
    vf = build_filter_graph(detect_hdr_flag=True, color_transfer=transfer)
    assert "pin=bt2020" in vf
    assert "min=bt2020nc" in vf
    assert expected_tin in vf


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
@pytest.mark.parametrize("transfer", ["smpte2084", "arib-std-b67"])
def test_d5_hdr_missing_color_matrix_tonemaps_to_sdr_bt709(tmp_path, transfer):
    src = tmp_path / f"hdr_{transfer}_nomatrix.mp4"
    run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
        "-color_primaries", "bt2020", "-color_trc", transfer,
        "-c:a", "aac", "-ac", "2", "-ar", "48000", "-shortest", src,
    )
    assert detect_hdr(probe_media(src))

    engine = FFmpegEngine()
    dest = tmp_path / f"out_{transfer}.mp4"
    assert engine.encode(str(src), str(dest), "Fast (Low CPU)"), engine.last_result.message
    out_probe = probe_media(engine.last_result.output_path)
    assert not detect_hdr(out_probe)
    video = _video_stream(out_probe)
    assert video["pix_fmt"] == "yuv420p"
    assert str(video.get("color_transfer", "")).lower() == "bt709"
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


# --------------------------------------------------------------------------- D6
@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d6_max_fps_30_enforced_across_copy_transcode_and_validator(tmp_path):
    assert HISENSE_SPECS["max_fps"] == 30

    src = make_media(
        tmp_path / "720p60.mp4",
        size="1280x720",
        rate=60,
        duration=1,
        profile="high",
        level=41,
        movflags="+faststart",
    )
    valid, msg = validate_output(src)
    assert not valid, "60fps output must be rejected by validator under <=30fps spec"
    assert "30 fps" in msg or "frame-rate" in msg.lower()

    engine = FFmpegEngine()
    dest = tmp_path / "720p_out.mp4"
    assert engine.encode(src, str(dest), "Fast (Low CPU)"), engine.last_result.message
    assert not engine.last_result.mode.startswith("Remux"), engine.last_result.mode
    out_video = _video_stream(probe_media(engine.last_result.output_path))
    rate = float(Fraction(str(out_video["avg_frame_rate"])))
    assert rate <= 30.0 + 1e-6, rate
    ok, msg = validate_output(engine.last_result.output_path)
    assert ok, msg


# --------------------------------------------------------------------------- D7
@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
def test_d7_copy_rejected_h264_respects_user_selected_preset(tmp_path):
    """Copy-rejected H.264 must use the user's selected preset, not forced High Quality."""
    src = make_media(
        tmp_path / "high_refs.mp4",
        size="1920x1080",
        duration=0.6,
        profile="high",
        level=41,
        preset="fast",
        movflags="+faststart",
        video_args=["-refs", "8"],
    )
    engine = FFmpegEngine()
    probe_data = engine._probe_checked(src)
    plan = engine._build_plan(
        src, probe_data, "Fast (Low CPU)", None, False, engine._duration_from_probe(probe_data)
    )
    assert plan["video_copy"] is False
    assert plan["preset"] == PRESETS["Fast (Low CPU)"]

    cmd = engine._build_plan_command(src, str(tmp_path / "tmp.mp4"), plan)
    assert cmd[cmd.index("-preset") + 1] == "veryfast"
    assert cmd[cmd.index("-crf") + 1] == str(PRESETS["Fast (Low CPU)"]["crf"])
