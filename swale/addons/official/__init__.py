"""Official optional add-ons (TTS & Ambience, AI Images), installed on demand from the Add-ons tab.

Since 0.7 the downloads (AppImage, Windows installer, AUR package) carry no add-on code at all:
an add-on is a separate package, swale-addon-<id>-<version>.zip (<id>/addon.json + code), that the
Add-ons tab fetches from the GitHub release (or the signed online config names), or that you
install from a file. It is unpacked into <data>/swale/addon-code/<id>/ - your own folder, so it
works the same for all three ways of installing Swale.

A source checkout still has the code under swale/addons/official/<id>/ ("bundled"); an add-on
package that is newer than that copy (and made for this Swale version) is imported instead.
A copy that fails to import is ignored, so a bad package never stops Swale from starting.
Exactly one previous copy is kept for Roll back and removed once the new one has worked a while.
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
import threading
import zipfile
from pathlib import Path

from swale import __version__
from swale.paths import addon_code_dir

_HERE = Path(__file__).resolve().parent
OFFICIAL_IDS = ("tts", "images")
_state: dict[str, dict] = {}
LOAD_ERRORS: list[str] = []
NOTES: list[str] = []          # housekeeping notes for the status bar (e.g. a withdrawn add-on version)

# What the Add-ons tab shows for an add-on whose code isn't on this computer yet.
CATALOG = {
    "tts": {"name": "TTS & Ambience", "icon": "audio-input-microphone", "order": 50, "size_text": "~335 MB",
            "description": "Turn scripts into natural speech offline (Kokoro, 54 voices), with optional "
                           "background ambience."},
    "images": {"name": "AI Images", "icon": "image-x-generic", "order": 60,
               "size_text": "Your ComfyUI: ~0 MB · own copy: 2-6 GB",
               "description": "Make pictures from a text prompt on your own computer with ComfyUI: SDXL / Pony / "
                              "Illustrious checkpoints, Krea 2 / Flux, and Anima, with LoRAs. Uses the ComfyUI and "
                              "models you already have, or downloads a private ComfyUI. Models are never downloaded "
                              "without asking."},
}


def _vkey(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def read_manifest(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / "addon.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("id") and data.get("version") else None
    except (OSError, ValueError):
        return None


def bundled_manifest(addon_id: str) -> dict | None:
    """The copy inside this Swale (only a source checkout has one since 0.7)."""
    if not (_HERE / addon_id / "__init__.py").exists():
        return None
    return read_manifest(_HERE / addon_id)


def _blocked(addon_id: str, version: str | None) -> str:
    try:
        from swale.core import remote
        return remote.addon_blocked(addon_id, version)
    except Exception:  # noqa: BLE001
        return ""


def _usable_override(addon_id: str) -> tuple[Path | None, dict | None]:
    root = addon_code_dir()
    folder = root / addon_id
    man = read_manifest(folder)
    bundled = bundled_manifest(addon_id) or {}
    if not man or man.get("id") != addon_id or not (folder / "__init__.py").exists():
        return None, man
    if _vkey(man.get("min_swale")) > _vkey(__version__):
        return None, man          # made for a newer Swale
    if bundled and _vkey(man["version"]) <= _vkey(bundled.get("version")):
        return None, man          # the shipped copy is as new or newer
    if _blocked(addon_id, man.get("version")):
        return None, man          # withdrawn version (online config blocklist)
    return root, man


def available(addon_id: str) -> bool:
    """Is this add-on's code on this computer (shipped in a source checkout, or installed)?"""
    return _usable_override(addon_id)[0] is not None or bundled_manifest(addon_id) is not None


def _setup() -> None:
    global __path__  # noqa: PLW0603
    for aid in OFFICIAL_IDS:
        bundled = bundled_manifest(aid) or {}
        st = {"bundled": bundled.get("version"), "override": None, "source": "bundled" if bundled else "",
              "running": bundled.get("version")}
        if os.environ.get("SWALE_NO_ADDON_OVERRIDE"):
            _state[aid] = st
            continue
        root, man = _usable_override(aid)
        if man:
            st["override"] = man.get("version")
        if root is not None:
            __path__ = [str(root), *[p for p in __path__ if p != str(root)]]   # noqa: F821
            try:
                importlib.import_module(f"{__name__}.{aid}")
                st.update(source="override", running=man["version"])
            except Exception as e:  # noqa: BLE001 - fall back to the shipped copy
                LOAD_ERRORS.append(f"Updated {aid} add-on {man['version']} failed to load ({e}); "
                                   + (f"using the shipped {bundled.get('version')}." if bundled else
                                      "roll it back in Settings → Components & updates."))
                __path__ = [p for p in __path__ if p != str(root)]
                for k in [k for k in sys.modules if k == f"{__name__}.{aid}" or k.startswith(f"{__name__}.{aid}.")]:
                    del sys.modules[k]
        _state[aid] = st


