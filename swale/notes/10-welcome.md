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
- **Converter** - turns audio into other formats, shrinks big videos (phone presets included), upscales small ones, converts video to MP4, MKV, WebM or MOV, or swaps containers in seconds (uses your GPU when it can: NVIDIA, AMD or Intel, otherwise the CPU). Its **GIF** section makes GIFs and animated WebPs from a part of a video, its **Images** section converts pictures (PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO, GIF) and makes Windows icons and Linux icon sets.
- **TTS &amp; Ambience** (optional add-on) - turns scripts into natural offline speech with a background bed.
- **AI Images** (optional add-on) - makes pictures from a text description on your own computer, using ComfyUI.
- **Settings** - app-wide options: **Create / Remove desktop shortcut**, **Forget download history**, **Check for updates**, **Update yt-dlp**, **Components &amp; updates** (Swale, yt-dlp, deno, ffmpeg, add-ons) and the Kokoro model folder. Each tab keeps its own save folder on that tab.
- **Notes** - opens this manual.

## What's new in 0.6.0 {#whats-new}

- **Cards you can arrange** on every tab: drag a card by its **⠿** handle to move it (also into the other column on a wide window), drag its bottom edge to make it taller, drag the gap between the two columns to make one wider. Right-click the handle for **Move up / Move down / Move to the other column / Automatic height**. Swale remembers the layout per tab; **Reset layout** (top right of each tab) or **Settings → Layout → Reset all tab layouts** puts everything back. See [Layout](#layout).
- **Scrolling never gets stuck**: the mouse wheel scrolls the page even when the pointer lands on a dropdown, number box or slider. Click a control first to change it with the wheel.
- **Downloader**: the container you pick is now always what you get (WebM really saves as .webm), **MOV** is new, and **short links** (t.co, youtu.be, bit.ly, vm.tiktok.com, Suno /s/ and others) are followed first. See [Downloader](#downloader).
- **Converter**: Shrink, Upscale and the new **Convert video** mode save as **MP4, MKV, WebM (VP9 + Opus) or MOV**; Upscale got the same quality options as Shrink; **Change container** works between all four and explains when the streams don't fit - with a **Convert them fully instead** button. See [Converter](#converter).
- **GIF** (Converter): watch the clip, **Set start** / **Set end**, pick frame rate, width and quality, and make a **GIF** or **animated WebP** - or turn a GIF / animated WebP into an **MP4** or **WebM**. See [GIF](#gif).
- **Images** (Converter): PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO and still GIF in any direction, single pictures or whole folders, with quality, resize and an optional **Strip metadata**. Windows **.ico** with the sizes you tick and a **Linux icon set**. See [Images](#images).
- **Add-on packages** install in the background - the window keeps responding while Swale checks a package.
- **AI Images** 0.6.0 uses the new cards; **TTS &amp; Ambience** 0.5.1 gets the scrolling fix.

## Layout {#layout}

- Every tab is made of **cards**. On a window narrower than about 1240 px they sit in one column; on a wider one in two.
- **Move a card**: drag its **⠿** handle (left of the card title) and drop it where the teal line shows. Or right-click the handle: **Move up**, **Move down**, **Move to the other column**.
- **Make a card taller**: drag the thin bar along its bottom edge. Double-click the bar (or right-click the handle → **Automatic height**) to let it size itself again. A card never gets shorter than its content.
- **Column widths**: drag the gap between the two columns.
- Swale remembers all of this per tab. **Reset layout** (top right of the tab) puts that tab back; **Settings → Layout → Reset all tab layouts** does every tab at once.
- Dropdowns, number boxes and sliders only react to the mouse wheel after you click into them, so the page always scrolls.

## What was new in 0.5.1 {#whats-new-051}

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
