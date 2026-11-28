"""Shared audio formats so every tab offers the same choices and quality.

Keys are stable strings saved in settings and presets. "opus" (= Opus 128 kbps) and
"m4a" (= AAC 256 kbps) are the original v0.1-0.3 keys and stay valid.
"""
from __future__ import annotations

SAMPLE_RATE = 48000   # Swale's house default: 48 kHz stereo
CHANNELS = 2
MP3_BITRATES = ["320", "256", "192", "160", "128"]  # kbps, 320 is the default everywhere
OPUS_BITRATES = ["256", "192", "160", "128", "96"]
AAC_BITRATES = ["320", "256", "192", "128"]
VORBIS_BITRATES = ["320", "256", "192", "128"]


def _fmt_table() -> dict[str, tuple[str, str, list[str]]]:
    t: dict[str, tuple[str, str, list[str]]] = {}
    for kb in MP3_BITRATES:
        tail = " (best)" if kb == "320" else " (small)" if kb == "128" else ""
        t[f"mp3_{kb}"] = (f"MP3 — {kb} kbps{tail}", "mp3", ["-c:a", "libmp3lame", "-b:a", f"{kb}k"])
    t["flac"] = ("FLAC (lossless)", "flac", ["-c:a", "flac"])
    t["alac"] = ("ALAC (lossless, Apple M4A)", "m4a", ["-c:a", "alac"])
    t["wav"] = ("WAV (uncompressed)", "wav", ["-c:a", "pcm_s16le"])
    for kb in OPUS_BITRATES:
        key = "opus" if kb == "128" else f"opus_{kb}"
        t[key] = (f"Opus (OGG) — {kb} kbps" + (" (small)" if kb == "96" else ""), "ogg",
                  ["-c:a", "libopus", "-b:a", f"{kb}k"])
    for kb in AAC_BITRATES:
        key = "m4a" if kb == "256" else f"aac_{kb}"
        t[key] = (f"AAC (M4A) — {kb} kbps", "m4a", ["-c:a", "aac", "-b:a", f"{kb}k"])
    for kb in VORBIS_BITRATES:
        t[f"vorbis_{kb}"] = (f"Vorbis (OGG) — {kb} kbps", "ogg", ["-c:a", "libvorbis", "-b:a", f"{kb}k"])
    return t


# key -> (label, extension, codec args).  Order = order shown in dropdowns.
FORMATS: dict[str, tuple[str, str, list[str]]] = _fmt_table()
DEFAULT_FORMAT = "mp3_320"
# Families, for separators in dropdowns and for the Notes tab.
FAMILIES = [("MP3", [k for k in FORMATS if k.startswith("mp3_")]),
            ("Lossless", ["flac", "alac", "wav"]),
            ("Opus", [k for k in FORMATS if k.startswith("opus")]),
            ("AAC", [k for k in FORMATS if k == "m4a" or k.startswith("aac_")]),
            ("Vorbis", [k for k in FORMATS if k.startswith("vorbis_")])]
RATES = [("48 kHz", 48000), ("44.1 kHz", 44100)]
CHANNEL_CHOICES = [("Stereo", 2), ("Mono", 1)]
# Formats whose containers can carry embedded cover art via ffmpeg.
COVER_ART_EXT = {"mp3", "m4a", "flac", "ogg", "opus"}  # Ogg via METADATA_BLOCK_PICTURE
LOSSLESS = {"flac", "alac", "wav"}


def format_ext(fmt: str) -> str:
    return FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])[1]


def format_label(fmt: str) -> str:
    return FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])[0]


def format_codec(fmt: str) -> str:
    """ffmpeg encoder name of a format key."""
    args = FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])[2]
    return args[args.index("-c:a") + 1]


def format_kbps(fmt: str) -> int | None:
    args = FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])[2]
    if "-b:a" in args:
        return int(args[args.index("-b:a") + 1].rstrip("k"))
    return None


def short_label(fmt: str) -> str:
    """Compact label: 'MP3 320k', 'FLAC', 'Opus 128k' ..."""
    fam = {"libmp3lame": "MP3", "flac": "FLAC", "alac": "ALAC", "pcm_s16le": "WAV", "libopus": "Opus",
           "aac": "AAC", "libvorbis": "Vorbis"}.get(format_codec(fmt), fmt.upper())
    kb = format_kbps(fmt)
    return f"{fam} {kb}k" if kb else fam


def fill_format_combo(combo, current: str | None = None, extra_top: list[tuple[str, str]] | None = None) -> None:
    """Fill a QComboBox with every shared format, grouped by family with separators."""
    combo.blockSignals(True)
    combo.clear()
    for label, key in extra_top or []:
        combo.addItem(label, key)
    for i, (_fam, keys) in enumerate(FAMILIES):
        if i or extra_top:
            combo.insertSeparator(combo.count())
        for k in keys:
            combo.addItem(FORMATS[k][0], k)
    idx = combo.findData(current if current is not None else DEFAULT_FORMAT)
    combo.setCurrentIndex(idx if idx >= 0 else max(0, combo.findData(DEFAULT_FORMAT)))
    combo.blockSignals(False)


def ffmpeg_audio_args(fmt: str = DEFAULT_FORMAT, rate: int | None = SAMPLE_RATE,
                      channels: int | None = CHANNELS) -> list[str]:
    """ffmpeg output args for a shared format. rate/channels None/0 = keep original."""
    _, ext, args = FORMATS.get(fmt, FORMATS[DEFAULT_FORMAT])
    args = list(args)
    if "libopus" in args:
        rate = 48000  # Opus only runs at 48 kHz (and lower speech rates)
    if rate:
        args += ["-ar", str(int(rate))]
    if channels:
        args += ["-ac", str(int(channels))]
    if ext == "mp3":
        args += ["-id3v2_version", "3"]
    return args


def ffmpeg_mp3_args(kbps: str | int = "320") -> list[str]:
    """MP3 CBR at the chosen bitrate, 48 kHz, stereo (kept for compatibility)."""
    return ffmpeg_audio_args(f"mp3_{int(kbps)}")


# yt-dlp --audio-format names for a shared key (Downloader)
def ytdlp_audio_format(fmt: str) -> tuple[str, str | None]:
    """-> (yt-dlp --audio-format, --audio-quality or None)."""
    codec = format_codec(fmt)
    name = {"libmp3lame": "mp3", "flac": "flac", "alac": "alac", "pcm_s16le": "wav", "libopus": "opus",
            "aac": "m4a", "libvorbis": "vorbis"}[codec]
    kb = format_kbps(fmt)
    return name, (f"{kb}K" if kb else None)


# Backwards-compatible view used by older code: key -> (label, ext, full args)
AUDIO_FORMATS = {k: (v[0], v[1], ffmpeg_audio_args(k)) for k, v in FORMATS.items()}
