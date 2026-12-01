#!/usr/bin/env bash
# Build the Windows x86_64 packages of Swale on Linux (no Wine needed):
#
#   packaging/windows/build-windows.sh [outdir]          (default: the folder above the repo)
#     -> Swale-<ver>-windows-x86_64-setup.exe      (NSIS: "for me only" or "all users")
#   (no portable zip since 0.5 - the setup .exe covers everyone, and the in-app updater uses it;
#    PORTABLE_ZIP=1 still builds one for testing)
#
# Everything is pinned and checksum-verified:
#   * CPython 3.14 for Windows (python-build-standalone) + pinned win_amd64 wheels
#     (requirements-windows.txt: PySide6-Essentials + Addons, Pillow, pillow-heif, soundcard, numpy, cffi, winrt-*)
#   * tools in bin/: ffmpeg + ffprobe (+ ffplay) "essentials" build (gyan.dev), yt-dlp.exe, deno.exe
#   * NSIS 3 + mingw-w64 from Debian 13 packages (unpacked locally, no root needed) to build
#     the installer and the tiny native Swale.exe launcher (icon, no console window)
# A Linux CPython 3.14 (python-build-standalone) runs pip and precompiles the bytecode.
#
# Env: CACHE (downloads; default /workspace/win-cache or ~/.cache/swale-windows), WORK,
#      SOURCE_DATE_EPOCH, WITH_FFPLAY=1 (default 1: TTS "Preview" plays through ffplay)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OUTDIR="$(mkdir -p "${1:-$REPO/..}" && cd "${1:-$REPO/..}" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$REPO/swale/__init__.py")"
WITH_FFPLAY="${WITH_FFPLAY:-1}"

# ---- pinned inputs -----------------------------------------------------------------------
PBS=https://github.com/astral-sh/python-build-standalone/releases/download/20261124
PY_VER=3.14.10
WINPY_FILE="cpython-${PY_VER}+20261124-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
WINPY_SHA=72d45d2d16c509293999550c684003b0411ab9ec6e473675d1df2af5be050790
HOSTPY_FILE="cpython-${PY_VER}+20261124-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
HOSTPY_SHA=73ee0629c19e9f87077f318cd50d7e703137c274479ce8e8fd5723e75c86c9bc
FFMPEG_VER=9.1
FFMPEG_FILE="ffmpeg-${FFMPEG_VER}-essentials_build.zip"
FFMPEG_URL="https://github.com/GyanD/codexffmpeg/releases/download/${FFMPEG_VER}/${FFMPEG_FILE}"
FFMPEG_SHA=b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd
YTDLP_VER=2026.11.23
YTDLP_URL="https://github.com/yt-dlp/yt-dlp/releases/download/${YTDLP_VER}/yt-dlp.exe"
YTDLP_SHA=622ed48023cac1daa52a3bf3a6ac38f03514de214b5f0fa069389fd0f6d17e5c
DENO_VER=2.9.8
DENO_URL="https://github.com/denoland/deno/releases/download/v${DENO_VER}/deno-x86_64-pc-windows-msvc.zip"
DENO_SHA=cba84b26e0df5ae7f74fc66b86a95b866872a86292ebd84fa1e959927edd93bf
PEFILE_REQ="pefile==2024.8.26"
DEB=https://deb.debian.org/debian
DEBS=(
  "pool/main/n/nsis/nsis_3.11-1_amd64.deb e6eb6ffb70f0df09e95dedb2d2cf55ad3c2679f7c2ae357d0c00cc4c83178690"
  "pool/main/n/nsis/nsis-common_3.11-1_all.deb 103a3284c1a5356efa0aba90fdfc391c3cde8e7df8726377cef0f98471584047"
  "pool/main/g/gcc-mingw-w64/gcc-mingw-w64-x86-64-win32_14.2.0-19+27+b1_amd64.deb a4d7abc5c9c97380eeac348d3b94d522a04e80028bb825cd44df09d9ba90092f"
  "pool/main/g/gcc-mingw-w64/gcc-mingw-w64-x86-64-win32-runtime_14.2.0-19+27+b1_amd64.deb 73a27ee935bec4c81331c3e92c2399e11f161e75fe27898524dcf2bae77f97cb"
  "pool/main/g/gcc-mingw-w64/gcc-mingw-w64-base_14.2.0-19+27+b1_amd64.deb 8d2c64b886ab4a435a78ddc4cd3b510f149b65fbd6be8472e8f460627562718a"
  "pool/main/b/binutils-mingw-w64/binutils-mingw-w64-x86-64_2.44-3+12+b1_amd64.deb b53f4a091b16a0d0952b8e3bd6027931641386258f96b37db1f0c62c787221d3"
  "pool/main/m/mingw-w64/mingw-w64-x86-64-dev_12.0.0-5_all.deb 0bf89cf7454cccb49cd2a46a6f7b33896f6ae3a1a2fe33e02c40be6155bbb385"
  "pool/main/m/mingw-w64/mingw-w64-common_12.0.0-5_all.deb 97dce5d0d8aff1cade4786ad4ef5078345477a598829afcac2e7f2fbc5399990"
)
# ------------------------------------------------------------------------------------------

