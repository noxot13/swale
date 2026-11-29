#!/usr/bin/env python3
"""Build the small update packages that go on a GitHub release next to the AppImage / setup .exe.

    python3 packaging/make-update-packages.py [OUT_DIR]

* swale-core-<ver>-rt<N>.zip - Swale's own code only (small core updates for the AppImage and
  the Windows version; RUNTIME N must match the runtime the AppImage / installer carries).
* swale-addon-<id>-<ver>.zip - one per official add-on (<id>/addon.json + code + notes/*.md).

Both are reproducible (fixed timestamps from SOURCE_DATE_EPOCH or the last commit).
Add their sha256 to the release's SHA256SUMS - Swale refuses a core package without one.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def epoch() -> int:
    if os.environ.get("SOURCE_DATE_EPOCH"):
        return int(os.environ["SOURCE_DATE_EPOCH"])
    try:
        return int(subprocess.check_output(["git", "-C", str(REPO), "log", "-1", "--format=%ct"], text=True))
    except (OSError, subprocess.SubprocessError, ValueError):
        return int((REPO / "swale" / "__init__.py").stat().st_mtime)


def addon_package(folder: Path, out_dir: Path, ep: int) -> Path:
    man = json.loads((folder / "addon.json").read_text(encoding="utf-8"))
    aid = man["id"]
    out = out_dir / f"swale-addon-{aid}-{man['version']}.zip"
    stamp = time.gmtime(max(ep, 315532800))[:6]
    tmp = out.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(folder.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or f.suffix in (".pyc", ".pyo"):
                continue
            zi = zipfile.ZipInfo(f"{aid}/{f.relative_to(folder).as_posix()}", stamp)
            zi.external_attr = 0o644 << 16
            z.writestr(zi, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp, out)
    return out


def main() -> int:
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else REPO.parent).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ["SWALE_NO_CORE_UPDATE"] = "1"
    import swale
    from swale.addons.official import inspect_package
    from swale.core import core_update
    ep = epoch()
    made = [core_update.build_package(REPO / "swale", out_dir, swale.__version__, swale.RUNTIME, ep)]
    core_update.inspect_package(made[0])
    for d in sorted((REPO / "swale" / "addons" / "official").iterdir()):
        if (d / "addon.json").is_file():
            p = addon_package(d, out_dir, ep)
            inspect_package(p)
            made.append(p)
    for p in made:
        print(f"{p}  ({p.stat().st_size / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
