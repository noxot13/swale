"""Base class for official add-ons: a tab plus an on-demand runtime.

Runtime Python packages go to   <data>/swale/addons/<id>/pylib   (pip --target),
large model files go to         <data>/swale/models/<...>.
Removing an add-on deletes both, so Swale's own install is never touched.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from swale import __version__
from swale.addons.loader import SwaleAddon
from swale.paths import addon_runtime_dir
from swale.platform.base import console_python
from swale.platform.pkg import install_hint
from swale.platform.base import popen_flags

Progress = Callable[[float, str], None]   # percent (0-100), status text
Log = Callable[[str], None]


class InstallCancelled(Exception):
    pass


def range_total(err) -> int | None:
    """The full size a server reports with "416 Range Not Satisfiable" (Content-Range: bytes */N)."""
    try:
        cr = (err.headers or {}).get("Content-Range") or ""
        tail = cr.rsplit("/", 1)[1].strip()
        return int(tail) if tail.isdigit() else None
    except (AttributeError, IndexError, ValueError):
        return None


@dataclass
class ModelFile:
    url: str
    path: Path
    approx_bytes: int
    min_bytes: int = 1024


class PipProgress:
    """Turns pip's output (``--progress-bar raw``) into live progress: which package, how far.

    pip prints ``Collecting torch``, ``Downloading torch-2.9.0-…whl (2.5 GB)``, then
    ``Progress 1048576 of 2500000000`` lines, then ``Installing collected packages: …``.
    ``progress(fraction 0..1, text)``; the fraction only grows (the total isn't known up front)."""

    _RE_PROG = re.compile(r"^\s*Progress (\d+) of (\d+)\s*$")
    _RE_DL = re.compile(r"^\s*Downloading (\S+?)(?:-\d[^\s]*)?(?:\.whl|\.tar\.gz|\.zip)?\s*\(([^)]+)\)")
    _RE_COLLECT = re.compile(r"^\s*Collecting (\S+)")

    def __init__(self, progress=None):
        self.progress = progress
        self.name = ""
        self.done_bytes = 0          # finished downloads
        self.frac = 0.0
        self.last_text = ""

    def _emit(self, frac: float, text: str) -> None:
        self.frac = max(self.frac, min(0.97, frac))
        self.last_text = text
        if self.progress is not None:
            self.progress(self.frac, text)

    def _overall(self, extra: int) -> float:
        gb = (self.done_bytes + extra) / 1e9
        return 0.9 * gb / (gb + 1.5)          # creeps towards 90% as gigabytes arrive

    def feed(self, line: str) -> bool:
        """Returns True for a raw progress line (not worth logging)."""
        m = self._RE_PROG.match(line)
        if m:
            n, total = int(m.group(1)), max(1, int(m.group(2)))
            self._emit(self._overall(n), f"Downloading {self.name or 'packages'}… "
                       f"{n / 1e6:,.0f} of {total / 1e6:,.0f} MB ({100 * n // total}%)")
            if n >= total:
                self.done_bytes += total
            return True
        m = self._RE_DL.match(line)
        if m:
            self.name = m.group(1).split("/")[-1]
            self._emit(self._overall(0), f"Downloading {self.name} ({m.group(2)})…")
            return False
        m = self._RE_COLLECT.match(line)
        if m:
            self._emit(self._overall(0), f"Looking at {m.group(1)}…")
            return False
        if line.startswith("Installing collected packages"):
            self._emit(0.92, "Unpacking and installing the packages (this can take a few minutes)…")
        elif line.startswith("Successfully installed"):
            self._emit(0.97, "Packages installed")
        return False


class OfficialAddon(SwaleAddon):
    id: str = "addon"
    size_text: str = ""
    # pip requirement groups; each entry is (requirements, extra pip args)
    pip_groups: list[tuple[list[str], list[str]]] = []
    import_check: str = ""        # module that proves the runtime is present

    # ---- locations ----------------------------------------------------------
    @property
    def runtime_dir(self) -> Path:
        return addon_runtime_dir(self.id)

    @property
    def pylib(self) -> Path:
        return self.runtime_dir / "pylib"

    def model_files(self) -> list[ModelFile]:
        return []

    # ---- hooks for add-ons (TTS now; e.g. an AI Images add-on later) ------------------------
    def notes_dir(self) -> Path | None:
        """Manual pages: a ``notes/`` folder of *.md files next to the add-on's code (shown in
        Notes → Open notes while the add-on is installed)."""
        import inspect
        try:
            d = Path(inspect.getfile(type(self))).with_name("notes")
        except (TypeError, OSError):
            return None
        return d if d.is_dir() else None

    def selftest(self) -> str:
        """Do one small piece of real work after an update (e.g. speak / render a test clip) and
        return a short description; raise to make Swale roll the update back. Runs in a separate
        Python after ``activate()``. The default has nothing to test."""
        return "no self-test"

    # ---- state --------------------------------------------------------------
    @property
    def _py_marker(self) -> Path:
        return self.pylib / ".swale-python"

    @staticmethod
    def _py_tag() -> str:
        return f"{sys.version_info.major}.{sys.version_info.minor}"

    def runtime_stale(self) -> bool:
        """True when the packages were installed for a different Python version
        (e.g. after a system Python upgrade) and must be reinstalled."""
        try:
            return self._py_marker.read_text().strip() != self._py_tag()
        except OSError:
            return False

    def runtime_installed(self) -> bool:
        return (bool(self.import_check) and (self.pylib / self.import_check).exists()
                and not self.runtime_stale())

    def models_installed(self) -> bool:
        return all(m.path.exists() and m.path.stat().st_size >= m.min_bytes for m in self.model_files())

    def is_installed(self) -> bool:
        return self.runtime_installed() and self.models_installed()

    def activate(self) -> None:
        """Make the add-on's packages importable."""
        p = str(self.pylib)
        if self.pylib.exists() and p not in sys.path:
            sys.path.insert(0, p)

    def deactivate(self) -> None:
        p = str(self.pylib)
        while p in sys.path:
            sys.path.remove(p)

    # ---- install / remove ---------------------------------------------------
    def install(self, progress: Progress, log: Log, cancel: threading.Event) -> None:
        total_model = sum(m.approx_bytes for m in self.model_files()) or 1
        pip_share = 25.0 if not self.runtime_installed() else 0.0
        if pip_share:
            progress(1, "Installing Python packages…")
            if self.runtime_stale():
                log("Python was updated - reinstalling the add-on's packages.")
                self.deactivate()
                shutil.rmtree(self.pylib, ignore_errors=True)
            self._pip_install(log, cancel, lambda f, t: progress(1 + (pip_share - 1) * f, t))
            self._py_marker.write_text(self._py_tag())
            progress(pip_share, "Python packages installed")
        done_bytes = 0
        for m in self.model_files():
            if cancel.is_set():
                raise InstallCancelled()
            if m.path.exists() and m.path.stat().st_size >= m.min_bytes:
                done_bytes += m.approx_bytes
                continue
            name = m.path.name

            def cb(n, _base=done_bytes, _name=name):
                pct = pip_share + (100 - pip_share) * min(1.0, (_base + n) / total_model)
                progress(pct, f"Downloading {_name}… {n / 1e6:.0f} MB")
            self._download(m, cb, cancel, log)
            done_bytes += m.approx_bytes
        self.activate()
        progress(100, "Installed")

    def remove(self) -> None:
        self.deactivate()
        shutil.rmtree(self.runtime_dir, ignore_errors=True)
        for m in self.model_files():
            m.path.unlink(missing_ok=True)
            Path(str(m.path) + ".part").unlink(missing_ok=True)
            try:
                m.path.parent.rmdir()
            except OSError:
                pass

    # ---- helpers --------------------------------------------------------------
    pip_need_bytes = 1_500_000_000      # free space wanted before pip starts (downloads + unpacked)

    def check_free_space(self, need: int | None = None) -> None:
        """Stop early with a clear message instead of failing half-way through a big pip run."""
        need = self.pip_need_bytes if need is None else need
        d = self.runtime_dir
        d.mkdir(parents=True, exist_ok=True)
        try:
            free = shutil.disk_usage(d).free
        except OSError:
            return
        if free < need:
            raise RuntimeError(f"Not enough free space for {self.name}: {free / 1e9:.1f} GB free on the drive with "
                               f"{d}, about {need / 1e9:.1f} GB needed. Free some space and try again.")

    def _pip_install(self, log: Log, cancel: threading.Event, progress=None) -> None:
        self.pylib.mkdir(parents=True, exist_ok=True)
        py = console_python()
        if getattr(sys, "frozen", False):
            raise RuntimeError("This Swale build can't install Python packages. Please use the full "
                               "installer build of Swale for add-ons.")
        self.check_free_space()
        meter = PipProgress(progress)
        for reqs, extra in self.pip_groups:
            base = [py, "-m", "pip", "install", "--target", str(self.pylib), "--upgrade",
                    "--disable-pip-version-check", "--no-warn-script-location", "--no-input",
                    "--progress-bar", "raw", *extra, *reqs]
            rc, out = self._run(base, log, cancel, meter.feed)
            if rc != 0 and "--progress-bar" in out and "invalid choice" in out:     # pip older than 24.1
                base = [a for a in base if a not in ("--progress-bar", "raw")]
                rc, out = self._run(base, log, cancel, meter.feed)
            if rc != 0 and "externally-managed" in out:
                # --target never touches the system site-packages, so this is safe.
                rc, out = self._run(base[:4] + ["--break-system-packages"] + base[4:], log, cancel, meter.feed)
            if rc != 0:
                if "No module named pip" in out:
                    raise RuntimeError("pip isn't available for this Python. Install it "
                                       f"({install_hint('python-pip')}) and try again.")
                raise RuntimeError("Installing Python packages failed - see the log for details.")

    @staticmethod
    def pip_env() -> dict:
        """pip's scratch files and cache live inside Swale's own folder - a small /tmp (tmpfs) or a
        full C:\\Users\\…\\Temp no longer breaks a multi-GB PyTorch install, and removing Swale's
        data folder removes them too."""
        from swale.paths import cache_dir, work_tmp_dir
        tmp = str(work_tmp_dir("pip"))
        return dict(os.environ, PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONNOUSERSITE="1",
                    TMPDIR=tmp, TEMP=tmp, TMP=tmp, PIP_CACHE_DIR=str(cache_dir("pip")))

    @staticmethod
    def _run(cmd: list[str], log: Log, cancel: threading.Event, feed=None) -> tuple[int, str]:
        log("$ " + " ".join(cmd))
        env = OfficialAddon.pip_env()
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors="replace", env=env, **popen_flags())
        lines: list[str] = []
        for line in p.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            if feed is not None and feed(line):
                if cancel.is_set():
                    p.terminate()
                    p.wait()
                    raise InstallCancelled()
                continue            # a raw progress line: shown on the bar, not in the log
            lines.append(line)
            if line:
                log(line)
            if cancel.is_set():
                p.terminate()
                p.wait()
                raise InstallCancelled()
        return p.wait(), "\n".join(lines[-80:])

    @staticmethod
    def _download(m: ModelFile, cb, cancel: threading.Event, log: Log, _retry: bool = True) -> None:
        m.path.parent.mkdir(parents=True, exist_ok=True)
        part = Path(str(m.path) + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": f"Swale/{__version__}"}
        if have:
            headers["Range"] = f"bytes={have}-"
        log(f"Downloading {m.url}" + (f" (resuming at {have / 1e6:.0f} MB)" if have else ""))
        req = urllib.request.Request(m.url, headers=headers)
        try:
            r = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            # "416": the .part file already holds everything (a finished download that wasn't moved
            # into place) or more than the file has - it used to fail like this on every try
            if e.code != 416 or not have:
                raise
            full = range_total(e)
            if full == have and have >= m.min_bytes:
                os.replace(part, m.path)
                cb(have)
                return
            part.unlink(missing_ok=True)
            if not _retry:
                raise
            log(f"{m.path.name}: the half-finished download didn't fit - starting it again.")
            return OfficialAddon._download(m, cb, cancel, log, _retry=False)
        with r:
            if have and r.status != 206:
                have = 0  # server ignored the range: start over
            total = int(r.headers.get("Content-Length") or 0) + have
            with open(part, "ab" if have else "wb") as f:
                n = have
                while True:
                    if cancel.is_set():
                        raise InstallCancelled()
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    n += len(chunk)
                    cb(n)
        size = part.stat().st_size
        if (total and size != total) or size < m.min_bytes:
            raise RuntimeError(f"{m.path.name} download looks incomplete ({size} bytes) - try again.")
        os.replace(part, m.path)
