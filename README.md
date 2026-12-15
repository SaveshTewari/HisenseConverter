# HisenseConverter

A simple, reliable, fully offline video converter dedicated to the **Hisense 43A6000F** television.

It converts common video files into a format the TV plays natively: **MP4 container, H.264 High Profile (Level 4.1), yuv420p video, and AAC-LC stereo audio**. No recurring costs, no cloud services, no telemetry.

## Requirements

- Python 3.10+
- `ffmpeg` and `ffprobe` available on `PATH`
- A display for the GUI (Tkinter)

## Setup (one time, offline after install)

```bash
cd /home/oc-review/Projects/HisenseConverter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Launch

```bash
./launch.sh
```

Or directly:

```bash
.venv/bin/python -m src.app
```

## Usage

1. Click **Select Videos** (or drag files onto the window when `tkdnd` is installed).
2. Optionally choose an **Output Folder** (default: `~/Videos/Hisense`).
3. Pick an encoding **Preset** — *Balanced (Recommended)*, *Fast (Low CPU)*, or *High Quality*.
4. Click **Start Conversion**. Progress and per-file status appear in the log.
5. **Cancel** stops the active encode; **Clear Queue** resets the selection.

Output files are written as `<name>_hisense.mp4` and automatically verified with FFprobe against the Hisense specification before being marked completed.

## Tests

```bash
.venv/bin/python -m pytest tests -v
```

## Documentation

- `docs/user_guide.md` — usage and troubleshooting
- `docs/specifications.md` — Hisense compatibility targets
- `docs/PROGRESS.md` — development milestones and verification record

## Scope

Dedicated Hisense video conversion only. No unnecessary features, no network access, no paid dependencies. Physical television playback verification is performed by the user.
