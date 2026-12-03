"""Persistent download queue driving yt-dlp.

* Saved to ~/.config/swale/queue.json after every change (survives restarts).
* Playlists are expanded into one item per video (yt-dlp --flat-playlist -J).
* Playlist items: finished videos are recorded by unique ID in a yt-dlp
  --download-archive, so resuming is safe even if the playlist was edited or reordered
  meanwhile. (Audio and video keep separate archives so you can grab both of one video.)
* A link you add yourself ("fresh" item) always downloads again - the archive is never
  consulted for it. It downloads into a private work folder first and is then moved
  next to the others under a name that never overwrites anything: "Title.mp4", then
  "Title (720p).mp4" (a tag from the settings), then "Title (2).mp4", "Title (3).mp4"...
* .part files are kept (--continue) so an interrupted file resumes mid-way.
* A polite delay between playlist items avoids YouTube soft-blocks.
  "Auto (smart)" pacing: random 2-4 s for playlists under 25 items, 5-8 s for
  bigger ones, and an automatic slow-down (with a cool-down) after a 429.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from swale.core import containers, site_helpers
from swale.core.audio import CHANNELS, FORMATS, LOSSLESS, SAMPLE_RATE, ytdlp_audio_format
from swale.core.error_parser import FriendlyError, parse_error
from swale.paths import config_dir, firefox_profile_dir
from swale.platform.base import kill_tree, popen_flags

QUEUED, DOWNLOADING, CONVERTING, DONE, PAUSED, RATE_LIMITED, FAILED = (
    "Queued", "Downloading", "Converting", "Done", "Paused", "Rate-Limited", "Failed")
ACTIVE = (DOWNLOADING, CONVERTING)

VIDEO_HEIGHTS = {"best": None, "2160p": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480,
                 "360p": 360}
VIDEO_CONTAINERS = ("original", "mp4", "mkv", "webm", "mov")
VIDEO_EXTS = {"mp4", "mkv", "webm", "mov", "m4v", "flv", "avi", "3gp", "ts", "mpg", "mpeg", "ogv", "wmv"}
FPS_CAPS = ("", "60", "30", "24")
ORIGINAL = "orig"               # audio quality key: keep the source codec, no re-encode
LARGE_PLAYLIST = 25
AUTO_SMALL = (2.0, 4.0)
AUTO_LARGE = (5.0, 8.0)
MAX_BACKOFF = 4.0
AUTO_RATE_LIMIT_RETRIES = 2
COOLDOWN_SEC = 60.0


def auto_delay_range(playlist_size: int, backoff: float = 1.0) -> tuple[float, float]:
    lo, hi = AUTO_LARGE if playlist_size >= LARGE_PLAYLIST else AUTO_SMALL
    return lo * backoff, hi * backoff


def auto_delay(playlist_size: int, backoff: float = 1.0, rng: random.Random | None = None) -> float:
    lo, hi = auto_delay_range(playlist_size, backoff)
    return (rng or random).uniform(lo, hi)
PROGRESS_TAG = "SWALE|"


@dataclass
class QueueItem:
    url: str
    title: str = ""
    kind: str = "audio"             # audio | video
    quality: str = "320"            # audio format key (mp3_320, flac, orig, ...; "320" = old MP3 key)
                                    # or video key (best/1080p/...)
    container: str = "mp4"          # video only: original | mp4 | mkv | webm | mov
    fps: str = ""                   # video only: "" (any) | 60 | 30 | 24 = frame-rate cap
    cookies: str = "none"
    subtitles: bool = False
    auto_subs: bool = True          # fall back to auto-generated captions
    out_dir: str = ""
    subdir: str = ""                # playlist folder name
    video_id: str = ""
    extractor: str = ""
    helper: str = ""                # site helper used instead of yt-dlp ("" | suno | page)
    plugin_tried: str = ""          # a site plug-in that couldn't get it (then yt-dlp, then the page)
    redirected_from: str = ""       # the link before Swale followed its redirects (generic short links)
    from_playlist: bool = False
    playlist_size: int = 0
    fresh: bool = False             # added by hand: ignore the archive, never overwrite (0.5)
    status: str = QUEUED
    progress: float = 0.0
    detail: str = ""                # speed / eta / note
    filename: str = ""
    error: dict | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    added: float = field(default_factory=time.time)


def archive_path(kind: str) -> Path:
    return config_dir() / ("archive.txt" if kind == "audio" else "archive-video.txt")


def forget_history() -> int:
    """Settings > Forget download history: delete both archives. Returns how many entries went."""
    n = 0
    for kind in ("audio", "video"):
        p = archive_path(kind)
        try:
            n += sum(1 for l in p.read_text(encoding="utf-8").splitlines() if l.strip())
        except OSError:
            pass
        p.unlink(missing_ok=True)
    return n


def history_count() -> int:
    return len(_load_archive("audio")) + len(_load_archive("video"))


WORK_PREFIX = ".swale-part-"        # private work folder of a fresh item (inside its output folder)
PARTIAL_SUFFIXES = (".part", ".ytdl", ".temp")


def settings_tag(item: "QueueItem") -> str:
    """Short tag from the download settings, used when the plain name is taken: '720p', 'MP3 320k'..."""
    if item.kind == "video":
        q = item.quality if item.quality in VIDEO_HEIGHTS else "best"
        tag = "best" if q == "best" else q
        if item.fps:
            tag += f" {item.fps}fps"
        return tag
    fmt = audio_format_key(item.quality)
    if fmt == ORIGINAL:
        return "original"
    from swale.core.audio import short_label
    return short_label(fmt)


def _is_partial(p: Path) -> bool:
    n = p.name.lower()
    return n.endswith(PARTIAL_SUFFIXES) or ".part-frag" in n or n.endswith(".part.tmp")


def unique_stem(out: Path, stem: str, exts: list[str], tag: str = "") -> str:
    """First stem for which none of stem+ext exist in `out`: 'stem', 'stem (tag)', 'stem (2)', ..."""
    def free(st: str) -> bool:
        return not any((out / f"{st}{e}").exists() for e in exts)
    if free(stem):
        return stem
    if tag and free(f"{stem} ({tag})"):
        return f"{stem} ({tag})"
    n = 2
    while not free(f"{stem} ({n})"):
        n += 1
    return f"{stem} ({n})"


def finalize_fresh(work: Path, out: Path, tag: str = "") -> Path | None:
    """Move a fresh download's files from its work folder into `out` without overwriting
    anything. Files sharing the main file's name (subtitles, thumbnails) keep matching names.
    Returns the main file's new path. The work folder is removed afterwards."""
    files = [f for f in work.iterdir() if f.is_file() and not _is_partial(f)] if work.exists() else []
    if not files:
        shutil.rmtree(work, ignore_errors=True)
        return None
    main = max(files, key=lambda f: f.stat().st_size)
    stem = main.stem
    group = [f for f in files if f.name.startswith(stem)]
    rest = [f for f in files if f not in group]
    out.mkdir(parents=True, exist_ok=True)
    new_stem = unique_stem(out, stem, [f.name[len(stem):] for f in group], tag)
    result = None
    for f in group:
        dest = out / (new_stem + f.name[len(stem):])
        shutil.move(str(f), str(dest))
        if f == main:
            result = dest
    for f in rest:
        st = unique_stem(out, f.stem, [f.suffix], tag)
        shutil.move(str(f), str(out / f"{st}{f.suffix}"))
    shutil.rmtree(work, ignore_errors=True)
    return result


