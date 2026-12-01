"""Site helpers: native download paths for sites yt-dlp can't handle (well).

* ``SunoHelper``   - suno.com/song/<id>, suno.com/s/<short>, cdn1.suno.ai/<id>.* links.
  Reads the public clip API (studio-api.prod.suno.com/api/clip/<id>) for the title,
  artist and cover (image_large_url). New songs serve an encrypted CloudFront M4A
  (media_urls, encoding 1.0.0); the helper asks the same public rights endpoint
  the website player uses (no login) and decrypts it. Older plain CDN links are
  still tried if they work.
* ``PageMediaHelper`` - generic fallback for any web page: finds og:audio / og:video,
  <audio>/<video>/<source> tags or direct links to media files in the page.

Helpers return a ``MediaInfo``; ``run_helper()`` downloads it, converts it with ffmpeg
to the chosen Downloader format and writes title / artist / cover tags.
"""
from __future__ import annotations

import html
import http.client
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.error
import urllib.request

from swale.core.suno_crypto import SunoCryptoError, decrypt_playback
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


# ---- short links ----------------------------------------------------------------------
# Link shorteners and share links that only redirect to the real page. They are opened first,
# so the real address decides who downloads it (yt-dlp, the Suno helper, ...).
SHORT_HOSTS = {
    "t.co", "youtu.be", "bit.ly", "bitly.com", "tinyurl.com", "goo.gl", "ow.ly", "buff.ly", "is.gd", "v.gd",
    "t.ly", "cutt.ly", "rb.gy", "shorturl.at", "tiny.cc", "x.gd", "rebrand.ly", "lnkd.in", "fb.me", "fb.watch",
    "amzn.to", "spoti.fi", "pin.it", "redd.it", "dlvr.it", "trib.al", "apple.co", "g.co", "s.id", "shor.by",
    "vm.tiktok.com", "vt.tiktok.com", "on.soundcloud.com", "snd.sc", "music.apple.co",
    "share.google", "l.facebook.com", "lm.facebook.com", "l.instagram.com", "out.reddit.com", "href.li",
    "tinyurl.ph", "shorte.st", "adf.ly", "soo.gd", "qr.ae", "mcaf.ee", "su.pr", "ift.tt",
    "aka.ms", "nyti.ms", "wp.me", "flic.kr", "db.tt", "1drv.ms", "smarturl.it", "lnk.to", "ffm.to",
}
SHORT_PATH_HOSTS = {"suno.com": ("/s/",), "www.suno.com": ("/s/",), "www.tiktok.com": ("/t/",),
                    "tiktok.com": ("/t/",), "www.reddit.com": ("/r/", "/s/")}
_META_REFRESH = re.compile(r"""<meta[^>]+http-equiv=["']?refresh["']?[^>]+content=["'][^"']*?url=([^"'>\s]+)""", re.I)


def _remote_short_hosts() -> tuple[set, dict]:
    """Extra short-link hosts from the online config's site rules (no new Swale needed)."""
    try:
        from swale.core import remote
        r = remote.site_rules()
        return ({str(h).lower() for h in r.get("short_hosts") or []},
                {str(k).lower(): tuple(v) for k, v in (r.get("short_path_hosts") or {}).items() if isinstance(v, list)})
    except Exception:  # noqa: BLE001
        return set(), {}


def _host_path(url: str) -> tuple[str, str]:
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return (u.hostname or "").lower(), u.path or "/"


