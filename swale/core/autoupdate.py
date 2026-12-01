"""Small things Swale keeps fresh by itself, in the background, at start-up:

* yt-dlp: once a week, Swale's own copy (<data>/swale/bin) is updated when a newer yt-dlp is
  out - that alone fixes most YouTube breakage. System / pacman copies are never touched; with
  "System yt-dlp" picked in Settings nothing is changed.
* The online config (swale.core.remote), then the signed hot-fixes and site plug-ins it lists.

Each switch is in Settings → Online fixes & tips. Nothing here ever blocks start-up or raises.
"""
from __future__ import annotations

import threading
import time

WEEK = 7 * 24 * 3600


def ytdlp_due(settings, now: float | None = None) -> bool:
    if not settings.get("ytdlp_auto_update", True):
        return False
    if settings.get("ytdlp_source", "auto") == "system":
        return False
    now = time.time() if now is None else now
    return now - float(settings.get("ytdlp_auto_checked", 0) or 0) >= WEEK


def ytdlp_weekly(settings, log=None, component=None) -> str:
    """Check (and update) yt-dlp when a week has passed. Returns what happened ('' = nothing)."""
    log = log or (lambda m: None)
    if not ytdlp_due(settings):
        return ""
    from swale.core import remote
    on, _msg = remote.feature("ytdlp_auto_update")
    if not on:
        return ""
    from swale.core.components import YtdlpComponent
    comp = component or YtdlpComponent()
    res = comp.check()
    if res.status == "error":
        return ""                      # offline: try again next start
    settings.set("ytdlp_auto_checked", time.time())
    settings.save()
    if res.status != "update":
        return ""
    try:
        msg = comp.update(res=res, log=log)
    except Exception as e:  # noqa: BLE001
        return f"yt-dlp update didn't work ({e}) - the current copy is kept."
    return msg


def hotfixes_and_plugins(settings, log=None, fetcher=None) -> list[str]:
    """Install signed hot-fixes / site plug-ins the online config lists. Returns messages."""
    log = log or (lambda m: None)
    out: list[str] = []
    if not settings.get("auto_hotfix", True):
        return out
    from swale.core import hotfix, site_plugins
    try:
        h = hotfix.pending_from_remote()
        if h:
            man = hotfix.download_and_install(h, fetcher)
            out.append(f"Hot-fix {man['id']} installed ({man.get('about') or 'small fix'}) - restart Swale to use it.")
    except Exception as e:  # noqa: BLE001
        log(f"Hot-fix not installed: {e}")
    try:
        for p in site_plugins.pending_from_remote():
            man = site_plugins.download_and_install(p, fetcher)
            out.append(f"Site plug-in {man['name']} {man.get('version')} installed.")
    except Exception as e:  # noqa: BLE001
        log(f"Site plug-in not installed: {e}")
    return out


def start(settings, report=None) -> threading.Thread | None:
    """Everything above on one background thread. ``report(msg)`` gets user-facing messages."""
    import os
    if os.environ.get("SWALE_NO_AUTOUPDATE"):
        return None
    report = report or (lambda m: None)

    def run():
        from swale.core import remote
        if settings.get("remote_config", True):
            t = remote.fetch_in_background()
            if t is not None:
                t.join(30)
            for m in hotfixes_and_plugins(settings):
                report(m)
        try:
            m = ytdlp_weekly(settings)
            if m:
                report(m)
        except Exception:  # noqa: BLE001
            pass
        try:
            from swale.addons.official import restore_missing_addons
            for m in restore_missing_addons():
                report(m)
        except Exception:  # noqa: BLE001
            pass
    t = threading.Thread(target=run, name="swale-autoupdate", daemon=True)
    t.start()
    return t
