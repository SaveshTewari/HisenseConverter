"""
Hisense 43A6000F TV Compatibility Specifications.
Defines codecs, profiles, levels, and parameters for playback on Hisense TV.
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
    "container": "mp4",
    "max_width": 1920,
    "max_height": 1080,
}

PRESETS = {
    "Balanced (Recommended)": {
        "crf": 23,
        "preset": "medium",
        "description": "Best balance of encoding speed and file size for Acer i5-6200U."
    },
    "Fast (Low CPU)": {
        "crf": 25,
        "preset": "veryfast",
        "description": "Fastest encoding, minimal CPU usage on mechanical HDD."
    },
    "High Quality": {
        "crf": 20,
        "preset": "slow",
        "description": "Higher visual quality, slower encoding time."
    }
}
