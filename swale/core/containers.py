"""Which codecs fit in which video container, and changing the container of a file.

Used by the Downloader (you asked for WebM / MOV / MP4 / MKV - that is what you get, even when the
site only has another type) and by the Converter's "Change container" (every pair of MP4, MKV,
MOV and WebM; a copy without re-encoding when the streams fit, otherwise a clear reason).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from swale.platform.base import popen_flags

VIDEO_FORMATS = ("mp4", "mkv", "webm", "mov")
FORMAT_LABELS = {"mp4": "MP4", "mkv": "MKV", "webm": "WebM", "mov": "MOV"}
# codecs each container takes as-is (stream copy). MKV takes everything.
VIDEO_OK = {
    "mp4": {"h264", "hevc", "av1", "vp9", "mpeg4", "mpeg2video", "mjpeg"},
    "mov": {"h264", "hevc", "mpeg4", "prores", "mjpeg", "mpeg2video", "dnxhd"},
    "webm": {"vp8", "vp9", "av1"},
}
AUDIO_OK = {
    "mp4": {"aac", "mp3", "opus", "flac", "alac", "ac3", "eac3"},
    "mov": {"aac", "mp3", "alac", "ac3", "pcm_s16le", "pcm_s24le", "pcm_s16be", "pcm_s24be", "pcm_f32le"},
    "webm": {"opus", "vorbis"},
}
SUB_CODEC = {"mp4": "mov_text", "mov": "mov_text", "webm": "webvtt", "mkv": None}
CODEC_NAMES = {"h264": "H.264", "hevc": "H.265/HEVC", "av1": "AV1", "vp9": "VP9", "vp8": "VP8", "aac": "AAC",
               "mp3": "MP3", "opus": "Opus", "vorbis": "Vorbis", "flac": "FLAC", "alac": "ALAC", "ac3": "AC-3",
               "eac3": "E-AC-3", "prores": "ProRes", "mpeg4": "MPEG-4"}
NEEDS = {"webm": "VP9, VP8 or AV1 video with Opus or Vorbis sound",
         "mov": "H.264, H.265 or ProRes video with AAC, MP3, ALAC or PCM sound",
         "mp4": "H.264, H.265, AV1 or VP9 video with AAC, MP3, Opus, FLAC or ALAC sound",
         "mkv": "anything"}
EXT_OF = {"matroska": "mkv", "webm": "webm", "mp4": "mp4", "mov": "mov"}


def probe(path: str | Path) -> dict:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                            str(path)], capture_output=True, text=True, timeout=60, **popen_flags())
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def streams(info: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """(video streams without cover pictures, audio streams, subtitle streams)."""
    v, a, s = [], [], []
    for st in (info or {}).get("streams", []):
        t = st.get("codec_type")
        if t == "video" and not (st.get("disposition") or {}).get("attached_pic"):
            v.append(st)
        elif t == "audio":
            a.append(st)
        elif t == "subtitle":
            s.append(st)
    return v, a, s


def name(codec: str | None) -> str:
    return CODEC_NAMES.get(codec or "", (codec or "?").upper())


def misfits(info: dict, target: str) -> list[tuple[str, str]]:
    """[(kind, codec)] of the streams that can't be copied into `target` ('video'/'audio')."""
    if target == "mkv":
        return []
    v, a, _s = streams(info)
    bad = [("video", x.get("codec_name", "")) for x in v if x.get("codec_name") not in VIDEO_OK[target]]
    bad += [("audio", x.get("codec_name", "")) for x in a if x.get("codec_name") not in AUDIO_OK[target]]
    out: list[tuple[str, str]] = []
    for b in bad:
        if b not in out:
            out.append(b)
    return out


def fits(info: dict, target: str) -> bool:
    return not misfits(info, target)


def explain(info: dict, target: str) -> str:
    """Plain reason a file can't be copied into `target` ("" if it can)."""
    bad = misfits(info, target)
    if not bad:
        return ""
    parts = [f"the {k} is {name(c)}" for k, c in bad]
    return (f"Can't copy into {FORMAT_LABELS.get(target, target.upper())} without re-encoding: "
            f"{' and '.join(parts)} ({FORMAT_LABELS.get(target, target)} needs {NEEDS[target]}).")


def current_format(path: str | Path, info: dict | None = None) -> str:
    ext = Path(path).suffix.lower().lstrip(".")
    return {"m4v": "mp4", "qt": "mov"}.get(ext, ext)


