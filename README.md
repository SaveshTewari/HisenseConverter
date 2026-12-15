# HisenseConverter

A lightweight, fully offline desktop video converter aimed at the **Hisense 43A6000F**
television. It prepares a conservative H.264 High / AAC-LC MP4 playback profile,
validates the actual result, and only then publishes it.

No telemetry, analytics, cloud services or runtime network access are used.
Television playback itself has not been physically verified by the developer; the
format targets are documented in [docs/specifications.md](docs/specifications.md).

## Requirements

- Linux with Python 3.10+ and Tkinter
- `customtkinter` (the bundled venv has it; pure-Tk fallback is supported)
- `ffmpeg` and `ffprobe` on `PATH`, built with `libx264`, `aac`, and for HDR
  sources `zscale` and `tonemap`
- A graphical desktop session

Startup checks report missing FFmpeg capabilities before the first conversion.

## Setup (if the included venv is absent or must be recreated)

Run from the project directory. The environment tools are resolved through
`PATH`; no network access occurs at conversion time.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Optional test tools:
.venv/bin/python -m pip install -r requirements-dev.txt
```

## Launch

```bash
./launch.sh
```

The launcher works from any current working directory, from a project directory
whose path contains spaces, and through a symlink. It uses the project venv when
usable and otherwise falls back to `python3` with a clear startup check.

You can also run the application from the project root:

```bash
.venv/bin/python -m src.app
```

## What it does

- Converts selected files one at a time with a single FFmpeg process and two
  libx264 encoder threads.
- Keeps compatible H.264 High / AAC-LC MP4 streams as a **lossless remux** when
  possible, avoids upscaling, and only re-encodes what is necessary.
- Transcodes otherwise to H.264 High, Level <=4.1, yuv420p, AAC-LC stereo
  48 kHz, MP4 `+faststart` (audio target 192 kbit/s when re-encoded).
- Preserves display aspect ratio, including anamorphic sources, and preserves
  source frame rate where compatible. 1080p50/60 is reduced to a cadence-
  preserving standard rate because Level 4.1 cannot carry 1080p60.
- Handles HDR10/HLG sources by tone-mapping to SDR BT.709.
- Adds silent stereo AAC when a source has no audio.
- Validates the complete output with FFprobe plus a full decode: container,
  streams, profile, level, actual macroblock throughput, frame size, pixel
  format, audio properties, SDR signalling, duration, decodability and
  faststart placement.
- Writes to a temporary file in the destination folder and publishes atomically
  only after validation. Existing outputs and symlinks are never overwritten;
  collisions get numeric suffixes such as `_1`.
- Removes its own temporary file on failure, invalid output or cancellation.
- Stops the current conversion and drops pending jobs on **Cancel**; **Start**
  is refused while a batch is running.
- Removes subtitle streams and extra audio tracks by design and reports that in
  the conversion log.

## Known scope boundaries

- Physical playback on the 43A6000F has not been verified.
- Native AAC is an ABR encoder: its actual stream bitrate can be below the
  192 kbit/s target on silence or simple audio. AAC bitrate is therefore not
  used as a compatibility gate.
- Subtitle handling is removal, not muxing. Only the first audio track is kept.
- Source metadata is currently preserved. Check privacy before sharing output.

## Tests

```bash
.venv/bin/python -m pytest tests -v
```

See [docs/REMEDIATION.md](docs/REMEDIATION.md) for the audit-to-release record,
test totals and measured performance.
