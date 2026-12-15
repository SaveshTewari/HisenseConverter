# Hisense 43A6000F Compatibility Specification

Target output profile enforced by the converter and checked independently by FFprobe.

| Property | Required value |
|---|---|
| Container | MP4 (`mov,mp4,m4a,3gp,3g2,mj2`), `+faststart` |
| Video codec | H.264 (`libx264`) |
| Video profile | High |
| Video level | <= 4.1 |
| Pixel format | `yuv420p` |
| Max resolution | 1920x1080 |
| Audio codec | AAC-LC (`aac`) |
| Audio channels | 2 (stereo) |
| Audio sample rate | 48000 Hz |
| Audio bitrate | 192 kbit/s |

## Encoding constraints (low-spec host)

- Exactly one concurrent FFmpeg encode process.
- Two libx264 threads initially (host: Intel Core i5-6200U, 4 GB RAM, mechanical HDD).
- CRF presets: 25 (Fast), 23 (Balanced), 20 (High Quality).

## Conversion pipeline

1. Probe input with FFprobe for duration and HDR metadata (`color_transfer` / `color_primaries`).
2. Build filter chain: optional deinterlace (`yadif`) -> downscale (lanczos) -> even dimensions -> optional HDR-to-SDR tone map (`zscale`/`tonemap=hable`) -> `format=yuv420p`.
3. Encode video/audio to the table above.
4. Independently re-probe the output and assert every required property.

## HDR-to-SDR

HDR is detected when `color_transfer` is `smpte2084` (PQ) or `arib-std-b67` (HLG), or BT.2020 primaries are present with a transfer characteristic. The tone-mapping chain uses `zscale=t=linear`, `format=gbrpf32le`, `zscale=p=bt709`, `tonemap=tonemap=hable:desat=0`, `zscale=t=bt709:m=bt709:r=tv`, `format=yuv420p`.
