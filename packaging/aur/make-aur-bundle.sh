#!/usr/bin/env bash
# Build swale-<ver>.tar.gz and an AUR folder (PKGBUILD with exact sha256 + .SRCINFO + tarball).
# The PKGBUILD source URL is the GitHub Release asset of the same tarball.
# Usage: packaging/aur/make-aur-bundle.sh [output-dir]   (default: the folder above the repo)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
out="$(cd "${1:-$repo/..}" && pwd)"
ver="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$repo/swale/__init__.py")"
name="swale-$ver"
tarball="$out/$name.tar.gz"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir "$stage/$name"
tar -C "$repo" --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc' \
    --exclude=dist --exclude=build --exclude='*.egg-info' -cf - . | tar -C "$stage/$name" -xf -
# reproducible-ish archive: fixed order, owner and mtime
tar -C "$stage" --sort=name --owner=0 --group=0 --numeric-owner --mtime="@${SOURCE_DATE_EPOCH:-0}" \
    -cf - "$name" | gzip -n -9 > "$tarball"
sha="$(sha256sum "$tarball" | cut -d' ' -f1)"
aur="$out/swale-aur-$ver"
rm -rf "$aur"
mkdir -p "$aur"
sed -e "s/^pkgver=.*/pkgver=$ver/" -e "s/^sha256sums=.*/sha256sums=('$sha')/" \
    "$here/PKGBUILD" > "$aur/PKGBUILD"
cp "$tarball" "$aur/"
# .SRCINFO (same content `makepkg --printsrcinfo` produces for this PKGBUILD)
(
  cd "$aur"
  # shellcheck disable=SC1091
  source ./PKGBUILD
  {
    echo "pkgbase = $pkgname"
    printf '\tpkgdesc = %s\n' "$pkgdesc"
    printf '\tpkgver = %s\n' "$pkgver"
    printf '\tpkgrel = %s\n' "$pkgrel"
    [ -n "${url:-}" ] && printf '\turl = %s\n' "$url"
    for a in "${arch[@]}"; do printf '\tarch = %s\n' "$a"; done
    for l in "${license[@]}"; do printf '\tlicense = %s\n' "$l"; done
    for d in "${makedepends[@]}"; do printf '\tmakedepends = %s\n' "$d"; done
    for d in "${depends[@]}"; do printf '\tdepends = %s\n' "$d"; done
    for d in "${optdepends[@]}"; do printf '\toptdepends = %s\n' "$d"; done
    for s in "${source[@]}"; do printf '\tsource = %s\n' "$s"; done
    for s in "${sha256sums[@]}"; do printf '\tsha256sums = %s\n' "$s"; done
    echo
    echo "pkgname = $pkgname"
  } > .SRCINFO
)
echo "tarball: $tarball"
echo "sha256:  $sha"
echo "aur dir: $aur"
