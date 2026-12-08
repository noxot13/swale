# Swale

A calm, dark media toolkit for Linux and Windows. Download audio and video, record what's playing, convert and resize files, make GIFs, convert pictures and icons, and optionally make layered text-to-speech tracks or AI pictures.

**Version 0.8.0** · [Releases](https://github.com/noxot13/swale/releases) · License: [MIT](LICENSE)

## Features

- **Downloader** – YouTube and 1,000+ other sites via yt-dlp. Audio (original, MP3, FLAC, Opus and more) or video up to 4K, with tags and cover art. Playlists resume where they left off.
- **Recorder** – records what your computer is playing and splits it into tracks with artist, title and cover art.
- **Converter** – convert audio and video, shrink or upscale video (with GPU acceleration), and change containers without re-encoding.
- **GIF** – cut a clip from a video and turn it into a GIF or animated WebP.
- **Images** – convert pictures between PNG, JPG, WebP, AVIF, HEIC and more, and make Windows and Linux icons.
- **Optional add-ons** – TTS & Ambience (offline Kokoro voices with background sounds) and AI Images (local picture generation with ComfyUI). Install them from the **Add-ons** tab; they aren't part of the main download.
- **Notes** – a searchable built-in manual with the details on every feature.

## Install

Downloads and checksums are on the [Releases](https://github.com/noxot13/swale/releases) page.

### Windows 10 / 11

Run `Swale-0.8.0-windows-x86_64-setup.exe`. If SmartScreen warns you, click **More info**, then **Run anyway** (the build isn't code-signed).

### Linux (AppImage)

Works on most recent distros (glibc 2.35 or newer):

```sh
chmod +x Swale-0.8.0-x86_64.AppImage
./Swale-0.8.0-x86_64.AppImage
```

If it doesn't start, install FUSE (`libfuse2` on Ubuntu/Debian, `fuse2` on Arch, `fuse` on Fedora).

### Arch / CachyOS

The AUR package isn't up yet. Download `PKGBUILD` and `swale-0.8.0.tar.gz` from the release into one folder, then run:

```sh
makepkg -si
```

### From source

Needs Python 3.10+, ffmpeg and deno.

```sh
git clone https://github.com/noxot13/swale.git
cd swale
./install.sh
```

## Updating

Use **Settings → Check for updates**. Tools and add-ons update from **Settings → Components & updates**.

## More

Full details on every feature are in Swale's **Notes** tab.

## License

Swale is public domain under the [Unlicense](LICENSE). This covers every version, including releases that were published under MIT before.
