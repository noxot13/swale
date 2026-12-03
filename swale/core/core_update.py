"""Small core-only updates for the AppImage and Windows builds.

A Swale release can carry ``swale-core-<version>-rt<N>.zip``: just Swale's own Python code
(a few hundred KB) plus ``core.json``. When the running bundle has the same runtime
generation ``N`` (``swale.RUNTIME``: the bundled Python, Qt and tools), Check for updates
downloads only that zip instead of the whole AppImage / installer (~100 MB).

* The zip is checked against the release's SHA256SUMS, unpacked to a new folder and
  imported once in a separate Python before anything is switched over.
* It lives in <data>/swale/core/<appimage|windows>/ (swale/ + core.json + state.json) and
  is picked up at start-up by ``swale/__init__.py`` inside the bundle.
* One previous core is kept as a backup (Roll back). A core that doesn't open properly twice
  in a row is skipped automatically and the bundled code is used again.
* When a full update (new AppImage / installer) brings a version that is as new or newer,
  the old core folder is cleaned up.
AUR and source installs never use this (pacman / git own their files).
"""
from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import swale
from swale.paths import backups_dir, data_dir

CORE_RE = re.compile(r"^swale-core-(\d+(?:\.\d+)+)-rt(\d+)\.zip$")
GOOD_AFTER_SEC = 8                        # Swale counts as "opened fine" after this long


class CoreUpdateError(RuntimeError):
    pass


def method() -> str | None:
    if os.environ.get("APPIMAGE"):
        return "appimage"
    if sys.platform == "win32" and os.environ.get("SWALE_EXE"):
        return "windows"
    return None


def supported() -> bool:
    return method() is not None


def core_root(m: str | None = None) -> Path:
    return data_dir() / "core" / (m or method() or "appimage")


def package_name(version: str, runtime: int | None = None) -> str:
    return f"swale-core-{version}-rt{swale.RUNTIME if runtime is None else runtime}.zip"


def _vkey(v: str | None) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in str(v or "0").replace("-", ".").split("."))


def find_core_asset(assets: list[dict], version: str) -> dict | None:
    """The core zip for `version` that fits this bundle's runtime, if the release has one."""
    for a in assets:
        m = CORE_RE.match(a.get("name", ""))
        if m and m.group(1) == version and int(m.group(2)) == swale.RUNTIME:
            return a
    return None


def running_overlay() -> bool:
    return bool(getattr(swale, "CORE_OVERLAY", ""))


def installed_version(m: str | None = None) -> str | None:
    try:
        return json.loads((core_root(m) / "core.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


def state(m: str | None = None) -> dict:
    try:
        return json.loads((core_root(m) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(st: dict, m: str | None = None) -> None:
    p = core_root(m) / "state.json"
    try:
        p.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass


def mark_good() -> bool:
    """Called once the main window has been open for a few seconds."""
    if not running_overlay():
        return False
    # only the core that is actually running can confirm itself: when a newer core was installed
    # meanwhile (Check for updates, not restarted yet), closing this Swale says nothing about it
    if installed_version() != swale.__version__ or not _same_path(core_root() / "swale",
                                                                 getattr(swale, "CORE_OVERLAY", "")):
        return False
    st = state()
    if st.get("version") not in (None, swale.__version__):
        return False
    if st.get("status") == "good":
        return False
    st.update(status="good", good_since=time.time())
    _write_state(st)
    return True


def _same_path(a, b) -> bool:
    try:
        return bool(b) and os.path.normcase(os.path.realpath(str(a))) in (
            os.path.normcase(os.path.realpath(str(b))),
            os.path.normcase(os.path.realpath(os.path.join(str(b), "swale"))))
    except OSError:
        return False


def _repoint_running(old: Path, new: Path) -> None:
    """The running Swale imports the rest of its code lazily from the core folder. When that
    folder moves (it becomes the backup), point the already-loaded packages at its new place so
    the rest of this session keeps working until the restart."""
    old_s, new_s = os.path.normcase(str(old)), str(new)
    for name, mod in list(sys.modules.items()):
        if not (name == "swale" or name.startswith("swale.")):
            continue
        paths = getattr(mod, "__path__", None)
        if paths is None:
            continue
        fixed = []
        for p in list(paths):
            np = os.path.normcase(str(p))
            fixed.append(new_s + str(p)[len(old_s):] if np.startswith(old_s) else p)
        try:
            mod.__path__[:] = fixed
        except TypeError:
            try:
                mod.__path__ = fixed
            except Exception:  # noqa: BLE001
                pass
    importlib.invalidate_caches()


def housekeeping() -> str | None:
    """Remove a core folder a newer full update made obsolete. Returns a note for the user
    when a core update had to be skipped because it didn't start."""
    m = method()
    if not m:
        return None
    root = core_root(m)
    v = installed_version(m)
    if v and _vkey(v) <= _vkey(swale.BUNDLED_VERSION) and not running_overlay():
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(backups_dir("swale-core"), ignore_errors=True)
        return None
    failed = getattr(swale, "CORE_UPDATE_FAILED", "")
    if failed:
        return (f"The Swale {failed} update didn't start properly, so Swale went back to "
                f"{swale.BUNDLED_VERSION}. Settings → Components & updates can try again.")
    return None


# ---- package checks ---------------------------------------------------------------------
def inspect_package(zip_path: Path) -> dict:
    try:
        zf = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise CoreUpdateError(f"Not a Swale core package ({e}).") from e
    with zf:
        names = zf.namelist()
        if "core.json" not in names or "swale/__init__.py" not in names or "swale/app.py" not in names:
            raise CoreUpdateError("Not a Swale core package (core.json / swale/ missing).")
        for n in names:
            p = Path(n)
            if p.is_absolute() or ".." in p.parts or p.parts[0] not in ("swale", "core.json"):
                raise CoreUpdateError("The core package contains unsafe paths.")
        try:
            man = json.loads(zf.read("core.json").decode("utf-8"))
        except ValueError as e:
            raise CoreUpdateError("The core package's core.json is damaged.") from e
    if int(man.get("runtime", -1)) != swale.RUNTIME:
        raise CoreUpdateError(f"This core update needs runtime {man.get('runtime')} (this Swale has "
                              f"{swale.RUNTIME}) - use the full download instead.")
    if not man.get("version"):
        raise CoreUpdateError("The core package has no version.")
    return man


def verify(folder: Path) -> tuple[bool, str]:
    """Import the new code (and its main window module) in a separate Python."""
    from swale.platform.base import console_python, popen_flags
    code = ("import sys; sys.path.insert(0, %r)\n"
            "import swale, swale.app, swale.core.components\n"
            "assert swale.__file__.startswith(%r), swale.__file__\n"
            "print(swale.__version__)\n") % (str(folder), str(folder))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SWALE_NO_CORE_UPDATE="1", SWALE_CHILD="1")
    env.pop("PYTHONPATH", None)
    try:
        r = subprocess.run([console_python(), "-I", "-c", code], capture_output=True, text=True, timeout=120,
                           env=env, **popen_flags())
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode != 0:
        return False, (r.stderr.strip().splitlines() or ["import failed"])[-1]
    return True, r.stdout.strip()


def install_package(zip_path: Path, expect_version: str | None = None, m: str | None = None) -> str:
    """Unpack + verify a core zip, keep the previous core as the one backup, switch over.
    Takes effect when Swale restarts. Returns the new version."""
    man = inspect_package(zip_path)
    ver = man["version"]
    if expect_version and ver != expect_version:
        raise CoreUpdateError(f"Expected core {expect_version}, the package is {ver}.")
    root = core_root(m)
    root.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".new-", dir=str(root.parent)))
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(stage)
        ok, why = verify(stage)
        if not ok:
            raise CoreUpdateError(f"Swale {ver} failed its self-check ({why}) - nothing was changed.")
        old = installed_version(m)
        if root.exists() and (old == ver or state(m).get("status") == "bad"):
            shutil.rmtree(root, ignore_errors=True)   # same version / one that never started: no backup
        if root.exists():
            bdir = backups_dir("swale-core")
            running_here = running_overlay() and _same_path(root / "swale", getattr(swale, "CORE_OVERLAY", ""))
            shutil.rmtree(bdir, ignore_errors=True)              # keep exactly one backup
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(root), str(bdir / (old or "previous")))
            if running_here:    # this Swale runs from the folder that just moved
                _repoint_running(root, bdir / (old or "previous"))
        (stage / "state.json").write_text(json.dumps({"version": ver, "status": "trial", "starts": 0}),
                                          encoding="utf-8")
        shutil.move(str(stage), str(root))
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return ver


