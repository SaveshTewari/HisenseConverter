"""Check H.264 High Profile level limits against headers and observed packets."""
from __future__ import annotations

import heapq
import math
import os
import re
from fractions import Fraction

from src.compatibility import H264_LEVEL_LIMITS, HISENSE_SPECS
from src.process_runner import Cancellation, ProcessCancelled, ProcessError, run_ffmpeg


# Annex A tables A-1 and A-4. Values are DPB macroblocks, base bitrate (kb/s),
# base CPB size (kbits), minimum compression ratio and macroblocks per slice.
_LEVEL_DETAILS = {
    10: (396, 64, 175, 2, 0),
    11: (900, 192, 500, 2, 0),
    12: (2376, 384, 1000, 2, 0),
    13: (2376, 768, 2000, 2, 0),
    20: (2376, 2000, 2000, 2, 0),
    21: (4752, 4000, 4000, 2, 0),
    22: (8100, 4000, 4000, 2, 0),
    30: (8100, 10000, 10000, 2, 22),
    31: (18000, 14000, 14000, 4, 60),
    32: (20480, 20000, 20000, 4, 60),
    40: (32768, 20000, 25000, 4, 60),
    41: (32768, 50000, 62500, 2, 24),
}
_HIGH_VCL_FACTOR = 1250
_HIGH_NAL_FACTOR = 1500
_MAX_DPB_FRAMES = 16
_MIN_FRAME_PERIOD = 1 / 172


