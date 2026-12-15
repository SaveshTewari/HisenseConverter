# User Guide

## Overview

HisenseConverter prepares video files for playback on the Hisense 43A6000F TV.
It targets a conservative H.264 High / AAC-LC MP4 profile, validates each output,
and never silently overwrites an existing file.

## Steps

1. **Select Videos.** Use the file picker. Drag-and-drop is not provided.
2. **Output folder.** Defaults to `~/Videos/Hisense`. Choose another folder if
   required. The folder is created when conversion starts.
3. **Preset.**
   - *Fast (Low CPU)* — CRF 25, `veryfast`. Best for the target i5 laptop and
     mechanical HDD.
   - *Balanced (Recommended)* — CRF 23, `medium`.
   - *High Quality* — CRF 20, `slow`.
4. **Start Conversion.** Jobs run one at a time. Start is disabled while a batch
   is running, so repeated clicks do not enqueue duplicate work.
5. **Monitor.** The progress bar tracks the active file. The log reports the
   probing, encoding and validation phases, the completed output path, whether
   the result was a lossless remux/hybrid or a lossy transcode, and any removed
   subtitle/audio tracks.
6. **Cancel / Clear.**
   - *Cancel* stops the active conversion and drops pending jobs. The partial
     temporary file is removed; no final output is published.
   - *Clear Queue* clears selected files when idle, or removes only jobs that
     have not started while an active conversion continues.

## Output naming and safety

- A normal output is `<name>_hisense.mp4`.
- If that file already exists (or is a symlink), the next free suffix is used:
  `<name>_hisense_1.mp4`, `_2`, and so on.
- If another process creates the chosen name while encoding is in progress, the
  publish is retried with a new suffix. Existing files are never overwritten.
- Inputs are read-only and are never renamed, moved or deleted.
- Temporary outputs are hidden files in the destination folder (`.hc-*.part.mp4`)
  and are removed on failure, invalidation or cancellation.

## Automatic processing

- Compatible H.264 High / yuv420p video and AAC-LC stereo 48 kHz audio are
  copied into MP4 with lossless stream copy. Video-only sources get silent AAC.
- If only the audio or only the video needs work, the unaffected stream is copied.
- Other content is transcoded to the documented target. This is lossy, and the
  log identifies it as a transcode rather than a remux.
- No upscaling. Resolution above 1920x1080 is downscaled with aspect ratio
  preserved.
- Anamorphic display aspect ratio is preserved.
- Frame rate is preserved where compatible. 1080p50/60 is reduced to 25/30 fps
  (or 29.97 for 59.94) to satisfy Level 4.1; rates above 60 are also reduced.
- HDR10/HLG sources are tone-mapped to SDR BT.709.
- Audio is converted to stereo AAC-LC 48 kHz (192 kbit/s encoder target) only
  when it is not already AAC-LC stereo 48 kHz.
- Outputs are written with `+faststart`.
- Subtitles and additional audio tracks are deliberately removed and disclosed.

## Validation and errors

A conversion is not marked completed merely because FFmpeg exited with zero.
The application independently checks the temporary file and fully decodes it.
A truncated input, invalid profile, wrong audio layout, unsupported frame size,
bad level throughput, missing faststart or decoder error is reported as a
failure and the temporary file is removed. Failed jobs do not prevent later
queued jobs from running.

If FFmpeg errors, the meaningful tail of its error is shown in the log. A
low-disk condition is checked before encoding and monitored during encoding.

## Troubleshooting

- **Startup dependency error** — install/repair FFmpeg so `ffmpeg` and `ffprobe`
  are on `PATH`, with `libx264` and `aac`; HDR needs `zscale` and `tonemap`.
- **"ffmpeg not found"** — install FFmpeg or add it to `PATH`.
- **Validation failed** — the log gives the specific mismatch. The source can
  be damaged/truncated or a required encoder capability may be missing.
- **Slow conversion** — use *Fast (Low CPU)* and keep other disk-heavy work
  closed. Verification intentionally performs one full decode pass.
- **No GUI window** — run `./launch.sh` from a desktop session and confirm
  `DISPLAY` is available.

## Limitations

- Physical playback on the television is verified by the user. This project
  verifies file conformance, not the TV's decoder.
- Subtitles are removed; only the first audio track is retained.
- Deinterlacing exists in the engine but is not exposed in the GUI.
- Source metadata is preserved.
