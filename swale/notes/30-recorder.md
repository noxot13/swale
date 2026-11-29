---
title: Recorder
order: 30
summary: Record what your computer plays, one file per song
---
# Recorder {#recorder}

- Press **Start**, then play your album or playlist. Leave it running - each song becomes its own file.
- **Split when song title changes** (default) follows the player's "now playing" info, so quiet parts never cut a song in two. Files are named *Artist - Title* with album and cover art added.
- Cover art is grabbed the moment the player shows it (even if it arrives a few seconds late), so fast-changing players such as short-video feeds still get the right picture.
- No song info from your player? Switch to **Split on silence** (1.5 s below -50 dB to start with) and turn off crossfade in the player.
- Keep other sounds (notifications, videos) off while recording.
<!-- windows -->
- On Windows the Recorder captures **WASAPI loopback** - exactly what goes to your speakers or headphones. **Default output** follows whatever device Windows is playing on; you can also pick one device.
- Song info and cover art come from **Windows Media Session** (the media overlay you see with the volume keys): Spotify, browsers, the Media Player app and most music apps show up there.
<!-- /windows -->
<!-- linux -->
- On Linux the Recorder records your output's *monitor* through **PipeWire** or **PulseAudio**; song info comes from **playerctl** (MPRIS), or gdbus if playerctl is missing.
<!-- /linux -->

## Ads {#ads}

> **Ads:** The Recorder captures everything your computer plays, ads included. If you're recording from a browser (YouTube, Spotify Web, etc.), use an ad blocker like uBlock Origin so ads don't end up in your files. For YouTube, the Downloader is usually better anyway: it grabs the original audio with no ads.
