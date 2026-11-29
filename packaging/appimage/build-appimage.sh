#!/usr/bin/env bash
# Build Swale-<version>-x86_64.AppImage from this source tree.
#
#   packaging/appimage/build-appimage.sh [outdir]      (default outdir: parent of the repo)
#
# What goes in (all pinned, all checksum-verified):
#   * portable CPython from python-build-standalone (needs glibc >= 2.17)
#   * PySide6-Essentials + PySide6-Addons manylinux wheels, trimmed to what Swale uses
#     (QtCore / QtGui / QtWidgets / QtSvg / QtDBus / QtMultimedia + its FFmpeg plugin,
#     xcb, wayland, offscreen platform plugins)
#   * Pillow + pillow-heif wheels for the Converter's Images section
#   * the xcb-util libraries Qt's xcb plugin needs, taken from Ubuntu 22.04 so they
#     only need an old glibc (libxcb-cursor0 is missing on many desktops)
#   * the static type2 AppImage runtime + appimagetool
#   * playerctl + libplayerctl (Ubuntu 22.04 builds) for song names; Swale uses it when the
#     system has none, and Settings > AppImage can copy it out (install / remove)
# Not baked in: ffmpeg / yt-dlp / deno (Swale uses the system copies and can download its
# own under Settings > Components & updates), and the optional TTS add-on (installed on demand into
# ~/.local/share/swale, with the bundled Python's pip).
#
# Env: CACHE (downloads, default /workspace/appimage-cache or ~/.cache/swale-appimage),
#      WORK (scratch AppDir, default $CACHE/work), SOURCE_DATE_EPOCH (reproducible mtimes).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OUTDIR="$(mkdir -p "${1:-$REPO/..}" && cd "${1:-$REPO/..}" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$REPO/swale/__init__.py")"
ARCH=x86_64
[ "$(uname -m)" = "$ARCH" ] || { echo "Build on x86_64 (this is $(uname -m))." >&2; exit 1; }

# ---- pinned inputs -----------------------------------------------------------------
PBS_TAG=20261124
PY_VER=3.14.10
PBS_FILE="cpython-${PY_VER}+${PBS_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/cpython-${PY_VER}%2B${PBS_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PBS_SHA=73ee0629c19e9f87077f318cd50d7e703137c274479ce8e8fd5723e75c86c9bc
PYSIDE_VER=6.12.0
PILLOW_VER=13.0.0
PILLOW_HEIF_VER=1.9.0
TOOL_URL=https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
RUNTIME_URL=https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64
# appimagetool / runtime only publish "continuous" builds: pinned by checksum, so a
# changed upstream file stops the build instead of silently changing the AppImage.
TOOL_SHA=e8c1169c4af66c3184d7ee110713d4be04befe671fa358e2c1591ee840553b03
RUNTIME_SHA=617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46
UBU=http://archive.ubuntu.com/ubuntu/pool
XCB_DEBS=(
  "universe/x/xcb-util-cursor/libxcb-cursor0_0.1.1-4ubuntu1_amd64.deb c9b5d1ad4af57397b1bd77e0a92750e34419def134c0282a0836ae9efc07cf64"
  "main/x/xcb-util-wm/libxcb-icccm4_0.4.1-1.1build2_amd64.deb 4dfe14a0ce681b823b740dabb3de84b3ce0958c9a404af61823b11f64047b0ef"
  "main/x/xcb-util-image/libxcb-image0_0.4.0-2_amd64.deb b52babc3b4f2aa5241cac3a7888ce3b37d25a7f18867cae180e8cd11ec945cb9"
  "main/x/xcb-util-keysyms/libxcb-keysyms1_0.4.0-1build3_amd64.deb 1d62f96a793cc1aa0df860de3f7d83edea2fa461d97e2b3d4d7f7e7a10e55f42"
  "main/x/xcb-util-renderutil/libxcb-render-util0_0.3.9-1build3_amd64.deb f87659a2369430ed2acb1cdae54a06fa9d60727a6545594e213173ddb4377727"
  "main/x/xcb-util/libxcb-util1_0.4.0-1build2_amd64.deb 237d51a378b93c1669ff193084ebeb6422fe1e2ea96c2e9a0099eac40992a345"
)
PLAYERCTL_DEBS=(
  "universe/p/playerctl/playerctl_2.4.1-1_amd64.deb 7d4ff20634e78397a5eeb4a0b7cf83e5350ba83c3677cf701ec9b93df8b896d5"
  "universe/p/playerctl/libplayerctl2_2.4.1-1_amd64.deb 46ac1f024bef3bd5f3addf0a08e1162b159a564005e33e10c5e0f2a522e23ca3"
)
# -------------------------------------------------------------------------------------

