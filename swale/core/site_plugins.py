"""Site helpers as plug-ins: Suno and the page grabber (and later others) can be updated on
their own, without a new Swale release.

* Shipped plug-ins live in ``swale.core.site_helpers`` (version 1 each).
* An updated plug-in is a signed package ``swale-site-<name>-<version>.zip``:
      plugin.json      {"name": "suno", "version": 2, "min_swale": "0.7.0", "file": "plugin.py",
                        "sha256": "<of plugin.py>"}
      plugin.json.sig  (tools/swale-sign.py)
      plugin.py        defines ``Helper`` (name, label, matches(url), resolve(url, fetch=...)) and may
                       define ``run(url, out_dir, kind, quality, progress, log, cancel)`` -> (path, info)
  It is unpacked to <data>/swale/sites/<name>/ (your own folder - AppImage, Windows and AUR alike)
  and used instead of the shipped one when it is newer. One that fails to load is ignored.
* Plug-ins are only the first try: when one can't get a link, the Downloader still tries yt-dlp
  and then the generic page grabber, so nothing gets narrower than without plug-ins.
* A plug-in can be switched off in the online config (feature ``site:<name>``) with a message.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from swale import __version__
from swale.core import trust
from swale.paths import sites_dir

_loaded: dict[str, object] = {}
ERRORS: list[str] = []


class PluginError(RuntimeError):
    pass


def _vkey(v) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def bundled() -> dict[str, object]:
    from swale.core import site_helpers as sh
    return {h.name: h for h in [*sh.BUNDLED_HELPERS, sh.FALLBACK]}


def _read_installed(name: str) -> tuple[dict, Path] | None:
    d = sites_dir() / name
    try:
        raw = (d / "plugin.json").read_bytes()
        sig = (d / "plugin.json.sig").read_bytes()
    except OSError:
        return None
    if not trust.is_signed(raw, sig):
        return None
    try:
        man = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    if man.get("name") != name or _vkey(man.get("min_swale")) > _vkey(__version__):
        return None
    f = d / str(man.get("file") or "plugin.py")
    try:
        if trust.sha256(f.read_bytes()) != str(man.get("sha256", "")).lower():
            return None
    except OSError:
        return None
    return man, f


def _load_module(name: str, f: Path):
    spec = importlib.util.spec_from_file_location(f"swale_site_{name}", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # type: ignore[union-attr]
    return mod


def helper(name: str):
    """The helper object to use for ``name``: an updated plug-in when one is installed, newer and
    loads, else the shipped one."""
    if name in _loaded:
        return _loaded[name]
    ship = bundled().get(name)
    got = _read_installed(name)
    h = ship
    if got:
        man, f = got
        if _vkey(man.get("version")) > _vkey(getattr(ship, "version", 1) if ship else 0):
            try:
                mod = _load_module(name, f)
                h = mod.Helper()
                h.version = man.get("version")
                if hasattr(mod, "run"):
                    h.run = mod.run
                h.source = "updated plug-in"
            except Exception as e:  # noqa: BLE001 - a broken plug-in never breaks the Downloader
                ERRORS.append(f"Site plug-in {name} {man.get('version')} didn't load ({e}); using the shipped one.")
                h = ship
    if h is None:
        raise KeyError(name)
    _loaded[name] = h
    return h


def names() -> list[str]:
    out = list(bundled())
    d = sites_dir()
    if d.exists():
        out += [p.name for p in d.iterdir() if p.is_dir() and p.name not in out]
    return out


def first_try() -> list:
    """Plug-ins tried before yt-dlp, in order (switched-off ones left out)."""
    from swale.core import remote
    out = []
    for n in names():
        if n == "page":
            continue
        on, _msg = remote.feature(f"site:{n}")
        if not on:
            continue
        try:
            out.append(helper(n))
        except Exception:  # noqa: BLE001
            continue
    return out


def switched_off_message(url: str) -> str:
    """When a plug-in that would handle ``url`` is switched off online: its message."""
    from swale.core import remote
    for n, h in bundled().items():
        try:
            if n != "page" and h.matches(url):
                on, msg = remote.feature(f"site:{n}")
                if not on:
                    return msg or f"Swale's {getattr(h, 'label', n)} helper is switched off for now."
        except Exception:  # noqa: BLE001
            continue
    return ""


def versions() -> dict[str, str]:
    out = {}
    for n in names():
        try:
            h = helper(n)
        except Exception:  # noqa: BLE001
            continue
        out[n] = f"{getattr(h, 'version', 1)} ({getattr(h, 'source', 'shipped')})"
    return out


def install(zip_path: str | Path) -> dict:
    try:
        z = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise PluginError(f"Not a Swale site plug-in ({e}).") from e
    with z:
        try:
            raw, sig = z.read("plugin.json"), z.read("plugin.json.sig")
        except KeyError as e:
            raise PluginError("Not a Swale site plug-in (no signed plugin.json).") from e
        try:
            trust.check(raw, sig, "site plug-in")
        except trust.SignatureError as e:
            raise PluginError(str(e)) from e
        man = json.loads(raw.decode("utf-8"))
        name = str(man.get("name") or "")
        if not re.match(r"^[a-z0-9_-]+$", name):
            raise PluginError("The plug-in has no valid name.")
        if _vkey(man.get("min_swale")) > _vkey(__version__):
            raise PluginError(f"This plug-in needs Swale {man['min_swale']} or newer.")
        fname = str(man.get("file") or "plugin.py")
        if "/" in fname or "\\" in fname or not fname.endswith(".py"):
            raise PluginError("The plug-in's file name isn't allowed.")
        code = z.read(fname)
        if trust.sha256(code) != str(man.get("sha256", "")).lower():
            raise PluginError("The plug-in is damaged (checksum).")
    sites_dir().mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"site-{name}-", dir=str(sites_dir())))
    try:
        (tmp / "plugin.json").write_bytes(raw)
        (tmp / "plugin.json.sig").write_bytes(sig)
        (tmp / fname).write_bytes(code)
        try:
            _load_module(name + "_check", tmp / fname).Helper()
        except Exception as e:  # noqa: BLE001
            raise PluginError(f"The {name} plug-in didn't load ({e}) - not used.") from e
        dest = sites_dir() / name
        old = sites_dir() / f".{name}.previous"
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            dest.rename(old)                   # one previous copy, for Roll back
        tmp.rename(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _loaded.pop(name, None)
    return man


def rollback(name: str) -> str:
    dest, old = sites_dir() / name, sites_dir() / f".{name}.previous"
    if not dest.exists():
        raise PluginError(f"No updated {name} plug-in is installed.")
    shutil.rmtree(dest, ignore_errors=True)
    if old.exists():
        old.rename(dest)
        msg = f"The {name} plug-in went back to the previous update."
    else:
        msg = f"The {name} plug-in update was removed - the shipped one is used."
    _loaded.pop(name, None)
    return msg


def pending_from_remote() -> list[dict]:
    from swale.core import remote
    out = []
    for p in remote.get("site_plugins") or []:
        if not isinstance(p, dict) or not p.get("name") or not p.get("url"):
            continue
        if _vkey(p.get("min_swale")) > _vkey(__version__):
            continue
        try:
            cur = helper(str(p["name"]))
            have = getattr(cur, "version", 1)
        except Exception:  # noqa: BLE001
            have = 0
        if _vkey(p.get("version")) > _vkey(have):
            out.append(p)
    return out


def download_and_install(entry: dict, fetcher=None) -> dict:
    from swale.core.components import download
    fetcher = fetcher or download
    with tempfile.TemporaryDirectory(prefix="swale-site-") as td:
        z = Path(td) / "plugin.zip"
        fetcher(entry["url"], z)
        if entry.get("sha256") and trust.sha256(z.read_bytes()) != str(entry["sha256"]).lower():
            raise PluginError("The plug-in download is damaged (checksum).")
        return install(z)
