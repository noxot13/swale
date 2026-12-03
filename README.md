# Swale

A calm, dark media toolkit for Linux and Windows. Download audio and video, record what's playing, convert and resize files, make GIFs, convert pictures and icons, and optionally make layered text-to-speech tracks or AI pictures.

**Version 0.8.0** · [GitHub](https://github.com/noxot13/swale) · License: [MIT](LICENSE)

## Features

- **Downloader** – YouTube and 1,000+ sites via yt-dlp. Audio as Original (no re-encode), MP3 320–128 kbps, FLAC, ALAC, WAV, Opus, AAC/M4A or Vorbis (48 kHz stereo when re-encoding; tags always, cover art in every format but WAV), or video (Best available, 2160p–360p; Original (as served), MP4, MKV, WebM or MOV container - the container you pick is what you get, fixed up after the download when the site's streams don't fit; optional 60/30/24 fps cap). New downloads default to Original audio and Best available + Original video. Short links (t.co, youtu.be, bit.ly, vm.tiktok.com, Suno /s/ and other shorteners) are followed first. Site helpers: native Suno support (title, artist, cover) and a generic page-media fallback for sites yt-dlp doesn't know. Cookies from a private **Firefox (Swale profile)** you sign in to once, or from your regular browser (Firefox, Chrome, Edge and others). A link you add by hand always downloads – even again – and never overwrites anything (a second copy becomes `Title (720p).mp4` or `Title (2).mp4`); finished rows have a **Download again** button (plus a right-click menu), and **Clear all** stops and empties the queue without touching finished files. Playlists expand into a persistent, resumable queue (`queue.json`, `.part` resume; a download history by video ID that only playlists use to skip what they already have – Settings → Forget download history clears it) with smart pacing (2–4 s, 5–8 s for 25+ items, automatic back-off after rate limits). Subtitles with auto-caption fallback. Friendly error messages + raw log, one-click **Update yt-dlp**.
- **Recorder** – records system audio (PipeWire or PulseAudio on Linux; WASAPI loopback on Windows). Splits on song-title change (MPRIS via playerctl, gdbus fallback; Windows Media Session on Windows), on silence, or not at all. Embeds artist / title / album + cover art (fetched and cached the moment the player announces it). MP3, FLAC, ALAC, WAV, Opus, AAC, Vorbis.
- **Converter** – any audio format, shrink video (High, Balanced, Small, and two Phone presets: 1080p or 720p at 30 fps, sized by short side, 320 kbps audio; Advanced: CRF/CQ, resolution, fps cap, H.264/HEVC/AV1, encoder speed, audio codec + bitrate or keep the original audio; NVIDIA NVENC, AMD/Intel VA-API, AMF, Quick Sync, or the CPU), upscale with Lanczos (720p–4K) with the same quality options, convert video at the same size - all three save as MP4, MKV, WebM (VP9 + Opus) or MOV - or change container between MP4, MKV, MOV and WebM without re-encoding (files whose streams don't fit are explained, with a one-click full convert). Cover art is preserved (or made from a video frame for video → audio) in MP3, M4A, FLAC and Opus/OGG, and kept through shrink / remux. Every conversion keeps its own row.
  - **GIF** – play a video (Qt Multimedia), **Set start / Set end** on the timeline, pick frame rate, width and quality, and make a GIF (palettegen + paletteuse) or an animated WebP, with a preview of the result; GIF / animated WebP → MP4 or WebM.
  - **Images** – PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO and still GIF in any direction, single files or whole folders; quality, lossless, resize, background for formats without transparency, and an optional (off by default) **Strip metadata**. Windows .ico with the sizes you tick (16–256, made square by padding or cropping, small sizes sharpened) and a **Linux icon set** (one PNG per hicolor size).
- **TTS & Ambience (optional add-on)** – not required to use Swale and not part of the Swale download: open the **Add-ons** tab and click **Install** to download the add-on (a small zip from the release, checked against `SHA256SUMS`), the Kokoro voice model and the Python packages it needs. Offline Kokoro voices with 1–4 voice blending, presets, pronunciations with single-click editing, built-in ambience (pink/brown noise, soft rain, warm drone, binaural beats, isochronic tones) or your own audio, and **Export Cleaned .txt** to save a script with your pronunciation rules applied for use in any TTS app. One **Start / Stop TTS engine (Kokoro)** button loads or frees the voice model and shows how much memory it uses; closing Swale always stops it. After every add-on update Swale speaks a short test clip and rolls back automatically if it fails. Existing Kokoro model files on the computer are reused instead of downloaded. Official add-ons update from **Settings → Components & updates**, or offline with **Install add-on package…** and a zip from [Releases](https://github.com/noxot13/swale/releases). Custom add-ons: drop a Python module into the add-ons folder (`~/.config/swale/addons/` on Linux, `%APPDATA%\swale\addons` on Windows).
- **Settings** – desktop shortcut (create / remove, plus a first-run prompt on Linux; on Windows the installer makes it), **Forget download history**, **Check for updates** (works for the AUR, AppImage and Windows installs), **Update yt-dlp**, and **Components & updates** (Swale, yt-dlp, deno, ffmpeg, add-ons, Kokoro runtime/model: Check all with per-item and total sizes, backup → install → self-check → automatic rollback, manual Roll back). AppImage launcher entry + bundled playerctl toggle, and the Kokoro model folder (auto-detect, Browse…, delete Swale's local duplicate copy).
- **Layout** – every tab is made of cards: drag a card's ⠿ handle to move it, drag its bottom edge to resize it, drag the gap between columns; Swale remembers it per tab, and **Reset layout** (or Settings → Reset all tab layouts) puts it back. The mouse wheel always scrolls the page; dropdowns, number boxes and sliders only take the wheel after you click into them.
- **Notes** – a searchable offline manual that opens in your browser (sticky sidebar, live search, collapsible sections, links to every section), written as one Markdown file per topic (`swale/notes/`). Installed add-ons add their own pages.

Default folders: `<Music>/Swale`, `<Music>/Swale/Recordings`, `<Music>/Swale/Converted`, `<Music>/Swale/TTS`, `<Videos>/Swale` (taken from your OS user folders on first run).

## Install

Downloads and checksums (`SHA256SUMS`) are on the [v0.8.0 release](https://github.com/noxot13/swale/releases/tag/v0.8.0).

### Windows 10 / 11 (x86_64)

Download the installer from [Releases](https://github.com/noxot13/swale/releases). (Since 0.5.0 there is no portable zip.)

- **Installer** (`Swale-0.8.0-windows-x86_64-setup.exe`) — run it, then choose "Install for me only" (no admin, `%LOCALAPPDATA%\Programs\Swale`) or "Install for all users" (`C:\Program Files\Swale`). Settings always stay per user (`%APPDATA%\swale`, `%LOCALAPPDATA%\swale`). The installer's "Desktop shortcut" box is the only shortcut offer (updates keep your choice). `Swale-debug.bat` in Swale's folder opens Swale with a console for troubleshooting.

Windows SmartScreen may warn the first time ("Windows protected your PC") because this build isn't code-signed: click **More info**, then **Run anyway**. Recording uses WASAPI loopback; track names come from the Windows Media Session.

### AppImage (any recent x86_64 Linux)

Ubuntu / Pop!_OS 22.04+, Debian 12+, Fedora, Arch, and other systems with glibc 2.35 or newer. Download `Swale-0.8.0-x86_64.AppImage` from [Releases](https://github.com/noxot13/swale/releases), mark it executable, and run it:

```sh
chmod +x Swale-0.8.0-x86_64.AppImage
./Swale-0.8.0-x86_64.AppImage
```

Needs FUSE (install `libfuse2` on Ubuntu/Debian, `fuse2` on Arch, or `fuse` on Fedora if it fails to start). The AppImage bundles a portable Python and a trimmed PySide6. ffmpeg, yt-dlp and deno can come from your system packages or from Settings → Components & updates (yt-dlp also from Settings → Update yt-dlp). On first run it registers a "Swale (AppImage)" launcher entry (kept in sync if the file moves) and carries its own playerctl. Optional add-ons such as TTS & Ambience install on demand with the AppImage's own pip into `~/.local/share/swale/addons/`.

### Arch / CachyOS

AUR new-account registration is currently closed (after a malicious-package incident), so the `swale` AUR package isn't published yet. It will go up once registration reopens:

```sh
yay -S swale
# or: paru -S swale
```

Until then, download `PKGBUILD` and `swale-0.8.0.tar.gz` from the [v0.8.0 release](https://github.com/noxot13/swale/releases/tag/v0.8.0) into the same folder, then:

```sh
makepkg -si
```

That builds Swale and installs it with Python, PySide6, Qt Multimedia, Pillow (with HEIC support), ffmpeg, yt-dlp, deno and playerctl from the official repos.

### TTS & Ambience (optional add-on)

Not required for download, record or convert, and not part of the AppImage / installer / AUR package. Open the **Add-ons** tab and click **Install** on TTS & Ambience. Swale downloads the add-on itself (`swale-addon-tts-<ver>.zip` from the release), then the Kokoro voice model and the Python packages it needs (it reuses Kokoro model files already on the computer).

Updates come through **Settings → Components & updates**. Offline: download `swale-addon-tts-<ver>.zip` from [Releases](https://github.com/noxot13/swale/releases) and use **Add-ons → Install add-on package…**.

### AI Images (optional add-on)

Makes pictures from a text description on your own computer, using [ComfyUI](https://github.com/comfyanonymous/ComfyUI). Open the **Add-ons** tab and click **Install** on AI Images (Swale downloads `swale-addon-images-<ver>.zip` first). Swale looks for a ComfyUI you already have: `~/ComfyUI`, Stability Matrix (including portable and custom library folders), and on Windows also `C:\ComfyUI`, the portable build and ComfyUI Desktop. You can also browse to one, or let Swale download a separate ComfyUI with the right PyTorch build for your graphics card (NVIDIA CUDA, AMD ROCm on Linux including built-in Radeon graphics, AMD's own ROCm build on Windows, Intel XPU, or CPU; about 2–6 GB, with live progress). PyTorch and ComfyUI are never part of Swale itself, and **models are only downloaded when you ask**: **Get models…** takes a Civitai / civitai.red / Hugging Face link (or offers starter models that fit your graphics memory) and puts the files in the right folder, with the text encoder / VAE they need; if a model type needs a file you don't have, the tab names it and offers **Download all**.

The tab covers checkpoints (SDXL / Pony / Illustrious / SD 1.5, with VAE override and CLIP skip), Krea 2 / Flux and Anima, plus LoRAs, .gguf models (ComfyUI-GGUF), eps / v-prediction, live preview, prompt snippets, presets and a gallery. It has one **Start / Stop image engine (ComfyUI)** button, and closing Swale always stops the ComfyUI it started. It never stops one you started yourself. Offline updates: `swale-addon-images-<ver>.zip` with **Install add-on package…**.

#### Getting models

Swale doesn't ship any models. Put the files in ComfyUI's `models` folder, then press **Refresh lists**. With Swale's own ComfyUI that folder is `%LOCALAPPDATA%\swale\addons\images\ComfyUI\models\` on Windows and `~/.local/share/swale/addons/images/ComfyUI/models/` on Linux. If you use your own ComfyUI, it's that ComfyUI's `models` folder.

| Model type | Main file goes in | Extra files it needs |
|---|---|---|
| SDXL / Pony / Illustrious / SD 1.5 checkpoint | `checkpoints` | none (optional VAE in `vae`) |
| Krea 2 / Flux | `diffusion_models` (or `unet`) | text encoders in `text_encoders`, Flux VAE (`ae.safetensors`) in `vae` |
| Anima | `diffusion_models` | `qwen_3_06b_base.safetensors` in `text_encoders`, `qwen_image_vae.safetensors` in `vae` |
| LoRAs | `loras` | none |

Where to find models: [Civitai](https://civitai.com) (SFW), [civitai.red](https://civitai.red) (NSFW), and [Hugging Face](https://huggingface.co).

**NSFW and gated models:** some downloads only work when you're logged in. On Civitai/civitai.red, log in and download in your browser, or create a free API key under your account settings. On Hugging Face, log in and accept the model's terms, or use a free access token. Public models download without any account.


### From source

Requirements: Python 3.10+, PySide6, ffmpeg, yt-dlp (or let Swale download its own), deno. Optional: playerctl, pip (for add-ons).

```sh
git clone https://github.com/noxot13/swale.git
cd swale
./install.sh                      # per-user install: venv, ~/.local/bin/swale, app-menu entry
swale --check                     # list detected tools
```

You can also extract `swale-0.8.0.tar.gz` from the release and run `./install.sh` from that folder.

## Updating

Settings → **Check for updates** works for the AUR, AppImage and Windows installs.

- **AppImage:** when the release has a small core package (`swale-core-<ver>-rt<N>.zip`, a few MB – only Swale's own code), Swale downloads just that, verifies it against `SHA256SUMS`, test-imports it and uses it after a restart; a core that can't start twice in a row is skipped automatically and Swale falls back to the code inside the AppImage. **Full download instead** (or a release that needs a new runtime) downloads the new AppImage, verifies it and swaps it in place.
- **Windows:** the same small core update, or the full new setup exe (verified against `SHA256SUMS`, then run).
- **Arch (PKGBUILD install):** download the new `PKGBUILD` and source tarball and run `makepkg -si` again. Once the AUR package is up: `yay -Syu swale` or `paru -Syu swale`, or Settings → Check for updates (shows the command and can open it in a terminal).
- **From source:** `git pull` and run `./install.sh` again.

Update checks are cached for 15 minutes, and when GitHub's rate limit is hit Swale waits until it resets instead of asking again. yt-dlp, ffmpeg, deno, official add-ons and the Kokoro runtime/model update separately from Settings → Components & updates (backup, install, self-check, automatic rollback).

**Updating add-ons:** open **Settings → Components & updates**, click **Check all**, then **Update selected** or **Update all**. In 0.7.0 a small signed fix (hot-fix 0.7.0-1) also adds an **Update** button to the Add-ons tab. It arrives on its own within about 12 hours, or right away with **Settings → Online fixes & tips → Check now**. Once it has arrived, quit Swale fully (not just the window) and reopen it, then leave it open for at least a minute so the fix is confirmed. Add-ons with a newer version then show "Update available" and an **Update** button on their card; the button disappears once they are up to date. Offline: **Add-ons → Install add-on package…** with the add-on zip from [Releases](https://github.com/noxot13/swale/releases).

## Building from source

```sh
./install.sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m tests.smoke
QT_QPA_PLATFORM=offscreen .venv/bin/python -m tests.test_v02
QT_QPA_PLATFORM=offscreen .venv/bin/python -m tests.test_v03
QT_QPA_PLATFORM=offscreen .venv/bin/python -m tests.test_v04
QT_QPA_PLATFORM=offscreen .venv/bin/python -m tests.test_tts04
QT_QPA_PLATFORM=offscreen .venv/bin/python -m tests.test_v05
.venv/bin/python -m tests.test_appimage    # + SWALE_APPIMAGE=<file> to test a built AppImage
.venv/bin/python -m tests.test_windows_pkg # + SWALE_WIN_SETUP=<exe> (and SWALE_WIN_ZIP=<zip> from a PORTABLE_ZIP=1 build) to inspect Windows builds
```

**AUR bundle** (Arch / CachyOS):

```sh
packaging/aur/make-aur-bundle.sh        # -> ../swale-<ver>.tar.gz and ../swale-aur-<ver>/
cd ../swale-aur-<ver> && makepkg -si
```

**AppImage** (built on Linux):

```sh
packaging/appimage/build-appimage.sh    # -> ../Swale-<ver>-x86_64.AppImage
```

**Windows** (also built on Linux; no Windows or Wine needed; downloads are pinned by SHA-256):

```sh
packaging/windows/build-windows.sh [outdir]
# -> Swale-<ver>-windows-x86_64-setup.exe   (PORTABLE_ZIP=1 also writes a zip, for tests only)
```

**Online config, hot-fixes and signing**: `remote/config.json` (+ `.sig`) is the signed online list Swale reads (starter models, GPU list, add-on known-good / blocklist, tips, snippets, site rules, feature switches, update message); `swale/remote_default.json` is the built-in copy. Hot-fix packages (`swale-hotfix-<ver>-<n>.zip`) and site plug-ins are signed the same way (Ed25519, public key in `swale/core/trust.py`). Sign with `python3 tools/swale-sign.py KEYFILE FILE...`; the private key never goes into the repository.

**Update packages** for a release (small core update + add-on zips; add them to `SHA256SUMS`):

```sh
python3 packaging/make-update-packages.py [outdir]
# -> swale-core-<ver>-rt<N>.zip and swale-addon-tts-<ver>.zip
```

**Notes / manual**: one Markdown file per topic in `swale/notes/` (front matter: `title`, `order`, `summary`; inline HTML and `<!-- windows -->` / `<!-- linux -->` blocks allowed). Add-ons ship theirs in a `notes/` folder next to their code. Rendered by the small built-in `swale/core/markdown.py` – no extra dependencies.

## Layout

```
swale/app.py                  main window, sidebar, tabs, first-run prompt
swale/settings.py             settings.json in the config dir (~/.config/swale or %APPDATA%\swale)
swale/paths.py                XDG / Known Folders, Swale-named defaults
swale/platform/               linux.py (PipeWire/PulseAudio/MPRIS), windows.py (WASAPI loopback + Windows Media Session), wasapi_capture.py, shortcuts.py
swale/core/                   queue_manager, error_parser, updater (yt-dlp), app_update (Swale),
                              core_update (small core updates), netcache (update-check cache),
                              markdown + manual (Notes), components (unified updater), site_helpers (Suno, page media),
                              browser_login, recorder, tagger, coverart, converter, tools, audio
swale/ui/                     one module per tab (including Notes) + update dialog + engine_toggle
swale/notes/                  the manual: one Markdown file per topic
swale/addons/loader.py        SwaleAddon base class + custom add-on discovery
swale/addons/official/        official add-ons (tts = TTS & Ambience, images = AI Images; separate downloads, not in builds)
packaging/                    swale.desktop, aur/ (PKGBUILD, make-aur-bundle.sh),
                              appimage/ (build-appimage.sh, AppRun, AppStream metadata),
                              windows/ (build-windows.sh, installer.nsi, launcher.c)
```

Update checks look at the `noxot13/swale` GitHub Releases (or `SWALE_GITHUB_REPO`).