if [ -z "${CACHE:-}" ]; then
  if [ -d /workspace ]; then CACHE=/workspace/win-cache; else CACHE="$HOME/.cache/swale-windows"; fi
fi
WORK="${WORK:-$CACHE/work}"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$REPO" log -1 --format=%ct 2>/dev/null || stat -c %Y "$REPO/swale/__init__.py")}"
mkdir -p "$CACHE/dl"

fetch() {  # url file sha
  local url=$1 out="$CACHE/dl/$2" sha=$3
  if [ ! -f "$out" ] || ! echo "$sha  $out" | sha256sum -c --status; then
    echo "Downloading $2"
    curl -fsSL --retry 3 -o "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  echo "$sha  $out" | sha256sum -c --status || { echo "Checksum mismatch: $2" >&2; exit 1; }
}
fetch "$PBS/cpython-${PY_VER}%2B20261124-x86_64-pc-windows-msvc-install_only_stripped.tar.gz" "$WINPY_FILE" "$WINPY_SHA"
fetch "$PBS/cpython-${PY_VER}%2B20261124-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz" "$HOSTPY_FILE" "$HOSTPY_SHA"
fetch "$FFMPEG_URL" "$FFMPEG_FILE" "$FFMPEG_SHA"
fetch "$YTDLP_URL" "yt-dlp-${YTDLP_VER}.exe" "$YTDLP_SHA"
fetch "$DENO_URL" "deno-${DENO_VER}-x86_64-pc-windows-msvc.zip" "$DENO_SHA"
for d in "${DEBS[@]}"; do set -- $d; fetch "$DEB/$1" "$(basename "$1")" "$2"; done

rm -rf "$WORK"; mkdir -p "$WORK"
echo "Toolchain: NSIS + mingw-w64 (unpacked from Debian packages)"
TC="$WORK/toolchain"; mkdir -p "$TC"
for d in "${DEBS[@]}"; do set -- $d; deb="$CACHE/dl/$(basename "$1")"
  if command -v dpkg-deb >/dev/null; then dpkg-deb -x "$deb" "$TC"
  else (cd "$TC" && ar x "$deb" && tar xf data.tar.* && rm -f data.tar.* control.tar.* debian-binary); fi
done
for t in gcc cpp; do ln -sf "x86_64-w64-mingw32-$t-win32" "$TC/usr/bin/x86_64-w64-mingw32-$t"; done
export PATH="$TC/usr/bin:$PATH"
export NSISDIR="$TC/usr/share/nsis"

echo "Host Python $PY_VER (runs pip + compileall)"
mkdir -p "$WORK/host" && tar xzf "$CACHE/dl/$HOSTPY_FILE" -C "$WORK/host"
HPY="$WORK/host/python/bin/python3"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONNOUSERSITE=1
"$HPY" -I -m pip install -q "$PEFILE_REQ"

STAGE="$WORK/Swale"
mkdir -p "$STAGE/bin"
echo "Windows Python $PY_VER"
tar xzf "$CACHE/dl/$WINPY_FILE" -C "$STAGE"            # -> Swale/python
SP="$STAGE/python/Lib/site-packages"

