"""Unified per-component updater: Swale itself, yt-dlp, deno, ffmpeg and add-ons.

Every component can:
  * ``check()``    -> newest version + download size (network)
  * ``update()``   -> back up the current copy, install the new one, run a self-check and
                      roll back automatically when the self-check fails
  * ``rollback()`` -> restore the last backup by hand (Settings > Updates > Roll back)

Swale's own copies of yt-dlp / deno / ffmpeg live in the managed bin folder
(~/.local/share/swale/bin, %LOCALAPPDATA%\\swale\\bin) and come first on Swale's PATH.
System copies (pacman/AUR, the Windows package's bin/) are never modified.
Backups: <data>/swale/backups/<component>/<version>/...
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from swale import __version__
from swale.paths import addon_code_dir, backups_dir, managed_bin_dir
from swale.platform.base import popen_flags, system_which

USER_AGENT = f"Swale/{__version__}"
Progress = Callable[[int], None]
Log = Callable[[str], None]
EXE = ".exe" if sys.platform == "win32" else ""


# ---- small helpers ------------------------------------------------------------------------
def vkey(v: str | None) -> tuple:
    if not v:
        return ()
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-+_]", v.lstrip("vVn")) if p != "")


def is_newer(a: str | None, b: str | None) -> bool:
    return vkey(a) > vkey(b)


def human_size(n: int | None) -> str:
    if not n:
        return "—"
    if n < 1000 * 1000:
        return f"{max(1, round(n / 1000))} KB"
    if n < 1000 ** 3:
        return f"{n / 1e6:.1f} MB"
    return f"{n / 1e9:.2f} GB"


def get_json(url: str, timeout: float = 20) -> dict:
    """GitHub / PyPI JSON through the 15-minute cache + rate-limit cool-down (netcache)."""
    from swale.core import netcache
    return netcache.get_json(url, {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
                             timeout=timeout)


def download(url: str, dest: Path, progress: Progress | None = None, timeout: float = 60) -> Path:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(512 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(min(99, int(done * 100 / total)))
    if total and done != total:              # the connection dropped part-way
        raise UpdateError("The download was incomplete - please try again.")
    if progress:
        progress(100)
    return dest


def tool_version(path: str | Path | None, args=("-version",), pattern=r"(\d+(?:\.\d+)+)") -> str | None:
    if not path or not Path(path).exists():
        return None
    try:
        r = subprocess.run([str(path), *args], capture_output=True, text=True, timeout=30, **popen_flags())
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    m = re.search(pattern, (r.stdout or "") + (r.stderr or ""))
    return m.group(1) if m else None


def _make_exec(p: Path) -> None:
    if sys.platform != "win32":
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@dataclass
class CheckResult:
    latest: str | None = None
    size: int = 0                 # bytes to download
    url: str = ""
    status: str = "unknown"       # update | current | unpublished | error | unavailable
    message: str = ""
    extra: dict = field(default_factory=dict)


class UpdateError(RuntimeError):
    pass


# ---- "proven" updates: drop the one backup once the new copy has worked a while -----------------
PROVEN_DAYS = 7                   # at least this many days ...
PROVEN_USES = 3                   # ... and this many successful uses (e.g. finished TTS renders)
PROVEN_MAX_DAYS = 30              # or this long, whatever happens


def _proof_path(component_id: str) -> Path:
    return backups_dir(component_id) / "proof.json"


def note_installed(component_id: str, version: str | None) -> None:
    p = _proof_path(component_id)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"version": version, "at": time.time(), "uses": 0}), encoding="utf-8")
    except OSError:
        pass


def note_success(*component_ids: str) -> None:
    """Something that depends on the component worked (e.g. a TTS render finished)."""
    for cid in component_ids:
        p = _proof_path(cid)
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d["uses"] = int(d.get("uses", 0)) + 1
        try:
            p.write_text(json.dumps(d), encoding="utf-8")
        except OSError:
            pass


def prune_proven_backups(now: float | None = None) -> list[str]:
    """Delete backups of updates that have proven themselves. Returns the component ids."""
    now = time.time() if now is None else now
    gone = []
    root = backups_dir()
    if not root.exists():
        return gone
    for d in root.iterdir():
        p = d / "proof.json"
        try:
            info = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        days = (now - float(info.get("at", now))) / 86400
        if (days >= PROVEN_DAYS and int(info.get("uses", 0)) >= PROVEN_USES) or days >= PROVEN_MAX_DAYS:
            shutil.rmtree(d, ignore_errors=True)
            gone.append(d.name)
    return gone


# ---- base component -----------------------------------------------------------------------
class Component:
    id = "component"
    name = "Component"
    description = ""
    can_install = True            # False -> updates happen elsewhere (package manager, installer)
    keep_backups = 2              # how many old copies make_backup() keeps
    prune_proven = False          # True -> the backup goes once the new copy has proven itself

    def __init__(self, fetch_json=get_json, fetcher=download):
        self.fetch_json = fetch_json
        self.fetcher = fetcher
        self.last: CheckResult | None = None

    # where Swale keeps its own copy (files that get backed up / restored)
    def files(self) -> list[Path]:
        return []

    def current(self) -> tuple[str | None, str]:
        """(version in use, origin text)."""
        return None, ""

    def check(self) -> CheckResult:
        raise NotImplementedError

    def install(self, res: CheckResult, workdir: Path, progress: Progress | None, log: Log) -> None:
        raise NotImplementedError

    def self_check(self) -> tuple[bool, str]:
        return True, ""

    # ---- checked downloads (0.8.0) ------------------------------------------------------
    # names of the checksum files the upstream projects publish next to their downloads
    SUM_NAMES = ("SHA2-256SUMS", "SHA256SUMS", "sha256sums.txt", "checksums.sha256")

    def find_checksum(self, assets, name: str) -> str:
        """URL of the checksum file for download ``name`` in a release's asset list ('' = none)."""
        assets = [a for a in (assets or []) if isinstance(a, dict)]
        for want in (f"{name}.sha256", f"{name}.sha256sum", *self.SUM_NAMES):
            a = next((x for x in assets if x.get("name") == want), None)
            if a and a.get("browser_download_url"):
                return a["browser_download_url"]
        return ""

    def fetch_checked(self, res: CheckResult, dest: Path, progress: Progress | None) -> Path:
        """Download res.url to dest; when the release publishes a checksum, the file must match it
        (a damaged or swapped download is refused before anything is replaced)."""
        self.fetcher(res.url, dest, progress)
        sum_url = (res.extra or {}).get("sha_url") or ""
        if not sum_url:
            return dest
        try:
            req = urllib.request.Request(sum_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as r:
                text = r.read(1 << 20).decode(errors="replace")
        except OSError as e:
            raise UpdateError(f"Couldn't fetch the checksum for the {self.name} download ({e}) - "
                              "nothing was changed, try again later.") from e
        from swale.core.app_update import parse_sha_list
        name = Path(urllib.parse.urlparse(res.url).path).name
        want = parse_sha_list(text, name, single_ok=not sum_url.rsplit("/", 1)[-1].startswith(self.SUM_NAMES))
        if not want:
            raise UpdateError(f"The {self.name} release has no checksum for {name} - nothing was changed.")
        h = hashlib.sha256()
        with open(dest, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        if h.hexdigest() != want:
            raise UpdateError(f"The {self.name} download is damaged (checksum) - nothing was changed.")
        return dest

    # ---- backups -----------------------------------------------------------------------
    @property
    def backup_root(self) -> Path:
        return backups_dir(self.id)

    def backups(self) -> list[Path]:
        if not self.backup_root.exists():
            return []
        return sorted((p for p in self.backup_root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime,
                      reverse=True)

    def has_backup(self) -> bool:
        """Something to roll back to: a backup, or (no backup yet) the system copy."""
        return bool(self.backups()) or (self.removable_own_copy() and any(f.exists() for f in self.files()))

    def removable_own_copy(self) -> bool:
        return True

    def backup_version(self) -> str | None:
        b = self.backups()
        return b[0].name if b else None

    def make_backup(self, keep: int | None = None) -> Path | None:
        keep = self.keep_backups if keep is None else keep
        files = [f for f in self.files() if f.exists()]
        if not files:
            return None
        ver = (self.current()[0] or time.strftime("%Y%m%d-%H%M%S")).replace(os.sep, "_")
        dest = self.backup_root / ver
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        for f in files:
            (shutil.copytree if f.is_dir() else shutil.copy2)(f, dest / f.name)
        for old in self.backups()[keep:]:
            shutil.rmtree(old, ignore_errors=True)
        return dest

    def restore(self, backup: Path) -> None:
        for f in self.files():
            target = f
            src = backup / f.name
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            elif target.exists():
                target.unlink()
            if src.exists():
                (shutil.copytree if src.is_dir() else shutil.copy2)(src, target)

    def remove_own_copy(self) -> None:
        for f in self.files():
            if f.is_dir():
                shutil.rmtree(f, ignore_errors=True)
            elif f.exists():
                f.unlink()

    # ---- the update flow ---------------------------------------------------------------
    def update(self, progress: Progress | None = None, log: Log | None = None,
               res: CheckResult | None = None) -> str:
        """Backup -> install -> self-check -> auto-rollback on failure. Returns a message."""
        log = log or (lambda m: None)
        res = res or self.last or self.check()
        if res.status not in ("update", "repair"):
            return res.message or f"{self.name} is up to date."
        if not self.can_install:
            raise UpdateError(res.message or f"{self.name} updates through your package manager.")
        old = self.current()[0]
        backup = self.make_backup()
        if backup:
            log(f"{self.name}: backed up {old or 'current copy'} to {backup}")
        with tempfile.TemporaryDirectory(prefix=f"swale-{self.id}-") as td:
            try:
                self.install(res, Path(td), progress, log)
                ok, why = self.self_check()
            except Exception as e:  # noqa: BLE001
                ok, why = False, str(e)
        if ok:
            new = self.current()[0] or res.latest
            self.last = CheckResult(new, 0, "", "current", f"{self.name} {new} installed.")
            if backup and self.prune_proven:
                note_installed(self.id, new)
            return f"{self.name} updated to {new}" + (f" (was {old})." if old else ".")
        # automatic rollback
        if backup:
            self.restore(backup)
            shutil.rmtree(backup, ignore_errors=True)   # same version as what's in use again
            msg = f"{self.name} {res.latest} failed its self-check ({why}) - rolled back to {old}."
        else:
            self.remove_own_copy()
            msg = f"{self.name} {res.latest} failed its self-check ({why}) - removed it again."
        log(msg)
        raise UpdateError(msg)

    def rollback(self) -> str:
        b = self.backups()
        if not b:
            if self.removable_own_copy() and any(f.exists() for f in self.files()):
                self.remove_own_copy()
                v, origin = self.current()
                return (f"Removed Swale's copy of {self.name} - using the {origin} ({v})." if v else
                        f"Removed Swale's copy of {self.name}.")
            raise UpdateError(f"There is no backup of {self.name} to roll back to.")
        target = b[0]
        cur = self.current()[0]
        # keep the current copy as a backup too, so a rollback can be undone
        tmp = None
        if any(f.exists() for f in self.files()):
            tmp = Path(tempfile.mkdtemp(prefix="swale-rb-"))
            for f in self.files():
                if f.exists():
                    (shutil.copytree if f.is_dir() else shutil.copy2)(f, tmp / f.name)
        self.restore(target)
        ok, why = self.self_check()
        if not ok:
            if tmp:
                self.restore(tmp)
            raise UpdateError(f"The backup of {self.name} doesn't work ({why}); kept the current copy.")
        shutil.rmtree(target, ignore_errors=True)
        if tmp and cur:
            dest = self.backup_root / cur
            shutil.rmtree(dest, ignore_errors=True)
            shutil.move(str(tmp), str(dest))
        elif tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        return f"{self.name} rolled back to {self.current()[0] or target.name}."


# ---- yt-dlp -------------------------------------------------------------------------------------
class YtdlpComponent(Component):
    id = "yt-dlp"
    name = "yt-dlp"
    description = "Downloads from YouTube and 1000+ sites. Updating fixes most download errors."
    API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"

    def _path(self) -> Path:
        from swale.core.updater import managed_ytdlp_path
        return managed_ytdlp_path()

    def files(self):
        return [self._path()]

    def current(self):
        from swale.core.updater import ytdlp_version
        mv = ytdlp_version(self._path())
        sp = system_which("yt-dlp")
        sv = ytdlp_version(sp) if sp else None
        if mv and (not sv or not is_newer(sv, mv)):
            return mv, "Swale's copy" + (f" (system: {sv})" if sv else "")
        if sv:
            return sv, "system copy" + (f" (Swale's: {mv})" if mv else "")
        return None, "not installed"

    def check(self):
        from swale.core.updater import _asset_name
        try:
            data = self.fetch_json(self.API)
        except Exception as e:  # noqa: BLE001
            self.last = CheckResult(status="error", message=f"Couldn't reach GitHub ({e}).")
            return self.last
        name = _asset_name()
        a = next((x for x in data.get("assets", []) if x.get("name") == name), None)
        tag = data.get("tag_name", "")
        if not a:
            self.last = CheckResult(tag, status="error", message=f"No {name} in the latest yt-dlp release.")
            return self.last
        cur = self.current()[0]
        st = "update" if not cur or is_newer(tag, cur) else "current"
        self.last = CheckResult(tag, int(a.get("size") or 0), a["browser_download_url"], st,
                                f"yt-dlp {tag} is available." if st == "update" else f"yt-dlp {cur} is up to date.",
                                {"sha_url": self.find_checksum(data.get("assets"), name)})
        return self.last

    def install(self, res, workdir, progress, log):
        tmp = workdir / ("yt-dlp" + EXE)
        self.fetch_checked(res, tmp, progress)
        _make_exec(tmp)
        dest = self._path()
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp), str(dest))

    def self_check(self):
        from swale.core.updater import ytdlp_version
        v = ytdlp_version(self._path())
        return (True, v) if v else (False, "yt-dlp --version didn't run")


# ---- deno ------------------------------------------------------------------------------------------
class DenoComponent(Component):
    id = "deno"
    name = "deno"
    description = "JavaScript runtime yt-dlp needs for YouTube."
    API = "https://api.github.com/repos/denoland/deno/releases/latest"

    @staticmethod
    def asset_name() -> str:
        arch = "aarch64" if platform.machine().lower() in ("aarch64", "arm64") else "x86_64"
        if sys.platform == "win32":
            return f"deno-{arch}-pc-windows-msvc.zip"
        if sys.platform == "darwin":
            return f"deno-{arch}-apple-darwin.zip"
        return f"deno-{arch}-unknown-linux-gnu.zip"

    def _path(self) -> Path:
        return managed_bin_dir() / ("deno" + EXE)

    def files(self):
        return [self._path()]

    def current(self):
        mv = tool_version(self._path(), ("--version",)) if self._path().exists() else None
        sp = system_which("deno")
        sv = tool_version(sp, ("--version",)) if sp else None
        if mv:
            return mv, "Swale's copy" + (f" (system: {sv})" if sv else "")
        if sv:
            return sv, "system copy"
        return None, "not installed"

    def check(self):
        try:
            data = self.fetch_json(self.API)
        except Exception as e:  # noqa: BLE001
            self.last = CheckResult(status="error", message=f"Couldn't reach GitHub ({e}).")
            return self.last
        name = self.asset_name()
        a = next((x for x in data.get("assets", []) if x.get("name") == name), None)
        tag = (data.get("tag_name") or "").lstrip("v")
        if not a:
            self.last = CheckResult(tag, status="error", message=f"No {name} in the latest deno release.")
            return self.last
        cur = self.current()[0]
        st = "update" if not cur or is_newer(tag, cur) else "current"
        self.last = CheckResult(tag, int(a.get("size") or 0), a["browser_download_url"], st,
                                f"deno {tag} is available." if st == "update" else f"deno {cur} is up to date.",
                                {"sha_url": self.find_checksum(data.get("assets"), name)})
        return self.last

    def install(self, res, workdir, progress, log):
        z = workdir / "deno.zip"
        self.fetch_checked(res, z, progress)
        with zipfile.ZipFile(z) as zf:
            member = next((n for n in zf.namelist() if Path(n).name == "deno" + EXE), None)
            if not member:
                raise UpdateError("The deno download has no deno program in it.")
            out = workdir / ("deno" + EXE)
            out.write_bytes(zf.read(member))
        _make_exec(out)
        self._path().parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(out), str(self._path()))

    def self_check(self):
        v = tool_version(self._path(), ("--version",))
        return (True, v) if v else (False, "deno --version didn't run")


