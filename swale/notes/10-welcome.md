---
title: Welcome
order: 10
summary: What Swale does and what's new
---
# Welcome to Swale {#welcome}

A swale slows water down and lets it soak in where it's useful. Swale does the same for media.
Everything in this manual works offline - it's a set of files on your computer, opened in your browser.

## What Swale does

- **Downloader** - saves videos or audio from YouTube and 1,000+ sites, whole playlists included, and resumes playlists where they left off.
- **Recorder** - records what your computer is playing and saves one tagged file per song, with its cover art.
- **Converter** - turns audio into other formats, shrinks big videos (phone presets included), upscales small ones, or swaps MKV ↔ MP4 in seconds (uses your GPU when it can: NVIDIA, AMD or Intel, otherwise the CPU).
- **TTS &amp; Ambience** (optional add-on) - turns scripts into natural offline speech with a background bed.
- **AI Images** (optional add-on) - makes pictures from a text description on your own computer, using ComfyUI.
- **Settings** - app-wide options: **Create / Remove desktop shortcut**, **Forget download history**, **Check for updates**, **Update yt-dlp**, **Components &amp; updates** (Swale, yt-dlp, deno, ffmpeg, add-ons) and the Kokoro model folder. Each tab keeps its own save folder on that tab.
- **Notes** - opens this manual.

## What's new in 0.5.1 {#whats-new}

- **AI Images** (new optional add-on): describe a picture, pick a model, press **Generate**. It uses **ComfyUI**: the one you already have (Swale finds *~/ComfyUI*, Stability Matrix and, on Windows, ComfyUI Desktop) or a separate copy Swale downloads with the right PyTorch for your graphics card. Checkpoints (SDXL, Pony, Illustrious, SD 1.5), Krea 2 / Flux and Anima, LoRAs, presets and a gallery. One **Start / Stop image engine (ComfyUI)** button, and closing Swale always stops it. Models are never downloaded on their own. Install it from the **Add-ons** tab; see [AI Images](#ai-images) once it's installed.
- **Notes tab:** zoom the quick tips with [[Ctrl]] + mouse wheel or [[Ctrl++]] / [[Ctrl+-]], and [[Ctrl+0]] to reset.

## What was new in 0.5.0 {#whats-new-050}

- **Download again**: a link you add by hand always downloads again - even if you downloaded it before. Every finished row has a **Download again** button (right-click a row for more). Nothing is ever overwritten: a second copy gets a name like *Title (720p).mp4* or *Title (2).mp4*.
- **Clear all** in the Downloader stops what's running and empties the queue (finished files are never deleted).
- **Settings → Download history → Forget download history** - the history is only used to resume playlists now.
- New Downloader defaults: video **Best available** + **Original (as served)**, audio **Original (no re-encode)**.
- Cleaner dropdowns: no more "(best)" / "(small)" tags or "Default: …" hints.
<!-- linux -->
- **Small core updates**: the AppImage can update just Swale's own code (a few MB) instead of downloading everything again. Update checks are cached for 15 minutes and back off if GitHub asks them to.
<!-- /linux -->
<!-- windows -->
- **Small core updates**: Swale can update just its own code (a few MB) instead of downloading the whole setup again. Update checks are cached for 15 minutes and back off if GitHub asks them to.
- Only one desktop shortcut (the installer's), and Swale for Windows now comes as a setup .exe only - no more portable zip.
<!-- /windows -->
- **TTS &amp; Ambience**: one **Start / Stop TTS engine (Kokoro)** button with a memory read-out, and add-on updates are tested with a real clip and rolled back automatically if it fails.
- **This manual**: searchable, opens in your browser, and add-ons bring their own pages.

See [Downloader](#downloader), [Updates](#updates) and [Add-ons](#addons) for details.

## What is DRM? {#drm}

DRM (Digital Rights Management) is encryption that locks a stream so only the official app can play it - no downloader can (or legally should) unlock it.
Crunchyroll, Netflix, Disney+, Spotify and Amazon Music streams are DRM-locked; for streaming music, use the **Recorder** tab instead.
