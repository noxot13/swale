---
title: Converter
order: 40
summary: Convert audio, shrink / upscale video, MKV ↔ MP4
---
# Converter {#converter}

## Tips {#converter-tips}

- Cover art comes along: audio files keep their embedded picture, and a video turned into audio gets its own cover (its embedded art, or a clean frame from about 2 s in). MP3, M4A (AAC / ALAC), FLAC and Opus / Vorbis (OGG) all carry covers; WAV can't.
- Shrinking a video or switching MKV ↔ MP4 keeps any embedded cover picture.
- Every conversion gets its own row. Convert the same file again (another format, or the same one) and a new row appears - earlier results stay listed. **Clear** empties the list; **Remove** drops the selected rows.
- **Save next to the original** is off to begin with; Swale remembers your choice.
- New conversions start as **MP3 320 kbps** for audio; pick any other format from the list.

## Shrinking &amp; upscaling video {#shrink}

- **Shrink presets**: **High quality** keeps the size and frame rate (CRF 21 on the CPU) - visibly identical, still smaller. **Balanced** - max 1080p, CRF 24. **Small** - max 720p, CRF 28. **Phone · 1080p** - 1080p at most 30 fps, CRF 26. **Phone · 720p, 30 fps** - the smallest: 720p, 30 fps, CRF 29. Lower CRF = better and bigger.
- Sizes always mean the **short side**, so a portrait phone video (1080×1920) counts as 1080p and is never squeezed sideways. Swale never enlarges while shrinking, and only lowers the frame rate when the source is faster.
- Every preset uses **320 kbps** audio.
- **Advanced video options** (the Shrink and Upscale modes): quality (CRF / CQ; *Preset* = the preset's value), resolution, frame-rate cap, codec (**H.264** plays everywhere, **H.265 / HEVC** is ~40% smaller, **AV1** smallest but slow to encode without a recent GPU), encoder speed (slower = smaller at the same quality) and the audio codec + bitrate.
- **Keep original audio (copy)** copies the sound untouched (no quality loss, fastest). If the original audio can't go into an MP4 (e.g. PCM or Vorbis), Swale converts it to AAC 320 kbps instead and says so in the log.
- **Upscale video** enlarges to 720p / 1080p / 1440p / 4K with the sharp **Lanczos** filter. It makes small videos fit big screens nicely but can't invent detail that isn't there.

## MP4 or MKV? {#mp4-mkv}

- **MP4** plays on everything - phones, TVs, browsers, editors, messaging apps. Use it when sharing.
- **MKV** holds anything: several audio tracks, subtitles, chapters and any codec. Great for archiving; some phones, TVs and editors won't open it.
- **Change container** swaps between them in seconds without re-encoding (no quality loss). Subtitle formats MP4 can't hold are dropped, with a note in the log.