def item_out_dir(item: "QueueItem") -> Path:
    out = Path(item.out_dir).expanduser()
    return out / item.subdir if item.subdir else out


def work_dir(item: "QueueItem") -> Path:
    return item_out_dir(item) / f"{WORK_PREFIX}{item.id}"


def delete_partials(item: "QueueItem") -> list[Path]:
    """Delete an unfinished item's partial download (.part / .ytdl / its work folder).
    Finished files are never touched."""
    gone: list[Path] = []
    if item.status == DONE:
        return gone
    w = work_dir(item)
    if w.exists():
        shutil.rmtree(w, ignore_errors=True)
        gone.append(w)
    if item.filename and not item.fresh:
        f = Path(item.filename)
        if not f.is_absolute():
            f = item_out_dir(item) / f
        if f.parent.exists():
            for p in f.parent.glob(glob_escape(f.name) + "*"):
                if p.is_file() and _is_partial(p):
                    p.unlink(missing_ok=True)
                    gone.append(p)
    return gone


def glob_escape(s: str) -> str:
    import glob
    return glob.escape(s)


def _safe_folder(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:120]


def _load_archive(kind: str) -> set[str]:
    try:
        return {l.strip().lower() for l in archive_path(kind).read_text(encoding="utf-8").splitlines() if l.strip()}
    except OSError:
        return set()


def audio_format_key(quality: str) -> str:
    """Normalise an audio quality value: '320' (old) -> 'mp3_320'; 'orig' stays."""
    q = str(quality or "320")
    if q == ORIGINAL or q in FORMATS:
        return q
    return f"mp3_{q}" if q.isdigit() else "mp3_320"


def cookie_args(cookies: str) -> list[str]:
    if not cookies or cookies == "none":
        return []
    if cookies == "firefox-swale":          # Swale's own Firefox profile (Sign in with Firefox)
        return ["--cookies-from-browser", f"firefox:{firefox_profile_dir()}"]
    return ["--cookies-from-browser", cookies]


