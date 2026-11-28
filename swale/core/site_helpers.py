"""Site helpers: native download paths for sites yt-dlp can't handle (well).

* ``SunoHelper``   - suno.com/song/<id>, suno.com/s/<short>, cdn1.suno.ai/<id>.* links.
  Reads the public clip API (studio-api.prod.suno.com/api/clip/<id>) for the title,
  artist and cover (image_large_url) and downloads the best playable media:
  media_urls[0].url when it is a plain M4A, else the clip's MP4/MP3 on the CDN.
* ``PageMediaHelper`` - generic fallback for any web page: finds og:audio / og:video,
  <audio>/<video>/<source> tags or direct links to media files in the page.

Helpers return a ``MediaInfo``; ``run_helper()`` downloads it, converts it with ffmpeg
to the chosen Downloader format and writes title / artist / cover tags.
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from swale import __version__
from swale.core.audio import DEFAULT_FORMAT, FORMATS, ffmpeg_audio_args, format_ext
from swale.platform.base import popen_flags

BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              f"Chrome/124 Safari/537.36 Swale/{__version__}")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
MEDIA_EXTS = ("mp3", "m4a", "aac", "flac", "wav", "ogg", "opus", "oga", "webm", "mp4", "m4v", "mov", "mkv")
AUDIO_EXTS = {"mp3", "m4a", "aac", "flac", "wav", "ogg", "opus", "oga"}
Fetch = Callable[[str], bytes]


@dataclass
class MediaInfo:
    id: str
    title: str
    media_urls: list[str]            # candidates, best first
    artist: str = ""
    album: str = ""
    thumb_url: str = ""
    page_url: str = ""
    helper: str = ""
    extra: dict = field(default_factory=dict)


class HelperError(RuntimeError):
    pass


def http_get(url: str, timeout: float = 30, limit: int | None = None, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit) if limit else r.read()


def final_url(url: str, timeout: float = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl()


# ---- Suno ---------------------------------------------------------------------------
class SunoHelper:
    name = "suno"
    label = "Suno"
    API = "https://studio-api.prod.suno.com/api/clip/{id}"
    HOST_RE = re.compile(r"^https?://([a-z0-9-]+\.)?suno\.(com|ai)/", re.I)

    def matches(self, url: str) -> bool:
        return bool(self.HOST_RE.match(url.strip()))

    def clip_id(self, url: str, resolve=final_url) -> str:
        m = UUID_RE.search(url)
        if m:
            return m.group(0).lower()
        try:                                   # short links (suno.com/s/xxxx) redirect to /song/<id>
            m = UUID_RE.search(resolve(url))
        except OSError as e:
            raise HelperError(f"Couldn't open the Suno link ({e}).") from e
        if not m:
            raise HelperError("That Suno link doesn't point at a song.")
        return m.group(0).lower()

    def resolve(self, url: str, fetch: Fetch = http_get, resolve=final_url) -> MediaInfo:
        cid = self.clip_id(url, resolve)
        try:
            data = json.loads(fetch(self.API.format(id=cid)).decode("utf-8", "replace"))
        except (OSError, ValueError) as e:
            raise HelperError("Suno didn't return this song - it may be private or deleted.") from e
        if not isinstance(data, dict) or not data.get("id"):
            raise HelperError("Suno didn't return this song - it may be private or deleted.")
        cands: list[str] = []
        for m in data.get("media_urls") or []:
            u = (m or {}).get("url") or ""
            if u:
                cands.append(u)               # verified as playable before it's used
        for key in ("audio_url", "video_url"):
            u = data.get(key) or ""
            if u.startswith("http") and "/forbidden" not in u:
                cands.append(u)
        cands += [f"https://cdn1.suno.ai/{cid}.mp3", f"https://cdn1.suno.ai/{cid}.mp4"]
        seen: list[str] = []
        for u in cands:
            if u not in seen:
                seen.append(u)
        meta = data.get("metadata") or {}
        return MediaInfo(id=cid, title=(data.get("title") or "").strip() or cid, media_urls=seen,
                         artist=(data.get("display_name") or data.get("handle") or "").strip(),
                         thumb_url=data.get("image_large_url") or data.get("image_url") or "",
                         page_url=f"https://suno.com/song/{cid}", helper=self.name,
                         extra={"tags": meta.get("tags", "")})


# ---- any page ----------------------------------------------------------------------------
class PageMediaHelper:
    name = "page"
    label = "Web page media"
    META_RE = re.compile(r"<meta\s+[^>]*?(?:property|name)\s*=\s*[\"']([^\"']+)[\"'][^>]*?content\s*=\s*[\"']([^\"']*)[\"']"
                         r"|<meta\s+[^>]*?content\s*=\s*[\"']([^\"']*)[\"'][^>]*?(?:property|name)\s*=\s*[\"']([^\"']+)[\"']",
                         re.I | re.S)
    TAG_RE = re.compile(r"<(?:audio|video|source)\b[^>]*?\ssrc\s*=\s*[\"']([^\"']+)[\"']", re.I | re.S)
    LINK_RE = re.compile(r"[\"'(=]\s*((?:https?:)?//[^\"'()\s<>]+?\.(?:" + "|".join(MEDIA_EXTS) +
                         r")(?:\?[^\"'()\s<>]*)?)[\"')\s]", re.I)

    def matches(self, url: str) -> bool:
        return url.strip().lower().startswith(("http://", "https://"))

    def parse(self, page: str, base: str) -> MediaInfo:
        meta: dict[str, str] = {}
        for m in self.META_RE.finditer(page):
            k, v = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            meta.setdefault(k.lower(), html.unescape(v))
        cands: list[str] = []
        for k in ("og:audio:secure_url", "og:audio", "og:audio:url", "og:video:secure_url", "og:video",
                  "og:video:url", "twitter:player:stream"):
            if meta.get(k):
                cands.append(meta[k])
        cands += [html.unescape(u) for u in self.TAG_RE.findall(page)]
        cands += [html.unescape(u) for u in self.LINK_RE.findall(page)]
        out: list[str] = []
        for u in cands:
            u = urllib.parse.urljoin(base, u.strip())
            if u.startswith("http") and not u.startswith("blob:") and u not in out:
                out.append(u)
        # audio files first, then video
        out.sort(key=lambda u: 0 if _ext_of(u) in AUDIO_EXTS else 1)
        title = meta.get("og:title") or meta.get("twitter:title") or ""
        if not title:
            t = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
            title = html.unescape(t.group(1)).strip() if t else ""
        artist = meta.get("og:audio:artist") or meta.get("music:musician") or meta.get("og:site_name") or ""
        if artist.startswith("http"):
            artist = ""
        return MediaInfo(id="", title=re.sub(r"\s+", " ", title).strip() or Path(urllib.parse.urlparse(base).path).stem
                         or "Download", media_urls=out, artist=artist,
                         thumb_url=urllib.parse.urljoin(base, meta.get("og:image", "")) if meta.get("og:image") else "",
                         page_url=base, helper=self.name)

    def resolve(self, url: str, fetch: Fetch = http_get, resolve=final_url) -> MediaInfo:
        if _ext_of(url) in MEDIA_EXTS:                       # a direct media link
            return MediaInfo(id="", title=Path(urllib.parse.urlparse(url).path).stem, media_urls=[url],
                             page_url=url, helper=self.name)
        try:
            raw = fetch(url)
        except OSError as e:
            raise HelperError(f"Couldn't open the page ({e}).") from e
        info = self.parse(raw[:4_000_000].decode("utf-8", "replace"), url)
        if not info.media_urls:
            raise HelperError("No audio or video was found on that page.")
        return info


HELPERS = [SunoHelper()]          # tried before yt-dlp
FALLBACK = PageMediaHelper()      # tried after yt-dlp says "Unsupported URL"


def helper_for(url: str) -> str:
    """Name of a native helper that should handle `url` instead of yt-dlp ('' = use yt-dlp)."""
    for h in HELPERS:
        if h.matches(url):
            return h.name
    return ""


def get_helper(name: str):
    for h in [*HELPERS, FALLBACK]:
        if h.name == name:
            return h
    raise KeyError(name)


def _ext_of(url: str) -> str:
    return Path(urllib.parse.urlparse(url).path).suffix.lower().lstrip(".")


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:200] or "download"


# ---- download + convert -----------------------------------------------------------------------
def download(url: str, dest: Path, progress=None, cancel=None, timeout: float = 60) -> Path:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel and cancel():
                raise HelperError("Cancelled")
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done * 100.0 / total if total else 0.0, done, total)
    return dest


MAGIC = (b"ID3", b"OggS", b"fLaC", b"RIFF", b"\x1aE\xdf\xa3")


def looks_playable(head: bytes) -> bool:
    """Quick check of the first bytes of a media file (skips obfuscated/encoded streams)."""
    if len(head) >= 8 and head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide"):
        return True
    if head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xf1", b"\xff\xf9"):   # MP3 / ADTS AAC
        return True
    return head.startswith(MAGIC)


def peek(url: str, n: int = 16, timeout: float = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Range": f"bytes=0-{n - 1}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(n)


def probe_streams(path: Path) -> dict:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                            str(path)], capture_output=True, text=True, timeout=60, **popen_flags())
        return json.loads(r.stdout or "{}") if r.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def _has(info: dict, kind: str) -> bool:
    return any(s.get("codec_type") == kind and not (s.get("disposition") or {}).get("attached_pic")
               for s in info.get("streams", []))


ORIGINAL_AUDIO_EXT = {"aac": "m4a", "mp3": "mp3", "opus": "opus", "vorbis": "ogg", "flac": "flac",
                      "alac": "m4a", "pcm_s16le": "wav"}


def convert_command(src: Path, out_dir: Path, title: str, kind: str, quality: str) -> tuple[list[str], Path]:
    """ffmpeg command turning a downloaded file into the Downloader's chosen output."""
    info = probe_streams(src)
    head = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(src)]
    stem = safe_name(title)
    if kind == "video" and _has(info, "video"):
        out = _unique(out_dir / f"{stem}.mp4")
        return head + ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-movflags", "+faststart", str(out)], out
    if quality in ("orig", "original", ""):
        codec = next((s.get("codec_name") for s in info.get("streams", []) if s.get("codec_type") == "audio"), "")
        ext = ORIGINAL_AUDIO_EXT.get(codec or "", "")
        if ext:
            out = _unique(out_dir / f"{stem}.{ext}")
            return head + ["-map", "0:a:0", "-vn", "-c:a", "copy", str(out)], out
        quality = "flac"                       # unknown codec: keep it lossless
    fmt = quality if quality in FORMATS else (f"mp3_{quality}" if quality.isdigit() else DEFAULT_FORMAT)
    out = _unique(out_dir / f"{stem}.{format_ext(fmt)}")
    return head + ["-map", "0:a:0", "-vn", *ffmpeg_audio_args(fmt), str(out)], out


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    n = 2
    while (q := p.with_name(f"{p.stem} ({n}){p.suffix}")).exists():
        n += 1
    return q


