# Changelog

## 0.8.0 — 3 December 2026

Bug-fix release (review of 0.7.0). No new features; settings, queue and add-ons carry over.

### Downloader queue
- A download that raises (output folder can't be created on an unplugged drive / full disk / no permission, or any other unexpected error) is marked **Failed** with a plain explanation and the queue goes on with the next row; before, the worker thread died silently, the row stayed "Queued"/"Downloading" and the queue said "0 done". Rows left "Downloading" when the worker ends are set to **Paused** ("Interrupted - press Resume").
- `queue.json` is written under one lock through a unique temporary file and `os.replace`; the shared `queue.tmp` could be swapped away by a second writer (FileNotFoundError that killed the worker or the link-expander). A failed save is logged and shown once instead of crashing.
- One bad link no longer aborts "add links" for the rest (each link falls back to a plain row).
- **Start** while the worker is still stopping no longer joins it for 5 s on the GUI thread (window freeze, and nothing running afterwards): the queue restarts by itself when the old worker ends. **Clear all** waits at most 2 s, then cleans up partial files in the background.

### Converter / container change
- ffmpeg runs with `-nostdin -nostats -loglevel error` and its messages are read while it runs, so a long re-encode (WebM/MKV) can't fill the pipe and hang at "Changing to WebM…".

### Settings
- Saved every 10 s when something changed, on log-out / shutdown (`aboutToQuit`) and on SIGTERM / SIGINT / SIGHUP - not only when the window is closed. Identical saves are skipped.
- `settings.json.bak` keeps the previous good file; a damaged settings file is kept as `settings.damaged-<time>.json` and the backup is used (status bar note). A settings file that is valid JSON but not an object, or a non-numeric `settings_version`, no longer stops Swale from starting.

### One Swale at a time
- A lock file in Swale's config folder (QLockFile, stale locks from crashes are taken over); a second start asks the open Swale to come to the front (and open the tab it was asked for) via a local socket and quits. A restart after an update (`--restarted`) waits up to 20 s for the old Swale to close. `SWALE_ALLOW_MULTIPLE=1` switches it off.

### Updates
- **AppImage / Windows full updates** are installed only when the release's checksum (`<file>.sha256` or `SHA256SUMS`) was found and matches; before, a checksum that couldn't be fetched meant "install unchecked". A bare checksum line is only accepted from `<file>.sha256`, never from a `SHA256SUMS` list. Windows downloads go to a private temp folder and are size-checked.
- **Add-on downloads** always need a checksum (an online-list entry without `sha256` falls back to the release's `SHA256SUMS`).
- **yt-dlp / deno / ffmpeg** updates are checked against the checksum file their projects publish (`SHA2-256SUMS`, `<file>.sha256sum`, `checksums.sha256`) when there is one; every download is compared with its announced size.
- **Core update safety net**: closing Swale only confirms the core that is actually running (installing a newer core and then closing the old one used to mark the new, never-started core "good"). Installing a core update while running from the old core keeps the running session's imports working until the restart.
- The update dialog no longer stays on "Checking…" when the check itself fails; the Components panel always becomes usable again after an error.

### Hot-fixes
- Swale's own helper processes (self-checks, add-on tests, the Windows recorder helper) set `SWALE_CHILD=1` and no longer count as starts of a hot-fix / core update on trial - that alone could switch a good fix off.
- A fix is confirmed after 8 s of running (was 60 s), like core updates.
- The loader no longer fails silently when a fix's `state.json` is missing.
- **Remove hot-fix** also works for a fix that was switched off; a removed fix is remembered and not installed again from the online list (installing it by file clears that). New **Switch hot-fix on again** button.
- The "hot-fix was switched off" status-bar note works again (it crashed on a number).

### Add-ons
- One install per add-on at a time (start-up restore and an Install / Update click could replace each other's files); a second request finds the version already installed.
- After the download, the progress line says the add-on is being checked and test-started instead of sitting at "100 %".
- The Add-ons tab looks for add-on updates whenever a newer online list arrives, not once 45 s after start-up.
- Model downloads: a finished `.part` file that the server answers with "416 Range Not Satisfiable" is completed (or restarted when it doesn't fit) instead of failing on every try.

### Recorder
- The capture program's messages are read while recording (a chatty `pw-record` / `parec` could stall after 64 KB).
- Each recording has its own stop flag (an old now-playing poller can't be revived); pressing Record while the last recording is still being saved shows a note instead of doing nothing.

### AI Images 0.8.0 (needs Swale 0.7.0+)
- The stats poller is per session: a quick Stop → Start no longer leaves the new session without stats, and an old poller can't clean up the new ComfyUI.
- The in-session gallery list keeps the same 300-picture cap as the saved gallery.
- Model downloads: the 416 fix above.

## 0.7.0 — 1 December 2026

### Add-ons
- **Not part of the download any more**: the AppImage, the Windows installer and the AUR package carry no add-on code. **Install** on an add-on card downloads `swale-addon-<id>-<ver>.zip` (from the signed online list's known-good entry, else the latest GitHub release, checked against `SHA256SUMS`) into the user's data folder, loads it without a restart and then runs the add-on's own setup. Offline: **Install add-on package…**.
- **Migration**: after updating from 0.6 (full or core update), an add-on that was set up (its packages / settings are still there) is downloaded again by itself; an add-on copy older than the online list's `min_version` is brought up to date (the old copy becomes the backup).
- **One rollback copy**: exactly one previous copy per add-on; extra backups are cleaned at start-up, and the backup goes once the new version has proven itself (unchanged rule: a few successful uses over about a week). Outdated copies (not newer than a shipped one in a source checkout) are removed.
- **Blocklist**: an add-on version the online list withdraws is never loaded, can't be installed, and is rolled back to its backup (or removed).
- TTS & Ambience **0.7.0** (still runs on Swale 0.5.0+), AI Images **0.7.0** (needs Swale 0.7.0).

### Online fixes & tips (new)
- **Signed online config** (`remote/config.json` + `.sig` on GitHub, Ed25519; built-in copy `swale/remote_default.json`): starter models, GPU / PyTorch lists, add-on known-good versions and blocklist, tips, prompt snippets, short-link / site rules, feature switches (e.g. `site:suno`) and an update message. Anti-rollback (`issued`), `min_swale`, fetched at most every 12 hours, never blocks start-up.
- **Hot-fixes**: signed packages that replace one or two `.py` files of this exact version; tried with a test start, used from the next start, switched off by themselves when Swale doesn't start cleanly with them, one previous fix kept, other versions' fixes cleaned up. Program Files / AppImage / pacman-owned files are never changed - everything lives in the user's data folder.
- **Site plug-ins**: site helpers (Suno) are separately updatable, signed plug-ins. If a plug-in fails or is switched off, Swale tries yt-dlp, then the generic page grabber.
- **Overrides folder**: the user's own `config.json` (merged on top of the online list) and `snippets.json`.
- Settings card **Online fixes & tips**: status, Check now, Install fix file…, Remove hot-fix, Open overrides folder, switches.

### Downloader
- **Suno** public song links work again. Suno now serves an encrypted playback stream, and the old CDN MP3/MP4 addresses return HTTP 403. Swale uses the same public rights request the website player uses (no login) and saves a normal file.
- **Paste** and **Download** sit right under the links box; the **Browser cookies** label sits beside its dropdown.
- **Any redirecting link** is followed (generic HTTP / meta-refresh / JavaScript redirects) when neither a site helper nor yt-dlp knows the address.
- **yt-dlp weekly auto-update** of Swale's own copy (Settings → Updates; system / pacman copies are never touched).

### AI Images 0.7.0
- **Get models…**: Civitai, civitai.red and Hugging Face links (model pages, single files, repo trees) or direct links → the right `models/` folder (auto-picked, changeable; all-in-one vs. model-only files moved after download), with the text encoders / VAE the model family needs (Krea 2, Flux, Anima). Optional **Civitai API key** and **Hugging Face token**, stored only locally (`keys.json`, mode 600) and only sent to their own host (dropped on cross-host redirects).
- **Starter models by graphics memory** (≤ 8 GB / built-in graphics / CPU, 8–12 GB incl. **Krea 2 Turbo FP8** and **Flux.1 Schnell GGUF**, 16 GB +) from the signed online list with a built-in fallback; VRAM read from nvidia-smi, the amdgpu sysfs or the Windows registry.
- **Download all** for missing files; free-space check before model downloads.
- Model lists **filtered by type and role** (by file name; never empty) with **Show all files**; **.gguf** models via ComfyUI-GGUF's UnetLoaderGGUF.
- **Prediction**: Auto / eps / v-prediction / v-prediction + zero terminal SNR (ModelSamplingDiscrete); Auto reads `vpred` / `zsnr` from the file name.
- **Live preview** while generating (ComfyUI `--preview-method auto`, binary websocket frames), with a switch.
- **Prompt snippets** (online list + your own `snippets.json`).
- Viewer shows the picture's **real pixel size**.
- **AMD on Windows**: AMD's own PyTorch (`stable.repo.amd.com/rocm/whl-next`, `torch[device-gfxNNNN]`) picked automatically by card name from the online list (built-in fallback), newest torch with a matching torchvision checked online, unpinned fallback when offline.
- **Built-in AMD graphics on Linux**: gfx target read from the ROCm driver, `HSA_OVERRIDE_GFX_VERSION` from the online list (your own value wins), a **graphics test** after installing, the processor as fallback, **Try the graphics again**.
- **PyTorch install**: live progress (pip `--progress-bar raw`: package, MB, %), pip's TMPDIR and cache inside Swale's data folder, free-space check first.
- Notes: model folders, Get models, keys for mature / gated models, prediction, live preview, AMD.

### Desktop integration
- **Windows taskbar**: the Start-menu / Desktop shortcuts carry Swale's AppUserModelID (`Swale.exe --set-aumid`, called by the installer and by Swale's own shortcut), so the running window groups with its icon.
- **AppImage**: **Add Swale to app menu** / **Remove from app menu** buttons.
- The update dialog's **Download & install** button shows its "&" (Qt mnemonic fixed).

### Packaging
- Official add-ons are excluded from the wheel (and so from the AppImage, the Windows installer and the AUR package) and from the core update zip; they are released as separate zips.
- Runtime stays **2**: 0.6.0 installs can take the 0.7.0 core update (pure-Python Ed25519, no new dependencies).
- `tools/swale-sign.py` signs / verifies files and makes keys; the public key is built into `swale/core/trust.py`.

## 0.6.0 — 29 November 2026

### Layout (every tab)
- Every tab is made of **cards** with the label above each control and a short help line under it. Drag a card by its **⠿** handle to move it (the teal line shows where it lands, also into the other column on a wide window); right-click the handle for **Move up / Move down / Move to the other column / Automatic height / Reset layout**.
- **Resizable**: drag a card's bottom edge to make it taller (never shorter than its content; double-click for automatic height) and the gap between the two columns to change their widths (QSplitter with minimum sizes).
- The layout is remembered per tab (`card_layouts` in the settings). **Reset layout** at the top right of each tab, and **Settings → Layout → Reset all tab layouts**.
- **Mouse wheel**: dropdowns, number boxes and sliders that you haven't clicked into pass the wheel on to the page, so scrolling never gets stuck on a control (app-wide, add-ons included). Clicked into, the wheel changes the value as before.

### Downloader
- **The container you pick is what you get**: WebM no longer arrives as .mp4. When the site's streams don't fit, Swale copies what fits and converts only the rest after the download (*Changing to WebM…*).
- **MOV** container (H.264 + AAC preferred).
- **Short links** are followed before yt-dlp or a site helper sees them: t.co, youtu.be, bit.ly, tinyurl, vm.tiktok.com, Suno /s/, reddit /s/ and other shorteners (generic redirect + meta-refresh following). A t.co link to a Suno song becomes a normal Suno download.

### Converter
- **Video formats**: Shrink, Upscale and the new **Convert video (another format, same size)** save as **MP4, MKV, WebM (VP9 + Opus) or MOV**. VP9 added to the codecs (CPU, libvpx-vp9).
- **Upscale** gets the same quality and Advanced video options as Shrink.
- **Change container** works between every pair of **MP4, MKV, MOV and WebM**. When the streams don't fit (for example H.264 into WebM), the row explains why and **Convert them fully instead** re-encodes only what has to change. Subtitles become mov_text (MP4 / MOV) or WebVTT (WebM).
- New **GIF** section: video preview with play / pause and a timeline (Qt Multimedia; still frames from ffmpeg if it's missing), **Set start / Set end**, **Play selection**, frame rate, width, quality and loop. **GIF** (palettegen + paletteuse in one pass), **animated WebP**, and **GIF / animated WebP → MP4 or WebM**. The **Result** card plays what you made and can load it back as the clip.
- New **Images** section: **PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO and still GIF** in any direction, single files, drag & drop or whole folders (with subfolders). Quality, lossless (WebP / AVIF / HEIC), resize (longest side, percent, width, height, exact), background colour for formats without transparency. **Strip metadata** is optional and off by default. **ICO** with the sizes you tick (16–256 px, all on), made square by padding or cropping, small sizes sharpened. **Linux icon set**: one PNG per hicolor size (16–512 px).

### Add-ons
- **Install add-on package…** checks and installs on a worker thread with a busy bar, so the window never stops responding (the TTS self-test can take a while).
- **AI Images 0.6.0**: uses Swale's cards (drag, resize, remembered layout, Reset layout); still runs on Swale 0.5.1 with its own simpler cards.
- **TTS & Ambience 0.6.0**: the same cards (labels above controls, drag, resize, remembered layout, Reset layout) and the mouse-wheel fix; otherwise unchanged. On Swale 0.5.x it keeps the earlier form layout.

### Packaging
- New dependencies: **Pillow** + **pillow-heif** (HEIC) and **Qt Multimedia**. The AppImage and the Windows installer bundle them (Qt Multimedia with its FFmpeg plugin); the AUR package depends on `python-pillow`, `python-pillow-heif`, `qt6-multimedia` and `qt6-multimedia-ffmpeg` (all in the official repos). A pip install without pillow-heif still works, HEIC is then greyed out.
- The runtime number goes to **2**: 0.5.x installs need the full 0.6.0 AppImage / installer once (small core updates resume after that).

## 0.5.1 — 29 November 2026

### AI Images (new optional add-on, 0.5.1)
- A new **AI Images** tab in Swale's look: model type, model files, LoRAs (up to 4), prompt and negative prompt, size presets, steps, CFG, sampler, scheduler, seed (random or fixed, **Use last seed**), batch size and runs. Every setting has a one-line explanation. Presets, its own save folder, and a results gallery (open, open folder, **Use these settings again**, copy seed).
- **Model types** with sensible starting settings each, remembered separately: **Checkpoint** (SDXL / Pony / Illustrious / SD 1.5; VAE override, CLIP skip), **Diffusion model** (Krea 2: qwen3vl_4b text encoder `krea2` + qwen_image_vae; Flux: clip_l + t5xxl + FluxGuidance) and **Anima** (UNETLoader + qwen_3_06b_base via CLIPLoader `stable_diffusion` + qwen_image_vae, no CLIP skip).
- Swale reads model file headers and **spots the wrong model type** (for example an Anima or model-only file under Checkpoint), then offers **Switch to Anima / Diffusion model**. ComfyUI errors get plain-language tips.
- **Missing files** (for example Anima's text encoder) are named with their purpose, size, exact folder and download link. **Models are never downloaded automatically**: *Download it for me* only runs when you press it and confirm.
- Runs on **ComfyUI** through its HTTP + websocket API (progress bar, **Cancel**). **Install** in the Add-ons tab finds an existing ComfyUI (*~/ComfyUI*, Stability Matrix incl. portable and custom library folders, Windows: *C:\ComfyUI*, ComfyUI portable, **ComfyUI Desktop**). You can also browse to a folder, or let Swale download a separate ComfyUI with the right PyTorch build (NVIDIA CUDA 13.0 / 12.6, AMD ROCm 7.2 on Linux, Intel XPU, CPU; AMD on Windows gets a clear note). PyTorch and ComfyUI are never part of Swale itself. Advanced: extra models folder (ComfyUI or Stability Matrix layout), port, extra launch options.
- One **Start image engine (ComfyUI)** / **Stop image engine (ComfyUI)** button with a status line (**Starting… / Running · graphics memory in use … / Stopped**). **Generate** starts it when needed, and the button shows that. **The ComfyUI Swale started always stops when Swale closes**, even if Swale crashes or is killed (Linux: kernel parent-death signal; Windows: a job object), and a leftover from an earlier crash is cleaned up at the next start. A ComfyUI you started yourself is offered for use and **never stopped**.
- Add-on updates (`swale-addon-images-<ver>.zip`) are checked like TTS: a backup is kept, then the engine is started and checked for every node the tab needs (plus a tiny 64×64 test picture if a checkpoint is set up). If the check fails, Swale rolls back automatically.
- Its own manual pages: what it is, installing, models and where files go, every setting, troubleshooting.

### Core
- **Notes tab:** the quick tips zoom with **Ctrl + mouse wheel**, **Ctrl + / Ctrl -**, and **Ctrl 0** to reset (remembered).
- Add-ons can ask questions before installing (used by AI Images' "which ComfyUI?" window) and can explain what Remove keeps. Add-ons without Python packages no longer show an empty runtime component.

## 0.5.0 — 29 November 2026

### Downloader: downloading again
- A link you add by hand **always downloads**, even if it was downloaded before ("Already downloaded" is gone for single links).
- **Nothing is ever overwritten.** When the name is taken, the new file gets the download settings in its name (`Title (720p).mp4`, `Song (MP3 320k).mp3`, `Title (1080p 60fps).mkv`), then a number (`Title (2).mp4`). Subtitles and thumbnails keep matching names.
- Finished rows have a **Download again** button (uses the settings currently picked; keeps the row's playlist folder). Right-click a row for **Download again / Open folder / Remove**.
- **Clear all** empties the queue. If something is downloading or waiting it asks *"Stop and clear everything?"*, stops the download and deletes its unfinished `.part` files. Finished files are never deleted. **Clear Done** is unchanged.
- The download history (archive) is now only used to **resume playlists**; single downloads are still noted in it so a later playlist run skips them. **Settings → Download history → Forget download history** clears it (no files are deleted).

### Defaults and labels
- New Downloader defaults: video **Best available** + **Original (as served)**, audio **Original (no re-encode)**. Settings from 0.4 that were still on the old defaults (MP3 320 / MP4) move to the new ones; choices you made yourself are kept.
- No more "(best)" / "(small)" tags in any dropdown, and no "Default: …" hint lines.

### Updates
- **Small core updates** for the AppImage and Windows: when a release only changes Swale's own code, Swale downloads a `swale-core-<ver>-rt<N>.zip` of a few MB instead of the whole AppImage / setup, checks it against `SHA256SUMS`, test-imports it and uses it after a restart. A core that fails to start twice is skipped automatically (Swale falls back to the bundled code and says so). **Full download instead** is always offered; one previous core is kept for **Roll back**. AUR and source installs are unchanged.
- Update checks are **cached for 15 minutes**, and a GitHub rate limit (403 / 429) puts Swale into a cool-down until GitHub's reset time instead of retrying.
- **Windows:** one desktop shortcut only — Swale no longer offers a second one on first start (the installer's checkbox is the offer); the installer removes a duplicate user/public copy and keeps your choice on upgrades. No portable zip any more (setup .exe only).

### TTS & Ambience 0.5.0
- One **Start TTS engine (Kokoro)** / **Stop TTS engine (Kokoro)** button with a status line (**Running · using 1.2 GB** / **Stopped**). Make audio and Preview start the engine when needed; closing Swale (or removing the add-on tab) always unloads it.
- After every add-on or Kokoro-runtime update Swale **speaks a short test clip**; if that fails, the previous version is restored automatically and a pop-up says so.
- One backup per add-on, deleted automatically once the new version has proven itself (7+ days and 3 successful renders, or 30 days).
- Python requirements stay unpinned (`>=`); the test clip is the safety net.
- The add-on's help moved to Markdown pages inside the add-on (`tts/notes/*.md`), so an add-on update brings its own help.

### Notes
- The Notes tab now has a big **Open notes** button and a few quick tips. The full manual opens in your default browser: an offline HTML page in Swale's colours with a sticky sidebar, live search with highlighting, collapsible sections and deep links (`…/index.html#download-again`).
- The manual is built from one Markdown file per topic (`swale/notes/*.md`, inline HTML allowed, per-OS blocks) by a tiny built-in renderer — no QtWebEngine, no new dependencies. Installed add-ons (official or your own, via `notes_dir()`) add their own pages.
- Every section is updated for 0.5.0, including the Recorder tip about ads and ad blockers.

### For add-on authors
- `SwaleAddon.notes_dir()` / `OfficialAddon.notes_dir()` (a `notes/` folder next to the code) for manual pages, `OfficialAddon.selftest()` for the post-update test, and `swale.ui.engine_toggle.EngineToggle` for a one-button Start / Stop of a heavy engine.

## 0.4.0 — 28 November 2026
- First public release: Downloader, Recorder, Converter, optional TTS & Ambience add-on, Components & updates; AUR bundle, AppImage and Windows builds.
