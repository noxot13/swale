"""Hot-fixes: a tiny signed package that replaces one or two of Swale's Python files for one
exact Swale version, without a new release.

    swale-hotfix-<swale version>-<n>.zip
        hotfix.json        {"swale": "0.7.0", "id": 1, "about": "...", "files": {"swale/core/x.py": "<sha256>"},
                            "check": ["swale.core.x"]}
        hotfix.json.sig    Ed25519 signature of hotfix.json (tools/swale-sign.py)
        files/swale/core/x.py

* Only for the Swale version named in it (a release always carries every earlier fix).
* The newest hot-fix for this version wins; it must carry every file it needs.
* Installed into <data>/swale/hotfix/<version>/<id>/ - your own folder, never the AppImage, Program
  Files or pacman's files - so it works the same for all three ways of installing Swale.
* Checked before it's switched on: signature, every file's sha256, then a separate Python imports
  the patched modules. A hot-fix that doesn't let Swale open twice in a row is skipped
  automatically (like small core updates) and the shipped code is used again.
"""
from __future__ import annotations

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

from swale import __version__
from swale.core import trust
from swale.paths import hotfix_dir

NAME_RE = re.compile(r"^swale-hotfix-(\d+(?:\.\d+)+)-(\d+)\.zip$")
SAFE_PATH = re.compile(r"^swale/[A-Za-z0-9_/]+\.py$")


class HotfixError(RuntimeError):
    pass


def version_root(version: str | None = None) -> Path:
    return hotfix_dir() / (version or __version__)


