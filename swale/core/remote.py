"""The online config: one small signed JSON file Swale reads, so many small fixes don't need
a new Swale version.

* Where: ``remote/config.json`` + ``remote/config.json.sig`` in the GitHub repo (raw file),
  ``SWALE_REMOTE_URL`` overrides the address. Any plain web host works the same way later.
* Trust: the file must be signed with the project's Ed25519 key (``swale.core.trust``); an
  older file than the one Swale already has is refused too (no replaying old configs).
* Offline / never fetched: the copy built into this Swale (``swale/remote_default.json``).
* Yours: ``<data>/swale/overrides/config.json`` (not signed - you put it there) is laid on top,
  key by key, and wins.

What's in it: starter models per graphics-memory tier, the GPU / PyTorch lists, add-on
known-good versions + blocklist, tips, prompt snippets, downloader site rules, feature
switches (turn a broken feature off with a message), the "update available" message, signed
hot-fixes and site plug-ins. Real logic still comes as code (a release, a hot-fix or a plug-in).
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

from swale import __version__
from swale.paths import overrides_dir, remote_dir

DEFAULT_URL = "https://raw.githubusercontent.com/noxot13/swale/main/remote/config.json"
FETCH_EVERY = 12 * 3600            # seconds between background checks
_BUILTIN = Path(__file__).resolve().parent.parent / "remote_default.json"
_lock = threading.Lock()
_cache: dict | None = None
_enabled = True
_status = {"source": "built-in", "fetched": 0.0, "error": "", "issued": ""}


def url() -> str:
    return os.environ.get("SWALE_REMOTE_URL") or DEFAULT_URL


def _vkey(v) -> tuple:
    import re
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def builtin() -> dict:
    try:
        d = json.loads(_BUILTIN.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _cached_signed() -> dict | None:
    """The last downloaded config, re-checked against its signature."""
    from swale.core import trust
    p = remote_dir() / "config.json"
    try:
        data = trust.check_file(p)
        d = json.loads(data.decode("utf-8"))
    except (OSError, ValueError, trust.SignatureError):
        return None
    return d if isinstance(d, dict) else None


def _user_override() -> dict:
    p = overrides_dir() / "config.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _newer(a: dict, b: dict) -> bool:
    """a was issued after b (ISO dates compare as text)."""
    return str(a.get("issued") or "") > str(b.get("issued") or "")


def set_enabled(on: bool) -> None:
    """Settings → Online fixes & tips → "Use the online config". Off = built-in list + your overrides."""
    global _enabled, _cache
    with _lock:
        _enabled = bool(on)
        _cache = None


def config(refresh: bool = False) -> dict:
    """The config in effect: newest of (downloaded + signed, built-in), then your overrides."""
    global _cache, _generation
    with _lock:
        if _cache is not None and not refresh:
            return _cache
        base = builtin()
        src = "built-in"
        got = _cached_signed() if _enabled else None
        if got and (not base or not _newer(base, got)):
            if _vkey(got.get("min_swale")) <= _vkey(__version__):
                base, src = got, "online"
        over = _user_override()
        out = copy.deepcopy(base)
        for k, v in over.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k] = {**out[k], **v}
            else:
                out[k] = v
        if over:
            src += " + your overrides"
        _status.update(source=src, issued=str(base.get("issued") or ""))
        if _cache is None or _cache != out:
            _generation += 1
        _cache = out
        return out


_generation = 0


def generation() -> int:
    """Goes up whenever the config in effect changes (e.g. a newer online list arrived), so the
    Add-ons tab can look for add-on updates right then instead of only once after start-up."""
    config()
    return _generation


def status() -> dict:
    config()
    st = dict(_status)
    try:
        st["fetched"] = float((remote_dir() / "fetched").read_text().strip() or 0)
    except (OSError, ValueError):
        pass
    return st


def get(key: str, default=None):
    v = config().get(key, default)
    return copy.deepcopy(v)


# ---- fetching ------------------------------------------------------------------------------------
def _http(u: str, timeout: float) -> bytes:
    if u.startswith("file://"):
        return Path(u[7:]).read_bytes()
    req = urllib.request.Request(u, headers={"User-Agent": f"Swale/{__version__}", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(2_000_000)


def fetch(timeout: float = 15.0) -> str:
    """Download the online config + signature, check them and keep them. Returns a short message;
    raises on a bad signature / network trouble (the previous config stays in use)."""
    from swale.core import trust
    u = url()
    data = _http(u, timeout)
    sig = _http(u + ".sig", timeout)
    trust.check(data, sig, "online config")
    d = json.loads(data.decode("utf-8"))
    if not isinstance(d, dict):
        raise ValueError("the online config isn't a JSON object")
    have = _cached_signed() or {}
    if have and _newer(have, d):
        raise ValueError("the online config is older than the one Swale already has - ignored")
    root = remote_dir()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / "config.json.part"
    tmp.write_bytes(data)
    (root / "config.json.sig.part").write_bytes(sig)
    os.replace(tmp, root / "config.json")
    os.replace(root / "config.json.sig.part", root / "config.json.sig")
    (root / "fetched").write_text(str(time.time()))
    _status.update(error="", fetched=time.time())
    config(refresh=True)
    return f"Online config from {d.get('issued') or '?'} is in use."


def due(now: float | None = None) -> bool:
    now = time.time() if now is None else now
    try:
        last = float((remote_dir() / "fetched").read_text().strip() or 0)
    except (OSError, ValueError):
        last = 0.0
    return now - last >= FETCH_EVERY


def fetch_in_background(on_done=None, force: bool = False) -> threading.Thread | None:
    """At start-up (and from Settings): fetch when it's been a while. Never raises."""
    if os.environ.get("SWALE_NO_REMOTE") or not _enabled:
        return None
    if not force and not due():
        return None

    def run():
        try:
            msg = fetch()
            ok = True
        except Exception as e:  # noqa: BLE001 - offline is fine, the built-in copy is used
            _status["error"] = str(e)
            msg, ok = f"Couldn't get the online config ({e}).", False
        if on_done:
            try:
                on_done(ok, msg)
            except Exception:  # noqa: BLE001
                pass
    t = threading.Thread(target=run, name="swale-remote-config", daemon=True)
    t.start()
    return t


