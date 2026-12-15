# User Guide

## Overview

HisenseConverter prepares video files for playback on the Hisense 43A6000F TV. It applies a conservative, device-safe encoding profile and validates every output with FFprobe.

## Step-by-step

1. **Add files.** Click *Select Videos* and choose one or more videos. If the optional `tkdnd` Tcl extension is installed, you can drag files straight onto the application window; otherwise the file picker is used.
2. **Output folder.** Defaults to `~/Videos/Hisense`. Change it with *Output Folder*.
3. **Preset:**
   - *Fast (Low CPU)* — CRF 25, `veryfast`. Best for the Acer i5-6200U / 4 GB RAM / HDD.
   - *Balanced (Recommended)* — CRF 23, `medium`. Good speed/quality balance.
   - *High Quality* — CRF 20, `slow`. Slower, higher visual fidelity.
4. **Start Conversion.** Jobs run **one at a time** with **two encoder threads** to avoid saturating the mechanical HDD and limited RAM.
5. **Monitor.** The progress bar tracks the current file; the log shows FFmpeg progress and completion/validation status.
6. **Cancel / Clear.** *Cancel* terminates the current encode and removes its partial output. *Clear Queue* empties the selection.

## Automatic processing

- Resolution is down-scaled only when above 1920x1080, with aspect ratio preserved and even dimensions enforced.
- HDR10 / HLG sources (PQ or BT.2020 transfer) are tone-mapped to SDR BT.709 with `zscale` + `tonemap=hable`.
- Audio is converted to stereo AAC-LC at 48 kHz / 192 kbit/s.
- Outputs are written with `+faststart` for immediate USB playback.

## Troubleshooting

- **"ffmpeg not found"** — install FFmpeg and ensure `ffmpeg`/`ffprobe` are on `PATH`.
- **Validation failed** — the log shows the exact mismatch; re-run with a different preset or source.
- **Slow conversion on HDD** — use *Fast (Low CPU)*; keep other disk-heavy applications closed.
- **No drag-and-drop** — install `tkdnd`; the file picker always works regardless.

## Limitations

- Physical playback on the television is verified by the user; the application only verifies the file specification via FFprobe.
- Deinterlacing is available in the engine but is disabled by default in the GUI to avoid unnecessary processing.
- No network features by design; everything runs locally.