if [ -z "${CACHE:-}" ]; then
  if [ -d /workspace ]; then CACHE=/workspace/appimage-cache; else CACHE="$HOME/.cache/swale-appimage"; fi
fi
WORK="${WORK:-$CACHE/work}"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$REPO" log -1 --format=%ct 2>/dev/null || stat -c %Y "$REPO/swale/__init__.py")}"
mkdir -p "$CACHE"

fetch() {  # url file sha
  local url=$1 out="$CACHE/$2" sha=$3
  if [ ! -f "$out" ] || ! echo "$sha  $out" | sha256sum -c --status; then
    echo "Downloading $2"
    curl -fsSL --retry 3 -o "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  echo "$sha  $out" | sha256sum -c --status || { echo "Checksum mismatch: $2" >&2; exit 1; }
}

fetch "$PBS_URL" "$PBS_FILE" "$PBS_SHA"
fetch "$TOOL_URL" appimagetool-x86_64.AppImage "$TOOL_SHA"
fetch "$RUNTIME_URL" runtime-x86_64 "$RUNTIME_SHA"
for d in "${XCB_DEBS[@]}" "${PLAYERCTL_DEBS[@]}"; do
  set -- $d; fetch "$UBU/$1" "$(basename "$1")" "$2"
done
chmod +x "$CACHE/appimagetool-x86_64.AppImage"

APPDIR="$WORK/Swale.AppDir"
rm -rf "$WORK"; mkdir -p "$APPDIR/usr"
echo "Unpacking Python $PY_VER"
tar xzf "$CACHE/$PBS_FILE" -C "$APPDIR/usr"         # -> usr/python
PY="$APPDIR/usr/python/bin/python3"
PYV="$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
SP="$APPDIR/usr/python/lib/python$PYV/site-packages"

echo "Installing PySide6-Essentials + Addons $PYSIDE_VER, Pillow $PILLOW_VER, pillow-heif $PILLOW_HEIF_VER + Swale $VERSION"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONNOUSERSITE=1
"$PY" -I -m pip install -q --no-cache-dir --no-compile --only-binary :all: "PySide6-Essentials==$PYSIDE_VER" \
  "PySide6-Addons==$PYSIDE_VER" "Pillow==$PILLOW_VER" "pillow-heif==$PILLOW_HEIF_VER"
SRC="$WORK/src"; mkdir -p "$SRC"
tar -C "$REPO" --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc' \
    --exclude=build --exclude=dist --exclude='*.egg-info' -cf - . | tar -C "$SRC" -xf -
"$PY" -I -m pip install -q --no-cache-dir --no-compile --no-deps "$SRC" >"$WORK/pip-swale.log" 2>&1 \
  || { cat "$WORK/pip-swale.log"; exit 1; }
rm -rf "$SRC"

echo "Trimming Qt + Python"
"$PY" -I - "$SP" "$APPDIR/usr/python" <<'PYEOF'
import os, shutil, subprocess, sys
from pathlib import Path
sp, pyroot = Path(sys.argv[1]), Path(sys.argv[2])
ps = sp / "PySide6"; qt = ps / "Qt"
# QtMultimedia: the Converter's GIF preview (its FFmpeg plugin needs QtQuick / QtQml libs)
KEEP_MODS = {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtSvgWidgets", "QtDBus", "QtMultimedia",
             "QtNetwork"}   # the QtMultimedia binding imports QtNetwork
for f in ps.glob("Qt*.abi3.so"):
    if f.name.split(".")[0] not in KEEP_MODS:
        f.unlink()
for f in ps.glob("*.pyi"):
    f.unlink()
for name in ("assistant", "designer", "linguist", "lrelease", "lupdate", "qmlformat", "qmllint",
             "qmlls", "svgtoqml", "balsam", "balsamui", "qsb", "doc", "include", "typesystems", "glue", "scripts", "support/deploy_lib"):
    p = ps / name
    shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
for f in ps.glob("libpyside6qml*"):
    f.unlink()