def rollback(m: str | None = None) -> str:
    """Go back to the previous core (or to the bundled code when there is none)."""
    root = core_root(m)
    bdir = backups_dir("swale-core")
    prev = sorted(bdir.iterdir()) if bdir.exists() else []
    shutil.rmtree(root, ignore_errors=True)
    if prev:
        shutil.move(str(prev[-1]), str(root))
        st = state(m)
        st.update(status="good", starts=0)
        _write_state(st, m)
        shutil.rmtree(bdir, ignore_errors=True)
        return f"Swale core rolled back to {installed_version(m)}. Restart Swale to use it."
    return f"Removed the core update - Swale {swale.BUNDLED_VERSION} (bundled) is used after a restart."


def restart() -> None:
    """Start a fresh Swale (the caller quits the current one)."""
    target = os.environ.get("APPIMAGE") or os.environ.get("SWALE_EXE")
    if target:
        from swale.platform.base import popen_flags
        env = {k: v for k, v in os.environ.items() if k != "SWALE_CHILD"}
        subprocess.Popen([target, "--restarted"], start_new_session=(sys.platform != "win32"), env=env,
                         **popen_flags())


# ---- building a core package (packaging/make-core-package.py) --------------------------------
def build_package(src_pkg: Path, out_dir: Path, version: str | None = None, runtime: int | None = None,
                  epoch: int | None = None) -> Path:
    """Zip the `swale` package folder `src_pkg` into swale-core-<ver>-rt<N>.zip."""
    version = version or swale.__version__
    runtime = swale.RUNTIME if runtime is None else runtime
    out = Path(out_dir) / package_name(version, runtime)
    stamp = time.gmtime(max(int(epoch or 0), 315532800))[:6]
    man = {"version": version, "runtime": runtime, "built": time.strftime("%Y-%m-%d", time.gmtime(epoch or 0))}
    tmp = out.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        zi = zipfile.ZipInfo("core.json", stamp)
        zi.external_attr = 0o644 << 16
        z.writestr(zi, json.dumps(man, indent=1), compress_type=zipfile.ZIP_DEFLATED)
        addon_dirs = [d for d in (Path(src_pkg) / "addons" / "official").glob("*") if (d / "addon.json").is_file()]
        for f in sorted(Path(src_pkg).rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or f.suffix in (".pyc", ".pyo"):
                continue
            if any(d in f.parents for d in addon_dirs):
                continue            # official add-ons are separate packages since 0.7
            arc = "swale/" + f.relative_to(src_pkg).as_posix()
            zi = zipfile.ZipInfo(arc, stamp)
            zi.external_attr = 0o644 << 16
            z.writestr(zi, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp, out)
    return out
