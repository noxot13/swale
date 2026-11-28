"""Embed artist / title / album and cover art into a finished audio file."""
from __future__ import annotations

import os
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from swale import __version__
from swale.core import coverart
from swale.core.audio import COVER_ART_EXT
from swale.platform.base import popen_flags

MAX_ART_BYTES = 8 * 1024 * 1024
ART_TIMEOUT = 5.0


def fetch_art(url: str, timeout: float = ART_TIMEOUT) -> bytes | None:
    """Read cover art from file:// or http(s):// with a short timeout and size cap."""
    if not url:
        return None
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme == "file":
            p = Path(urllib.request.url2pathname(parsed.path))   # also file:///C:/... on Windows
            if p.is_file() and p.stat().st_size <= MAX_ART_BYTES:
                return p.read_bytes()
            return None
        if parsed.scheme in ("http", "https"):
            req = urllib.request.Request(url, headers={"User-Agent": f"Swale/{__version__}"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(MAX_ART_BYTES + 1)
            return data if 0 < len(data) <= MAX_ART_BYTES else None
    except (OSError, ValueError):
        return None
    return None


def _image_ext(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".jpg"


def tag_file(path: str | Path, title: str = "", artist: str = "", album: str = "",
             art: bytes | None = None) -> bool:
    """Rewrite tags (and cover) in place with ffmpeg -c copy. Returns True on success."""
    path = Path(path)
    ext = path.suffix.lower().lstrip(".")
    meta = []
    for k, v in (("title", title), ("artist", artist), ("album", album)):
        if v:
            meta += ["-metadata", f"{k}={v}"]
    if not meta and not art:
        return False
    tmp_out = path.with_name(f".swale-tag-{os.getpid()}-{path.name}")
    art_file = None
    try:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path)]
        use_art = bool(art) and ext in COVER_ART_EXT
        if use_art and ext in coverart.OGG_ART_EXT:
            # Ogg can't hold a picture stream: write a METADATA_BLOCK_PICTURE comment instead.
            fd, art_file = tempfile.mkstemp(suffix=_image_ext(art) if _image_ext(art) != ".webp" else ".jpg")  # type: ignore[arg-type]
            os.close(fd)
            if _image_ext(art) == ".webp":  # type: ignore[arg-type]
                Path(art_file).with_suffix(".webp").write_bytes(art)  # type: ignore[arg-type]
                conv = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i",
                                       str(Path(art_file).with_suffix(".webp")), "-frames:v", "1", "-c:v", "mjpeg",
                                       "-f", "image2", art_file], capture_output=True, timeout=30, **popen_flags())
                Path(art_file).with_suffix(".webp").unlink(missing_ok=True)
                if conv.returncode != 0:
                    return tag_file(path, title, artist, album, None)
            else:
                Path(art_file).write_bytes(art)  # type: ignore[arg-type]
            tags = {k: v for k, v in (("title", title), ("artist", artist), ("album", album)) if v}
            meta_file = coverart.write_ogg_picture_meta(art_file, art_file + ".ffmeta", tags)
            cmd += ["-f", "ffmetadata", "-i", str(meta_file), "-map", "0:a", "-c", "copy",
                    "-map_metadata", "0", "-map_metadata:s:a:0", "1:g"]
            meta = []
        elif use_art:
            fd, art_file = tempfile.mkstemp(suffix=_image_ext(art))  # type: ignore[arg-type]
            with os.fdopen(fd, "wb") as f:
                f.write(art)  # type: ignore[arg-type]
            img_args = ["-i", art_file]
            # webp isn't valid cover art for MP3/M4A/FLAC players - convert to jpeg.
            vcodec = ["-c:v", "mjpeg"] if art_file.endswith(".webp") else ["-c:v", "copy"]
            if ext == "m4a" and art_file.endswith(".webp"):
                vcodec = ["-c:v", "mjpeg"]
            cmd += img_args + ["-map", "0:a", "-map", "1:v", "-c:a", "copy", *vcodec,
                               "-disposition:v:0", "attached_pic",
                               "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
        else:
            cmd += ["-map", "0:a", "-c", "copy"]
        if ext == "mp3":
            cmd += ["-id3v2_version", "3"]
        cmd += meta + [str(tmp_out)]
        r = subprocess.run(cmd, capture_output=True, timeout=60, **popen_flags())
        if r.returncode != 0 and use_art:
            # Some containers reject the picture: keep the text tags at least.
            return tag_file(path, title, artist, album, None)
        if r.returncode != 0:
            return False
        os.replace(tmp_out, path)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
        if art_file:
            Path(art_file).unlink(missing_ok=True)
            Path(art_file + ".ffmeta").unlink(missing_ok=True)
