"""Small on-disk cache + cool-down for update checks (GitHub / PyPI JSON).

Swale only talks to GitHub when you press Check for updates / Check all, but pressing it
several times in a row used to send the same requests again each time. Now:

* every JSON answer is remembered for ``TTL`` seconds (15 minutes) in <config>/update-cache.json,
  so repeated checks - and the several components that read the same release - reuse it;
* when GitHub says "rate limit exceeded" (403/429 with X-RateLimit-Reset / Retry-After),
  Swale stops asking that host until the limit resets and says when it can check again.

``force=True`` skips the cache (but never the rate-limit cool-down).
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TTL = 15 * 60                     # seconds a cached answer stays fresh
MAX_ENTRIES = 64
_lock = threading.Lock()


class CoolingDown(OSError):
    """Raised instead of contacting a host that asked Swale to wait."""

    def __init__(self, host: str, until: float):
        self.host, self.until = host, until
        mins = max(1, round((until - time.time()) / 60))
        super().__init__(f"{host} asked Swale to wait - checking again is possible in about {mins} min")


def cache_path() -> Path:
    from swale.paths import config_dir
    return config_dir() / "update-cache.json"


def _load(path: Path | None = None) -> dict:
    try:
        d = json.loads((path or cache_path()).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict, path: Path | None = None) -> None:
    p = path or cache_path()
    entries = d.get("entries", {})
    if len(entries) > MAX_ENTRIES:   # keep the newest
        keep = sorted(entries.items(), key=lambda kv: kv[1].get("t", 0), reverse=True)[:MAX_ENTRIES]
        d["entries"] = dict(keep)
    try:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()


def cooldown_until(url: str, path: Path | None = None) -> float:
    return float(_load(path).get("cooldown", {}).get(_host(url), 0) or 0)


def age(url: str, path: Path | None = None) -> float | None:
    """Seconds since `url` was fetched, or None when it isn't cached."""
    e = _load(path).get("entries", {}).get(url)
    return time.time() - e["t"] if e else None


def clear(path: Path | None = None) -> None:
    (path or cache_path()).unlink(missing_ok=True)


def _raw_get(url: str, headers: dict, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def get_json(url: str, headers: dict | None = None, timeout: float = 20, ttl: float = TTL, force: bool = False,
             path: Path | None = None, opener=None) -> dict:
    """GET a JSON document through the cache. Raises urllib errors like urlopen would,
    or CoolingDown while a host's rate limit is in force."""
    headers = headers or {}
    now = time.time()
    with _lock:
        d = _load(path)
    until = float(d.get("cooldown", {}).get(_host(url), 0) or 0)
    if until > now:
        raise CoolingDown(_host(url), until)
    e = d.get("entries", {}).get(url)
    if e and not force and now - e.get("t", 0) < ttl:
        return e["data"]
    try:
        raw = (opener or _raw_get)(url, headers, timeout)
    except urllib.error.HTTPError as err:
        if err.code in (403, 429):
            reset = None
            try:
                hdr = err.headers or {}
                if hdr.get("X-RateLimit-Remaining") == "0" and hdr.get("X-RateLimit-Reset"):
                    reset = float(hdr.get("X-RateLimit-Reset"))
                elif hdr.get("Retry-After"):
                    reset = now + float(hdr.get("Retry-After"))
                elif err.code == 429:
                    reset = now + 600
            except (TypeError, ValueError):
                reset = None
            if reset and reset > now:
                with _lock:
                    d = _load(path)
                    d.setdefault("cooldown", {})[_host(url)] = min(reset, now + 3 * 3600)
                    _save(d, path)
                raise CoolingDown(_host(url), reset) from err
        raise
    data = json.loads(raw.decode())
    with _lock:
        d = _load(path)
        d.setdefault("entries", {})[url] = {"t": now, "data": data}
        d.get("cooldown", {}).pop(_host(url), None)
        _save(d, path)
    return data