def remux_args(info: dict, target: str, subs: bool = True) -> list[str]:
    """Stream-copy arguments (maps + codecs) to put the streams of `info` into `target`."""
    v, a, s = streams(info)
    maps: list[str] = []
    for st in v:
        maps += ["-map", f"0:{st['index']}"]
    for st in a:
        maps += ["-map", f"0:{st['index']}"]
    out = maps + ["-c", "copy"]
    if subs and s:
        if target == "mkv":
            out += ["-map", "0:s?"]
        else:
            text_subs = [st for st in s if st.get("codec_name") in ("subrip", "ass", "ssa", "mov_text", "webvtt", "text")]
            for st in text_subs:
                out += ["-map", f"0:{st['index']}"]
            if text_subs:
                out += ["-c:s", SUB_CODEC[target]]
    if target in ("mp4", "mov"):
        out += ["-movflags", "+faststart"]
    if target == "mp4" and any(x.get("codec_name") == "hevc" for x in v):
        out += ["-tag:v", "hvc1"]
    return out


def reencode_args(info: dict, target: str, crf: int = 20, akbps: int = 192) -> list[str]:
    """Arguments that copy what fits and re-encode only what doesn't (best quality, CPU encoders)."""
    v, a, _s = streams(info)
    vbad = any(x.get("codec_name") not in VIDEO_OK.get(target, {x.get("codec_name")}) for x in v) if target != "mkv" else False
    abad = any(x.get("codec_name") not in AUDIO_OK.get(target, {x.get("codec_name")}) for x in a) if target != "mkv" else False
    out: list[str] = (["-map", f"0:{v[0]['index']}"] if v else []) + [x for st in a for x in ("-map", f"0:{st['index']}")]
    if v:
        if not vbad:
            out += ["-c:v", "copy"]
        elif target == "webm":
            out += ["-c:v", "libvpx-vp9", "-crf", str(min(63, crf + 11)), "-b:v", "0", "-row-mt", "1",
                    "-deadline", "good", "-cpu-used", "4", "-pix_fmt", "yuv420p"]
        else:
            out += ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if a:
        if not abad:
            out += ["-c:a", "copy"]
        elif target == "webm":
            out += ["-c:a", "libopus", "-b:a", f"{min(510, akbps)}k", "-ar", "48000"]
        else:
            out += ["-c:a", "aac", "-b:a", f"{akbps}k"]
    if target in ("mp4", "mov"):
        out += ["-movflags", "+faststart"]
    return out


def _run(cmd: list[str], cancel=None, timeout: float | None = None) -> tuple[bool, str]:
    kw = popen_flags()
    if os.name == "posix":
        kw["start_new_session"] = True
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace", **kw)
    except OSError as e:
        return False, str(e)
    import collections
    import threading
    import time
    # Read ffmpeg's messages while it works: a pipe nobody reads fills up (64 KB) and then ffmpeg
    # waits forever - a long re-encode used to hang on "Changing to …" that way.
    tail_lines: collections.deque = collections.deque(maxlen=200)

    def drain():
        try:
            for line in p.stderr:  # type: ignore[union-attr]
                tail_lines.append(line)
        except (OSError, ValueError):
            pass
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    t0 = time.monotonic()
    while p.poll() is None:
        if cancel is not None and cancel():
            from swale.platform.base import kill_tree
            kill_tree(p)
            p.wait()
            reader.join(2)
            return False, "Cancelled"
        if timeout and time.monotonic() - t0 > timeout:
            p.kill()
            p.wait()
            reader.join(2)
            return False, "Timed out"
        time.sleep(0.1)
    reader.join(5)
    tail = [l.strip() for l in tail_lines if l.strip()]
    return p.returncode == 0, (tail[-1] if tail else "")


def ensure_container(path: str | Path, target: str, log=None, cancel=None) -> tuple[Path, str]:
    """Make `path` a `target` file (mp4 / mkv / webm / mov). Copies the streams when they fit and
    re-encodes only the ones that don't. The original is removed once the new file is complete.
    Returns (final path, what was done: '' | 'remuxed' | 're-encoded')."""
    src = Path(path)
    if target not in VIDEO_FORMATS or current_format(src) == target or not src.exists():
        return src, ""
    info = probe(src)
    v, a, _s = streams(info)
    if not v and not a:
        return src, ""
    out = src.with_suffix(f".{target}")
    n = 2
    while out.exists():
        out = src.with_name(f"{src.stem} ({n}).{target}")
        n += 1
    head = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error", "-y", "-i", str(src)]
    if fits(info, target):
        how = "remuxed"
        ok, msg = _run(head + remux_args(info, target) + ["-map_metadata", "0", str(out)], cancel)
        if not ok and not (cancel and cancel()):
            ok, msg = _run(head + remux_args(info, target, subs=False) + ["-map_metadata", "0", str(out)], cancel)
    else:
        how = "re-encoded"
        if log:
            log(explain(info, target).replace("Can't copy", "Couldn't copy") + " Re-encoding that part.")
        ok, msg = _run(head + reencode_args(info, target) + ["-map_metadata", "0", str(out)], cancel)
    if not ok:
        out.unlink(missing_ok=True)
        raise RuntimeError(f"Couldn't make a {FORMAT_LABELS[target]} file: {msg or 'ffmpeg failed'}")
    try:
        src.unlink()
    except OSError:
        pass
    return out, how
