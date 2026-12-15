"""
Hisense 43A6000F TV compatibility specifications.

These are conservative software-encoding targets; they do not replace physical
playback testing on the television.
"""

HISENSE_SPECS = {
    "video_codec": "libx264",
    "video_profile": "high",
    "video_level": "4.1",
    "pixel_format": "yuv420p",
    "audio_codec": "aac",
    "audio_channels": 2,
    "audio_sample_rate": 48000,
    "audio_bitrate": "192k",
    "audio_bitrate_bps": 192000,
    "container": "mp4",
    "max_width": 1920,
    "max_height": 1080,
    "max_fps": 60,
}

# H.264 Annex A limits needed for the supported target levels:
# level -> (maximum frame size in macroblocks, maximum macroblocks per second).
H264_LEVEL_LIMITS = {
    10: (99, 1485),
    11: (396, 3000),
    12: (396, 6000),
    13: (396, 11880),
    20: (396, 11880),
    21: (792, 19800),
    22: (1620, 20250),
    30: (1620, 40500),
    31: (3600, 108000),
    32: (5120, 216000),
    40: (8192, 245760),
    41: (8192, 245760),
}

PRESETS = {
    "Balanced (Recommended)": {
        "crf": 23,
        "preset": "medium",
        "description": "Best balance of encoding speed and file size for an Intel i5-6200U."
    },
    "Fast (Low CPU)": {
        "crf": 25,
        "preset": "veryfast",
        "description": "Fastest encoding, minimal CPU usage on a mechanical HDD."
    },
    "High Quality": {
        "crf": 20,
        "preset": "slow",
        "description": "Higher visual quality, slower encoding time."
    }
}
