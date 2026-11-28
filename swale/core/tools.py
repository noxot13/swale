"""Detect external tools (ffmpeg, GPU encoders, yt-dlp, playerctl, ...)."""
from __future__ import annotations

import glob
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache

from swale.platform import get_platform
from swale.platform.base import popen_flags

# Hardware H.264 encoders, in order of preference per OS.
HW_ENCODERS = {
    "h264_nvenc": "NVIDIA NVENC",
    "h264_vaapi": "VA-API (AMD / Intel)",
    "h264_amf": "AMD AMF",
    "h264_qsv": "Intel Quick Sync",
    "h264_videotoolbox": "Apple VideoToolbox",
}
CPU_ENCODER = "libx264"


def _candidates() -> list[str]:
    if sys.platform == "win32":
        return ["h264_nvenc", "h264_amf", "h264_qsv"]
    if sys.platform == "darwin":
        return ["h264_videotoolbox"]
    return ["h264_nvenc", "h264_vaapi", "h264_qsv"]


def vaapi_devices() -> list[str]:
    return sorted(glob.glob("/dev/dri/renderD*"))


@lru_cache(maxsize=1)
def compiled_encoders() -> frozenset[str]:
    ff = shutil.which("ffmpeg")
    if not ff:
        return frozenset()
    try:
        r = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20,
                           **popen_flags())
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    names = set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6:
            names.add(parts[1])
    return frozenset(names)


def _try_encode(args_before: list[str], vf: list[str], enc_args: list[str]) -> bool:
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    cmd = [ff, "-hide_banner", "-loglevel", "error", *args_before, "-f", "lavfi", "-i",
           "color=c=black:s=256x256:d=0.2", *vf, *enc_args, "-f", "null", "-"]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=20, **popen_flags()).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@lru_cache(maxsize=None)
def encoder_works(name: str) -> bool:
    """True only if the encoder actually runs on this machine (not merely compiled in)."""
    if name not in compiled_encoders():
        return False
    if name == "h264_vaapi":
        return bool(working_vaapi_device())
    if name.endswith("_vaapi"):
        dev = working_vaapi_device()
        return bool(dev) and _try_encode(["-vaapi_device", dev], ["-vf", "format=nv12,hwupload"], ["-c:v", name])
    return _try_encode([], [], ["-c:v", name])


@lru_cache(maxsize=1)
def working_vaapi_device() -> str | None:
    if "h264_vaapi" not in compiled_encoders():
        return None
    for dev in vaapi_devices():
        if _try_encode(["-vaapi_device", dev], ["-vf", "format=nv12,hwupload"], ["-c:v", "h264_vaapi"]):
            return dev
    return None


@lru_cache(maxsize=1)
def hardware_encoders() -> tuple[str, ...]:
    """Working hardware H.264 encoders, best first."""
    return tuple(e for e in _candidates() if encoder_works(e))


def best_hw_encoder() -> str | None:
    hw = hardware_encoders()
    return hw[0] if hw else None


def nvenc_available() -> bool:
    return encoder_works("h264_nvenc")


def pick_encoder(choice: str = "auto") -> str:
    """choice: auto | gpu | cpu  ->  concrete ffmpeg encoder name."""
    if choice == "cpu":
        return CPU_ENCODER
    return best_hw_encoder() or CPU_ENCODER


def encoder_label(name: str | None) -> str:
    if not name or name == CPU_ENCODER:
        return "CPU (libx264)"
    if name in ("libx265", "libsvtav1", "libaom-av1"):
        return f"CPU ({name})"
    if name.startswith(("hevc_", "av1_")):
        fam, hw = name.split("_", 1)
        return f"{HW_ENCODERS.get('h264_' + hw, hw)} ({'HEVC' if fam == 'hevc' else 'AV1'})"
    return HW_ENCODERS.get(name, name)


@dataclass
class ToolReport:
    ffmpeg: str | None = None
    ffprobe: str | None = None
    ffplay: str | None = None
    nvenc: bool = False
    hw_encoders: list[str] = field(default_factory=list)
    ytdlp: str | None = None
    ytdlp_version: str | None = None
    ytdlp_origin: str = ""
    js_runtime: str | None = None
    playerctl: str | None = None
    pactl: str | None = None
    pw_record: str | None = None
    parec: str | None = None
    audio_system: str = ""
    capture_backends: list[str] = field(default_factory=list)
    now_playing_methods: list[str] = field(default_factory=list)

    @property
    def gpu_label(self) -> str:
        return encoder_label(self.hw_encoders[0]) if self.hw_encoders else "none"

    def summary_lines(self) -> list[str]:
        ok = lambda v: "yes" if v else "missing"
        gpu = ", ".join(encoder_label(e) for e in self.hw_encoders) or "none (CPU libx264)"
        return [
            f"yt-dlp: {self.ytdlp_version or 'missing'} ({self.ytdlp_origin or '-'})",
            f"ffmpeg: {ok(self.ffmpeg)}  |  GPU video encoding: {gpu}",
            f"JS runtime for YouTube (deno): {self.js_runtime or 'missing'}",
            f"Audio: {self.audio_system or 'unknown'}  |  capture: {', '.join(self.capture_backends) or 'none'}",
            f"Track info: {', '.join(self.now_playing_methods) or 'none (timestamp names)'}"
            + ("" if self.playerctl else "  (playerctl not installed - using gdbus)"
               if "gdbus" in self.now_playing_methods else ""),
        ]

    def missing_optional(self) -> list[str]:
        out = []
        tools = [("ffmpeg", self.ffmpeg), ("yt-dlp", self.ytdlp), ("deno", self.js_runtime)]
        if sys.platform != "win32":      # Windows reads track info from Windows Media Session
            tools.append(("playerctl", self.playerctl))
        for name, val in tools:
            if not val:
                out.append(name)
        return out


def detect_tools(ytdlp_source: str = "auto") -> ToolReport:
    from swale.core.updater import resolve_ytdlp
    plat = get_platform()
    rep = ToolReport()
    rep.ffmpeg = shutil.which("ffmpeg")
    rep.ffprobe = shutil.which("ffprobe")
    rep.ffplay = shutil.which("ffplay")
    rep.hw_encoders = list(hardware_encoders())
    rep.nvenc = "h264_nvenc" in rep.hw_encoders
    yt = resolve_ytdlp(ytdlp_source)
    rep.ytdlp, rep.ytdlp_version, rep.ytdlp_origin = yt.path, yt.version, yt.origin
    rep.js_runtime = shutil.which("deno")
    rep.playerctl = shutil.which("playerctl")
    rep.pactl = shutil.which("pactl")
    rep.pw_record = shutil.which("pw-record")
    rep.parec = shutil.which("parec")
    rep.audio_system = plat.audio_system()
    rep.capture_backends = plat.capture_backends()
    rep.now_playing_methods = plat.now_playing_methods()
    return rep