# ---- ffmpeg ----------------------------------------------------------------------------------------
class FfmpegComponent(Component):
    id = "ffmpeg"
    name = "ffmpeg"
    description = "Converts, records and shrinks audio & video (ffmpeg, ffprobe, ffplay)."
    LINUX_API = "https://api.github.com/repos/FFmpeg-Builds/FFmpeg-Builds/releases/latest"
    WINDOWS_API = "https://api.github.com/repos/GyanD/codexffmpeg/releases/latest"
    TOOLS = ("ffmpeg", "ffprobe", "ffplay")

    def files(self):
        return [managed_bin_dir() / (t + EXE) for t in self.TOOLS]

    def current(self):
        own = managed_bin_dir() / ("ffmpeg" + EXE)
        mv = tool_version(own, ("-version",), r"version n?(\d+(?:\.\d+)+)") if own.exists() else None
        sp = system_which("ffmpeg")
        sv = tool_version(sp, ("-version",), r"version n?(\d+(?:\.\d+)+)") if sp else None
        if mv:
            return mv, "Swale's copy" + (f" (system: {sv})" if sv else "")
        if sv:
            return sv, "system copy"
        return None, "not installed"

    def pick_asset(self, data: dict) -> tuple[str, dict | None]:
        assets = data.get("assets", [])
        if sys.platform == "win32":
            for a in assets:
                m = re.match(r"ffmpeg-(\d+(?:\.\d+)+)-essentials_build\.zip$", a.get("name", ""))
                if m:
                    return m.group(1), a
            return "", None
        arch = "linuxarm64" if platform.machine().lower() in ("aarch64", "arm64") else "linux64"
        best: tuple[tuple, str, dict | None] = ((), "", None)
        for a in assets:
            m = re.match(rf"ffmpeg-n(\d+(?:\.\d+)+)-latest-{arch}-gpl-[\d.]+\.tar\.xz$", a.get("name", ""))
            if m and vkey(m.group(1)) > best[0]:
                best = (vkey(m.group(1)), m.group(1), a)
        return best[1], best[2]

    def check(self):
        if sys.platform not in ("win32", "linux"):
            self.last = CheckResult(status="unavailable", message="Use your system's ffmpeg on this OS.")
            return self.last
        try:
            data = self.fetch_json(self.WINDOWS_API if sys.platform == "win32" else self.LINUX_API)
        except Exception as e:  # noqa: BLE001
            self.last = CheckResult(status="error", message=f"Couldn't reach GitHub ({e}).")
            return self.last
        ver, a = self.pick_asset(data)
        if not a:
            self.last = CheckResult(status="error", message="No ffmpeg build for your system in the latest release.")
            return self.last
        cur = self.current()[0]
        st = "update" if not cur or is_newer(ver, cur) else "current"
        self.last = CheckResult(ver, int(a.get("size") or 0), a["browser_download_url"], st,
                                f"ffmpeg {ver} is available." if st == "update" else f"ffmpeg {cur} is up to date.",
                                {"sha_url": self.find_checksum(data.get("assets"), a.get("name", ""))})
        return self.last

    def install(self, res, workdir, progress, log):
        arc = workdir / Path(res.url).name
        self.fetch_checked(res, arc, progress)
        found: dict[str, bytes] = {}
        names = {t + EXE for t in self.TOOLS}
        if arc.suffix == ".zip":
            with zipfile.ZipFile(arc) as zf:
                for n in zf.namelist():
                    if Path(n).name in names and "/bin/" in "/" + n:
                        found[Path(n).name] = zf.read(n)
        else:
            with tarfile.open(arc, "r:*") as tf:
                for m in tf.getmembers():
                    if m.isfile() and Path(m.name).name in names and "/bin/" in "/" + m.name:
                        f = tf.extractfile(m)
                        if f:
                            found[Path(m.name).name] = f.read()
        if "ffmpeg" + EXE not in found or "ffprobe" + EXE not in found:
            raise UpdateError("The ffmpeg download is missing ffmpeg or ffprobe.")
        d = managed_bin_dir()
        d.mkdir(parents=True, exist_ok=True)
        for name, data in found.items():
            tmp = d / f".{name}.new"
            tmp.write_bytes(data)
            _make_exec(tmp)
            os.replace(tmp, d / name)
        log(f"ffmpeg: installed {', '.join(sorted(found))} into {d}")

    def self_check(self):
        d = managed_bin_dir()
        v = tool_version(d / ("ffmpeg" + EXE), ("-version",), r"version n?(\d+(?:\.\d+)+|\S+)")
        p = tool_version(d / ("ffprobe" + EXE), ("-version",), r"version n?(\S+)")
        if not v or not p:
            return False, "ffmpeg/ffprobe -version didn't run"
        # a real encode, so a broken build is caught before it's used
        try:
            r = subprocess.run([str(d / ("ffmpeg" + EXE)), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                                "-i", "sine=d=0.2", "-c:a", "libmp3lame", "-f", "null", "-"],
                               capture_output=True, timeout=30, **popen_flags())
            if r.returncode != 0:
                return False, "test encode failed"
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)
        return True, v


