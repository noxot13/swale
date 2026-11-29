---
title: TTS & Ambience
order: 110
summary: Offline speech with a background bed (add-on)
---
# TTS &amp; Ambience {#tts}

Write or load a script, pick a voice, press **Make audio**. Everything runs offline with the **Kokoro** voice model.

## The TTS engine {#tts-engine}

- **Start TTS engine (Kokoro)** loads the voice model into memory; the button then reads **Stop TTS engine (Kokoro)** and frees that memory again. The status line beside it shows **Running · using 0.8 GB** (about how much memory the model takes) or **Stopped**.
- Starting it first makes the first **Make audio** or **Preview** respond right away. If it's stopped, Make audio and Preview start it themselves; it then stays running until you press **Stop** or close Swale.
- **Closing Swale always stops the engine** - it never keeps running in the background.

## Voices &amp; preview {#tts-voices}

- **Voices**: pick 1, 2, 3 or 4 voices (Voice 2 starts as **af_bella**). With more than one, each row's slider sets its share of the blend and the percentages always add up to 100%. Presets save every voice, its weight, the speed and all ambience layers.
- **Preview** plays the whole voice mix. With 2+ voices a **Solo** group sits right beside it with **▶ 1** to **▶ 4**: each plays just that voice slot (at your speed) so you can hear what every voice adds. Press the same button again to stop.
- While a preview plays its button turns into **■** / **■ Stop preview**; press it to stop early.

## Background ambience {#tts-ambience}

- Ambience is built from **layers** - as many as you like. Each layer has a sound dropdown (None, **Built-in ambience / tone**: pink noise, brown noise, soft rain, warm drone, binaural beats, isochronic tones - or **Custom audio file…**), its own settings and volume, a solo **▶** preview (about 10 seconds of just that layer) and a **×** remove button. Layer 1 can be set to None but not removed; press **+ Add layer** for more. Fade in / out apply to every layer.
- **Match isochronic to binaural**: tick it on an Isochronic layer and its carrier and pulse follow the first Binaural beats layer, so the two always agree. It is available once a Binaural layer exists.
- **Binaural beats** play a slightly different pitch in each ear (200 Hz carrier, 6 Hz Theta beat to start with) - use headphones. **Isochronic tones** pulse a single tone on and off (200 Hz, 10 Hz Alpha to start with) and work on speakers. Both are editable.

## Script tools &amp; export {#tts-export}

- **Pronunciations**: click a cell to edit and press Tab to move between *Word* and *Spoken as*. **Add word** reuses an empty row instead of piling up blanks, and empty rows are tidied away.
- **Export Cleaned .txt…** applies your pronunciation rules to the script and saves a .txt you can use in any TTS app.
- **Export format**: choose MP3 (320 / 256 / 192 / 160 / 128 kbps), FLAC, ALAC, WAV, Opus, AAC / M4A or Vorbis under the Make audio button; a small hint shows the file type and whether it is lossless. Older presets and settings with a single ambience still load as layer 1.

## Updates {#tts-updates}

- The add-on and its Kokoro runtime update from **Settings → Components &amp; updates**. After every update Swale speaks a short **test clip**; if that fails, it goes back to the previous version by itself and tells you.
- One backup is kept and removed automatically once the new version has made audio successfully a few times over about a week.