for name in ("qml", "metatypes", "libexec"):
    shutil.rmtree(qt / name, ignore_errors=True)
tr = qt / "translations"
for f in tr.rglob("*"):
    if f.is_file() and not f.name.startswith("qtbase_"):
        f.unlink()
shutil.rmtree(tr / "qtwebengine_locales", ignore_errors=True)
KEEP_PLUGINS = {
    "platforms": {"libqxcb.so", "libqwayland.so", "libqoffscreen.so", "libqminimal.so"},
    "platformthemes": None, "iconengines": None, "imageformats": None, "xcbglintegrations": None,
    # input methods (ibus / compose) yes; the QML virtual keyboard would drag in QtQuick
    "platforminputcontexts": {"libcomposeplatforminputcontextplugin.so", "libibusplatforminputcontextplugin.so"},
    "generic": {"libqevdevkeyboardplugin.so", "libqevdevmouseplugin.so", "libqevdevtabletplugin.so",
                "libqevdevtouchplugin.so", "libqlibinputplugin.so"},
    "wayland-decoration-client": None, "wayland-shell-integration": None,
    "wayland-graphics-integration-client": None,
    "multimedia": {"libffmpegmediaplugin.so"},
}
for d in (qt / "plugins").iterdir():
    if d.name not in KEEP_PLUGINS:
        shutil.rmtree(d); continue
    keep = KEEP_PLUGINS[d.name]
    if keep is not None:
        for f in d.iterdir():
            if f.name not in keep:
                f.unlink()

def needed(f: Path) -> list[str]:
    out = subprocess.run(["readelf", "-d", str(f)], capture_output=True, text=True).stdout
    return [l.split("[", 1)[1].split("]")[0] for l in out.splitlines() if "(NEEDED)" in l]

libdir = qt / "lib"
roots = [p for p in ps.rglob("*.so*") if p.is_file() and libdir not in p.parents]
roots += [p for p in (sp / "shiboken6").rglob("*.so*") if p.is_file()]
roots += [libdir / n for n in ("libQt6XcbQpa.so.6", "libQt6WaylandClient.so.6") if (libdir / n).exists()]
seen, todo = set(), list(roots)
while todo:
    f = todo.pop()
    for n in needed(f):
        p = libdir / n
        if p.exists() and n not in seen:
            seen.add(n); todo.append(p)
seen |= {r.name for r in roots if r.parent == libdir}
removed = []
for f in libdir.iterdir():
    if f.is_file() and f.name.startswith(("libQt6", "libicu")) and f.name not in seen:
        removed.append(f.name); f.unlink()
# Drop plugins that need a Qt library we just removed (e.g. the PDF image plugin).
for f in list((qt / "plugins").rglob("*.so")):
    gone = [n for n in needed(f) if n.startswith("libQt6") and not (libdir / n).exists()]
    if gone:
        print(f"  plugin {f.parent.name}/{f.name} dropped (needs {', '.join(gone)})")
        f.unlink()
print("  Qt libs kept:", ", ".join(sorted(n for n in seen if n.startswith("libQt6"))))
print("  Qt libs removed:", len(removed))

# Python stdlib: drop GUI toolkits/tests we never use (pip stays - add-ons need it).
lib = next((pyroot / "lib").glob("python3.*"))
for name in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "pydoc_data", "turtle.py"):
    p = lib / name
    shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
for p in (lib / "lib-dynload").glob("_tkinter*"):
    p.unlink()
for p in list((pyroot / "lib").glob("libtcl*")) + list((pyroot / "lib").glob("libtk*")) \
        + list((pyroot / "lib").glob("tcl*")) + list((pyroot / "lib").glob("tk*")) \
        + list((pyroot / "lib").glob("itcl*")) + list((pyroot / "lib").glob("thread*")):
    shutil.rmtree(p) if p.is_dir() else p.unlink()
for p in (pyroot / "bin").iterdir():
    if p.name.startswith(("idle", "pydoc", "2to3")):
        p.unlink()
for p in pyroot.rglob("__pycache__"):
    shutil.rmtree(p)
PYEOF

echo "Adding xcb-util libraries (Ubuntu 22.04 builds)"
X="$WORK/xcb"; mkdir -p "$X"
for d in "${XCB_DEBS[@]}"; do
  set -- $d; deb="$CACHE/$(basename "$1")"
  if command -v dpkg-deb >/dev/null; then dpkg-deb -x "$deb" "$X"
  else (cd "$X" && ar x "$deb" data.tar.zst 2>/dev/null || ar x "$deb"; tar xf data.tar.* && rm -f data.tar.* control.tar.* debian-binary); fi