# ---- small accessors -----------------------------------------------------------------------------
def feature(name: str) -> tuple[bool, str]:
    """(on, message). Unknown features are on."""
    f = (config().get("features") or {}).get(name)
    if isinstance(f, bool):
        return f, ""
    if isinstance(f, dict):
        if f.get("below") and _vkey(__version__) >= _vkey(f["below"]):
            return True, ""                     # switched off only for older Swale versions
        return bool(f.get("on", True)), str(f.get("message") or "")
    return True, ""


def tips() -> list[str]:
    return [str(t) for t in config().get("tips") or [] if t]


def update_message() -> dict | None:
    """{"text", "url"} for Swale versions older than ``below`` (empty = none)."""
    m = config().get("update_message") or {}
    if not isinstance(m, dict) or not m.get("text"):
        return None
    if m.get("below") and _vkey(__version__) >= _vkey(m["below"]):
        return None
    return {"text": str(m["text"]), "url": str(m.get("url") or "")}


def site_rules() -> dict:
    r = config().get("site_rules") or {}
    return r if isinstance(r, dict) else {}


def addon_info(aid: str) -> dict:
    a = (config().get("addons") or {}).get(aid) or {}
    return a if isinstance(a, dict) else {}


def addon_blocked(aid: str, version: str | None) -> str:
    """Why add-on ``aid`` ``version`` must not run ('' = fine)."""
    for b in (config().get("addons") or {}).get("blocklist") or []:
        if isinstance(b, dict) and b.get("id") == aid and str(b.get("version")) == str(version or ""):
            return str(b.get("why") or "it was withdrawn")
    return ""