echo "Windows packages (pinned by hash) + Swale $VERSION"
"$HPY" -I -m pip install -q --no-cache-dir --upgrade --no-compile --target "$SP" \
    --platform win_amd64 --python-version 3.14 --implementation cp --abi cp314 --only-binary=:all: \
    --require-hashes -r "$HERE/requirements-windows.txt"
SRC="$WORK/src"; mkdir -p "$SRC"
tar -C "$REPO" --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc' \
    --exclude=build --exclude=dist --exclude='*.egg-info' -cf - . | tar -C "$SRC" -xf -
"$HPY" -I -m pip install -q --no-cache-dir --upgrade --no-compile --no-deps --target "$SP" "$SRC" \
    >"$WORK/pip-swale.log" 2>&1 || { cat "$WORK/pip-swale.log"; exit 1; }
rm -rf "$SRC" "$SP"/bin

echo "Trimming Python + PySide6 (keeping QtCore/Gui/Widgets/Svg + qwindows)"
"$HPY" -I "$HERE/trim_windows.py" "$STAGE/python"

echo "Tools: ffmpeg $FFMPEG_VER essentials, yt-dlp $YTDLP_VER, deno $DENO_VER"
T="$WORK/tools"; mkdir -p "$T"
"$HPY" -I -m zipfile -e "$CACHE/dl/$FFMPEG_FILE" "$T/ff"
FFB="$(dirname "$(find "$T/ff" -name ffmpeg.exe | head -1)")"
install -m644 "$FFB/ffmpeg.exe" "$FFB/ffprobe.exe" "$STAGE/bin/"
[ "$WITH_FFPLAY" = 1 ] && install -m644 "$FFB/ffplay.exe" "$STAGE/bin/"
mkdir -p "$STAGE/bin/licenses"
install -m644 "$FFB/../LICENSE" "$STAGE/bin/licenses/ffmpeg-LICENSE.txt"
[ -f "$FFB/../README.txt" ] && install -m644 "$FFB/../README.txt" "$STAGE/bin/licenses/ffmpeg-build-README.txt"
install -m644 "$CACHE/dl/yt-dlp-${YTDLP_VER}.exe" "$STAGE/bin/yt-dlp.exe"
"$HPY" -I -m zipfile -e "$CACHE/dl/deno-${DENO_VER}-x86_64-pc-windows-msvc.zip" "$T/deno"
install -m644 "$T/deno/deno.exe" "$STAGE/bin/deno.exe"
rm -rf "$T"

echo "Precompiling bytecode (Program Files is read-only for Swale)"
"$HPY" -I -m compileall -q -j0 --invalidation-mode unchecked-hash -s "$STAGE/python" -p "" \
    "$STAGE/python/Lib" >/dev/null

echo "Swale.exe launcher (mingw-w64, icon + version info)"
L="$WORK/launcher"; mkdir -p "$L"
cp "$REPO/swale/assets/swale.ico" "$HERE/swale.manifest" "$L/"
IFS=. read -r V1 V2 V3 <<<"$VERSION"
sed -e "s/@V1@/${V1:-0}/g; s/@V2@/${V2:-0}/g; s/@V3@/${V3:-0}/g; s/@VERSION@/$VERSION/g" "$HERE/swale.rc" > "$L/swale.rc"
(cd "$L" && x86_64-w64-mingw32-windres swale.rc -O coff -o res.o)
x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows -Wall -Wl,--no-insert-timestamp \
    -o "$STAGE/Swale.exe" "$HERE/launcher.c" "$L/res.o" -lole32 -luuid -lshell32
install -m644 "$HERE/Swale-debug.bat" "$STAGE/Swale-debug.bat"
install -m644 "$REPO/swale/assets/swale.ico" "$STAGE/swale.ico"
sed 's/$/\r/' "$REPO/LICENSE" > "$STAGE/LICENSE.txt"
sed -e "s/@VERSION@/$VERSION/g; s/@PY@/$PY_VER/g; s/@FFMPEG@/$FFMPEG_VER/g; s/@YTDLP@/$YTDLP_VER/g; s/@DENO@/$DENO_VER/g" \
    "$HERE/THIRD-PARTY-NOTICES.txt" | sed 's/$/\r/' > "$STAGE/THIRD-PARTY-NOTICES.txt"