def is_short_link(url: str) -> bool:
    """A link that only redirects somewhere else (t.co, youtu.be, bit.ly, vm.tiktok.com, suno.com/s/...)."""
    if not re.match(r"^https?://", url, re.I):
        return False
    host, path = _host_path(url)
    h = host[4:] if host.startswith("www.") else host
    extra, extra_paths = _remote_short_hosts()
    if h in SHORT_HOSTS or host in SHORT_HOSTS or h in extra or host in extra:
        return path not in ("", "/")
    if host == "www.reddit.com" and "/s/" in path:          # reddit share links: /r/<sub>/s/<id>
        return True
    for prefix in [*SHORT_PATH_HOSTS.get(host, ()), *extra_paths.get(host, ())]:
        if path.startswith(prefix) and prefix != "/r/":
            return True
    # generic: a very short domain with one short path part (e.g. "xy.zz/AbC123")
    parts = h.split(".")
    segs = [x for x in path.split("/") if x]
    return (len(parts) == 2 and len(parts[0]) <= 3 and len(parts[1]) <= 3 and len(segs) == 1
            and 3 <= len(segs[0]) <= 16 and "?" not in url)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):  # noqa: D401 - we follow the hops ourselves
        return None


_JS_LOCATION = re.compile(r"""(?:window\.)?location(?:\.href)?\s*(?:=|\.replace\(|\.assign\()\s*["']([^"']+)["']""")


def follow_redirects(url: str, timeout: float = 12, hops: int = 8, opener=None) -> str:
    """Generic short-link resolving for any address: follow HTTP redirects, a <meta refresh> or a
    tiny "location = ..." page until a real page answers. Used when yt-dlp doesn't know a link."""
    return resolve_short_link(url, timeout, hops, opener, any_host=True)


def resolve_short_link(url: str, timeout: float = 12, hops: int = 8, opener=None, any_host: bool = False) -> str:
    """Follow a short link's redirects to the real page. Returns `url` unchanged when it isn't a
    short link or can't be opened (the downloader then tries the link as it is)."""
    if not any_host and not is_short_link(url):
        return url
    if not re.match(r"^https?://", url, re.I):
        return url
    op = opener or urllib.request.build_opener(_NoRedirect)
    cur = url
    for _ in range(hops):
        loc = ""
        for method in ("HEAD", "GET"):
            req = urllib.request.Request(cur, method=method, headers={"User-Agent": "Mozilla/5.0 Swale/" + __version__,
                                                                      "Accept": "text/html,*/*"})
            try:
                with op.open(req, timeout=timeout) as r:
                    if method == "GET":
                        body = r.read(65536).decode("utf-8", "replace")
                        m = _META_REFRESH.search(body)
                        if m:
                            loc = m.group(1)
                        elif len(body) < 4096 and "<video" not in body and "<audio" not in body:
                            m = _JS_LOCATION.search(body)    # tiny "redirecting..." pages
                            if m:
                                loc = m.group(1)
                    if not loc and method == "GET":
                        return cur if cur != url else (r.geturl() or url)
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    loc = e.headers["Location"]
                elif method == "HEAD":
                    continue                       # some shorteners don't answer HEAD
                else:
                    return cur
            except (OSError, ValueError):
                return cur
            if loc:
                break
        if not loc:
            return cur
        from urllib.parse import urljoin
        nxt = urljoin(cur, loc.replace("&amp;", "&"))
        if not re.match(r"^https?://", nxt, re.I) or nxt == cur:
            return cur
        cur = nxt
        if not any_host and not is_short_link(cur):
            return cur
    return cur


# ---- Suno ---------------------------------------------------------------------------
class SunoHelper:
    name = "suno"
    label = "Suno"
    version = 1                       # site plug-in version (an updated plug-in has a higher one)
    API = "https://studio-api.prod.suno.com/api/clip/{id}"
    RIGHTS = "https://studio-api.prod.suno.com/api/mango/rights"
    ENCODED_AUDIO = "https://d2lwuy8qc234o3.cloudfront.net/1/clip/{id}.m4a"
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
        encoded: dict[str, str] = {}
        for m in data.get("media_urls") or []:
            u = (m or {}).get("url") or ""
            if u:
                cands.append(u)               # verified as playable (or decrypted) before it's used
                if (m or {}).get("encoding") == "1.0.0":
                    encoded[u] = "1.0.0"
        for key in ("audio_url", "video_url"):
            u = data.get(key) or ""
            if u.startswith("http") and "/forbidden" not in u:
                cands.append(u)
        cands += [f"https://cdn1.suno.ai/{cid}.mp3", f"https://cdn1.suno.ai/{cid}.mp4"]
        fallback = self.ENCODED_AUDIO.format(id=cid)
        if fallback not in cands:
            cands.append(fallback)
            encoded[fallback] = "1.0.0"
        seen: list[str] = []
        for u in cands:
            if u not in seen:
                seen.append(u)
        meta = data.get("metadata") or {}
        extra = {"tags": meta.get("tags", ""), "encoded": encoded}
        try:
            dur = float(meta.get("duration") or 0)
            if dur > 0:
                extra["duration"] = dur
        except (TypeError, ValueError):
            pass
        return MediaInfo(id=cid, title=(data.get("title") or "").strip() or cid, media_urls=seen,
                         artist=(data.get("display_name") or data.get("handle") or "").strip(),
                         thumb_url=data.get("image_large_url") or data.get("image_url") or "",
                         page_url=f"https://suno.com/song/{cid}", helper=self.name,
                         extra=extra)


