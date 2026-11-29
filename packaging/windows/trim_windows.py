"""Trim the Windows Python + PySide6 tree to what Swale uses, then verify DLL imports.

    python trim_windows.py <Swale>/python

Keeps QtCore / QtGui / QtWidgets / QtSvg / QtSvgWidgets / QtMultimedia, the qwindows platform plugin,
the FFmpeg multimedia plugin,
the Windows styles, image formats and SVG icons; drops Qt Quick / QML / Designer /
WebEngine-style extras, tools and headers. Every remaining .pyd / .dll must have all of
its imports inside the bundle or in Windows itself, otherwise this exits non-zero.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pefile

KEEP_PYD = {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtSvgWidgets", "QtMultimedia",
            "QtNetwork"}   # the QtMultimedia binding imports QtNetwork
KEEP_PLUGINS = {
    "platforms": {"qwindows.dll", "qoffscreen.dll", "qminimal.dll"},
    "styles": None,
    "imageformats": {"qsvg.dll", "qico.dll", "qjpeg.dll", "qgif.dll", "qwebp.dll"},
    "iconengines": None,
    "multimedia": {"ffmpegmediaplugin.dll"},      # GIF preview (Qt's own FFmpeg build)
}
# DLLs every Windows 10/11 x64 has (system32), incl. the UCRT api sets.
SYSTEM = {
    "kernel32", "user32", "gdi32", "advapi32", "shell32", "ole32", "oleaut32", "ws2_32", "comdlg32",
    "version", "winmm", "imm32", "dwmapi", "uxtheme", "shlwapi", "setupapi", "userenv", "netapi32",
    "wtsapi32", "crypt32", "bcrypt", "secur32", "ncrypt", "mpr", "authz", "dnsapi", "iphlpapi",
    "rpcrt4", "shcore", "combase", "d3d9", "d3d11", "d3d12", "dxgi", "dwrite", "d2d1", "dcomp",
    "opengl32", "gdiplus", "comctl32", "msvcrt", "ntdll", "psapi", "powrprof", "propsys",
    "uiautomationcore", "wintrust", "cfgmgr32", "hid", "winhttp", "wininet", "urlmon", "mfplat",
    "mf", "mfreadwrite", "avrt", "ksuser", "msimg32", "usp10", "dbghelp", "normaliz", "runtimeobject",
    "coremessaging", "windowscodecs", "d3dcompiler_47", "mscms",
    "avicap32", "wldap32", "bcryptprimitives", "ntdll", "synchronization", "mfuuid", "strmiids",
    "dxva2", "evr",   # DirectX video acceleration (Qt FFmpeg media plugin)
    "icuuc", "icuin", "icu",   # system ICU, part of Windows 10 1703+ / 11
}


def is_system(name: str) -> bool:
    n = name.lower().removesuffix(".dll")
    return n in SYSTEM or n.startswith(("api-ms-win-", "ext-ms-win-"))


def imports(path: Path) -> list[str]:
    try:
        pe = pefile.PE(str(path), fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        return [e.dll.decode() for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
    except pefile.PEFormatError:
        return []


def rm(p: Path) -> None:
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()


def main(py: Path) -> int:
    lib = py / "Lib"
    sp = lib / "site-packages"
    # ---- Python
    for name in ("include", "libs", "tcl", "Scripts"):
        rm(py / name)
    for name in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "pydoc_data", "turtle.py"):
        rm(lib / name)
    for p in (py / "DLLs").glob("*"):
        if p.name.lower().startswith(("_tkinter", "tcl", "tk", "_test", "xxlimited")):
            rm(p)
    for p in list(py.rglob("__pycache__")):
        rm(p)
    for p in sp.glob("*.dist-info"):
        for junk in ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json"):
            rm(p / junk)
    # ---- numpy: tests, typing stubs and build helpers aren't needed at run time
    np_ = sp / "numpy"
    for p in list(np_.rglob("tests")) + [np_ / "_pyinstaller", np_ / "typing", np_ / "_typing" / "tests",
                                          np_ / "f2py" / "tests", np_ / "_core" / "include", np_ / "random" / "lib"]:
        rm(p)
    for p in list(sp.rglob("*.pyi")) + list(sp.rglob("*.lib")) + list(sp.rglob("*.h")) \
            + list(sp.rglob("*.c")) + list(sp.rglob("*.pxd")):
        if "soundcard" in p.parts:        # soundcard reads its *.h COM declarations at run time
            continue
        rm(p)
    # ---- PySide6
    ps = sp / "PySide6"
    for f in ps.glob("Qt*.pyd"):
        if f.stem.split(".")[0] not in KEEP_PYD:
            f.unlink()
    for f in list(ps.glob("*.pyi")) + list(ps.glob("*.exe")) + list(ps.glob("pyside6qml*")):
        f.unlink()
    for name in ("qml", "metatypes", "include", "typesystems", "glue", "doc", "scripts", "resources",
                 "examples", "support/deploy_lib", "lib"):
        rm(ps / name)
    rm(ps / "opengl32sw.dll")            # software OpenGL; Swale's widgets never need it
    tr = ps / "translations"
    if tr.is_dir():
        for f in tr.rglob("*"):
            if f.is_file() and not f.name.startswith("qtbase_"):
                f.unlink()
    plug = ps / "plugins"
    for d in plug.iterdir():
        if d.name not in KEEP_PLUGINS:
            rm(d)
            continue
        keep = KEEP_PLUGINS[d.name]
        if keep is not None:
            for f in d.iterdir():
                if f.name not in keep:
                    f.unlink()
    # ---- Qt DLL closure from what's left
    bundled = {p.name.lower(): p for p in py.rglob("*.dll")}
    roots = [p for p in sp.rglob("*.pyd")] + [p for p in plug.rglob("*.dll")] + \
            [p for p in (sp / "shiboken6").glob("*.dll")] + [p for p in ps.glob("pyside6.*.dll")] + \
            [py / "python.exe", py / "pythonw.exe"]
    need, todo = set(), list(roots)
    while todo:
        f = todo.pop()
        for dll in imports(f):
            key = dll.lower()
            if key in bundled and key not in need:
                need.add(key)
                todo.append(bundled[key])
    removed = 0
    # MSVC extras shipped by PySide6 that nothing imports (concrt, OpenMP, C++/CX, AMP ...)
    for f in ps.glob("*.dll"):
        n = f.name.lower()
        if not n.startswith(("qt6", "pyside6")) and n not in need:
            f.unlink()
    for f in ps.glob("Qt6*.dll"):
        if f.name.lower() not in need:
            f.unlink()
            removed += 1
    kept = sorted(f.name for f in ps.glob("Qt6*.dll"))
    print(f"  Qt DLLs kept: {', '.join(kept)} ({removed} removed)")
    # ---- verify: every import resolvable
    bundled = {p.name.lower() for p in py.rglob("*.dll")} | {"python3.dll", "python314.dll"}
    missing = []
    for f in [*py.rglob("*.pyd"), *py.rglob("*.dll"), py / "python.exe", py / "pythonw.exe"]:
        for dll in imports(f):
            if dll.lower() not in bundled and not is_system(dll):
                missing.append(f"{f.relative_to(py)} -> {dll}")
    if missing:
        print("  UNRESOLVED imports:\n    " + "\n    ".join(sorted(set(missing))))
        return 1
    print("  all DLL imports resolve (bundle or Windows system DLLs)")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
