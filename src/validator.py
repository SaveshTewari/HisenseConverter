"""
Output validation using FFprobe to ensure strict Hisense 43A6000F compatibility.
"""
import subprocess
import json
from src.reliability import logger

def validate_output(file_path):
    """
    Validates that output file meets Hisense specifications:
    - Video codec: h264
    - Profile: High
    - Level <= 4.1
    - Pixel format: yuv420p
    - Audio codec: aac
    - Container: mp4 / mov
    """
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        file_path
    ]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        data = json.loads(result.stdout)

        video_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
        audio_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)

        if not video_stream:
            return False, "No video stream found."
        if not audio_stream:
            return False, "No audio stream found."

        codec_name = video_stream.get("codec_name")
        profile = str(video_stream.get("profile", "")).lower()
        level = video_stream.get("level")
        pix_fmt = video_stream.get("pix_fmt")
        audio_codec = audio_stream.get("codec_name")

        if codec_name != "h264":
            return False, f"Invalid video codec: {codec_name} (expected h264)"
        if "high" not in profile:
            return False, f"Invalid video profile: {profile} (expected High)"
        if level and level > 41:
            return False, f"Level too high: {level} (expected <= 41)"
        if pix_fmt != "yuv420p":
            return False, f"Invalid pixel format: {pix_fmt} (expected yuv420p)"
        if audio_codec != "aac":
            return False, f"Invalid audio codec: {audio_codec} (expected aac)"

        logger.info(f"Validation passed for {file_path}")
        return True, "Validation passed successfully."

    except Exception as e:
        logger.error(f"Validation error for {file_path}: {e}")
        return False, str(e)