sed -e "s/@VERSION@/$VERSION/g" "$HERE/README-windows.txt" | sed 's/$/\r/' > "$STAGE/README.txt"
rm -rf "$L"

find "$STAGE" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

SETUP="$OUTDIR/Swale-$VERSION-windows-x86_64-setup.exe"
ZIP=""
rm -f "$OUTDIR/Swale-$VERSION-windows-x86_64-portable.zip"
if [ "${PORTABLE_ZIP:-0}" = 1 ]; then
ZIP="$OUTDIR/Swale-$VERSION-windows-x86_64-portable.zip"
echo "Portable zip (PORTABLE_ZIP=1)"
"$HPY" -I - "$STAGE" "$ZIP" <<'PYEOF'
import os, sys, time, zipfile
src, out = sys.argv[1], sys.argv[2]
epoch = int(os.environ["SOURCE_DATE_EPOCH"])
stamp = time.gmtime(max(epoch, 315532800))[:6]
root = os.path.basename(src.rstrip("/"))
tmp = out + ".part"
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for d, dirs, files in os.walk(src):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            arc = os.path.join(root, os.path.relpath(p, src)).replace(os.sep, "/")
            zi = zipfile.ZipInfo(arc, stamp)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            with open(p, "rb") as fh:
                z.writestr(zi, fh.read(), compresslevel=9)
os.replace(tmp, out)
PYEOF
fi

echo "Installer (NSIS, solid LZMA)"
makensis -V4 -INPUTCHARSET UTF8 -DVERSION="$VERSION" -DSRCDIR="$STAGE" -DOUTFILE="$SETUP" "$HERE/installer.nsi" \
  > "$WORK/makensis.log" || { tail -40 "$WORK/makensis.log" >&2; exit 1; }
tail -3 "$WORK/makensis.log"

for f in $ZIP "$SETUP"; do
  s=$(stat -c %s "$f")
  echo "$(basename "$f"): $s bytes ($(awk "BEGIN{printf \"%.1f\", $s/1048576}") MiB)  sha256 $(sha256sum "$f" | cut -d' ' -f1)"
done

# Optional: split anything over SPLIT_LIMIT_MIB (default 100) into SPLIT_PART_MIB pieces
# (default 95) plus a join .bat, for transfer tools with a per-file size limit.
SPLIT_LIMIT_MIB=${SPLIT_LIMIT_MIB:-100}
SPLIT_PART_MIB=${SPLIT_PART_MIB:-95}
PARTS="$OUTDIR/Swale-$VERSION-windows-x86_64-parts"
if [ "$SPLIT_LIMIT_MIB" != 0 ]; then
  rm -rf "$PARTS"
  for f in $ZIP "$SETUP"; do
    [ "$(stat -c %s "$f")" -gt $((SPLIT_LIMIT_MIB * 1048576)) ] || continue
    mkdir -p "$PARTS"
    name=$(basename "$f")
    split -b "${SPLIT_PART_MIB}M" -d -a 3 --numeric-suffixes=1 "$f" "$PARTS/$name."
    list=$(cd "$PARTS" && ls "$name".[0-9][0-9][0-9] | paste -sd+)
    sha=$(sha256sum "$f" | cut -d' ' -f1)
    printf '@echo off\r\nrem Rebuilds %s from its parts (keep all parts in this folder).\r\ncd /d "%%~dp0"\r\ncopy /b %s "%s" >nul || (echo Join failed & pause & exit /b 1)\r\necho Expected SHA-256: %s\r\ncertutil -hashfile "%s" SHA256\r\npause\r\n' \
      "$name" "$list" "$name" "$sha" "$name" > "$PARTS/join-$name.bat"
    echo "$sha  $name" >> "$PARTS/SHA256SUMS.txt"
    (cd "$PARTS" && sha256sum "$name".[0-9][0-9][0-9] >> SHA256SUMS.txt)
  done
  [ -d "$PARTS" ] && { echo "Split parts in $PARTS:"; ls -l "$PARTS"; }
fi
