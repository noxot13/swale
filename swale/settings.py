"""Tiny JSON settings store at ~/.config/swale/settings.json."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from swale.paths import config_dir, default_folders

SETTINGS_VERSION = 4
FOLDER_KEYS = ("dl_audio_dir", "dl_video_dir", "rec_dir", "conv_out_dir", "tts_out_dir")

DEFAULTS: dict[str, Any] = {
    "settings_version": SETTINGS_VERSION,
    "window_geometry": None,
    "last_tab": "Downloader",
    "shortcut_prompted": False,
    # Downloader
    "dl_mode": "audio",
    "dl_audio_quality": "orig",      # shared format key, or "orig" (no re-encode) - 0.5 default
    "dl_video_quality": "best",      # Best available
    "dl_container": "original",      # original (as served) | mp4 | mkv | webm - 0.5 default
    "dl_fps": "",              # "" = any, else frame-rate cap
    "dl_cookies": "none",
    "dl_subtitles": False,
    "dl_auto_subs": True,
    "dl_delay_mode": "auto",   # auto | custom
    "dl_delay": 3,
    "dl_advanced_open": False,
    "ytdlp_source": "auto",    # auto | system | managed
    # Recorder
    "rec_source": "",
    "rec_format": "mp3_320",
    "rec_split_mode": "title",  # title | silence | none
    "rec_silence_db": -50,
    "rec_silence_sec": 1.5,
    "rec_min_track_sec": 5,
    "rec_rate": 48000,
    "rec_channels": 2,
    "rec_tag": True,
    # Converter
    "conv_mode": "audio",      # audio | shrink | remux
    "conv_format": "mp3_320",
    "conv_shrink_preset": "balanced",
    "conv_encoder": "auto",    # auto | gpu | cpu
    "conv_remux_to": "mp4",
    "conv_same_dir": False,
    "conv_rate": 48000,        # 0 = keep original
    "conv_channels": 2,
    "conv_upscale_to": 1080,
    "conv_crf": 0,             # 0 = preset
    "conv_res": 0,             # 0 = preset, -1 = keep original, else short side
    "conv_fps": 0,
    "conv_vcodec": "h264",
    "conv_speed": "medium",
    "conv_acodec": "aac",      # aac | opus | mp3 | copy (keep original audio)
    "conv_akbps": 320,
    "conv_video_adv_open": False,
    # Tools / updates
    "appimage_launcher": True,   # AppImage: keep "Swale (AppImage)" in the app launcher
    "playerctl_bundled": False,  # AppImage: use the playerctl copy that ships inside it
    # Online fixes & tips (0.7)
    "remote_config": True,        # read the signed online config (starter models, tips, fixes)
    "auto_hotfix": True,          # install signed hot-fixes / site plug-ins it lists
    "ytdlp_auto_update": True,    # weekly check of Swale's own yt-dlp copy
    "ytdlp_auto_checked": 0,
    # Add-ons
    "addons_enabled": [],
}

# v0.1 defaults that should move to the new Swale-named folders.
_OLD_DEFAULT_TAILS = {
    "dl_audio_dir": ("Music", "Downloads"),
    "dl_video_dir": ("Videos", "Downloads"),
    "rec_dir": ("Music", "Recordings"),
    "conv_out_dir": ("Music", "Converted"),
}


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or (config_dir() / "settings.json")
        self._lock = threading.Lock()
        self._data: dict[str, Any] = dict(DEFAULTS)
        self._written = ""                  # the text last written / read (save() skips identical writes)
        self.load_note = ""                 # set when settings.json was damaged and a backup was used
        saved = self._read(self.path)
        if saved is None and self.path.exists():
            # damaged (half-written, edited by hand ...): keep a copy, use the last good backup
            try:
                import time as _t
                bad = self.path.with_name(f"settings.damaged-{_t.strftime('%Y%m%d-%H%M%S')}.json")
                self.path.replace(bad)
            except OSError:
                bad = None
            saved = self._read(self._bak_path())
            self.load_note = ("Your settings file was damaged" + (f" (kept as {bad.name})" if bad else "")
                              + ("; the last good copy was used." if saved is not None else
                                 "; Swale started with its default settings."))
        saved = saved or {}
        self._data.update(saved)
        dirty = self._migrate(saved)
        # Folder defaults: look up the OS user folders once, only if missing.
        missing = [k for k in FOLDER_KEYS if not self._data.get(k)]
        if missing:
            folders = default_folders()
            for k in missing:
                self._data[k] = folders[k]
            dirty = True
        if dirty:
            try:
                self.save()
            except OSError:
                pass

    def _bak_path(self) -> Path:
        return self.path.with_name(self.path.name + ".bak")

    @staticmethod
    def _read(p: Path) -> dict | None:
        """The saved settings, or None when the file is missing or not a JSON object."""
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    @staticmethod
    def _version(saved: dict) -> int:
        try:
            return int(saved.get("settings_version", 1))
        except (TypeError, ValueError):
            return 1

    def _migrate(self, saved: dict) -> bool:
        if not saved or self._version(saved) >= SETTINGS_VERSION:
            return False
        if self._version(saved) >= 2:          # v2 -> v3 (Swale 0.4)
            q = str(saved.get("dl_audio_quality", ""))
            if q.isdigit():
                self._data["dl_audio_quality"] = f"mp3_{q}"
            self._migrate_v4(saved)
            self._data["settings_version"] = SETTINGS_VERSION
            return True
        for key, tail in _OLD_DEFAULT_TAILS.items():
            val = saved.get(key)
            if val and Path(val).parts[-2:] == tail:
                self._data[key] = ""  # re-derive the new Swale-named default
        if saved.get("conv_out_dir", None) == "":
            self._data["conv_same_dir"] = True
        if "rec_split" in saved and not saved.get("rec_split"):
            self._data["rec_split_mode"] = "none"
        if isinstance(saved.get("last_tab"), int):
            self._data["last_tab"] = "Downloader"
        fmt = saved.get("conv_mp3_quality")
        if fmt in ("320", "192", "128"):
            self._data["conv_format"] = f"mp3_{fmt}"
        if saved.get("conv_mode") == "mp3":
            self._data["conv_mode"] = "audio"
        q = str(saved.get("dl_audio_quality", ""))
        if q.isdigit():
            self._data["dl_audio_quality"] = f"mp3_{q}"
        for k in ("rec_split", "rec_mpris_names", "conv_mp3_quality"):
            self._data.pop(k, None)
        self._migrate_v4(saved)
        self._data["settings_version"] = SETTINGS_VERSION
        return True

    def _migrate_v4(self, saved: dict) -> None:
        """Swale 0.5: the Downloader's defaults became Original audio and Best available video in
        its Original (as served) container. Settings still on the old defaults (MP3 320 / MP4)
        move to the new ones; anything else someone picked stays as it was."""
        if self._version(saved) >= 4:
            return
        if str(self._data.get("dl_audio_quality")) in ("mp3_320", "320"):
            self._data["dl_audio_quality"] = DEFAULTS["dl_audio_quality"]
        if self._data.get("dl_container") == "mp4":
            self._data["dl_container"] = DEFAULTS["dl_container"]

    def get(self, key: str, default: Any = None) -> Any:
        v = self._data.get(key, DEFAULTS.get(key, default))
        return default if v is None and default is not None else v

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value

    def save(self) -> bool:
        """Write settings.json (atomically). Nothing is written when nothing changed since the last
        write; the previous file is kept as settings.json.bak. Returns True when it wrote."""
        with self._lock:
            text = json.dumps(self._data, indent=2, default=str)
            if text == self._written and self.path.exists():
                return False
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            if self.path.exists():
                try:
                    import shutil
                    shutil.copyfile(self.path, self._bak_path())
                except OSError:
                    pass
            tmp.replace(self.path)
            self._written = text
            return True

    save_if_changed = save