done
for f in "$X"/usr/lib/x86_64-linux-gnu/libxcb-*.so.*; do
  [ -L "$f" ] && continue
  soname="$(readelf -d "$f" | sed -n 's/.*(SONAME).*\[\(.*\)\]/\1/p')"
  install -m644 "$f" "$SP/PySide6/Qt/lib/$soname"      # libqxcb's RUNPATH points here
done
rm -rf "$X"

echo "Adding playerctl (Ubuntu 22.04 build)"
X="$WORK/playerctl"; mkdir -p "$X" "$APPDIR/usr/bin" "$APPDIR/usr/lib"
for d in "${PLAYERCTL_DEBS[@]}"; do
  set -- $d; deb="$CACHE/$(basename "$1")"
  if command -v dpkg-deb >/dev/null; then dpkg-deb -x "$deb" "$X"
  else (cd "$X" && ar x "$deb" data.tar.zst 2>/dev/null || ar x "$deb"; tar xf data.tar.* && rm -f data.tar.* control.tar.* debian-binary); fi
done
install -m755 "$X/usr/bin/playerctl" "$APPDIR/usr/bin/playerctl"
install -m644 "$X"/usr/lib/x86_64-linux-gnu/libplayerctl.so.2.*.* "$APPDIR/usr/lib/libplayerctl.so.2"
install -Dm644 /dev/null "$APPDIR/usr/share/doc/playerctl/README"
echo "playerctl 2.4.1 (LGPL-3.0) from Ubuntu 22.04 - https://github.com/altdesktop/playerctl" > "$APPDIR/usr/share/doc/playerctl/README"
rm -rf "$X"

echo "Precompiling bytecode (the AppImage is read-only)"
"$PY" -I -m compileall -q -j0 --invalidation-mode unchecked-hash "$APPDIR/usr/python/lib" >/dev/null

echo "Desktop entry, icon, AppStream"
install -m755 "$HERE/AppRun" "$APPDIR/AppRun"
mkdir -p "$APPDIR/usr/share/applications" "$APPDIR/usr/share/metainfo" \
         "$APPDIR/usr/share/icons/hicolor/256x256/apps" "$APPDIR/usr/share/icons/hicolor/scalable/apps"
sed -e 's/^Exec=.*/Exec=swale %U/' "$REPO/packaging/swale.desktop" > "$APPDIR/swale.desktop"
grep -q '^X-AppImage-Version=' "$APPDIR/swale.desktop" || echo "X-AppImage-Version=$VERSION" >> "$APPDIR/swale.desktop"
cp "$APPDIR/swale.desktop" "$APPDIR/usr/share/applications/swale.desktop"
install -m644 "$REPO/swale/assets/swale.png" "$APPDIR/swale.png"
install -m644 "$REPO/swale/assets/swale.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/swale.png"
install -m644 "$REPO/swale/assets/swale.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/swale.svg"
ln -sf swale.png "$APPDIR/.DirIcon"
sed -e "s/@VERSION@/$VERSION/" -e "s/@DATE@/$(date -u -d "@$SOURCE_DATE_EPOCH" +%F)/" \
    "$HERE/swale.appdata.xml" > "$APPDIR/usr/share/metainfo/swale.appdata.xml"
install -m644 "$REPO/LICENSE" "$APPDIR/usr/share/LICENSE.swale"

find "$APPDIR" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

OUT="$OUTDIR/Swale-$VERSION-$ARCH.AppImage"
echo "Packing $OUT"
rm -f "$OUT"
ARCH=$ARCH "$CACHE/appimagetool-x86_64.AppImage" --appimage-extract-and-run --no-appstream \
    --runtime-file "$CACHE/runtime-x86_64" --comp zstd \
    --mksquashfs-opt -Xcompression-level --mksquashfs-opt 19 \
    "$APPDIR" "$OUT" >"$WORK/appimagetool.log" 2>&1 || { cat "$WORK/appimagetool.log"; exit 1; }
chmod 755 "$OUT"
echo "AppImage: $OUT"
echo "size:     $(stat -c %s "$OUT") bytes"
echo "sha256:   $(sha256sum "$OUT" | cut -d' ' -f1)"
