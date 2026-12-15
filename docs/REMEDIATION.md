# HisenseConverter — Audit Remediation Record

## Follow-up to recovery checkpoint `769bd0a`

- MP4 outputs omit chapters and their generated data tracks. Duration and
  stream selection ignore discarded subtitles, attachments and other tracks.
- When selected-track timing is missing, a strict source decode measures the
  video frame count and audio sample span before conversion. Progress is
  indeterminate when the selected streams lack duration metadata. A valid raw
  stream ending at a complete frame boundary cannot be distinguished from a
  longer recording truncated at that boundary without an external reference.
- Output validation checks the MP4 file type brand and independently measures
  decoded video and audio timing, including relative start offsets. It checks
  each stream against the selected source track or generated silence. Existing
  AAC priming/padding and frame rounding receive a small timing allowance.
- The bounded synthetic run for this checkpoint passed all 77 tests, including
  the original 69 and eight new timing/container cases.
- H.264 copy eligibility and publication now both inspect sequence headers,
  coded dimensions, the decoded-picture buffer, reference and reorder limits,
  signalled bitrate and buffer schedules, actual packet cadence and size,
  and slice rate. Unsupported or unverified copy candidates receive a video
  transcode at High Quality settings. Compatible audio can still be copied.
  New encodes use level-specific reference and bitrate/buffer limits. The
  checks use [H.264 Annex A limits](https://www.itu.int/rec/T-REC-H.264).
- The decoder sample count catches missing audio inside a stream whose start
  and end timestamps still span the expected duration. Conversion compares
  this count with the selected source so deliberate gaps can be preserved.
- The H.264 checks and full decode do not constitute a formal bitstream
  conformance test. FFmpeg's header trace does not expose each macroblock's
  motion vectors or independently simulate every signalled HRD schedule.
  Physical playback and long-duration performance remain unverified.
- Final bounded synthetic run: **81 passed in 80.49 seconds**, with no failures
  or skips. This includes all 69 original tests and 12 follow-up cases.

**Baseline:** audit of commit `fd6f748` (tag `v1.0.0`)

**Release:** 1.1.0, remediated in staged commits after the baseline
**Audit verdict before remediation:** FAIL

The original audit commit and tag remain in Git history. This record tracks
the repair and release evidence.

## High-severity findings resolved

| Audit finding | Resolution | Evidence |
|---|---|---|
| H1 — silent overwrite of existing outputs and symlink targets | FFmpeg writes only to a unique hidden temp file. The validated temp is published with `RENAME_NOREPLACE` (or atomic link fallback). Existing paths, symlinks and destination collisions receive numeric suffixes. | `src/file_safety.py`; safety tests for existing files, symlinks, race collisions and input==output |
| H2 — duplicate batch output names | Each output is published against the requested name with collision retries; queued duplicate basenames produce separate `_1` outputs. | `src/ffmpeg_wrapper.py`; batch collision test |
| H3 — truncated input reported as success | Probe/encode failures, output duration, stream layout, faststart and full decode are now checked before publish; invalid candidates are deleted. | `src/validator.py`, `src/ffmpeg_wrapper.py`; truncated/corrupt tests |
| H4 — incomplete validation | Added container, stream count, video profile/level, actual frame size and macroblock throughput, pixel format, SDR signalling, audio profile/channels/sample-rate, measurable audio bitrate, duration tolerance, faststart atom order and full decode verification. | `src/validator.py`; eleven validator acceptance/rejection tests |
| H5 — 1080p60 mislabelled Level 4.1 | Frame rate is reduced using cadence-preserving standard rates where the Level 4.1 macroblock limit requires it; 1080p60 becomes 30 fps while 720p60 is retained. Throughput and level are validated from the actual output. | `choose_compatible_frame_rate`, validator; 1080p60 and 720p60 tests |
| D22 — destination symlink followed | Output symlinks are treated as occupied paths and never used as write targets. | safety tests |

### Audio bitrate decision

The original 192 kbit/s entry was ambiguous between a hard compatibility
requirement and an encoder target. Controlled tests with the available FFmpeg
native AAC encoder showed 94 kbit/s for a simple tone and 2.3 kbit/s for digital
silence even when `-minrate`/`-maxrate` were set to 192 kbit/s. A hard actual
bitrate floor therefore rejects valid, TV-compatible AAC-LC and would also break
silent-video support.

The release keeps **192 kbit/s as the encode target**, copies compatible
AAC-LC stereo 48 kHz audio losslessly, verifies that the actual bitrate is
measurable, and does not gate on nominal bitrate. This is documented in
[specifications.md](specifications.md) and [user_guide.md](user_guide.md).

## Other defects fixed

- No-audio inputs now receive silent stereo AAC and pass validation.
- A compatible source is copied losslessly when possible; hybrid and transcode
  paths are identified in the completion log. Stream packet hashes confirm the
  lossless remux path.
- Anamorphic display aspect ratio is preserved; unconditional `setsar=1` was
  removed.
- Rotated phone video is auto-rotated and downscaled correctly (tested to
  608x1080 with no residual display matrix).
- 2560x1440 is downscaled to 1920x1080; low-resolution sources are not upscaled.
- Subtitle streams and extra audio tracks are dropped with explicit notices.
- Destination collision during encoding is handled without overwriting.
- Partial temp outputs are removed on failure, invalidation and cancellation.
- Cancellation works before probing, during probing, during encoding and during
  validation; process groups receive SIGTERM and then bounded SIGKILL escalation.
- Probe timeout and encoding inactivity detection were added. There is no total
  duration limit for legitimate long encodes.
- Queue Stop now cancels the active job and drops pending jobs deterministically.
- Clear Queue removes only pending jobs while an active job continues.
- Duplicate Start calls are rejected; a batch dies naturally and can be restarted.
- Failed jobs do not stop later queued jobs.
- GUI worker callbacks are marshalled through a thread-safe event queue to the Tk
  main thread.
- The UI log is trimmed to a fixed line count and progress logging is throttled.
- Window close requests cancellation and waits boundedly for the worker.
- Pure-Tk fallback no longer passes CTk-only `fg_color` options.
- Broken drag-and-drop support was removed rather than advertised.
- Disk space is checked before conversion and monitored during encoding.
- Startup checks cover ffmpeg, ffprobe, libx264, aac, zscale and tonemap.
- The launcher resolves its own path, works from any cwd and through symlinks,
  and no longer relies on the current directory.
- Generated venv command wrappers, bash activation and pyvenv metadata are
  relocatable; obsolete csh/fish activation helpers were removed. The obsolete
  `/home/oc-review/...` path is gone.
- Project permissions were hardened: `launch.sh` is 0755, source/docs are 0644,
  and no project file is group/world writable.
- `pytest` is no longer a runtime dependency; test dependencies moved to
  `requirements-dev.txt` and an optional `test` dependency group.
- Existing source metadata is preserved and disclosed as a privacy limitation.

## Test results

Final automated run on the target-class host:

```
.venv/bin/python -B -m pytest tests -v -p no:cacheprovider
69 passed in 100.79s
```

Earlier 68-test runs took 73.82s and 84.55s before the progress regression was
added; timings vary with host load.

- 0 failed, 0 skipped, 0 blocked.
- The original seven tests are included and pass.
- Counts by area: cancellation 8, compatibility/validation 25, original converter
  7, launcher/startup 9, progress 1, queue 5, file safety 11, UI logic 3.

During development, an initial 45-test run had 3 failures caused by the rejected
hard audio-bitrate floor; the policy was corrected and the affected tests were
replaced with explicit native-AAC behavior checks. The final suite is 69 tests.

## Measurements

Host: Intel Core i5-6200U, 4 logical CPUs, 3.6 GiB RAM. `/tmp` was tmpfs, so HDD
I/O performance remains unmeasured.

Synthetic 8-second 1280x720 30 fps noisy source with PCM stereo audio, forcing a
full video/audio transcode. Full pipeline includes independent validation decode.

| Preset | Wall | Child CPU | Peak child RSS | Output | SSIM | PSNR |
|---|---:|---:|---:|---:|---:|---:|
| Fast (Low CPU) | 12.41 s | 13.00 s (104.7%) | 174,132 KiB | 2.22 MB | 0.9241 | 28.04 dB |
| Balanced (Recommended) | 14.16 s | 28.07 s (198.2%) | 270,568 KiB | 3.45 MB | 0.9267 | 28.07 dB |
| High Quality | 48.11 s | 85.16 s (177.0%) | 304,564 KiB | 10.76 MB | 0.9291 | 28.10 dB |

Lossless remux of the Fast output: 1.11 s wall, 82 MiB peak child RSS, identical
output size and unchanged stream packets. Python process RSS peaked around
17.5 MB. Metrics were computed with FFmpeg SSIM/PSNR against the synthetic
source; VMAF proper was not available in this FFmpeg build.

## Git checkpoints

- `fd6f748` — original audited baseline, tag `v1.0.0` (preserved)
- `aeae560` — conversion core: atomic safety, planning, validation
- `7c80adc` — queue, UI, launcher, startup and permissions
- Final regression/docs commit is the release `HEAD` shown by `git log -1`.

## Remaining limitations and next checkpoint

- **Manual GUI smoke test pending:** no isolated headless X server is available.
  The automated suite covers import, headless startup diagnostics, fallback
  button construction, event-thread safety, log bounds and queue behavior, but
  not an actual visible window click-through.
- **Physical TV playback pending.** Use the checklist in the release report.
- Mechanical HDD throughput and long-duration resource behavior were not measured.
- Native AAC may undershoot the 192 kbit/s target; this is deliberate and
  documented.
- Source metadata is preserved; subtitle streams and extra audio tracks are
  dropped.
- csh/fish activation helpers are not included; `launch.sh` is the supported
  entry point.

Next checkpoint: perform the manual GUI smoke test and the physical television
playback checklist, then record the observed result. No code change is planned
unless those checks expose a defect.