def addon_versions() -> dict[str, dict]:
    """{id: {bundled, override, running, source, active}}; active = what runs after a restart."""
    out = {}
    for aid, st in _state.items():
        st = dict(st)
        root, man = _usable_override(aid)
        st["override"] = (man or {}).get("version") if man else None
        st["active"] = man["version"] if root is not None and man else st["bundled"]
        st["restart_needed"] = st["active"] != st["running"]
        out[aid] = st
    return out


class PackageError(RuntimeError):
    pass


def inspect_package(zip_path: str | Path) -> dict:
    """Validate an add-on package; returns its manifest."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise PackageError(f"Not a Swale add-on package ({e}).") from e
    with zf:
        names = zf.namelist()
        mans = [n for n in names if n.count("/") == 1 and n.endswith("/addon.json")]
        if len(mans) != 1:
            raise PackageError("Not a Swale add-on package (no addon.json).")
        try:
            man = json.loads(zf.read(mans[0]).decode("utf-8"))
        except ValueError as e:
            raise PackageError("The add-on package's addon.json is damaged.") from e
        aid = mans[0].split("/")[0]
        if man.get("id") != aid or aid not in OFFICIAL_IDS:
            raise PackageError(f"Unknown add-on '{aid}'.")
        why = _blocked(aid, man.get("version"))
        if why:
            raise PackageError(f"{man.get('name', aid)} {man.get('version')} was withdrawn ({why}).")
        for n in names:
            p = Path(n)
            if p.is_absolute() or ".." in p.parts or p.parts[0] != aid:
                raise PackageError("The add-on package contains unsafe paths.")
        if f"{aid}/__init__.py" not in names:
            raise PackageError("The add-on package has no code.")
        if _vkey(man.get("min_swale")) > _vkey(__version__):
            raise PackageError(f"This add-on needs Swale {man['min_swale']} or newer.")
        return man


def install_addon_package(zip_path: str | Path, expect_id: str | None = None, backup: bool = True) -> dict:
    """Unpack an add-on package into addon-code/<id> (backing up the previous copy),
    verify it imports, and roll back if it doesn't. Takes effect after a restart."""
    man = inspect_package(zip_path)
    aid = man["id"]
    if expect_id and aid != expect_id:
        raise PackageError(f"That package is for '{aid}', not '{expect_id}'.")
    comp = None
    if backup:
        from swale.core.components import AddonCodeComponent
        comp = AddonCodeComponent(aid, man.get("name", aid))
        comp.make_backup()
    root = addon_code_dir()
    root.mkdir(parents=True, exist_ok=True)
    dest = root / aid
    old = None
    if dest.exists():
        old = Path(tempfile.mkdtemp(prefix=f"swale-{aid}-old-"))
        shutil.move(str(dest), str(old / aid))
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(root)
        ok, why = verify_addon_code(aid)
        if ok:
            ok, why = run_addon_selftest(aid)          # TTS: a short test clip with the new code
        if not ok:
            raise PackageError(f"The {aid} add-on {man['version']} failed its self-check ({why}) - "
                               f"the previous version was kept.")
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        if old:
            shutil.move(str(old / aid), str(dest))
        raise
    finally:
        if old:
            shutil.rmtree(old, ignore_errors=True)
    if comp is not None:
        from swale.core.components import note_installed
        note_installed(comp.id, man["version"])
    return man


