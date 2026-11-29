---
title: Converter
order: 40
summary: Audio, video (MP4 / MKV / WebM / MOV), GIFs and pictures
---
# Converter {#converter}

The Converter has three sections - switch at the top: **Audio &amp; video**, **GIF** and **Images**.

## Video formats {#video-formats}

- **Shrink video**, **Upscale video** and **Convert video (another format, same size)** each save as **MP4**, **MKV**, **WebM (VP9 + Opus)** or **MOV** - pick it under **Video format**.
- **MP4**: plays everywhere. **MKV**: holds any codec, subtitles and cover art. **WebM**: VP9 (or AV1) video and Opus sound, for the web - VP9 is encoded on the CPU, so it takes longer. **MOV**: H.264 / H.265 + AAC, for Apple apps and editors.
- **Quality** (Shrink's presets, or High quality / Balanced / Smaller file for Upscale and Convert): higher quality means a bigger file. **Advanced video options** fine-tune CRF, resolution, frame rate, codec, encoder speed and audio.

## Change container {#remux}

- Swaps between **MP4, MKV, MOV and WebM** in seconds: the streams are copied, nothing is re-encoded, no quality is lost.
- It only works when the streams fit the new container: WebM takes VP8 / VP9 / AV1 video and Opus / Vorbis sound; MP4 and MOV take H.264 / H.265 / AV1 (MP4) and AAC / MP3 / ALAC / AC-3 and similar. If a file doesn't fit, its row says why (for example *WebM can't hold H.264 video*) and **Convert them fully instead** re-encodes just the parts that don't fit.
- Subtitles come along where the container can carry them (MP4 / MOV: mov_text, WebM: WebVTT).

## Tips {#converter-tips}

- Cover art comes along: audio files keep their embedded picture, and a video turned into audio gets its own cover (its embedded art, or a clean frame from about 2 s in). MP3, M4A (AAC / ALAC), FLAC and Opus / Vorbis (OGG) all carry covers; WAV can't.
- Shrinking a video or changing its container keeps any embedded cover picture (WebM can't hold one).
- Every conversion gets its own row. Convert the same file again (another format, or the same one) and a new row appears - earlier results stay listed. **Clear** empties the list; **Remove** drops the selected rows.
- **Save next to the original** is off to begin with; Swale remembers your choice.
- New conversions start as **MP3 320 kbps** for audio; pick any other format from the list.

## Shrinking &amp; upscaling video {#shrink}

- **Shrink presets**: **High quality** keeps the size and frame rate (CRF 21 on the CPU) - visibly identical, still smaller. **Balanced** - max 1080p, CRF 24. **Small** - max 720p, CRF 28. **Phone · 1080p** - 1080p at most 30 fps, CRF 26. **Phone · 720p, 30 fps** - the smallest: 720p, 30 fps, CRF 29. Lower CRF = better and bigger.
- Sizes always mean the **short side**, so a portrait phone video (1080×1920) counts as 1080p and is never squeezed sideways. Swale never enlarges while shrinking, and only lowers the frame rate when the source is faster.
- Every preset uses **320 kbps** audio.
- **Advanced video options** (the Shrink, Upscale and Convert modes): quality (CRF / CQ; *Preset* = the preset's value), resolution, frame-rate cap, codec (**H.264** plays everywhere, **H.265 / HEVC** is ~40% smaller, **AV1** smallest but slow to encode without a recent GPU), encoder speed (slower = smaller at the same quality) and the audio codec + bitrate.
- **Keep original audio (copy)** copies the sound untouched (no quality loss, fastest). If the original audio can't go into an MP4 (e.g. PCM or Vorbis), Swale converts it to AAC 320 kbps instead and says so in the log.
- **Upscale video** enlarges to 720p / 1080p / 1440p / 4K with the sharp **Lanczos** filter. It makes small videos fit big screens nicely but can't invent detail that isn't there.

## MP4 or MKV? {#mp4-mkv}

- **MP4** plays on everything - phones, TVs, browsers, editors, messaging apps. Use it when sharing.
- **MKV** holds anything: several audio tracks, subtitles, chapters and any codec. Great for archiving; some phones, TVs and editors won't open it.
- **Change container** swaps between them (and MOV / WebM) in seconds without re-encoding (no quality loss). Subtitle formats MP4 can't hold are converted or dropped, with a note in the log. See [Change container](#remux).

## GIF {#gif}

- **Choose…** (or drop) a video, a GIF or an animated WebP. Play it, drag the timeline, and press **Set start** and **Set end** at the spots you want - or type the times. **Play selection** loops just that part; **Whole clip** clears the range.
- **Make a**: **GIF** (plays everywhere), **Animated WebP** (full colour, usually much smaller), **MP4 video** or **WebM video** (also turns a GIF or animated WebP into a real video).
- **Frame rate** (fewer frames = smaller file), **Width** (the height follows) and **Quality**. GIFs get a colour palette made for that clip (ffmpeg's palettegen + paletteuse): **High quality** = 256 colours with smooth dithering, **Balanced** = tuned for movement, **Smaller file** = 128 colours and only changed areas redrawn. **Loop forever** is on by default.
- The **Result** card plays what you made, with its size. **Use as the clip** loads it back as the source - for example to turn the new GIF into an MP4.
- The file is saved next to the original or in the folder you pick; nothing is ever overwritten (*clip (2).gif*).

## Images {#images}

- Converts pictures between **PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO** and still **GIF**, in any direction. Add single pictures, drop them, or **Add folder…** (with or without subfolders) to do a whole batch.
- **Quality** for JPG, WebP, AVIF and HEIC; **Lossless** for WebP, AVIF and HEIC. **Background** fills transparent parts for JPG and BMP, which have no transparency.
- **Size**: keep it, or resize by the longest side, a percentage, width, height or an exact size (fit inside, or stretch).
- **Strip metadata** is **off** unless you tick it: camera details, location and the colour profile are kept as far as the new format allows. Tick it to remove them (for example before sharing).
- **ICO (Windows icon)**: tick the sizes to put in the file (16, 24, 32, 48, 64, 128, 256 px - all ticked to begin with). **Make square** pads a non-square picture with transparency or crops the middle; **Sharpen the small sizes** keeps 16-48 px icons crisp.
- **Linux icon set**: one PNG per standard size (16 to 512 px) in *hicolor/&lt;size&gt;x&lt;size&gt;/apps/&lt;name&gt;.png*, for apps on Linux desktops.
<!-- linux -->
- Copy the *hicolor* folder into *~/.local/share/icons* and use the name as *Icon=* in your .desktop file.
<!-- /linux -->
- HEIC needs *pillow-heif*; formats this computer can't write are greyed out with the reason.