# ---- Swale itself ----------------------------------------------------------------------------------
class CoreComponent(Component):
    id = "swale"
    name = "Swale"
    description = "The app itself."

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from swale.core import app_update as au
        self.au = au
        self.method = au.install_method()
        self.can_install = self.method in ("appimage", "windows")
        self.mode = ""                 # "core" (small code-only update) | "full" | ""

    def removable_own_copy(self) -> bool:
        return False

    def has_backup(self) -> bool:
        return bool(self.backups()) or bool(self.rollback_hint())

    def rollback(self) -> str:
        from swale.core import core_update
        if core_update.supported() and core_update.core_root().exists():
            return core_update.rollback()
        if self.backups():
            return super().rollback() + " Restart Swale to use it."
        if self.rollback_hint():
            return self.rollback_hint()
        raise UpdateError("There is no backup of Swale to roll back to.")

    def has_backup(self) -> bool:
        from swale.core import core_update
        return ((core_update.supported() and core_update.core_root().exists()) or bool(self.backups())
                or bool(self.rollback_hint()))

    def files(self):
        if self.mode == "core":
            return []                  # the core installer keeps its own single backup
        if self.method == "appimage" and os.environ.get("APPIMAGE"):
            return [Path(os.environ["APPIMAGE"])]
        return []

    def current(self):
        import swale
        from swale.ui.update_dialog import METHOD_LABELS
        origin = METHOD_LABELS.get(self.method, self.method)
        if getattr(swale, "CORE_OVERLAY", ""):
            origin += f" · core update (bundle {swale.BUNDLED_VERSION})"
        return __version__, origin

    def check(self):
        info = self.au.check_for_update()
        self.mode = ""
        if info.status != "update":
            self.last = CheckResult(info.latest or None, 0, info.url, info.status, info.message)
            return self.last
        size = 0
        msg = info.message
        if self.method in ("appimage", "windows"):
            if info.core_asset:
                self.mode = "core"
                size = info.core_size
                msg += f" Small update: only Swale's own code ({human_size(size)})."
            else:
                self.mode = "full"
                a = self.au.pick_asset(info.assets, self.method)
                size = int((a or {}).get("size") or 0)
                if self.method == "windows":
                    msg += " Download & install from Check for updates."
        if self.method == "aur":
            msg += f" Update with: {self.au.aur_update_command()}"
        elif self.method == "source":
            msg += " " + self.au.source_hint()
        self.last = CheckResult(info.latest, size, info.url, "update", msg, extra={"info": info, "mode": self.mode})
        return self.last

    def install(self, res, workdir, progress, log):
        info = res.extra.get("info")
        if not info:
            raise UpdateError("Check for updates first.")
        if res.extra.get("mode") == "core":
            self.mode = "core"
            ver = self.au.update_core(info, progress)
            log(f"Swale core {ver} installed - restart Swale to use it.")
            return
        if self.method != "appimage":
            raise UpdateError("Use Settings → Check for updates to download and run the new installer.")
        self.au.update_appimage(info, progress)

    def self_check(self):
        if self.mode == "core":
            from swale.core import core_update
            ok, why = core_update.verify(core_update.core_root())
            if not ok:
                core_update.rollback()     # back to the previous core / the bundled code
            return ok, why
        target = os.environ.get("APPIMAGE")
        if not target:
            return True, ""
        ok = self.au.is_appimage_file(Path(target))
        return (True, "") if ok else (False, "the new AppImage isn't valid")

    def rollback_hint(self) -> str:
        if self.method == "aur":
            return ("Arch keeps old packages: sudo pacman -U /var/cache/pacman/pkg/swale-<old version>-1-any"
                    ".pkg.tar.zst")
        if self.method == "windows":
            return "Run the previous Swale setup .exe again - it installs over the newer version."
        return ""