def _state(d: Path) -> dict:
    try:
        return json.loads((d / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(d: Path, st: dict) -> None:
    try:
        (d / "state.json").write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass


def _removed_path() -> Path:
    return version_root() / "removed.json"


def removed_ids() -> set[int]:
    """Hot-fixes you removed by hand: never installed again by themselves (a newer one still is)."""
    try:
        return {int(x) for x in json.loads(_removed_path().read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return set()


def _set_removed(ids: set[int]) -> None:
    try:
        _removed_path().parent.mkdir(parents=True, exist_ok=True)
        _removed_path().write_text(json.dumps(sorted(ids)), encoding="utf-8")
    except OSError:
        pass


def installed() -> list[dict]:
    """Hot-fixes for this version, newest first: {id, about, status, dir}."""
    out = []
    root = version_root()
    if not root.exists():
        return out
    for d in root.iterdir():
        if not d.is_dir() or not d.name.isdigit():
            continue
        try:
            man = json.loads((d / "hotfix.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        st = _state(d)
        out.append({"id": int(d.name), "about": man.get("about", ""), "status": st.get("status", "trial"),
                    "dir": d, "files": sorted((man.get("files") or {}).keys())})
    return sorted(out, key=lambda h: h["id"], reverse=True)


def active() -> dict | None:
    for h in installed():
        if h["status"] != "bad":
            return h
    return None


def _check_manifest(man: dict) -> None:
    if not isinstance(man, dict) or not isinstance(man.get("files"), dict) or not man["files"]:
        raise HotfixError("The hot-fix has no files.")
    if str(man.get("swale")) != __version__:
        raise HotfixError(f"That hot-fix is for Swale {man.get('swale')}, this is {__version__}.")
    if not str(man.get("id", "")).isdigit():
        raise HotfixError("The hot-fix has no number.")
    for rel in man["files"]:
        if not SAFE_PATH.match(rel) or ".." in rel or rel.endswith("__init__.py"):
            raise HotfixError(f"The hot-fix wants to replace a file it may not ({rel}).")


def inspect(zip_path: str | Path) -> dict:
    """Validate a hot-fix package (signature + checksums); returns its manifest."""
    try:
        z = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise HotfixError(f"Not a Swale hot-fix ({e}).") from e
    with z:
        try:
            raw = z.read("hotfix.json")
            sig = z.read("hotfix.json.sig")
        except KeyError as e:
            raise HotfixError("Not a Swale hot-fix (no signed hotfix.json).") from e
        try:
            trust.check(raw, sig, "hot-fix")
        except trust.SignatureError as e:
            raise HotfixError(str(e)) from e
        man = json.loads(raw.decode("utf-8"))
        _check_manifest(man)
        for rel, sha in man["files"].items():
            try:
                data = z.read("files/" + rel)
            except KeyError as e:
                raise HotfixError(f"The hot-fix is missing {rel}.") from e
            if trust.sha256(data) != str(sha).lower():
                raise HotfixError(f"{rel} in the hot-fix is damaged (checksum).")
    return man


def self_check(d: Path, modules: list[str], timeout: float = 120) -> tuple[bool, str]:
    """Import Swale with this hot-fix in a separate Python (nothing is switched on yet)."""
    root = str(Path(__import__("swale").__file__).resolve().parent.parent)
    code = ("import sys; sys.path.insert(0, %r)\nimport swale, importlib\n"
            "assert swale.HOTFIX, 'not applied'\n"
            "for m in %r: importlib.import_module(m)\nprint('ok', swale.HOTFIX)\n") % (root, modules)
    env = dict(os.environ, SWALE_HOTFIX_TRIAL=str(d), QT_QPA_PLATFORM="offscreen", SWALE_CHILD="1")
    from swale.platform.base import console_python, popen_flags
    try:
        r = subprocess.run([console_python(), "-c", code], capture_output=True, text=True, timeout=timeout, env=env,
                           **popen_flags())
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode != 0:
        return False, (r.stderr.strip().splitlines() or ["import failed"])[-1]
    return True, r.stdout.strip()


def install(zip_path: str | Path) -> dict:
    """Check, unpack, self-test and switch on a hot-fix (after a restart). Returns the manifest."""
    man = inspect(zip_path)
    hid = int(man["id"])
    root = version_root()
    root.mkdir(parents=True, exist_ok=True)
    cur = active()
    if cur and cur["id"] > hid:
        raise HotfixError(f"Hot-fix {cur['id']} (newer) is already in use.")
    tmp = Path(tempfile.mkdtemp(prefix=f"hotfix-{hid}-", dir=str(root)))
    try:
        with zipfile.ZipFile(zip_path) as z:
            (tmp / "hotfix.json").write_bytes(z.read("hotfix.json"))
            (tmp / "hotfix.json.sig").write_bytes(z.read("hotfix.json.sig"))
            for rel in man["files"]:
                dest = tmp / "files" / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read("files/" + rel))
        mods = [str(m) for m in man.get("check") or []] or [
            rel[:-3].replace("/", ".") for rel in man["files"]]
        ok, why = self_check(tmp, mods)
        if not ok:
            raise HotfixError(f"Hot-fix {hid} failed its self-check ({why}) - not used.")
        dest = root / str(hid)
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
        _write_state(dest, {"status": "trial", "starts": 0, "installed": time.time()})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if hid in removed_ids():                    # installed on purpose: forget that it was removed
        _set_removed(removed_ids() - {hid})
    # older hot-fixes for this version are replaced by the new one; keep just one previous for rollback
    for h in installed()[2:]:
        shutil.rmtree(h["dir"], ignore_errors=True)
    return man


def remove(hid: int | None = None) -> str:
    """Roll back: drop the active hot-fix (the previous one, if kept, takes over). With nothing
    active, the newest installed one goes (also one that was switched off after a bad start).
    A removed hot-fix is remembered, so the online list doesn't install it again by itself."""
    if hid is None:
        h = active() or next(iter(installed()), None)
    else:
        h = next((x for x in installed() if x["id"] == hid), None)
    if not h:
        raise HotfixError("No hot-fix is installed.")
    shutil.rmtree(h["dir"], ignore_errors=True)
    _set_removed(removed_ids() | {int(h["id"])})
    nxt = active()
    return (f"Hot-fix {h['id']} removed" + (f" - hot-fix {nxt['id']} is used after a restart." if nxt else
                                             " - Swale's shipped code is used after a restart."))


def retry(hid: int | None = None) -> str:
    """Give a hot-fix that was switched off (didn't start cleanly) another two tries."""
    h = next((x for x in installed() if hid is None or x["id"] == hid), None)
    if not h:
        raise HotfixError("No hot-fix is installed.")
    st = _state(h["dir"])
    st.update(status="trial", starts=0)
    _write_state(h["dir"], st)
    return f"Hot-fix {h['id']} is switched on again - restart Swale to use it."


def mark_good() -> None:
    import swale
    d = getattr(swale, "HOTFIX_DIR", "")
    if not d:
        return
    st = _state(Path(d))
    if st.get("status") != "good":
        st.update(status="good", good_since=time.time())
        _write_state(Path(d), st)


def housekeeping() -> None:
    """Hot-fixes for other Swale versions are useless after an update."""
    root = hotfix_dir()
    if not root.exists():
        return
    for d in root.iterdir():
        if d.is_dir() and d.name != __version__:
            shutil.rmtree(d, ignore_errors=True)


def pending_from_remote() -> dict | None:
    """The newest signed hot-fix the online config lists for this version that isn't installed."""
    from swale.core import remote
    have = {h["id"] for h in installed()} | removed_ids()
    best = None
    for h in remote.get("hotfixes") or []:
        if not isinstance(h, dict) or str(h.get("swale")) != __version__ or not h.get("url"):
            continue
        try:
            hid = int(h.get("id"))
        except (TypeError, ValueError):
            continue
        if hid in have:
            continue
        if best is None or hid > int(best["id"]):
            best = h
    cur = active()
    if best and cur and cur["id"] >= int(best["id"]):
        return None
    return best


def download_and_install(entry: dict, fetcher=None) -> dict:
    from swale.core.components import download
    fetcher = fetcher or download
    with tempfile.TemporaryDirectory(prefix="swale-hotfix-") as td:
        z = Path(td) / f"swale-hotfix-{__version__}-{entry.get('id')}.zip"
        fetcher(entry["url"], z)
        if entry.get("sha256") and trust.sha256(z.read_bytes()) != str(entry["sha256"]).lower():
            raise HotfixError("The hot-fix download is damaged (checksum).")
        return install(z)