def run_addon_selftest(aid: str, timeout: float = 300) -> tuple[bool, str]:
    """Run an installed official add-on's own self-test in a separate Python, with the code
    Swale would use after a restart (TTS & Ambience: speak a short test clip). Skipped (ok)
    when the add-on isn't installed or has no self-test."""
    swale_root = str(Path(__import__("swale").__file__).resolve().parent.parent)
    code = ("import sys, os, tempfile; sys.path.insert(0, %r)\n"
            "import swale.addons.official as o\n"
            "a = next((x for x in o.official_addons() if x.id == %r), None)\n"
            "fn = getattr(a, 'selftest', None)\n"
            "if a is None or fn is None or not a.is_installed():\n"
            "    print('skipped'); raise SystemExit(0)\n"
            "a.activate()\n"
            "print(fn())\n") % (swale_root, aid)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SWALE_CHILD="1")
    env.pop("SWALE_NO_ADDON_OVERRIDE", None)
    from swale.platform.base import console_python, popen_flags
    try:
        r = subprocess.run([console_python(), "-c", code], capture_output=True, text=True, timeout=timeout,
                           env=env, **popen_flags())
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"test clip: {e}"
    if r.returncode != 0:
        return False, "test clip failed: " + (r.stderr.strip().splitlines() or ["no output"])[-1]
    return True, (r.stdout.strip().splitlines() or [""])[-1]


def verify_addon_code(aid: str) -> tuple[bool, str]:
    """Import the add-on code in a separate Python, the way Swale would at start-up."""
    folder = addon_code_dir() / aid
    if not folder.exists():
        return True, "shipped copy"
    swale_root = str(Path(__import__("swale").__file__).resolve().parent.parent)
    code = ("import sys; sys.path.insert(0, %r)\n"
            "import swale.addons.official as o\n"
            "v = o.addon_versions()[%r]\n"
            "assert not o.LOAD_ERRORS, o.LOAD_ERRORS\n"
            "import swale.addons.official.%s as m\n"
            "print(v['running'], v['source'])\n") % (swale_root, aid, aid)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SWALE_CHILD="1")
    env.pop("SWALE_NO_ADDON_OVERRIDE", None)
    from swale.platform.base import console_python, popen_flags
    try:
        r = subprocess.run([console_python(), "-c", code], capture_output=True, text=True, timeout=120, env=env,
                           **popen_flags())
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode != 0:
        return False, (r.stderr.strip().splitlines() or ["import failed"])[-1]
    return True, r.stdout.strip()


def remove_addon_update(aid: str) -> None:
    shutil.rmtree(addon_code_dir() / aid, ignore_errors=True)


def load_addon(aid: str) -> bool:
    """Make freshly installed add-on code importable in this running Swale (nothing of it was
    imported yet, so no restart is needed). Returns True when it loaded."""
    mod = f"{__name__}.{aid}"
    if mod in sys.modules:
        return True
    global __path__  # noqa: PLW0603
    root, man = _usable_override(aid)
    if root is None:
        return bundled_manifest(aid) is not None
    if str(root) not in __path__:  # noqa: F821
        __path__ = [str(root), *__path__]  # noqa: F821
    try:
        importlib.import_module(mod)
    except Exception as e:  # noqa: BLE001
        LOAD_ERRORS.append(f"{aid} add-on {man.get('version')} failed to load ({e}).")
        for k in [k for k in sys.modules if k == mod or k.startswith(mod + ".")]:
            del sys.modules[k]
        return False
    _state[aid] = {"bundled": (bundled_manifest(aid) or {}).get("version"), "override": man.get("version"),
                   "source": "override", "running": man.get("version")}
    return True


_setup()

from swale.addons.official.base import OfficialAddon  # noqa: E402


class MissingAddon(OfficialAddon):
    """Stand-in for an official add-on whose code isn't on this computer yet: the Add-ons tab
    offers to download it (a small package) before the add-on's own install runs."""
    available = False
    pip_groups: list = []

    def __init__(self, aid: str):
        info = CATALOG.get(aid, {})
        self.id = aid
        self.name = info.get("name", aid)
        self.icon = info.get("icon", "application-x-addon")
        self.order = info.get("order", 100)
        self.size_text = info.get("size_text", "")
        self.description = info.get("description", "")
        self.version = ""

    def is_installed(self) -> bool:
        return False

    def runtime_installed(self) -> bool:
        return False

    def was_installed(self) -> bool:
        """Its runtime / setup is still on disk (e.g. after an update from a Swale that shipped it)."""
        from swale.paths import addon_runtime_dir
        d = addon_runtime_dir(self.id)
        try:
            return d.exists() and any(d.iterdir())
        except OSError:
            return False

    def install(self, progress, log, cancel) -> None:
        fetch_addon(self.id, progress=lambda p: progress(p, download_text(self.name, p)), log=log)
        progress(100, "Add-on downloaded")

    def remove(self) -> None:
        pass

    def create_widget(self, ctx):  # pragma: no cover - never shown
        raise RuntimeError("not installed")