def video_selector(height: int | None, fps: str, prefer: str = "") -> str:
    """yt-dlp -f selector with optional height and frame-rate caps (falls back to any)."""
    flt = (f"[height<={height}]" if height else "") + (f"[fps<={fps}]" if fps else "")
    pv = f"[ext={prefer}]" if prefer else ""
    parts = []
    if prefer:
        parts += [f"bv*{flt}{pv}+ba[ext={'webm' if prefer == 'webm' else 'm4a'}]", f"bv*{flt}{pv}+ba"]
    parts += [f"bv*{flt}+ba", f"b{flt}"]
    if flt:
        parts += ["bv*+ba", "b"]
    out: list[str] = []
    for p in parts:
        if p not in out:
            out.append(p)
    return "/".join(out)


def build_command(ytdlp: str, item: QueueItem) -> list[str]:
    out = item_out_dir(item)
    archive: list[str] = []
    if item.fresh:
        out = work_dir(item)          # never skipped, never overwrites: see finalize_fresh()
    else:
        archive = ["--download-archive", str(archive_path(item.kind))]
    cmd = [ytdlp, "--newline", "--continue", "--no-playlist", "--ignore-config", *archive,
           "--retries", "10", "--fragment-retries", "10", "--extractor-retries", "3",
           "--progress-template",
           "download:" + PROGRESS_TAG + "%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
           "-P", str(out), "-o", "%(title).200B.%(ext)s"]
    if item.kind == "audio":
        fmt = audio_format_key(item.quality)
        cmd += ["-f", "bestaudio/best", "-x"]
        if fmt == ORIGINAL:
            # keep the source codec (Opus / AAC ...) - no re-encode, no resample
            cmd += ["--audio-format", "best"]
        else:
            name, aq = ytdlp_audio_format(fmt)
            cmd += ["--audio-format", name] + (["--audio-quality", aq] if aq else [])
            cmd += ["--postprocessor-args", f"ExtractAudio:-ar {SAMPLE_RATE} -ac {CHANNELS}"]
        if fmt == ORIGINAL or FORMATS[fmt][1] != "wav":
            cmd += ["--embed-thumbnail", "--convert-thumbnails", "jpg"]
        cmd += ["--add-metadata"]
    else:
        h = VIDEO_HEIGHTS.get(item.quality)
        fps = item.fps if item.fps in FPS_CAPS else ""
        cont = item.container if item.container in VIDEO_CONTAINERS else "mp4"
        if cont == "mp4":
            cmd += ["-f", video_selector(h, fps), "--merge-output-format", "mp4/mkv",
                    "-S", "res,fps,vcodec:h264,acodec:aac"]
        elif cont == "webm":
            cmd += ["-f", video_selector(h, fps, "webm"), "--merge-output-format", "webm/mkv",
                    "-S", "res,fps,vcodec:vp9,acodec:opus"]
        elif cont == "mkv":
            cmd += ["-f", video_selector(h, fps), "--merge-output-format", "mkv", "--embed-thumbnail"]
        elif cont == "mov":
            cmd += ["-f", video_selector(h, fps), "--merge-output-format", "mov/mkv",
                    "-S", "res,fps,vcodec:h264,acodec:aac"]
        else:                                # original: whatever the site serves, merged as needed
            cmd += ["-f", video_selector(h, fps)]
        cmd += ["--add-metadata"]
    if item.subtitles:
        cmd += ["--write-subs", "--sub-langs", "en.*,-live_chat", "--convert-subs", "srt"]
        if item.auto_subs:
            cmd += ["--write-auto-subs"]
        if item.kind == "video":
            cmd += ["--embed-subs"]
    cmd += cookie_args(item.cookies)
    cmd += ["--", item.url]
    return cmd


def site_plugins_message(url: str) -> str:
    try:
        from swale.core import site_plugins
        return site_plugins.switched_off_message(url)
    except Exception:  # noqa: BLE001
        return ""


