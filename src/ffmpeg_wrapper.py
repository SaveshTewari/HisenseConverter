"""
FFmpeg execution engine and progress parser.
Optimized for Acer i5-6200U, 4GB RAM, and mechanical HDD (2 threads max, 1 concurrent process).
"""
import subprocess
import re
import os

from src.compatibility import HISENSE_SPECS, PRESETS
from src.media_filters import build_filter_graph, detect_hdr
from src.reliability import logger


class FFmpegEngine:
    def __init__(self):
        self.process = None
        self._is_cancelled = False

    def probe(self, input_path):
        """Return stream metadata dict for an input file, or {} on failure."""
        try:
            cmd = [
                "ffprobe", "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", input_path,
            ]
            result = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, check=True,
            )
            import json
            return json.loads(result.stdout)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to probe {input_path}: {exc}")
            return {}

    def get_duration(self, input_path):
        """Get video duration in seconds using ffprobe."""
        try:
            cmd = [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", input_path,
            ]
            result = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, check=True,
            )
            return float(result.stdout.strip())
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to get duration for {input_path}: {exc}")
            return 0.0

    def build_command(self, input_path, output_path, preset_name, hdr=None,
                      deinterlace=False):
        """Build the FFmpeg argument list for a Hisense-compatible MP4."""
        preset_cfg = PRESETS.get(preset_name, PRESETS["Balanced (Recommended)"])

        if hdr is None:
            hdr = detect_hdr(self.probe(input_path))

        vf = build_filter_graph(
            detect_hdr_flag=hdr,
            scale_to_1080p=True,
            deinterlace=deinterlace,
        )

        return [
            "ffmpeg", "-hide_banner", "-nostdin", "-y",
            "-i", input_path,
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", HISENSE_SPECS["video_codec"],
            "-profile:v", HISENSE_SPECS["video_profile"],
            "-level", HISENSE_SPECS["video_level"],
            "-pix_fmt", HISENSE_SPECS["pixel_format"],
            "-crf", str(preset_cfg["crf"]),
            "-preset", preset_cfg["preset"],
            "-threads", "2",  # tuned for i5-6200U (2c/4t) + 4GB RAM
            "-vf", vf,
            "-c:a", HISENSE_SPECS["audio_codec"],
            "-b:a", HISENSE_SPECS["audio_bitrate"],
            "-ac", str(HISENSE_SPECS["audio_channels"]),
            "-ar", str(HISENSE_SPECS["audio_sample_rate"]),
            "-movflags", "+faststart",
            "-max_muxing_queue_size", "1024",
            output_path,
        ]

    def encode(self, input_path, output_path, preset_name="Balanced (Recommended)",
               progress_callback=None, hdr=None, deinterlace=False):
        self._is_cancelled = False
        duration = self.get_duration(input_path)
        cmd = self.build_command(input_path, output_path, preset_name, hdr, deinterlace)

        logger.info(f"Starting encoding: {' '.join(cmd)}")

        try:
            self.process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                universal_newlines=True, encoding="utf-8", errors="replace",
            )

            time_regex = re.compile(r"time=(\d{2}):(\d{2}):(\d{2}\.\d{2})")

            assert self.process.stdout is not None
            for line in self.process.stdout:
                if self._is_cancelled:
                    self.process.terminate()
                    break
                match = time_regex.search(line)
                if match and duration > 0:
                    h, m, s = map(float, match.groups())
                    current = h * 3600 + m * 60 + s
                    progress = min(1.0, current / duration)
                    if progress_callback:
                        progress_callback(progress, line.strip())

            rc = self.process.wait()

            if self._is_cancelled:
                logger.info("Encoding cancelled by user.")
                if os.path.exists(output_path):
                    os.remove(output_path)
                return False

            if rc == 0:
                logger.info(f"Encoding successful: {output_path}")
                return True

            logger.error(f"FFmpeg exited with code {rc}")
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Encoding exception: {exc}")
            return False
        finally:
            self.process = None

    def cancel(self):
        self._is_cancelled = True
        if self.process:
            try:
                self.process.terminate()
            except Exception:  # noqa: BLE001
                pass