def official_addons() -> list[OfficialAddon]:
    out: list[OfficialAddon] = []
    for aid in OFFICIAL_IDS:
        if not available(aid):
            out.append(MissingAddon(aid))
            continue
        try:
            out.append(real_addon(aid))
        except Exception as e:  # noqa: BLE001 - one broken add-on never hides the others
            LOAD_ERRORS.append(f"{CATALOG.get(aid, {}).get('name', aid)} add-on couldn't load ({e}).")
            out.append(MissingAddon(aid))
    return out


def real_addon(aid: str) -> OfficialAddon:
    if aid == "tts":
        from swale.addons.official.tts import TTSAmbienceAddon
        return TTSAmbienceAddon()
    if aid == "images":
        from swale.addons.official.images import AIImagesAddon
        return AIImagesAddon()
    raise KeyError(aid)


# ---- getting an add-on's code ------------------------------------------------------------------
def pick_download(aid: str, fetch_json=None) -> dict:
    """Where to get add-on ``aid``: {version, url, sha256, size}. The signed online config's entry
    first (known-good version), else the newest swale-addon-<id>-<ver>.zip on the GitHub release,
    checked against that release's SHA256SUMS."""
    from swale.core import remote
    info = remote.addon_info(aid)
    if info.get("url") and info.get("sha256") and _vkey(info.get("min_swale")) <= _vkey(__version__) \
            and not _blocked(aid, info.get("version")):
        return {"version": str(info.get("version") or ""), "url": info["url"], "sha256": str(info.get("sha256") or ""),
                "size": int(info.get("size") or 0)}
    from swale.core import app_update as au
    from swale.core.components import get_json
    fetch_json = fetch_json or get_json
    repo = au.github_repo()
    if not repo:
        raise PackageError("No download address for add-ons - use Install add-on package… with a file.")
    data = fetch_json(f"https://api.github.com/repos/{repo}/releases/latest")
    if not isinstance(data, dict):
        raise PackageError("GitHub sent an answer Swale didn't understand - try again later.")
    best = None
    for a in data.get("assets") or []:
        if not isinstance(a, dict):
            continue
        m = re.match(rf"swale-addon-{re.escape(aid)}-(\d+(?:\.\d+)+)\.zip$", a.get("name", ""))
        if m and not _blocked(aid, m.group(1)) and (best is None or _vkey(m.group(1)) > _vkey(best[0])):
            best = (m.group(1), a)
    if not best:
        raise PackageError(f"The latest Swale release has no {CATALOG.get(aid, {}).get('name', aid)} add-on.")
    sha = au._expected_sha(data.get("assets", []), best[1]["name"]) or ""
    if not sha:
        raise PackageError("Couldn't check the add-on download (no SHA256SUMS on the release).")
    return {"version": best[0], "url": best[1]["browser_download_url"], "sha256": sha,
            "size": int(best[1].get("size") or 0)}


def download_text(name: str, pct) -> str:
    """Progress text: after the download, the add-on is checked and test-started, which takes a while."""
    try:
        pct = int(pct)
    except (TypeError, ValueError):
        pct = 0
    if pct >= 100:
        return f"Checking and test-starting the {name} add-on… (this can take a minute)"
    return f"Downloading the {name} add-on… {pct}%"


_FETCH_LOCKS: dict[str, threading.Lock] = {}
_FETCH_LOCKS_GUARD = threading.Lock()


def _fetch_lock(aid: str) -> threading.Lock:
    with _FETCH_LOCKS_GUARD:
        return _FETCH_LOCKS.setdefault(aid, threading.Lock())


def fetch_addon(aid: str, progress=None, log=None, fetcher=None, fetch_json=None) -> dict:
    """Download + check + install add-on ``aid``'s code package. Returns its manifest.
    One install per add-on at a time (the start-up restore and an Install/Update click used to
    run together and replace each other's files); a second one finds the version already there."""
    with _fetch_lock(aid):
        return _fetch_addon(aid, progress, log, fetcher, fetch_json)


