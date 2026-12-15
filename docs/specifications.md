# Hisense 43A6000F Compatibility Specification

This is the software target enforced by the release. It is a conservative
encoding profile; it is not a claim of physical playback verification.

| Property | Target |
|---|---|
| Container | MP4 (`mov,mp4,m4a,3gp,3g2,mj2`), `+faststart` |
| Video codec | H.264 (`libx264`) |
| Video profile | High |
| Video level | <= 4.1 |
| Pixel format | `yuv420p` |
| Max resolution | 1920x1080 |
| Max frame rate | 60 fps; Level 4.1 throughput limit applies (1080p is at most ~30 fps) |
| Audio codec | AAC-LC (`aac`) |
| Audio channels | 2 (stereo) |
| Audio sample rate | 48000 Hz |
| Audio bitrate | 192 kbit/s encoder target when transcoding |
| Audio copy policy | compatible AAC-LC stereo 48 kHz is copied without generation loss |

## Conversion policy

- If the stream set is already compatible, video and/or audio are copied.
  Video-only compatible sources get silent stereo AAC.
- A pure stream copy is reported as a lossless remux. A mix of copied and
  re-encoded streams is a hybrid. Any re-encode is lossy and is reported as a
  transcode.
- Resolution above 1920x1080 is downscaled. No upscaling is performed.
- Display aspect ratio is preserved, including anamorphic sources.
- Frame rate is preserved where Level 4.1 permits. 1080p50/60 is reduced to a
  cadence-preserving standard rate; the 60 fps cap is then applied.
- H.264 High is forced; High 10, High 4:4:4 and other profiles are not accepted
  as a copy and are transcoded.
- HDR (PQ/HLG/BT.2020) is tone-mapped to SDR BT.709 using zscale/tonemap.
- Audio is copied only when it is already AAC-LC, stereo, 48 kHz; otherwise it
  is encoded at the 192 kbit/s target.
- Subtitle streams and additional audio tracks are removed.

## Compatibility validation

Each output is checked independently of the encoder settings:

1. Probe container, stream layout, codecs, profile, pixel format, dimensions,
   audio layout and duration.
2. Reject HDR signalling, wrong levels/profiles, oversize frames and excess
   frame-size/throughput.
3. Verify expected duration within a practical tolerance.
4. Parse the MP4 top-level atoms and require `moov` before `mdat`.
5. Fully decode every video and audio packet to null output and require a clean
   decoder exit.

Bitrate is reported and must be measurable. Native AAC can legitimately fall
far below its 192 kbit/s target on silence and simple passages, so bitrate is
not used as a compatibility gate.

## Host constraints

- Sequential conversion, one FFmpeg process at a time.
- Two libx264 encoder threads.
- CRF presets: 25 (Fast), 23 (Balanced), 20 (High Quality).
- Target laptop: Intel Core i5-6200U, approximately 4 GB RAM, mechanical HDD,
  Linux Mint 22.3 XFCE.