# ---- add-on code (e.g. TTS & Ambience) -------------------------------------------------------------
class AddonCodeComponent(Component):
    """An official add-on's code, updated independently of Swale (data/addon-code/<id>/)."""

    def __init__(self, addon_id: str, name: str, *a, **kw):
        super().__init__(*a, **kw)
        self.id = f"addon-{addon_id}"
        self.addon_id = addon_id
        self.name = f"{name} add-on"
        self.description = f"The {name} add-on's own code (installed from a Swale add-on package)."
        self.can_install = True
        self.keep_backups = 1          # one backup, removed once the new version has proven itself
        self.prune_proven = True

    def files(self):
        return [addon_code_dir() / self.addon_id]

    def current(self):
        from swale.addons.official import addon_versions
        v = addon_versions().get(self.addon_id)
        if not v or not v.get("active"):
            return None, "not installed (Add-ons tab)"
        src = "installed package" if v["active"] != v["bundled"] else "shipped with Swale"
        if v.get("restart_needed"):
            src += " - restart Swale to use it"
        return v["active"], src

    def has_backup(self) -> bool:
        from swale.addons.official import bundled_manifest
        return bool(self.backups()) or ((addon_code_dir() / self.addon_id).exists()
                                        and bundled_manifest(self.addon_id) is not None)

    def rollback(self) -> str:
        if self.backups():
            return super().rollback() + " Restart Swale to use it."
        own = addon_code_dir() / self.addon_id
        from swale.addons.official import bundled_manifest
        if not own.exists() or not bundled_manifest(self.addon_id):
            # since 0.7 the add-on isn't shipped: removing the only copy would remove the add-on
            raise UpdateError(f"There is no older {self.name} to roll back to.")
        shutil.rmtree(own, ignore_errors=True)
        return f"{self.name}: removed the update - Swale's shipped copy is used after a restart."

    def check(self):
        from swale.core import app_update as au
        repo = au.github_repo()
        if not repo:
            self.last = CheckResult(status="unpublished",
                                    message="Install add-on updates from a file (Add-ons > Install add-on package…).")
            return self.last
        try:
            data = self.fetch_json(f"https://api.github.com/repos/{repo}/releases/latest")
        except Exception as e:  # noqa: BLE001
            self.last = CheckResult(status="error", message=f"Couldn't reach GitHub ({e}).")
            return self.last
        best = None
        for a in data.get("assets", []):
            m = re.match(rf"swale-addon-{re.escape(self.addon_id)}-(\d+(?:\.\d+)+)\.zip$", a.get("name", ""))
            if m and (best is None or is_newer(m.group(1), best[0])):
                best = (m.group(1), a)
        if not best:
            self.last = CheckResult(status="current", message=f"No newer {self.name} published.")
            return self.last
        cur = self.current()[0]
        if not cur:
            self.last = CheckResult(best[0], status="unavailable",
                                    message="Not installed - install it in the Add-ons tab.")
            return self.last
        st = "update" if is_newer(best[0], cur) else "current"
        self.last = CheckResult(best[0], int(best[1].get("size") or 0), best[1]["browser_download_url"], st,
                                f"{self.name} {best[0]} is available." if st == "update" else
                                f"{self.name} {cur} is up to date.")
        return self.last

    def install(self, res, workdir, progress, log):
        from swale.addons.official import install_addon_package
        z = workdir / "addon.zip"
        self.fetcher(res.url, z, progress)
        install_addon_package(z, expect_id=self.addon_id, backup=False)

    def self_check(self):
        from swale.addons.official import run_addon_selftest, verify_addon_code
        ok, why = verify_addon_code(self.addon_id)
        if not ok:
            return ok, why
        return run_addon_selftest(self.addon_id)     # e.g. TTS: a short test clip with the new code


