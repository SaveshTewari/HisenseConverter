"""
Advanced media processing filters for HisenseConverter.
Handles HDR-to-SDR tone mapping, scaling, deinterlacing, and frame rate handling.
"""
from __future__ import annotations


def detect_hdr(probe_data: dict) -> bool:
    """Detect HDR10 / HDR10+ / Dolby Vision sources from an ffprobe dict."""
    for stream in probe_data.get("streams", []):
        if stream.get("codec_type") != "video":
            continue
        transfer = str(stream.get("color_transfer", "") or "").lower()
        primaries = str(stream.get("color_primaries", "") or "").lower()
        if "smpte2084" in transfer or "arib-std-b67" in transfer:
            return True
        if "bt2020" in primaries and transfer:
            return True
        side_data = stream.get("side_data_list", []) or []
        if isinstance(side_data, str):
            side_text = side_data.lower()
        else:
            side_text = " ".join(str(item).lower() for item in side_data)
        if "hdr" in side_text or "dolby vision" in side_text:
            return True
    return False


def get_rotation(stream: dict) -> int:
    """Return the display-matrix rotation in degrees, when ffprobe provides it."""
    try:
        for side_data in stream.get("side_data_list", []) or []:
            if isinstance(side_data, dict) and "rotation" in side_data:
                return int(round(float(side_data["rotation"])))
    except (TypeError, ValueError):
        pass
    try:
        tags = stream.get("tags", {}) or {}
        if "rotate" in tags:
            return int(round(float(tags["rotate"])))
    except (TypeError, ValueError):
        pass
    return 0


def display_dimensions(stream: dict) -> tuple[int, int]:
    """Return coded dimensions after applying metadata rotation."""
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if abs(get_rotation(stream)) % 180 == 90:
        width, height = height, width
    return width, height


def fit_output_dimensions(width: int, height: int, max_width: int = 1920, max_height: int = 1080) -> tuple[int, int]:
    """Estimate the even, aspect-preserving coded size the scale filter will use."""
    if width <= 0 or height <= 0:
        return 0, 0
    scale = min(1.0, max_width / width, max_height / height)
    out_width = max(2, int(round(width * scale)))
    out_height = max(2, int(round(height * scale)))
    out_width -= out_width % 2
    out_height -= out_height % 2
    return max(2, out_width), max(2, out_height)


def build_filter_graph(detect_hdr_flag: bool = False, scale_to_1080p: bool = True,
                       deinterlace: bool = False, fps=0,
                       color_transfer: str | None = None) -> str:
    """Build a comma-separated FFmpeg video filter chain.

    The display aspect ratio is deliberately preserved.  In particular, no
    unconditional ``setsar=1`` is applied, so anamorphic sources (for example
    720x576 with 16:15 SAR) keep their correct display geometry.
    """
    filters = []

    if deinterlace:
        filters.append("yadif=mode=0:parity=-1:deint=interlaced")

    if scale_to_1080p:
        # Down-scale only when source exceeds the target box, preserve the
        # display aspect ratio and guarantee even dimensions for yuv420p.
        filters.append("scale=w='min(iw,1920)':h='min(ih,1080)':"
                       "force_original_aspect_ratio=decrease:"
                       "force_divisible_by=2:flags=lanczos")

    if fps and float(fps) > 0:
        filters.append(f"fps={fps}")

    if detect_hdr_flag:
        # HDR (PQ or HLG / BT.2020) -> SDR BT.709 using zscale + tonemap.
        # Provide explicit input color fallbacks (pin/tin/min) so HDR sources
        # missing color-matrix tags still convert cleanly in zimg/zscale.
        transfer = str(color_transfer or "").lower()
        tin = "arib-std-b67" if ("arib-std-b67" in transfer or "hlg" in transfer) else "smpte2084"
        filters.append(
            f"zscale=pin=bt2020:tin={tin}:min=bt2020nc:t=linear:npl=100,"
            "format=gbrpf32le,zscale=pin=bt2020:p=bt709,"
            "tonemap=tonemap=hable:desat=0.0,zscale=t=bt709:m=bt709:r=tv,"
            "format=yuv420p"
        )
    else:
        filters.append("format=yuv420p")

    return ",".join(filters)