def run_helper(name: str, url: str, out_dir: str | Path, kind: str = "audio", quality: str = DEFAULT_FORMAT,
               progress=None, log=None, cancel=None, fetch: Fetch = http_get,
               peek_fn=peek) -> tuple[Path, MediaInfo]:
    """Resolve + download + convert + tag. Returns (output file, info). Raises HelperError."""
    from swale.core.tagger import tag_file
    helper = get_helper(name)
    log = log or (lambda m: None)
    info = helper.resolve(url, fetch=fetch)
    log(f"[{helper.label}] {info.title}" + (f" - {info.artist}" if info.artist else ""))
    out_dir = Path(out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="swale-helper-") as td:
        src = None
        last_err = ""
        for i, mu in enumerate(info.media_urls):
            if cancel and cancel():
                raise HelperError("Cancelled")
            dest = Path(td) / f"media{i}.{_ext_of(mu) or 'bin'}"
            try:
                if not looks_playable(peek_fn(mu)):
                    log(f"[{helper.label}] skipped (not a plain media file): {mu}")
                    last_err = "not a playable media file"
                    continue
            except OSError as e:
                last_err = str(e)
                continue
            try:
                log(f"[{helper.label}] downloading {mu}")
                download(mu, dest, (lambda p, d, t: progress(p, d, t)) if progress else None, cancel)
            except (OSError, HelperError) as e:
                last_err = str(e)
                if "Cancelled" in last_err:
                    raise
                continue
            pinfo = probe_streams(dest)
            if _has(pinfo, "audio") or (kind == "video" and _has(pinfo, "video")):
                src = dest
                break
            last_err = "not a playable media file"
            log(f"[{helper.label}] skipped (not playable): {mu}")
        if src is None:
            raise HelperError(f"Couldn't download a playable file ({last_err or 'no media found'}).")
        cmd, out = convert_command(src, out_dir, info.title, kind, quality)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, **popen_flags())
        if r.returncode != 0:
            out.unlink(missing_ok=True)
            raise HelperError("ffmpeg couldn't convert the download: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        art = None
        if info.thumb_url:
            try:
                art = fetch(info.thumb_url)
            except OSError:
                art = None
        if out.suffix.lower() != ".mp4" and out.suffix.lower() != ".wav":
            tag_file(out, info.title, info.artist, info.album, art)
        return out, info