def _fetch_addon(aid: str, progress=None, log=None, fetcher=None, fetch_json=None) -> dict:
    import hashlib
    from swale.core.components import download
    log = log or (lambda m: None)
    pick = pick_download(aid, fetch_json)
    if not pick.get("sha256"):
        raise PackageError("Couldn't check the add-on download (no checksum) - nothing was changed.")
    have = read_manifest(addon_code_dir() / aid)
    if have and pick.get("version") and str(have.get("version")) == pick["version"]:
        log(f"{aid} add-on {pick['version']} is already installed.")
        if progress:
            progress(100)
        load_addon(aid)
        return have
    log(f"{aid} add-on {pick['version']}: {pick['url']}")
    from swale.paths import work_tmp_dir
    with tempfile.TemporaryDirectory(prefix=f"addon-{aid}-", dir=str(work_tmp_dir())) as td:
        z = Path(td) / f"swale-addon-{aid}-{pick['version'] or 'x'}.zip"
        (fetcher or download)(pick["url"], z, progress)
        got = hashlib.sha256(z.read_bytes()).hexdigest()
        if got != pick["sha256"].lower():
            raise PackageError("The add-on download is damaged (checksum) - nothing was changed.")
        man = install_addon_package(z, expect_id=aid)
    load_addon(aid)
    return man


def restore_missing_addons(fetcher=None, fetch_json=None) -> list[str]:
    """After an update from a Swale that shipped the add-ons: an add-on that was set up (its packages /
    settings are still there) but whose code is gone is downloaded again by itself."""
    out = []
    for aid in OFFICIAL_IDS:
        if available(aid):
            # an add-on copy older than the online list's minimum (e.g. 0.6 code after a core update
            # to 0.7) is brought up to the known-good version; the old one stays as the backup
            root, man = _usable_override(aid)
            try:
                from swale.core import remote
                want = remote.addon_info(aid)
            except Exception:  # noqa: BLE001
                want = {}
            if root is not None and man and want.get("min_version") and \
                    _vkey(man.get("version")) < _vkey(want["min_version"]):
                try:
                    new = fetch_addon(aid, fetcher=fetcher, fetch_json=fetch_json)
                    out.append(f"{CATALOG[aid]['name']} add-on updated {man.get('version')} → {new['version']} "
                               "(made for this Swale) - restart Swale to use it.")
                except Exception:  # noqa: BLE001
                    pass
            continue
        ph = MissingAddon(aid)
        if not ph.was_installed():
            continue
        try:
            man = fetch_addon(aid, fetcher=fetcher, fetch_json=fetch_json)
            out.append(f"{ph.name} add-on {man['version']} downloaded again (it was set up before).")
        except Exception as e:  # noqa: BLE001 - offline: the Add-ons tab offers it
            out.append(f"{ph.name} was set up before, but its add-on couldn't be downloaded ({e}). "
                       "Get it in the Add-ons tab.")
    return out


def housekeeping() -> list[str]:
    """Tidy add-on copies at start-up:
    * an installed copy that is as old as (or older than) the shipped one goes;
    * a withdrawn version (online blocklist) is rolled back to its backup, or removed;
    * backups: exactly one previous copy per add-on (older extras go)."""
    from swale.paths import backups_dir
    notes = []
    for aid in OFFICIAL_IDS:
        folder = addon_code_dir() / aid
        man = read_manifest(folder)
        b = bundled_manifest(aid)
        if man and b and _vkey(man.get("version")) <= _vkey(b.get("version")):
            shutil.rmtree(folder, ignore_errors=True)
            notes.append(f"Removed an outdated {aid} add-on copy ({man.get('version')}).")
        elif man and _blocked(aid, man.get("version")):
            from swale.core.components import AddonCodeComponent
            comp = AddonCodeComponent(aid, CATALOG.get(aid, {}).get("name", aid))
            why = _blocked(aid, man.get("version"))
            try:
                if comp.backups():
                    comp.rollback()
                    notes.append(f"{comp.name} {man.get('version')} was withdrawn ({why}) - rolled back.")
                else:
                    shutil.rmtree(folder, ignore_errors=True)
                    notes.append(f"{comp.name} {man.get('version')} was withdrawn ({why}) - removed; get it again "
                                 "in the Add-ons tab.")
            except Exception as e:  # noqa: BLE001
                notes.append(f"{comp.name}: {e}")
        root = backups_dir(f"addon-{aid}")
        if root.exists():
            olds = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
            for extra in olds[1:]:
                shutil.rmtree(extra, ignore_errors=True)
    return notes


__all__ = ["OfficialAddon", "official_addons", "addon_versions", "install_addon_package", "inspect_package",
           "verify_addon_code", "run_addon_selftest", "PackageError", "LOAD_ERRORS", "MissingAddon",
           "available", "fetch_addon", "load_addon", "restore_missing_addons", "housekeeping", "CATALOG"]