class QueueManager(QObject):
    changed = Signal()                 # list structure changed
    item_updated = Signal(str)         # item id
    log = Signal(str)                  # raw log line
    friendly_error = Signal(object)    # FriendlyError
    running_changed = Signal(bool)
    message = Signal(str)              # short status-bar text

    def __init__(self, settings, ytdlp_resolver: Callable[[], str | None], parent=None):
        super().__init__(parent)
        self._helper_error = ""
        self.settings = settings
        self._resolve = ytdlp_resolver
        self.path = config_dir() / "queue.json"
        self.items: list[QueueItem] = []
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._expanding = 0
        self._save_lock = threading.Lock()   # one writer at a time (worker, GUI and link-reader threads)
        self._save_error = ""
        self._restart = False                # Resume pressed while a pausing worker was still finishing
        self.load()

    # ---- persistence ---------------------------------------------------
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = set(QueueItem.__dataclass_fields__)
        for d in raw if isinstance(raw, list) else []:
            try:
                it = QueueItem(**{k: v for k, v in d.items() if k in known})
            except TypeError:
                continue
            if it.status in ACTIVE:
                it.status, it.detail = PAUSED, "Interrupted - press Resume"
            self.items.append(it)

    def save(self) -> None:
        """Write queue.json. Several threads save (the worker, the GUI, the link reader): the writes
        are serialised and each uses its own temporary file, and a failed write (disk full, folder
        gone) is reported instead of killing the thread that asked for it."""
        with self._lock:
            data = [asdict(i) for i in self.items]
        text = json.dumps(data, indent=1)
        with self._save_lock:
            tmp = self.path.with_name(f"{self.path.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, self.path)
                self._save_error = ""
            except OSError as e:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                msg = f"Couldn't save the download queue ({e})."
                if msg != self._save_error:          # say it once, not on every progress save
                    self._save_error = msg
                    self.log.emit(msg)
                    self.message.emit(msg)

    # ---- queries -------------------------------------------------------
    def get(self, item_id: str) -> QueueItem | None:
        with self._lock:
            return next((i for i in self.items if i.id == item_id), None)

    @property
    def running(self) -> bool:
        return bool(self._worker and self._worker.is_alive())

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        with self._lock:
            for i in self.items:
                c[i.status] = c.get(i.status, 0) + 1
        return c

    # ---- adding --------------------------------------------------------
    def add_urls(self, urls: list[str], opts: dict, autostart: bool = True) -> None:
        urls = [u.strip() for u in urls if u.strip() and not u.strip().startswith("#")]
        if not urls:
            return
        with self._lock:
            self._expanding += 1
        self.message.emit(f"Reading {len(urls)} link(s)...")
        threading.Thread(target=self._expand_all, args=(urls, dict(opts), autostart), daemon=True).start()

    def _expand_all(self, urls, opts, autostart):
        try:
            for u in urls:
                try:
                    found = self._expand(u, opts)
                except Exception as e:  # noqa: BLE001 - one odd link never loses the others
                    self.log.emit(f"Couldn't read {u} ({e}) - added as a single link.")
                    found = [QueueItem(url=u, title=u, fresh=True, kind=opts.get("kind", "audio"),
                                       quality=str(opts.get("quality", "320")), out_dir=opts.get("out_dir", ""))]
                with self._lock:
                    self.items.extend(found)
                self.save()
                self.changed.emit()
        finally:
            with self._lock:
                self._expanding -= 1
        self.message.emit("Links added to the queue.")
        if autostart:
            self.start()

    def _expand(self, url: str, opts: dict) -> list[QueueItem]:
        base = dict(kind=opts.get("kind", "audio"), quality=str(opts.get("quality", "320")),
                    container=opts.get("container", "mp4"), fps=str(opts.get("fps", "") or ""),
                    cookies=opts.get("cookies", "none"),
                    subtitles=bool(opts.get("subtitles")), auto_subs=bool(opts.get("auto_subs", True)),
                    out_dir=opts.get("out_dir", ""))
        if site_helpers.is_short_link(url):    # t.co, youtu.be, bit.ly, vm.tiktok.com ... -> the real page
            real = site_helpers.resolve_short_link(url)
            if real != url:
                self.log.emit(f"Short link {url} -> {real}")
                url = real
        helper = site_helpers.helper_for(url)
        if helper:                       # native site helper (e.g. Suno) - no yt-dlp needed
            title = url
            try:
                title = site_helpers.get_helper(helper).resolve(url).title
            except Exception:  # noqa: BLE001 - the real error shows when it downloads
                pass
            return [QueueItem(url=url, title=title, helper=helper, fresh=True, **base)]
        ytdlp = self._resolve()
        # A video opened from a YouTube "Mix" (list=RD...) means "just this video".
        if not ytdlp or re.search(r"[?&]list=(RD|UL)", url):
            return [QueueItem(url=url, title=url, fresh=True, **base)]
        cmd = [ytdlp, "--flat-playlist", "-J", "--ignore-config", "--no-warnings"]
        cmd += cookie_args(base["cookies"])
        cmd += ["--", url]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180, **popen_flags())
            info = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
        except (OSError, subprocess.SubprocessError, ValueError):
            info = None
        if not info:
            it = QueueItem(url=url, title=url, fresh=True, **base)
            if 'r' in locals() and r.stderr:
                self.log.emit(r.stderr.strip())
            return [it]
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            archive = _load_archive(base["kind"])      # only playlists resume from the archive
            folder = _safe_folder(info.get("title") or "Playlist")
            out = []
            entries = [e for e in (info.get("entries") or []) if e]
            for e in entries:
                if not e:
                    continue
                vid, ie = e.get("id", ""), (e.get("ie_key") or info.get("extractor_key") or "")
                eurl = e.get("url") or e.get("webpage_url") or ""
                if not eurl.startswith("http"):
                    eurl = f"https://www.youtube.com/watch?v={vid}" if ie.lower().startswith("youtube") else eurl
                it = QueueItem(url=eurl, title=e.get("title") or vid or eurl, video_id=vid,
                               extractor=ie, from_playlist=True, subdir=folder,
                               playlist_size=len(entries), **base)
                if vid and f"{ie.lower()} {vid.lower()}" in archive:
                    it.status, it.progress, it.detail = DONE, 100.0, "Already downloaded"
                out.append(it)
            self.log.emit(f"Playlist '{info.get('title')}': {len(out)} item(s).")
            return out
        vid, ie = info.get("id", ""), info.get("extractor_key", "")
        # A single link added by hand always downloads again (new name if the file exists).
        return [QueueItem(url=info.get("webpage_url") or url, title=info.get("title") or url,
                          video_id=vid, extractor=ie, fresh=True, **base)]

    # ---- controls ------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            for i in self.items:
                if i.status == PAUSED:
                    i.status, i.detail = QUEUED, ""
            if self.running and self._stop.is_set():
                # a pausing worker is still finishing: it starts the queue again as it ends
                # (waiting for it here froze the window while holding the lock it needs)
                self._restart = True
                self.changed.emit()
                return
            if self.running:
                return
            self._stop.clear()
            self.backoff = 1.0
            self._auto_retries = 0
            self._announced: set[str] = set()
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()
        self.changed.emit()
        self.running_changed.emit(True)

    resume = start

    def pause(self) -> None:
        self._stop.set()
        self._kill_proc()
        with self._lock:
            for i in self.items:
                if i.status in ACTIVE + (QUEUED,):
                    i.status, i.detail = PAUSED, "Paused"
        self.save()
        self.changed.emit()
        self.message.emit("Paused. Partial files are kept - Resume continues where it stopped.")

    def retry_failed(self) -> None:
        with self._lock:
            for i in self.items:
                if i.status in (FAILED, RATE_LIMITED):
                    i.status, i.error, i.detail = QUEUED, None, ""
        self.save()
        self.changed.emit()
        self.start()

    def clear_done(self) -> None:
        with self._lock:
            self.items = [i for i in self.items if i.status != DONE]
        self.save()
        self.changed.emit()

    def remove(self, ids: list[str]) -> None:
        with self._lock:
            if self._current_id in ids:
                self._kill_proc()
            self.items = [i for i in self.items if i.id not in ids]
        self.save()
        self.changed.emit()

    def pending(self) -> bool:
        """Anything still downloading, waiting or paused half-way (Clear all asks first)."""
        with self._lock:
            return self.running or any(i.status in ACTIVE + (QUEUED, PAUSED) for i in self.items)

    def clear_all(self) -> int:
        """Empty the whole queue: stop the running download, delete unfinished partial files
        (.part / work folders) and remove every row. Finished files are never deleted.
        Waits at most 2 s for the download to stop; if it takes longer, its partial files are
        deleted in the background once it has stopped (the window never hangs on it)."""
        self._restart = False
        self._stop.set()
        self._kill_proc()
        w = self._worker
        if w and w.is_alive() and w is not threading.current_thread():
            w.join(timeout=2)
        with self._lock:
            items, self.items = self.items, []
        self.save()
        self.changed.emit()
        unfinished = [it for it in items if it.status != DONE]

        def tidy() -> int:
            if w and w.is_alive() and w is not threading.current_thread():
                w.join(timeout=60)
            return sum(len(delete_partials(it)) for it in unfinished)
        if w and w.is_alive():
            def later():
                n = tidy()
                self.message.emit("Queue cleared." + (f" Deleted {n} unfinished download(s)." if n else ""))
            threading.Thread(target=later, daemon=True).start()
            return 0
        n = tidy()
        self.message.emit("Queue cleared." + (f" Deleted {n} unfinished download(s)." if n else ""))
        return n

    def download_again(self, ids: list[str], opts: dict | None = None, autostart: bool = True) -> list[QueueItem]:
        """Queue finished rows once more (a new row each), with `opts` (the Downloader's current
        settings) or the row's own. Always downloads; the new file never overwrites the old one."""
        new: list[QueueItem] = []
        with self._lock:
            for src in [i for i in self.items if i.id in ids]:
                d = asdict(src)
                for k in ("id", "added", "status", "progress", "detail", "filename", "error"):
                    d.pop(k, None)
                if opts:
                    for k in ("kind", "quality", "container", "fps", "cookies", "subtitles", "auto_subs", "out_dir"):
                        if k in opts and opts[k] is not None:
                            d[k] = str(opts[k]) if k in ("quality", "fps") else opts[k]
                d.update(fresh=True, from_playlist=False)
                it = QueueItem(**d)
                new.append(it)
                self.items.append(it)
        if new:
            self.save()
            self.changed.emit()
            self.message.emit(f"Downloading {len(new)} item(s) again.")
            if autostart:
                self.start()
        return new

    def shutdown(self) -> None:
        if self.running:
            self.pause()

    # ---- worker --------------------------------------------------------
    _current_id: str | None = None
    backoff = 1.0
    _auto_retries = 0
    _announced: set = set()

    def _delay_for(self, item: QueueItem) -> tuple[float, str]:
        if self.settings.get("dl_delay_mode", "auto") == "custom":
            d = float(self.settings.get("dl_delay", 3) or 0)
            return d, f"Waiting {d:g}s (playlist delay)"
        d = auto_delay(item.playlist_size, self.backoff)
        lo, hi = auto_delay_range(item.playlist_size, self.backoff)
        key = item.subdir or "playlist"
        if key not in self._announced and (item.playlist_size >= LARGE_PLAYLIST or self.backoff > 1):
            self._announced.add(key)
            why = "Large playlist" if item.playlist_size >= LARGE_PLAYLIST else "Slowed down after a rate-limit"
            self.message.emit(f"{why} — pacing at ~{(lo + hi) / 2:.0f}s to avoid YouTube limits.")
        return d, f"Waiting {d:.1f}s (smart pacing)"

    def _next(self) -> QueueItem | None:
        with self._lock:
            return next((i for i in self.items if i.status == QUEUED), None)

    def _kill_proc(self) -> None:
        kill_tree(self._proc)

    def _run(self) -> None:
        last_was_playlist = False
        try:
            while not self._stop.is_set():
                item = self._next()
                if not item:
                    break
                if last_was_playlist and item.from_playlist:
                    delay, note = self._delay_for(item)
                    if delay > 0:
                        item.detail = note
                        self.item_updated.emit(item.id)
                        if self._stop.wait(delay):
                            break
                try:
                    ok = self._download(item)
                except Exception as e:  # noqa: BLE001 - one item never stops the whole queue silently
                    ok = False
                    try:
                        self._kill_proc()
                    except Exception:  # noqa: BLE001
                        pass
                    self._proc = None
                    if self._stop.is_set():
                        item.status, item.detail = PAUSED, "Paused"
                    else:
                        fe = FriendlyError("internal", "Couldn't download this item",
                                           f"Swale hit a problem with this item: {e}",
                                           "Check that the output folder exists and can be written to "
                                           "(an unplugged drive or a full disk), then press Retry failed.",
                                           [], raw=traceback.format_exc(limit=6))
                        item.status, item.error, item.detail = FAILED, asdict(fe), fe.title
                        self.log.emit(f"[queue] {item.title or item.url}: {e}")
                        self.friendly_error.emit(fe)
                    self.item_updated.emit(item.id)
                last_was_playlist = item.from_playlist
                self.save()
                if (not ok and item.status == RATE_LIMITED
                        and self.settings.get("dl_delay_mode", "auto") == "auto"
                        and self._auto_retries < AUTO_RATE_LIMIT_RETRIES):
                    # Auto mode: cool down, then continue the rest more slowly.
                    self._auto_retries += 1
                    self.backoff = min(MAX_BACKOFF, self.backoff * 2)
                    self._announced.clear()
                    wait = COOLDOWN_SEC * self._auto_retries
                    lo, hi = auto_delay_range(item.playlist_size, self.backoff)
                    item.status, item.detail = QUEUED, f"Rate-limited - retrying after {wait:.0f}s cool-down"
                    self.item_updated.emit(item.id)
                    self.message.emit(f"YouTube asked us to slow down - waiting {wait:.0f}s, then continuing "
                                      f"at ~{(lo + hi) / 2:.0f}s between items.")
                    self.save()
                    if self._stop.wait(wait):
                        break
                    last_was_playlist = False
                    continue
                if not ok and item.status == RATE_LIMITED:
                    # Stop hammering: leave the rest queued for a later Resume.
                    with self._lock:
                        for i in self.items:
                            if i.status == QUEUED:
                                i.status, i.detail = PAUSED, "Waiting for Resume"
                    self.save()
                    self.changed.emit()
                    break
        finally:
            self._current_id = None
            restart = self._restart
            self._restart = False
            with self._lock:   # never leave a row looking busy when nothing works on it any more
                for i in self.items:
                    if i.status in ACTIVE:
                        i.status, i.detail = PAUSED, "Interrupted - press Resume"
            try:
                self.save()
            except Exception:  # noqa: BLE001
                pass
            self.running_changed.emit(False)
            c = self.counts()
            if not self._stop.is_set():
                self.message.emit(f"Queue finished: {c.get(DONE, 0)} done, {c.get(FAILED, 0)} failed, "
                                  f"{c.get(RATE_LIMITED, 0)} rate-limited.")
            if restart:
                self._worker = None
                self.start()

    def _download(self, item: QueueItem) -> bool:
        if item.helper == "page":
            return self._download_helper(item)
        if item.helper:
            # A site plug-in is only the first try: when it can't get the link, yt-dlp and then the
            # generic page grabber still get their turn.
            if self._download_helper(item, quiet_fail=True):
                return True
            if self._stop.is_set():
                if item.status == DOWNLOADING:
                    item.status, item.detail = PAUSED, "Paused"
                    self.item_updated.emit(item.id)
                return False
            item.plugin_tried, item.helper = item.helper, ""
            self.log.emit(f"The {item.plugin_tried} plug-in couldn't get this link ({self._helper_error}) - "
                          "trying yt-dlp, then the page itself.")
        ytdlp = self._resolve()
        if not ytdlp:
            item.status = FAILED
            item.error = asdict(FriendlyError("missing", "yt-dlp not found",
                                              "Swale needs yt-dlp to download.",
                                              "Press 'Update yt-dlp' to install Swale's own copy.",
                                              ["update_ytdlp"]))
            self.item_updated.emit(item.id)
            self.friendly_error.emit(FriendlyError(**item.error))
            return False
        out = work_dir(item) if item.fresh else item_out_dir(item)
        out.mkdir(parents=True, exist_ok=True)
        cmd = build_command(ytdlp, item)
        self.log.emit("$ " + " ".join(cmd))
        item.status, item.detail, item.error = DOWNLOADING, "Starting...", None
        self._current_id = item.id
        self.item_updated.emit(item.id)
        env = dict(os.environ, NO_COLOR="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        tail: list[str] = []
        try:
            kw = popen_flags()
            if os.name == "posix":
                kw["start_new_session"] = True
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                          encoding="utf-8", errors="replace", bufsize=1, env=env, **kw)
        except OSError as e:
            item.status, item.detail = FAILED, str(e)
            self.item_updated.emit(item.id)
            return False
        last_emit = 0.0
        already = False
        for line in self._proc.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            if not line:
                continue
            if line.startswith(PROGRESS_TAG):
                parts = line.split("|")
                try:
                    item.progress = float(parts[1].strip().rstrip("%"))
                except (ValueError, IndexError):
                    pass
                speed = parts[2].strip() if len(parts) > 2 else ""
                eta = parts[3].strip() if len(parts) > 3 else ""
                item.detail = f"{speed}  ETA {eta}" if eta and eta != "NA" else speed
                now = time.monotonic()
                if now - last_emit > 0.25:
                    last_emit = now
                    self.item_updated.emit(item.id)
                continue
            tail.append(line)
            del tail[:-80]
            self.log.emit(line)
            if "has already been recorded in the archive" in line:
                already = True
            m = re.search(r"\[(?:download|ExtractAudio|Merger|ffmpeg)\] (?:Destination|Merging formats into): \"?(.+?)\"?$", line)
            if m:
                item.filename = m.group(1)
            if re.match(r"\[(ExtractAudio|Merger|EmbedThumbnail|Metadata|VideoConvertor|FixupM3u8)\]", line):
                item.status, item.progress, item.detail = CONVERTING, 100.0, "Converting..."
                self.item_updated.emit(item.id)
        rc = self._proc.wait()
        self._proc = None
        if self._stop.is_set():
            item.status, item.detail = PAUSED, "Paused (partial kept)"
            self.item_updated.emit(item.id)
            return False
        if rc == 0:
            if not self._honor_container(item):
                return False
            if item.fresh:
                try:
                    final = finalize_fresh(work_dir(item), item_out_dir(item), settings_tag(item))
                except OSError as e:
                    item.status, item.detail = FAILED, f"Couldn't move the file into place: {e}"
                    self.item_updated.emit(item.id)
                    return False
                if final:
                    item.filename = str(final)
                self._record(item)
            item.status, item.progress = DONE, 100.0
            item.detail = "Already downloaded" if already else (Path(item.filename).name if item.filename else "Saved")
            self.item_updated.emit(item.id)
            return True
        fe = parse_error("\n".join(tail), rc)
        if fe.category == "unsupported" and not item.helper and not item.redirected_from:
            # Any link that only forwards somewhere else (a short link from a host Swale doesn't
            # know yet): follow it and try again with the real page.
            try:
                real = site_helpers.follow_redirects(item.url)
            except Exception:  # noqa: BLE001
                real = item.url
            if real and real != item.url:
                self.log.emit(f"Link {item.url} forwards to {real} - trying that.")
                item.redirected_from, item.url = item.url, real
                h = site_helpers.helper_for(real)
                if h and h != item.plugin_tried:
                    item.helper = h
                return self._download(item)
        if fe.category == "unsupported" and not item.helper:
            # yt-dlp doesn't know this site: look for audio/video on the page itself.
            self.log.emit("yt-dlp doesn't support this link - looking for media on the page instead.")
            item.helper = "page"
            if self._download_helper(item, quiet_fail=True):
                return True
            item.helper = ""
        if item.plugin_tried:
            # the plug-in's own explanation says more than yt-dlp's "unsupported URL"
            off = site_plugins_message(item.url)
            fe = FriendlyError("helper", "Couldn't download this link",
                               off or self._helper_error or fe.message,
                               "Check that the link opens in your browser and is public.", [],
                               raw="\n".join(tail[-20:]))
        item.status, item.error, item.detail = fe.status, asdict(fe), fe.title
        self.item_updated.emit(item.id)
        self.friendly_error.emit(fe)
        return False

    # ---- the format you asked for ------------------------------------------------------
    def _main_file(self, item: QueueItem) -> Path | None:
        if item.fresh:
            w = work_dir(item)
            files = [f for f in w.iterdir() if f.is_file() and not _is_partial(f)] if w.exists() else []
            vids = [f for f in files if f.suffix.lower().lstrip(".") in VIDEO_EXTS]
            return max(vids or files, key=lambda f: f.stat().st_size) if (vids or files) else None
        if item.filename:
            f = Path(item.filename)
            if not f.is_absolute():
                f = item_out_dir(item) / f
            return f if f.exists() else None
        return None

    def _honor_container(self, item: QueueItem) -> bool:
        """Video downloads: make sure the file is the type picked (WebM stays WebM even when the site
        only had MP4). Copies the streams when they fit, re-encodes only what doesn't."""
        if item.kind != "video" or item.container not in containers.VIDEO_FORMATS:
            return True
        f = self._main_file(item)
        if f is None or f.suffix.lower().lstrip(".") not in VIDEO_EXTS:
            return True
        if containers.current_format(f) == item.container:
            return True
        label = containers.FORMAT_LABELS[item.container]
        item.status, item.progress, item.detail = CONVERTING, 100.0, f"Changing to {label}…"
        self.item_updated.emit(item.id)
        self.log.emit(f"The site sent {f.suffix.lstrip('.').upper()} - changing it to {label} as asked.")
        try:
            new, how = containers.ensure_container(f, item.container, log=self.log.emit, cancel=self._stop.is_set)
        except RuntimeError as e:
            if self._stop.is_set():
                item.status, item.detail = PAUSED, "Paused"
            else:
                item.status, item.detail = FAILED, str(e)
            self.item_updated.emit(item.id)
            return False
        self.log.emit(f"{label}: {how or 'kept'} -> {new.name}")
        if not item.fresh:
            item.filename = str(new)
        return True

    # ---- native site helpers -----------------------------------------------------------
    def _record(self, item: QueueItem) -> None:
        """Note a finished fresh download in the archive, so a later playlist run skips it."""
        if not (item.video_id and item.extractor):
            return
        line = f"{item.extractor.lower()} {item.video_id}"
        if line.lower() in _load_archive(item.kind):
            return
        try:
            with open(archive_path(item.kind), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _download_helper(self, item: QueueItem, quiet_fail: bool = False) -> bool:
        out = work_dir(item) if item.fresh else item_out_dir(item)
        item.status, item.detail, item.error = DOWNLOADING, "Starting...", None
        self._current_id = item.id
        self.item_updated.emit(item.id)
        last = [0.0]

        def progress(pct, done, total):
            item.progress = pct if total else 0.0
            item.detail = f"{done / 1e6:.1f} MB" + (f" of {total / 1e6:.1f} MB" if total else "")
            now = time.monotonic()
            if now - last[0] > 0.25:
                last[0] = now
                self.item_updated.emit(item.id)

        try:
            path, info = site_helpers.run_helper(item.helper, item.url, out, item.kind, item.quality,
                                                 progress=progress, log=self.log.emit,
                                                 cancel=self._stop.is_set)
        except Exception as e:  # noqa: BLE001
            self._helper_error = str(e)
            if self._stop.is_set():
                item.status, item.detail = PAUSED, "Paused"
                self.item_updated.emit(item.id)
                return False
            if quiet_fail:
                self.log.emit(f"No media found on the page: {e}")
                return False
            fe = FriendlyError("helper", "Couldn't download this link", str(e),
                               "Check that the link opens in your browser and is public.", [], raw=str(e))
            item.status, item.error, item.detail = FAILED, asdict(fe), fe.title
            self.item_updated.emit(item.id)
            self.friendly_error.emit(fe)
            return False
        item.title = info.title or item.title
        item.filename = str(path)
        if not self._honor_container(item):
            return False
        path = Path(item.filename)
        if item.fresh:
            try:
                path = finalize_fresh(out, item_out_dir(item), settings_tag(item)) or path
            except OSError as e:
                item.status, item.detail = FAILED, f"Couldn't move the file into place: {e}"
                self.item_updated.emit(item.id)
                return False
        item.filename = str(path)
        item.status, item.progress, item.detail = DONE, 100.0, path.name
        if info.id:
            try:
                with open(archive_path(item.kind), "a", encoding="utf-8") as f:
                    f.write(f"{info.helper} {info.id}\n")
            except OSError:
                pass
        self.item_updated.emit(item.id)
        return True