# ---- add-on Python packages (pip --target) -----------------------------------------------------------
class AddonRuntimeComponent(Component):
    """Python packages an official add-on installed (e.g. kokoro-onnx + onnxruntime for TTS)."""
    PYPI = "https://pypi.org/pypi/{name}/json"

    def __init__(self, addon, *a, **kw):
        super().__init__(*a, **kw)
        self.addon = addon
        self.id = f"runtime-{addon.id}"
        self.name = f"{addon.name} runtime" if addon.id != "tts" else "Kokoro TTS runtime"
        self.description = "Python packages the add-on installed (" + ", ".join(self.packages()) + ")."
        self.keep_backups = 1          # one backup, removed once the new version has proven itself
        self.prune_proven = True

    def packages(self) -> list[str]:
        out = []
        for reqs, _extra in self.addon.pip_groups:
            for r in reqs:
                out.append(re.split(r"[<>=!~\[ ]", r, 1)[0])
        return out

    def files(self):
        return [self.addon.pylib]

    def removable_own_copy(self) -> bool:
        return False

    def installed_versions(self) -> dict[str, str]:
        out = {}
        pylib = self.addon.pylib
        if not pylib.exists():
            return out
        for d in pylib.glob("*.dist-info"):
            m = re.match(r"(.+?)-(\d[^-]*)\.dist-info$", d.name)
            if m:
                out[m.group(1).lower().replace("_", "-")] = m.group(2)
        return out

    def current(self):
        if not self.addon.runtime_installed():
            return None, "not installed"
        iv = self.installed_versions()
        main = self.packages()[-1].lower()
        return iv.get(main) or iv.get(main.replace("-", "_")) or "installed", ", ".join(
            f"{k} {v}" for k, v in sorted(iv.items()) if k in [p.lower() for p in self.packages()])

    def check(self):
        if not self.addon.runtime_installed():
            self.last = CheckResult(status="unavailable", message=f"Install {self.addon.name} first (Add-ons tab).")
            return self.last
        iv = self.installed_versions()
        newer, size = [], 0
        tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
        plat = "win_amd64" if sys.platform == "win32" else "manylinux"
        for pkg in self.packages():
            try:
                data = self.fetch_json(self.PYPI.format(name=pkg))
            except Exception as e:  # noqa: BLE001
                self.last = CheckResult(status="error", message=f"Couldn't reach PyPI ({e}).")
                return self.last
            latest = (data.get("info") or {}).get("version", "")
            have = iv.get(pkg.lower()) or iv.get(pkg.lower().replace("-", "_"))
            if latest and (not have or is_newer(latest, have)):
                newer.append(f"{pkg} {have or '-'} → {latest}")
                files = data.get("urls") or []
                pick = next((f for f in files if tag in f.get("filename", "") and plat in f.get("filename", "")),
                            None) or next((f for f in files if f.get("filename", "").endswith("none-any.whl")),
                                          None) or (files[0] if files else None)
                size += int((pick or {}).get("size") or 0)
        if newer:
            self.last = CheckResult(", ".join(newer), size, "", "update", "Newer packages: " + "; ".join(newer))
        else:
            self.last = CheckResult(self.current()[0], 0, "", "current", f"{self.name} is up to date.")
        return self.last

    def install(self, res, workdir, progress, log):
        cancel = __import__("threading").Event()
        if progress:
            progress(5)
        self.addon._pip_install(log, cancel)
        if progress:
            progress(100)

    def self_check(self):
        from swale.platform.base import console_python
        code = f"import sys; sys.path.insert(0, {str(self.addon.pylib)!r}); import {self.addon.import_check}"
        try:
            r = subprocess.run([console_python(), "-c", code], capture_output=True, text=True, timeout=120,
                               **popen_flags())
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)
        if r.returncode != 0:
            return False, (r.stderr.strip().splitlines() or ["import failed"])[-1]
        from swale.addons.official import run_addon_selftest
        return run_addon_selftest(self.addon.id)     # TTS: generate a short test clip