def max_dpb_frames(level: int, macroblocks: int) -> int:
    return min(_MAX_DPB_FRAMES, _LEVEL_DETAILS[level][0] // macroblocks)


def level_41_vbv_args() -> list[str]:
    _, bitrate, buffer_size, _, _ = _LEVEL_DETAILS[41]
    return ["-maxrate", str(bitrate * _HIGH_VCL_FACTOR),
            "-bufsize", str(buffer_size * _HIGH_VCL_FACTOR), "-x264-params", "nal-hrd=vbr"]


class _HeaderCheck:
    def __init__(self, level: int):
        self.level = level
        self.fields: dict[str, int] = {}
        self.in_sps = False
        self.hrd_factor = _HIGH_NAL_FACTOR
        self.hrd_rate_ok: dict[int, bool] = {}
        self.hrd_buffer_ok: dict[int, bool] = {}
        self.macroblocks = 0
        self.packet_slices = 0
        self.packet_starts = 0
        self.max_slices = 0
        self.access_units = 0
        self.error = None

    def _finish_hrd(self) -> None:
        if self.hrd_rate_ok or self.hrd_buffer_ok:
            if not any(ok and self.hrd_buffer_ok.get(index) for index, ok in self.hrd_rate_ok.items()):
                self.error = self.error or "H.264 signalled bitrate or coded picture buffer exceeds the level."
            self.hrd_rate_ok.clear()
            self.hrd_buffer_ok.clear()

    def _finish_sps(self) -> None:
        if not self.in_sps:
            return
        self.in_sps = False
        self._finish_hrd()
        f = self.fields
        if (f.get("profile_idc") != 100 or f.get("level_idc") != self.level
                or f.get("chroma_format_idc") != 1 or f.get("bit_depth_luma_minus8") != 0
                or f.get("bit_depth_chroma_minus8") != 0 or f.get("frame_mbs_only_flag") != 1):
            self.error = self.error or "H.264 sequence is outside the supported progressive High profile."
            return
        width = f.get("pic_width_in_mbs_minus1", -1) + 1
        height = f.get("pic_height_in_map_units_minus1", -1) + 1
        macroblocks = width * height
        max_frame_size, _ = H264_LEVEL_LIMITS[self.level]
        if (not 0 < macroblocks <= max_frame_size or max(width, height) ** 2 > 8 * max_frame_size
                or self.macroblocks not in (0, macroblocks)):
            self.error = self.error or "H.264 coded dimensions exceed the level or change midstream."
            return
        self.macroblocks = macroblocks
        capacity = max_dpb_frames(self.level, macroblocks)
        buffering = f.get("max_dec_frame_buffering", capacity + 1)
        if not 0 <= max(f.get("max_num_ref_frames", capacity + 1),
                         f.get("max_num_reorder_frames", capacity + 1)) <= buffering <= capacity:
            self.error = self.error or f"H.264 decoder buffer exceeds the level limit of {capacity} frames or is unspecified."
        if self.level >= 30 and f.get("direct_8x8_inference_flag") != 1:
            self.error = self.error or "H.264 direct 8x8 inference is required at this level."

    def _finish_packet(self) -> None:
        if self.packet_slices:
            if self.packet_starts != 1:
                self.error = self.error or "H.264 access units cannot be verified."
            self.max_slices = max(self.max_slices, self.packet_slices)
            self.access_units += 1
        self.packet_slices = 0
        self.packet_starts = 0

    def observe(self, line: str) -> bool:
        if not line.startswith("[trace_headers ") or "] [info] " not in line:
            return any(f"[{level}]" in line for level in ("error", "fatal", "panic"))
        message = line.split("] [info] ", 1)[1]
        if message == "Sequence Parameter Set":
            self._finish_sps()
            self.in_sps = True
            self.fields.clear()
            self.hrd_factor = _HIGH_NAL_FACTOR
        elif message == "Picture Parameter Set":
            self._finish_sps()
        elif message.startswith("Packet:"):
            self._finish_sps()
            self._finish_packet()
        elif message == "Slice Header":
            self._finish_sps()
            self.packet_slices += 1
        elif self.in_sps or "first_mb_in_slice" in message:
            field = re.fullmatch(r"\d+\s+(\w+)(?:\[(\d+)\])?\s+[01]+\s+= (\d+)", message)
            if field is not None:
                name, index, value = field.groups()
                value = int(value)
                if self.in_sps:
                    self._sps_field(name, index, value)
                elif name == "first_mb_in_slice" and value == 0:
                    self.packet_starts += 1
        else:
            self._finish_sps()
        return False

    def _sps_field(self, name: str, index: str | None, value: int) -> None:
        if name == "vcl_hrd_parameters_present_flag":
            self._finish_hrd()
            self.hrd_factor = _HIGH_VCL_FACTOR
        if index is None:
            self.fields[name] = value
        elif name == "bit_rate_value_minus1":
            limit = _LEVEL_DETAILS[self.level][1] * self.hrd_factor
            self.hrd_rate_ok[int(index)] = (value + 1) << (6 + self.fields["bit_rate_scale"]) <= limit
        elif name == "cpb_size_value_minus1":
            limit = _LEVEL_DETAILS[self.level][2] * self.hrd_factor
            self.hrd_buffer_ok[int(index)] = (value + 1) << (4 + self.fields["cpb_size_scale"]) <= limit

    def finish(self) -> None:
        self._finish_sps()
        self._finish_packet()


class _PacketCheck:
    def __init__(self, level: int):
        _, bitrate, buffer_size, self.min_compression, _ = _LEVEL_DETAILS[level]
        self.macroblocks_per_second = H264_LEVEL_LIMITS[level][1]
        self.rate = bitrate * _HIGH_NAL_FACTOR
        self.capacity = buffer_size * _HIGH_NAL_FACTOR
        self.occupancy = 0.0
        self.time_base = 0.0
        self.last_dts = None
        self.last_pts = None
        self.presentation_queue: list[int] = []
        self.first_size = 0
        self.count = 0
        self.shortest_interval = math.inf
        self.error = None

    def observe(self, line: str) -> bool:
        if line.startswith("#tb 0:"):
            self.time_base = float(Fraction(line.split(":", 1)[1].strip()))
        if not line.startswith("0,"):
            return False
        _, dts, pts, _, size, _ = line.split(",", 5)
        try:
            dts, pts, size = int(dts), int(pts), int(size)
        except ValueError:
            self.error = "H.264 packet timing could not be verified."
            return True
        heapq.heappush(self.presentation_queue, pts)
        if len(self.presentation_queue) > _MAX_DPB_FRAMES:
            self._observe_pts(heapq.heappop(self.presentation_queue))
        if self.last_dts is None:
            self.first_size = size
            self.occupancy = size * 8
        else:
            delta = (dts - self.last_dts) * self.time_base
            # Allow one container tick for rounding (for example Matroska's ms timestamps).
            interval = delta + self.time_base
            self.shortest_interval = min(self.shortest_interval, interval)
            self.occupancy = max(0.0, self.occupancy - delta * self.rate) + size * 8
            if delta <= 0:
                self.error = "H.264 packet decode timestamps are not strictly increasing."
            elif size > 384 * self.macroblocks_per_second * interval / self.min_compression:
                self.error = self.error or "H.264 access unit exceeds the level compression bound."
        if self.occupancy > self.capacity:
            self.error = self.error or "H.264 packet bitrate exceeds the level coded picture buffer."
        self.last_dts = dts
        self.count += 1
        return True

    def _observe_pts(self, pts: int) -> None:
        if self.last_pts is not None:
            if pts <= self.last_pts:
                self.error = self.error or "H.264 packet presentation order could not be verified."
            interval = (pts - self.last_pts + 1) * self.time_base
            self.shortest_interval = min(self.shortest_interval, interval)
        self.last_pts = pts

    def finish(self) -> None:
        while self.presentation_queue:
            self._observe_pts(heapq.heappop(self.presentation_queue))


def inspect_h264_level(
    path: str, video: dict, *, ffmpeg: str, cancel: Cancellation | None, stall_timeout: float,
) -> str | None:
    """Return the reason compatibility could not be established, or None on success."""
    level = int(video.get("level") or 0)
    if level not in _LEVEL_DETAILS:
        return "H.264 stream has no supported level."
    headers = _HeaderCheck(level)
    packets = _PacketCheck(level)
    mapping = f"0:{video['index']}"
    command = [
        ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "repeat+level+info",
        "-xerror", "-copyts", "-protocol_whitelist", "file,crypto,data", "-i", path,
        "-map", mapping, "-c:v", "copy", "-copytb", "1", "-f", "framecrc", "pipe:1",
        "-map", mapping, "-c:v", "copy", "-bsf:v", "filter_units=pass_types=1-5|7|8,trace_headers",
        "-y", "-f", "framecrc", os.devnull,
    ]
    try:
        code, errors = run_ffmpeg(
            command, cancel=cancel, stall_timeout=stall_timeout,
            stdout_observer=packets.observe, stderr_observer=headers.observe,
        )
    except ProcessCancelled:
        raise
    except ProcessError as exc:
        return f"H.264 bitstream inspection failed: {exc}"
    headers.finish()
    packets.finish()
    if code or errors:
        return f"H.264 bitstream inspection failed: {errors[-500:] or f'FFmpeg exit code {code}'}"
    if headers.error or packets.error:
        return headers.error or packets.error
    if not headers.macroblocks or not packets.count or packets.count != headers.access_units:
        return "H.264 sequence headers or access units could not be verified."

    _, max_mbps = H264_LEVEL_LIMITS[level]
    min_interval = max(headers.macroblocks / max_mbps, 1 / HISENSE_SPECS["max_fps"])
    if packets.shortest_interval + 1e-9 < min_interval:
        return "H.264 packet cadence exceeds the level throughput or frame-rate limit."
    _, _, _, min_compression, slice_rate = _LEVEL_DETAILS[level]
    first_unit_bound = 384 * max(headers.macroblocks, max_mbps * _MIN_FRAME_PERIOD) / min_compression
    if packets.first_size > first_unit_bound:
        return "Initial H.264 access unit exceeds the level compression bound."
    if slice_rate and headers.max_slices > max_mbps * packets.shortest_interval / slice_rate:
        return "H.264 slice rate exceeds the level limit."
    return None
