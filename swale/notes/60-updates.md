---
title: Updates
order: 60
summary: Components & updates, small core updates, roll-back
---
# Updates {#updates}

- **Settings → Components &amp; updates** lists everything Swale relies on: **Swale** itself, **yt-dlp**, **deno**, **ffmpeg**, add-ons and the **Kokoro** runtime and model. **Check all** shows the newest versions with each download's size and the total.
- **Update selected** / **Update all**: each component is backed up first, installed, then tested (e.g. ffmpeg must encode a test sound). If the test fails, Swale puts the old copy back automatically. **Roll back selected** undoes an update by hand.
- Update checks are **cached for 15 minutes**, and if GitHub says "too many requests" Swale waits until GitHub allows it again instead of asking over and over.

## Small core updates {#core-updates}

<!-- linux -->
The **AppImage** can update just Swale's own code: when a release only changes Swale (not Python, Qt or the bundled tools), **Download &amp; install** fetches a small *swale-core* package of a few MB instead of the whole AppImage. Swale tests the new code before using it, restarts, and if the new code can't start twice in a row it goes back to the version inside the AppImage by itself. **Full download instead** gets the complete AppImage as before.
<!-- /linux -->
<!-- windows -->
The Windows version can update just Swale's own code: when a release only changes Swale (not Python, Qt or the bundled tools), **Download &amp; install** fetches a small *swale-core* package of a few MB instead of the whole setup. Swale tests the new code before using it, restarts, and if the new code can't start twice in a row it goes back to the installed version by itself. **Full download instead** gets the complete setup .exe as before.
<!-- /windows -->

The previous core update is kept as a backup, so **Roll back selected** on the Swale row goes back one step.

## Where updates go {#where}

<!-- linux -->
- Updated yt-dlp / deno / ffmpeg go into Swale's own folder (~/.local/share/swale/bin) and are used first; system copies from your package manager are never touched. Rolling back Swale's first copy simply returns to the system one.
- Swale itself: the AppImage gets small core updates or updates in place (with a backup); the **AUR** package updates with your AUR helper (the command is shown - roll back with `sudo pacman -U` and the older package in /var/cache/pacman/pkg).
<!-- /linux -->
<!-- windows -->
- Updated yt-dlp / deno / ffmpeg go into %LOCALAPPDATA%\swale\bin and are used before the copies bundled with Swale (which are never changed). Rolling back Swale's first copy simply returns to the bundled one.
- Swale itself gets small core updates, or runs the new setup .exe for a full update; to go back after a full update, run the previous setup .exe again.
<!-- /windows -->