def fetch_suno_rights(clip_id: str, timeout: float = 30) -> dict:
    """Public rights endpoint the website player uses (no login)."""
    body = json.dumps({"content_params": {"content_id": clip_id, "content_type": "clip"}}).encode()
    req = urllib.request.Request(SunoHelper.RIGHTS, data=body, method="POST",
                                 headers={"User-Agent": BROWSER_UA, "Content-Type": "application/json",
                                          "Accept": "application/json", "Origin": "https://suno.com",
                                          "Referer": "https://suno.com/"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except (OSError, ValueError) as e:
        raise HelperError(f"Suno didn't return playback keys for this song ({e}).") from e
    if not isinstance(data, dict) or not (data.get("key") and data.get("iv") and data.get("glt")):
        raise HelperError("Suno didn't return playback keys for this song.")
    return data


# ---- any page ----------------------------------------------------------------------------
class PageMediaHelper:
    name = "page"
    label = "Web page media"
    version = 1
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


BUNDLED_HELPERS = [SunoHelper()]  # shipped plug-ins tried before yt-dlp (swale.core.site_plugins)
HELPERS = BUNDLED_HELPERS         # older name
FALLBACK = PageMediaHelper()      # tried after yt-dlp says "Unsupported URL"


def helper_for(url: str) -> str:
    """Name of a site plug-in that should try `url` before yt-dlp ('' = use yt-dlp).
    Updated plug-ins (signed, <data>/swale/sites) replace the shipped ones; switched-off ones are skipped."""
    try:
        from swale.core import site_plugins
        cands = site_plugins.first_try()
    except Exception:  # noqa: BLE001 - plug-in trouble: the shipped helpers
        cands = list(BUNDLED_HELPERS)
    for h in cands:
        try:
            if h.matches(url):
                return h.name
        except Exception:  # noqa: BLE001
            continue
    return ""


def get_helper(name: str):
    try:
        from swale.core import site_plugins
        return site_plugins.helper(name)
    except KeyError:
        raise
    except Exception:  # noqa: BLE001
        for h in [*BUNDLED_HELPERS, FALLBACK]:
            if h.name == name:
                return h
        raise KeyError(name) from None


def _ext_of(url: str) -> str:
    return Path(urllib.parse.urlparse(url).path).suffix.lower().lstrip(".")


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:200] or "download"


# ---- download + convert -----------------------------------------------------------------------
def download(url: str, dest: Path, progress=None, cancel=None, timeout: float = 120,
             attempts: int = 6) -> Path:
    """Download `url` to `dest`. Retries and resumes with Range when the connection drops."""
    last: Exception | None = None
    dest.unlink(missing_ok=True)
    total = 0
    for n in range(max(1, attempts)):
        have = dest.stat().st_size if dest.exists() else 0
        headers = {"User-Agent": BROWSER_UA}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                cr = r.headers.get("Content-Range") or ""
                cl = int(r.headers.get("Content-Length") or 0)
                if r.status == 206 and "/" in cr:
                    try:
                        total = int(cr.rsplit("/", 1)[1])
                    except ValueError:
                        total = max(total, have + cl)
                    mode, start = "ab", have
                elif have and r.status == 200:
                    dest.unlink(missing_ok=True)
                    have, mode, start, total = 0, "wb", 0, cl or total
                else:
                    mode, start, total = "wb", 0, cl or total
                done = start
                with open(dest, mode) as f:
                    while True:
                        if cancel and cancel():
                            raise HelperError("Cancelled")
                        try:
                            chunk = r.read(256 * 1024)
                        except http.client.IncompleteRead as e:
                            if e.partial:
                                f.write(e.partial)
                                done += len(e.partial)
                            last = e
                            break
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done * 100.0 / total if total else 0.0, done, total)
            have = dest.stat().st_size if dest.exists() else 0
            if total and have < total:
                last = http.client.IncompleteRead(b"", total - have)
                continue
            if have:
                return dest
            last = HelperError("Download was empty.")
        except urllib.error.HTTPError as e:
            if e.code in (416, 200) and dest.exists() and dest.stat().st_size:
                # 416 = we already have the whole file
                return dest
            if e.code in (401, 403, 404, 410, 451):
                dest.unlink(missing_ok=True)
                raise
            last = e
            if n == max(1, attempts) - 1:
                dest.unlink(missing_ok=True)
                raise
        except HelperError:
            dest.unlink(missing_ok=True)
            raise
        except (OSError, http.client.IncompleteRead, http.client.HTTPException) as e:
            last = e
            if n == max(1, attempts) - 1:
                dest.unlink(missing_ok=True)
                raise HelperError(f"Download failed ({e}).") from e
    if dest.exists() and dest.stat().st_size and (not total or dest.stat().st_size >= total):
        return dest
    dest.unlink(missing_ok=True)
    raise HelperError(f"Download failed ({last}).")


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
               peek_fn=peek, rights_fn=None) -> tuple[Path, MediaInfo]:
    """Resolve + download + convert + tag. Returns (output file, info). Raises HelperError."""
    from swale.core.tagger import tag_file
    helper = get_helper(name)
    log = log or (lambda m: None)
    own_run = getattr(helper, "run", None)
    if callable(own_run):                 # an updated plug-in that downloads in its own way
        return own_run(url, out_dir, kind, quality, progress=progress, log=log, cancel=cancel)
    info = helper.resolve(url, fetch=fetch)
    log(f"[{helper.label}] {info.title}" + (f" - {info.artist}" if info.artist else ""))
    out_dir = Path(out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    encoded = (info.extra or {}).get("encoded") or {}
    rights = None

    def get_rights():
        nonlocal rights
        if rights is None:
            rights = (rights_fn or fetch_suno_rights)(info.id)
        return rights

    with tempfile.TemporaryDirectory(prefix="swale-helper-") as td:
        src = None
        last_err = ""
        for i, mu in enumerate(info.media_urls):
            if cancel and cancel():
                raise HelperError("Cancelled")
            dest = Path(td) / f"media{i}.{_ext_of(mu) or 'bin'}"
            needs_dec = encoded.get(mu) == "1.0.0"
            if not needs_dec:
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
            if needs_dec and dest.exists() and not looks_playable(dest.read_bytes()[:16]):
                try:
                    log(f"[{helper.label}] decrypting the playback stream")
                    dest.write_bytes(decrypt_playback(dest.read_bytes(), info.id, get_rights()))
                except (OSError, TypeError, SunoCryptoError, HelperError) as e:
                    last_err = str(e)
                    log(f"[{helper.label}] decrypt failed: {e}")
                    continue
            pinfo = probe_streams(dest)
            expected = (info.extra or {}).get("duration")
            if expected:
                try:
                    actual = float((pinfo.get("format") or {}).get("duration") or 0)
                except (TypeError, ValueError):
                    actual = 0.0
                if actual and actual < float(expected) * 0.9:
                    last_err = f"download was truncated ({actual:.0f}s of {float(expected):.0f}s)"
                    log(f"[{helper.label}] {last_err}: {mu}")
                    continue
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
