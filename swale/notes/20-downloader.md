---
title: Downloader
order: 20
summary: Videos and audio from YouTube and 1,000+ sites
---
# Downloader {#downloader}

Paste one or more links (or press **Paste**), pick **Audio** or **Video**, press **Download**.

## Short links {#short-links}

- Short links - **t.co** (X / Twitter), **youtu.be**, **bit.ly**, **tinyurl**, **vm.tiktok.com**, **Suno /s/** share links, **reddit /s/** and other link shorteners - are followed to the real page first, so the right site helper or yt-dlp handles them. The raw log shows *Short link … -> …*.
- A t.co link to a Suno song, for example, ends up as a normal Suno download with title, artist and cover art.

## Downloading again &amp; file names {#download-again}

- **A link you add by hand always downloads**, even if you downloaded it before. Swale never says "Already downloaded" for a single link.
- **Download again**: every finished row has a **Download again** button. It uses the Downloader's *current* settings, so you can grab the same video again in another quality or format. Right-click a row for **Download again**, **Open folder** and **Remove**.
- **Nothing is ever overwritten.** If the name is taken, Swale adds the settings to the name - *Title (720p).mp4*, *Title (1080p 60fps).mkv*, *Song (MP3 320k).mp3* - and if that is taken too, a number: *Title (2).mp4*.
- **Playlists resume**: Swale remembers what a playlist already downloaded and skips those videos next time, so a stopped playlist picks up where it left off. That history is the *only* thing it's used for. **Settings → Download history → Forget download history** clears it (no files are deleted).

## The queue {#queue}

- **Pause / Resume**: stopped half-way? Press **Resume** - finished items are skipped.
- **Clear done** removes finished rows from the list (the files stay).
- **Clear all** empties the whole list. If something is downloading or waiting, Swale asks *"Stop and clear everything?"* first, stops the download and deletes its unfinished *.part* files. **Finished files are never deleted.**
- **Remove** drops the selected rows.

## Formats {#formats}

- **Defaults**: video downloads use **Best available** quality in the **Original (as served)** container (whatever the site sends, no remux); audio downloads use **Original (no re-encode)**.
- **Audio formats**: **Original (no re-encode)** keeps the site's own stream exactly as it is (usually Opus or AAC - the best quality, no conversion). **FLAC** / **ALAC** / **WAV** are lossless containers (they can't add quality the source didn't have, but nothing more is lost). **Opus** is the most efficient lossy format, **AAC (M4A)** plays everywhere including Apple devices, **Vorbis** is the classic OGG format, **MP3** is the safest choice for old players and cars.
- **Video**: up to 2160p (4K), with an optional **frame-rate cap** (60 / 30 / 24 fps) to keep files small. Containers: **MP4** (plays everywhere; H.264 + AAC preferred), **MKV** (holds any codec, subtitles and chapters), **WebM** (VP9/AV1 + Opus, great for the web), **MOV** (H.264 + AAC, for Apple apps and editors) or **Original (as served)**.
- **The container you pick is what you get.** If the site only has streams that don't fit (say, H.264 for a WebM), Swale changes the file after the download - it copies what fits and converts only the rest - and the row shows *Changing to WebM…*. Pick **Original (as served)** to skip that.

## Tips {#downloader-tips}

- **Auto (smart)** pacing waits 2-4 s between videos (5-8 s for playlists of 25+) and slows down by itself if YouTube complains, so big playlists finish instead of getting blocked.
- Strange YouTube errors are usually fixed by updating yt-dlp in **Settings → Components &amp; updates** (or **Update yt-dlp**).
- **Site helpers**: some sites need a little help. **Suno** links (suno.com/song/…, /s/ share links) are handled by Swale itself: title, artist and cover art are added, and the file is saved in the format you picked (choose *Original* for the untouched stream (Opus in M4A for current Suno songs)). For pages yt-dlp doesn't know, Swale looks for an audio / video file on the page as a fallback.
- **Sign in with Firefox (Swale profile)**: for videos that need you to be logged in (age-restricted, members-only), press **Sign in with Firefox (Swale profile)…** - Firefox opens with a separate Swale profile; log in there and close it. Swale then uses only that profile's cookies, never your everyday browser's. **Forget sign-in** deletes that profile.
<!-- windows -->
- **Browser cookies on Windows**: Chrome and Edge lock (and encrypt) their cookie file while they are open, so yt-dlp often can't read it. Use **Firefox** for cookies, or fully close Chrome / Edge first (check the system tray).
<!-- /windows -->
