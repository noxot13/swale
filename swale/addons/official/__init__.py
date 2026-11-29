"""Official optional add-ons shipped with Swale (installed on demand from the Add-ons tab).

An official add-on's code can be updated on its own, without a new Swale release:
an add-on package (swale-addon-<id>-<version>.zip, holding <id>/addon.json + code) is
unpacked into <data>/swale/addon-code/<id>/. When that copy is newer than the one shipped
with Swale (and made for this Swale version), it is imported instead of the shipped one.
A copy that fails to import is ignored, so a bad package never stops Swale from starting.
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
import zipfile
from pathlib import Path

from swale import __version__
from swale.paths import addon_code_dir

_HERE = Path(__file__).resolve().parent
OFFICIAL_IDS = ("tts", "images")
_state: dict[str, dict] = {}
LOAD_ERRORS: list[str] = []


def _vkey(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def read_manifest(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / "addon.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("id") and data.get("version") else None
    except (OSError, ValueError):
        return None


def _usable_override(addon_id: str) -> tuple[Path | None, dict | None]:
    root = addon_code_dir()
    folder = root / addon_id
    man = read_manifest(folder)
    bundled = read_manifest(_HERE / addon_id) or {}
    if not man or man.get("id") != addon_id or not (folder / "__init__.py").exists():
        return None, man
    if _vkey(man.get("min_swale")) > _vkey(__version__):
        return None, man          # made for a newer Swale
    if _vkey(man["version"]) <= _vkey(bundled.get("version")):
        return None, man          # the shipped copy is as new or newer
    return root, man


def _setup() -> None:
    global __path__  # noqa: PLW0603
    for aid in OFFICIAL_IDS:
        bundled = read_manifest(_HERE / aid) or {}
        st = {"bundled": bundled.get("version"), "override": None, "source": "bundled",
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
                                   f"using the shipped {bundled.get('version')}.")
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
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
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
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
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


_setup()

from swale.addons.official.base import OfficialAddon  # noqa: E402


def official_addons() -> list[OfficialAddon]:
    from swale.addons.official.tts import TTSAmbienceAddon
    out: list[OfficialAddon] = [TTSAmbienceAddon()]
    try:
        from swale.addons.official.images import AIImagesAddon
        out.append(AIImagesAddon())
    except Exception as e:  # noqa: BLE001 - one broken add-on never hides the others
        LOAD_ERRORS.append(f"AI Images add-on couldn't load ({e}).")
    return out


__all__ = ["OfficialAddon", "official_addons", "addon_versions", "install_addon_package", "inspect_package",
           "verify_addon_code", "run_addon_selftest", "PackageError", "LOAD_ERRORS"]