# ---- Kokoro model files --------------------------------------------------------------------------------
class KokoroModelComponent(Component):
    id = "kokoro-model"
    name = "Kokoro voice model"
    description = "kokoro-v1.0.onnx + voices-v1.0.bin (about 335 MB)."

    def __init__(self, addon, *a, **kw):
        super().__init__(*a, **kw)
        self.addon = addon

    def files(self):
        return []                     # 335 MB: repaired in place, not backed up

    def removable_own_copy(self) -> bool:
        return False

    def current(self):
        from swale.addons.official.tts import models
        d = models.active_dir()
        if models.is_valid_dir(d):
            return "v1.0", ("Swale's copy" if models.same_dir(d, models.local_dir()) else f"reused: {d}")
        return None, "not installed"

    def check(self):
        from swale.addons.official.tts import models
        if not self.addon.runtime_installed() and not models.models_ready():
            self.last = CheckResult(status="unavailable", message="Install TTS & Ambience first (Add-ons tab).")
            return self.last
        missing = [mf for mf in self.addon.model_files()
                   if not mf.path.exists() or mf.path.stat().st_size < mf.min_bytes]
        if missing:
            self.last = CheckResult("v1.0", sum(m.approx_bytes for m in missing), "", "repair",
                                    "Model files are missing or damaged - Update downloads them again.")
        else:
            self.last = CheckResult("v1.0", 0, "", "current", "Kokoro v1.0 is the newest model Swale supports.")
        return self.last

    def install(self, res, workdir, progress, log):
        cancel = __import__("threading").Event()
        self.addon._download_models(lambda p, t="": progress and progress(int(p)), log, cancel)

    def self_check(self):
        from swale.addons.official.tts import models
        models.clear_cache()
        return (True, "") if models.models_ready() else (False, "model files still missing")


def all_components(fetch_json=get_json, fetcher=download) -> list[Component]:
    comps: list[Component] = [CoreComponent(fetch_json, fetcher), YtdlpComponent(fetch_json, fetcher),
                              DenoComponent(fetch_json, fetcher), FfmpegComponent(fetch_json, fetcher)]
    try:
        from swale.addons.official import official_addons
        for a in official_addons():
            comps.append(AddonCodeComponent(a.id, a.name, fetch_json, fetcher))
            if not getattr(a, "available", True):
                continue                # not downloaded yet: nothing else of it to check
            if a.pip_groups:            # AI Images runs ComfyUI's own Python - nothing pip-installed to track
                comps.append(AddonRuntimeComponent(a, fetch_json, fetcher))
            if a.id == "tts":
                comps.append(KokoroModelComponent(a, fetch_json, fetcher))
    except Exception:  # noqa: BLE001 - add-on trouble never hides the core components
        pass
    return comps


def total_size(results: list[CheckResult]) -> int:
    return sum(r.size for r in results if r and r.status in ("update", "repair"))
