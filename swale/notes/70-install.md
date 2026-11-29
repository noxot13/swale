---
title: Installing
order: 70
summary: Install, desktop shortcut, troubleshooting
---
# Installing &amp; troubleshooting {#install}

<!-- linux -->
- Works with **PipeWire** and **PulseAudio**. The **AUR** package (Arch / CachyOS) brings the core tools for you: ffmpeg, yt-dlp, deno and playerctl (Swale falls back to gdbus for song info if playerctl is missing).
- The **AppImage** (any recent x86_64 distro: Ubuntu / Pop!_OS 22.04+, Debian 12+, Fedora, Arch...) carries its own Python and Qt but uses the **ffmpeg** from your system - install it with your package manager (Debian / Ubuntu / Pop!_OS: `sudo apt install ffmpeg`), or let **Components &amp; updates** fetch one just for Swale. **Settings &gt; Update yt-dlp** downloads a yt-dlp just for Swale; YouTube downloads also want **deno** (deno.com, also available under Components &amp; updates). Add-ons install with the AppImage's own pip.
- The AppImage adds a **Swale (AppImage)** entry to your app launcher the first time it runs and keeps it pointing at the AppImage if you move it (**Settings → AppImage** turns this off). It also carries its own **playerctl** for song names; **Install the bundled playerctl** copies it out for Swale's use, untick to remove it.
- **Desktop shortcut**: Swale offers one the first time it starts; **Settings → Desktop shortcut** creates or removes it any time.
- Something odd? Start Swale from a terminal (`swale`, or the AppImage) to see its messages and any errors.
<!-- /linux -->
<!-- windows -->
- The Windows version bundles its own Python, Qt and tools in its **bin** folder: **ffmpeg** / **ffprobe**, **yt-dlp** and **deno** (for YouTube). Nothing else to install.
- Recording uses **WASAPI loopback**; track names and cover art use **Windows Media Session**.
- Installed **for me only** (no admin) or **for all users** (Program Files) - either way every Windows user keeps their own settings in %APPDATA%\swale and their own Music / Videos folders.
- **Desktop shortcut**: the installer makes it (one tick box). Swale doesn't offer a second one; **Settings → Desktop shortcut** creates or removes it later. Updating keeps your choice.
- Swale for Windows comes as a setup .exe only (no portable zip).
- Add-ons such as **TTS &amp; Ambience** install with Swale's own Python into %LOCALAPPDATA%\swale\addons.
- Something odd? Start **Swale-debug.bat** (in Swale's folder) to see messages in a console window; errors also go to %LOCALAPPDATA%\swale\swale.log.
<!-- /windows -->
