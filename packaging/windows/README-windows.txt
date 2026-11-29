Swale @VERSION@ for Windows 10 / 11 (64-bit)
=============================================

Start Swale from the Start menu (or Swale.exe in this folder). Everything Swale needs
is inside this folder:
  python\  - Swale and its own Python + Qt
  bin\     - ffmpeg, ffprobe, ffplay, yt-dlp and deno (used automatically)

Your settings live in %APPDATA%\swale, add-ons and Swale's own yt-dlp updates in
%LOCALAPPDATA%\swale, recordings and downloads in Music\Swale and Videos\Swale.

Troubleshooting: run Swale-debug.bat to see messages in a console window. Errors from
normal starts are written to %LOCALAPPDATA%\swale\swale.log.

Windows SmartScreen may warn the first time ("Windows protected your PC") because this
build isn't code-signed: click "More info" -> "Run anyway".

The manual (Notes -> Open notes) opens in your web browser and works offline.
