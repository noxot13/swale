"""Linux backend: PipeWire / PulseAudio capture, MPRIS now-playing."""
from __future__ import annotations

import json
import re

from swale.platform import playerctl_bundle
from swale.platform.base import (CHANNELS, SAMPLE_RATE, AudioSource, PlatformBackend,
                                 TrackInfo, run_quiet)


class LinuxBackend(PlatformBackend):
    name = "linux"

    # ---- audio system --------------------------------------------------
    def audio_system(self) -> str:
        r = run_quiet(["pactl", "info"]) if self.which("pactl") else None
        if r and r.returncode == 0:
            m = re.search(r"Server Name:\s*(.+)", r.stdout)
            if m:
                name = m.group(1).strip()
                if "PipeWire" in name:
                    v = re.search(r"PipeWire ([\d.]+)", name)
                    return f"PipeWire {v.group(1) if v else ''}".strip()
                return name
        if self.which("pw-record"):
            return "PipeWire"
        return "unknown"

    def capture_backends(self) -> list[str]:
        out = []
        if self.which("parec"):
            out.append("parec")
        if self.which("pw-record"):
            out.append("pw-record")
        if self.which("ffmpeg"):
            out.append("ffmpeg")
        return out

    def _default_sink(self) -> str:
        r = run_quiet(["pactl", "get-default-sink"]) if self.which("pactl") else None
        if r and r.returncode == 0:
            return r.stdout.strip()
        return ""

    def list_monitor_sources(self) -> list[AudioSource]:
        sources: list[AudioSource] = []
        default_mon = (self._default_sink() + ".monitor") if self._default_sink() else ""
        if self.which("pactl"):
            r = run_quiet(["pactl", "-f", "json", "list", "sources"])
            parsed = False
            if r and r.returncode == 0 and r.stdout.strip().startswith("["):
                try:
                    for s in json.loads(r.stdout):
                        name = s.get("name", "")
                        if not name.endswith(".monitor"):
                            continue
                        desc = s.get("description") or name
                        sources.append(AudioSource(name, desc, name == default_mon))
                    parsed = True
                except ValueError:
                    parsed = False
            if not parsed:
                r = run_quiet(["pactl", "list", "short", "sources"])
                if r and r.returncode == 0:
                    for line in r.stdout.splitlines():
                        parts = line.split("\t")
                        if len(parts) > 1 and parts[1].endswith(".monitor"):
                            sources.append(AudioSource(parts[1], parts[1], parts[1] == default_mon))
        sources.sort(key=lambda s: not s.is_default)
        # Always offer "whatever is playing now" which follows the default output.
        sources.insert(0, AudioSource("@DEFAULT_MONITOR@", "Default output (follows your speakers/headphones)", True))
        return sources

    def _resolve(self, source_id: str) -> str:
        if source_id == "@DEFAULT_MONITOR@":
            sink = self._default_sink()
            return f"{sink}.monitor" if sink else "@DEFAULT_MONITOR@"
        return source_id

    def capture_command(self, source, backend=None) -> list[str]:
        sid = source.id if isinstance(source, AudioSource) else str(source)
        backends = self.capture_backends()
        if not backends:
            raise RuntimeError("No capture tool found (need parec, pw-record or ffmpeg).")
        backend = backend if backend in backends else backends[0]
        if backend == "parec":
            # parec understands @DEFAULT_MONITOR@ itself.
            return ["parec", f"--device={sid}", "--format=s16le", f"--rate={SAMPLE_RATE}",
                    f"--channels={CHANNELS}", "--latency-msec=40", "--raw"]
        if backend == "pw-record":
            # Native PipeWire: target the sink node itself and capture its output.
            target = self._resolve(sid).removesuffix(".monitor")
            return ["pw-record", "--target", target, "-P", "stream.capture.sink=true",
                    "--format", "s16", "--rate", str(SAMPLE_RATE), "--channels", str(CHANNELS), "-"]
        return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "pulse", "-i", self._resolve(sid),
                "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]

    # ---- MPRIS ----------------------------------------------------------
    def now_playing_methods(self) -> list[str]:
        out = []
        if playerctl_bundle.command():
            out.append("playerctl")
        if self.which("gdbus"):
            out.append("gdbus")
        return out

    def now_playing(self) -> TrackInfo | None:
        if playerctl_bundle.command():
            info = self._playerctl()
            if info is not None:
                return info
        if self.which("gdbus"):
            return self._gdbus()
        return None

    def _playerctl(self) -> TrackInfo | None:
        pc = playerctl_bundle.command() or ("playerctl", None)
        extra = {"env": pc[1]} if pc[1] else {}
        r = run_quiet([pc[0], "metadata", "--format",
                       "{{status}}\t{{playerName}}\t{{artist}}\t{{title}}\t{{album}}\t{{mpris:artUrl}}"],
                      timeout=2, **extra)
        if not r or r.returncode != 0 or not r.stdout.strip():
            return None
        parts = (r.stdout.rstrip("\n").split("\t") + [""] * 6)[:6]
        return TrackInfo(title=parts[3], artist=parts[2], player=parts[1], playing=parts[0] == "Playing",
                         album=parts[4], art_url=parts[5])

    # gdbus fallback: no extra packages needed on most desktops.
    def _gdbus(self) -> TrackInfo | None:
        r = run_quiet(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                       "--object-path", "/org/freedesktop/DBus", "--method",
                       "org.freedesktop.DBus.ListNames"], timeout=2)
        if not r or r.returncode != 0:
            return None
        players = re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", r.stdout)
        best: TrackInfo | None = None
        for p in players:
            st = self._gdbus_get(p, "PlaybackStatus")
            md = self._gdbus_get(p, "Metadata")
            if md is None:
                continue
            title = _gv_string(md, "xesam:title")
            artist = _gv_first(md, "xesam:artist")
            info = TrackInfo(title=title, artist=artist, player=p.split(".", 3)[-1],
                             playing=bool(st and "Playing" in st), album=_gv_string(md, "xesam:album"),
                             art_url=_gv_string(md, "mpris:artUrl"))
            if info.playing:
                return info
            if best is None:
                best = info
        return best

    @staticmethod
    def _gdbus_get(dest: str, prop: str) -> str | None:
        r = run_quiet(["gdbus", "call", "--session", "--dest", dest, "--object-path",
                       "/org/mpris/MediaPlayer2", "--method", "org.freedesktop.DBus.Properties.Get",
                       "org.mpris.MediaPlayer2.Player", prop], timeout=2)
        if not r or r.returncode != 0:
            return None
        return r.stdout


def _unescape(s: str) -> str:
    return s.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")


def _gv_string(text: str, key: str) -> str:
    m = re.search(r"'" + re.escape(key) + r"':\s*<\s*'((?:[^'\\]|\\.)*)'", text)
    if not m:
        m = re.search(r"'" + re.escape(key) + r"':\s*<\s*\"((?:[^\"\\]|\\.)*)\"", text)
    return _unescape(m.group(1)) if m else ""


def _gv_first(text: str, key: str) -> str:
    m = re.search(r"'" + re.escape(key) + r"':\s*<\s*\[\s*['\"]((?:[^'\"\\]|\\.)*)['\"]", text)
    return _unescape(m.group(1)) if m else _gv_string(text, key)
