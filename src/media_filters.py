"""
Advanced media processing filters for HisenseConverter.
Handles HDR-to-SDR tone mapping, scaling, deinterlacing, and frame rate handling.
"""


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
        side = str(stream.get("side_data_list", "") or "").lower()
        if "hdr" in side or "dolby vision" in side:
            return True
    return False


def build_filter_graph(detect_hdr_flag: bool = False, scale_to_1080p: bool = True,
                       deinterlace: bool = False, fps: int = 0) -> str:
    """Build a comma-separated FFmpeg video filter chain."""
    filters = []

    if deinterlace:
        filters.append("yadif=mode=0:parity=-1:deint=interlaced")

    if scale_to_1080p:
        # Down-scale only when source exceeds 1920x1080, preserve aspect ratio,
        # pad to even dimensions required by yuv420p.
        filters.append("scale=w='min(iw,1920)':h='min(ih,1080)':"
                       "force_original_aspect_ratio=decrease:flags=lanczos")
        # Normalise to even dimensions required by yuv420p (no padding to
        # 1920x1080, which would waste disk/CPU on small sources).
        filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1")

    if fps and fps > 0:
        filters.append(f"fps={fps}")

    if detect_hdr_flag:
        # HDR10 (PQ / BT.2020) -> SDR BT.709 using zscale + tonemap (libplacebo
        # not required; zscale is available in this ffmpeg build).
        filters.append(
            "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
            "tonemap=tonemap=hable:desat=0.0,zscale=t=bt709:m=bt709:r=tv,"
            "format=yuv420p"
        )
    else:
        filters.append("format=yuv420p")

    return ",".join(filters)
