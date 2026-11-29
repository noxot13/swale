# Changelog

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
