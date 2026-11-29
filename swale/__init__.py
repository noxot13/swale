"""Swale - a calm little media toolkit (download, record, convert)."""
__version__ = "0.6.0"
APP_NAME = "Swale"
APP_ID = "swale"
# GitHub "owner/repo" used for update checks. Override with SWALE_GITHUB_REPO if needed.
GITHUB_REPO: str | None = "noxot13/swale"
# Package name on the AUR (used to build the update command).
AUR_PACKAGE = "swale"
# Runtime generation of the AppImage / Windows bundles (Python 3.14 + PySide6 6.12 with
# QtCore/Gui/Widgets/Svg/DBus + QtMultimedia (2), Pillow (2), bundled tools). A small core update (swale-core-<ver>-rt<N>.zip)
# only installs on a bundle with the same number; bump it whenever new code needs a new bundle.
RUNTIME = 2

# ---- small core updates ------------------------------------------------------------------
# The AppImage and the Windows build can update just Swale's own Python code: the newer
# package is unpacked to <data>/swale/core/<appimage|windows>/swale and this file - the copy
# inside the bundle - points the `swale` package there before anything else is imported.
# A core that never confirms a good start (two tries) is skipped automatically, so a bad
# update can't stop Swale from opening. SWALE_NO_CORE_UPDATE=1 always uses the bundled code.
BUNDLED_VERSION = __version__
CORE_OVERLAY = ""              # folder of the core update in use ("" = bundled code)
CORE_UPDATE_FAILED = ""        # version of a core update that was skipped because it didn't start


def _core_overlay():  # noqa: C901 - kept self-contained on purpose (runs before any import)
    import json
    import os
    import sys
    if os.environ.get("SWALE_NO_CORE_UPDATE"):
        return None
    if os.environ.get("APPIMAGE"):
        method = "appimage"
    elif sys.platform == "win32" and os.environ.get("SWALE_EXE"):
        method = "windows"
    else:
        return None                # AUR / source installs update through pacman / git
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    root = os.path.join(base, APP_ID, "core", method)

    def vkey(v):
        return tuple(int(p) if p.isdigit() else 0 for p in str(v).replace("-", ".").split("."))
    try:
        with open(os.path.join(root, "core.json"), encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError):
        return None
    pkg = os.path.join(root, "swale")
    if (not isinstance(man, dict) or int(man.get("runtime", -1)) != RUNTIME
            or vkey(man.get("version", "0")) <= vkey(__version__)
            or not os.path.isfile(os.path.join(pkg, "__init__.py"))):
        return None
    state_path = os.path.join(root, "state.json")
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    if state.get("version") != man["version"]:
        state = {"version": man["version"], "status": "trial", "starts": 0}
    if state.get("status") == "bad":
        return ("failed", man["version"])
    # only real (window) starts count; `swale --version` / `--check` exit at once by design
    quick = any(a in ("--version", "--check", "-h", "--help") for a in sys.argv[1:])
    if state.get("status") != "good" and not quick:
        state["starts"] = int(state.get("starts", 0)) + 1
        if state["starts"] > 2:                 # started twice without ever opening properly
            state["status"] = "bad"
    try:
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except OSError:
        pass
    if state.get("status") == "bad":
        return ("failed", man["version"])
    return ("ok", pkg)


if not globals().get("_SWALE_REDIRECTED"):
    try:
        _ov = _core_overlay()
    except Exception:  # noqa: BLE001 - never let the core-update check stop Swale
        _ov = None
    if _ov and _ov[0] == "failed":
        CORE_UPDATE_FAILED = _ov[1]
    elif _ov:
        import os as _os
        _bundled = __version__
        _SWALE_REDIRECTED = True
        __path__ = [_ov[1]]                                  # noqa: F821 - submodules come from the update
        __file__ = _os.path.join(_ov[1], "__init__.py")
        with open(__file__, encoding="utf-8") as _f:
            exec(compile(_f.read(), __file__, "exec"))       # noqa: S102 - the update's own __init__
        BUNDLED_VERSION = _bundled
        CORE_OVERLAY = _os.path.dirname(_ov[1])
        CORE_UPDATE_FAILED = ""
        del _os, _f, _bundled
    del _ov
