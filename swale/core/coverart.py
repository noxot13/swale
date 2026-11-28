"""Cover art helpers shared by the Converter and the tagger.

* find embedded cover art (``attached_pic`` streams) with ffprobe
* extract it (or grab a clean video frame) to a small image file
* build the ffmpeg arguments that embed a picture in each audio container:
  - MP3 / M4A / FLAC: a second input mapped as an ``attached_pic`` video stream
  - Ogg (Opus / Vorbis): a ``METADATA_BLOCK_PICTURE`` Vorbis comment, passed through an
    ffmetadata file because ffmpeg's Ogg muxer can't take picture streams and the
    base64 text is too long for a command-line argument.
"""
from __future__ import annotations

import base64
import json
import struct
import subprocess
from pathlib import Path

from swale.platform.base import popen_flags

STREAM_ART_EXT = {"mp3", "m4a", "flac"}       # picture as an attached_pic stream
OGG_ART_EXT = {"ogg", "opus", "oga"}           # picture as METADATA_BLOCK_PICTURE
COVER_EXTS = STREAM_ART_EXT | OGG_ART_EXT
FRAME_AT_SEC = 2.0                             # where to grab a frame from a video
MAX_FRAME_WIDTH = 1280


def probe(path: str | Path) -> dict:
    """ffprobe streams + format as a dict ({} on failure)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                            str(path)], capture_output=True, text=True, timeout=30, **popen_flags())
        return json.loads(r.stdout or "{}") if r.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def is_attached_pic(stream: dict) -> bool:
    return bool((stream.get("disposition") or {}).get("attached_pic"))


def video_streams(info: dict) -> tuple[list[dict], list[dict]]:
    """-> (real video streams, cover-art streams)."""
    main, pics = [], []
    for s in info.get("streams", []):
        if s.get("codec_type") != "video":
            continue
        (pics if is_attached_pic(s) else main).append(s)
    return main, pics


def attachment_count(info: dict) -> int:
    return sum(1 for s in info.get("streams", []) if s.get("codec_type") == "attachment")


def duration_of(info: dict) -> float:
    try:
        return float((info.get("format") or {}).get("duration") or 0)
    except ValueError:
        return 0.0


def _run(cmd: list[str], timeout: float = 60) -> bool:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, **popen_flags())
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def extract_attached_pic(src: str | Path, stream: dict, dest_dir: str | Path) -> Path | None:
    """Copy an embedded cover out losslessly (JPEG/PNG), or re-encode other codecs to JPEG."""
    codec = stream.get("codec_name", "")
    idx = stream.get("index", 0)
    dest_dir = Path(dest_dir)
    if codec in ("mjpeg", "png"):
        out = dest_dir / ("cover.jpg" if codec == "mjpeg" else "cover.png")
        if _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-map", f"0:{idx}",
                 "-c", "copy", "-frames:v", "1", "-f", "image2", str(out)]) and out.exists() \
                and out.stat().st_size > 0:
            return out
    out = dest_dir / "cover.jpg"
    if _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-map", f"0:{idx}",
             "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "2", "-f", "image2", str(out)]) and out.exists():
        return out
    return None


def grab_frame(src: str | Path, stream: dict, dest_dir: str | Path, duration: float = 0.0) -> Path | None:
    """One clean JPEG frame: ~2 s in (first frame for very short clips)."""
    at = FRAME_AT_SEC if duration <= 0 or duration > FRAME_AT_SEC * 2 else 0.0
    out = Path(dest_dir) / "frame.jpg"
    vf = f"scale='min({MAX_FRAME_WIDTH},iw)':-2"
    for t in ((at, 0.0) if at else (0.0,)):
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if t:
            cmd += ["-ss", f"{t:.2f}"]
        cmd += ["-i", str(src), "-map", f"0:{stream.get('index', 0)}", "-frames:v", "1", "-vf", vf,
                "-c:v", "mjpeg", "-q:v", "2", "-f", "image2", str(out)]
        if _run(cmd) and out.exists() and out.stat().st_size > 0:
            return out
    return None


def cover_for(src: str | Path, info: dict, dest_dir: str | Path, *, allow_frame: bool = True) \
        -> tuple[Path | None, str]:
    """Best cover for `src`: its embedded picture, else (optionally) a video frame.
    Returns (image path or None, where it came from: "embedded" | "frame" | "")."""
    main, pics = video_streams(info)
    if pics:
        p = extract_attached_pic(src, pics[0], dest_dir)
        if p:
            return p, "embedded"
    if allow_frame and main:
        p = grab_frame(src, main[0], dest_dir, duration_of(info))
        if p:
            return p, "frame"
    return None, ""


def image_info(path: str | Path) -> tuple[str, int, int]:
    """(mime, width, height) of an image file."""
    data = Path(path).read_bytes()[:32]
    mime = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
    w = h = 0
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, timeout=15, **popen_flags())
        w, h = (int(x) for x in r.stdout.strip().split(",")[:2])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return mime, w, h


def flac_picture_b64(path: str | Path, description: str = "Cover (front)") -> str:
    """Base64 FLAC picture block (front cover) for a METADATA_BLOCK_PICTURE comment."""
    data = Path(path).read_bytes()
    mime, w, h = image_info(path)
    m, d = mime.encode(), description.encode()
    blk = (struct.pack(">II", 3, len(m)) + m + struct.pack(">I", len(d)) + d
           + struct.pack(">IIIII", w, h, 24, 0, len(data)) + data)
    return base64.b64encode(blk).decode("ascii")


def _ffmeta_escape(v: str) -> str:
    for ch in ("\\", "=", ";", "#", "\n"):
        v = v.replace(ch, "\\" + ch)
    return v


SKIP_TAGS = {"metadata_block_picture", "encoder", "vendor_id", "major_brand", "minor_version",
             "compatible_brands", "handler_name", "creation_time", "duration"}


def source_tags(info: dict) -> dict[str, str]:
    """Format tags + first audio stream tags (Ogg keeps its tags on the stream)."""
    tags: dict[str, str] = {}
    for k, v in ((info.get("format") or {}).get("tags") or {}).items():
        tags[k] = str(v)
    for s in info.get("streams", []):
        if s.get("codec_type") == "audio":
            for k, v in (s.get("tags") or {}).items():
                tags.setdefault(k, str(v))
            break
    return {k: v for k, v in tags.items() if k.lower() not in SKIP_TAGS}


def write_ogg_picture_meta(image: str | Path, dest: str | Path, tags: dict[str, str] | None = None) -> Path:
    dest = Path(dest)
    lines = [";FFMETADATA1"]
    for k, v in (tags or {}).items():
        if k.lower() not in SKIP_TAGS and v:
            lines.append(f"{_ffmeta_escape(k)}={_ffmeta_escape(str(v))}")
    lines.append("METADATA_BLOCK_PICTURE=" + _ffmeta_escape(flac_picture_b64(image)))
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def audio_cover_args(ext: str, image: str | Path | None, input_index: int, workdir: str | Path,
                     tags: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(extra input args, output args) that embed `image` into an audio file with extension `ext`.
    The main audio must be mapped by the caller (e.g. ``-map 0:a:0``)."""
    ext = ext.lower().lstrip(".")
    if not image or ext not in COVER_EXTS:
        return [], []
    if ext in STREAM_ART_EXT:
        return (["-i", str(image)],
                ["-map", f"{input_index}:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic",
                 "-metadata:s:v:0", "title=Album cover", "-metadata:s:v:0", "comment=Cover (front)"])
    # Ogg keeps tags per stream, so the source tags travel in the same metadata file.
    meta = write_ogg_picture_meta(image, Path(workdir) / "cover.ffmeta", tags)
    return ["-f", "ffmetadata", "-i", str(meta)], ["-map_metadata:s:a:0", f"{input_index}:g"]


def has_cover(path: str | Path) -> bool:
    return bool(video_streams(probe(path))[1])
