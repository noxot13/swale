"""AppImage checks.

    python -m tests.test_appimage                       # distro hints + AppImage-aware code
    SWALE_APPIMAGE=/path/Swale-0.3.0-x86_64.AppImage python -m tests.test_appimage
                                                        # + the built AppImage itself
    SWALE_APPIMAGE_ADDON=1 ...                          # + real TTS add-on install inside it
                                                        #   (pip downloads; model reused, not downloaded)
The AppImage is run with --appimage-extract-and-run (no FUSE needed), offscreen and on a
private Xvfb, with a throw-away HOME.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V = re.search(r'__version__ = "([^"]+)"', (ROOT / "swale/__init__.py").read_text()).group(1)
APPIMAGE = os.environ.get("SWALE_APPIMAGE", "")
TMP = Path(tempfile.mkdtemp(prefix="swale-appimage-test-"))
results: list[tuple[str, bool, str]] = []
# 0.6: Qt Multimedia (GIF preview) is in, with the QtQuick / QtQml libs its FFmpeg plugin needs
BIG_QT = ("Qt6WebEngine", "Qt63D", "Qt6Quick3D", "Qt6Designer", "Qt6Pdf", "Qt6Charts", "Qt6DataVis", "Qt6Location")


def check(name):
    def deco(fn):
        t0 = time.time()
        print(f"... {name}", flush=True)
        try:
            info = fn()
            results.append((name, True, f"{info or ''} [{time.time() - t0:.1f}s]"))
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}"))
        return fn
    return deco


def clean_env(home: Path, **extra) -> dict:
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_DATA_HOME": str(home / ".local/share"), "XDG_CACHE_HOME": str(home / ".cache"),
           "XDG_RUNTIME_DIR": str(home / "run"), "LANG": "C.UTF-8", "QT_QPA_PLATFORM": "offscreen",
           "APPIMAGE_EXTRACT_AND_RUN": "1", "TMPDIR": str(TMP)}
    (home / "run").mkdir(parents=True, exist_ok=True)
    os.chmod(home / "run", 0o700)
    env.update(extra)
    return env


def elf_files(root: Path):
    for p in root.rglob("*"):
        if p.is_file() and not p.is_symlink():
            with open(p, "rb") as f:
                if f.read(4) == b"\x7fELF":
                    yield p


def glibc_max(path: Path) -> tuple[int, ...]:
    out = subprocess.run(["objdump", "-T", str(path)], capture_output=True, text=True).stdout
    vers = [tuple(int(x) for x in v.split(".")) for v in re.findall(r"GLIBC_(\d+(?:\.\d+)+)", out)]
    return max(vers) if vers else (0,)


def main() -> int:
    sys.path.insert(0, str(ROOT))

    # ------------------------------------------------------------------ code (any Python)
    @check("distro-aware install hints (pacman / apt / dnf / zypper) replace Arch-only text")
    def _():
        from swale.platform import pkg
        assert pkg.install_command("ffmpeg", "apt") == "sudo apt install ffmpeg"
        assert pkg.install_command("ffmpeg", "pacman") == "sudo pacman -S ffmpeg"
        assert pkg.install_command("ffmpeg", "dnf") == "sudo dnf install ffmpeg"
        assert pkg.install_command("python-pip", "apt") == "sudo apt install python3-pip"
        assert pkg.install_command("python-pip", "pacman") == "sudo pacman -S python-pip"
        assert pkg.install_command("yt-dlp", "pacman", upgrade=True) == "sudo pacman -Syu yt-dlp"
        assert pkg.install_command("ffmpeg", None) is None
        assert pkg.install_hint("ffmpeg", None) == "your package manager (ffmpeg)"
        hits = []
        for f in (ROOT / "swale").rglob("*.py"):
            for i, line in enumerate(f.read_text().splitlines(), 1):
                if re.search(r"sudo pacman -S\b", line) and f.name not in ("pkg.py",):
                    hits.append(f"{f.name}:{i}")
        assert not hits, hits
        return f"apt/pacman/dnf hints OK; this box -> {pkg.install_hint('ffmpeg')!r}"

    @check("AppImage desktop shortcut: Exec = the .AppImage, icon copied out of the (temporary) mount")
    def _():
        home = TMP / "sc-home"
        fake = TMP / "Swale-test.AppImage"
        fake.write_bytes(b"\x7fELF")
        env_backup = dict(os.environ)
        try:
            os.environ.update({"APPIMAGE": str(fake), "HOME": str(home),
                               "XDG_DATA_HOME": str(home / ".local/share"),
                               "XDG_CONFIG_HOME": str(home / ".config")})
            from swale.platform import shortcuts
            assert shortcuts.launcher_command() == [str(fake)]
            icon = shortcuts.icon_ref()
            assert icon == str(home / ".local/share/swale/icons/swale.png"), icon
            assert Path(icon).read_bytes() == (ROOT / "swale/assets/swale.png").read_bytes()
            p = shortcuts.create_desktop_shortcut(home / "Desktop")
            text = p.read_text()
            assert f"Exec={fake}" in text and f"Icon={icon}" in text, text
        finally:
            os.environ.clear(); os.environ.update(env_backup)
        return "Exec + persistent icon OK"

    @check("Notes: AppImage section is honest (system ffmpeg, Swale's own yt-dlp, deno, add-ons via own pip)")
    def _():
        from swale.ui.notes_tab import NOTES
        assert "AppImage</b> (any recent x86_64 distro" in NOTES
        assert "sudo apt install ffmpeg" in NOTES and "Update yt-dlp" in NOTES and "deno" in NOTES
        assert "the AppImage and the Windows installer bring" not in NOTES
        return "OK"

    @check("build script + AppRun + AppStream template are generic and pinned")
    def _():
        d = ROOT / "packaging/appimage"
        s = (d / "build-appimage.sh").read_text()
        for pin in ("PBS_SHA=", "TOOL_SHA=", "RUNTIME_SHA=", "PYSIDE_VER=", "libxcb-cursor0_"):
            assert pin in s, pin
        run = (d / "AppRun").read_text()
        assert "LD_LIBRARY_PATH" not in run.split("exec")[1] and "-I -m swale" in run
        assert os.access(d / "AppRun", os.X_OK) and os.access(d / "build-appimage.sh", os.X_OK)
        bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b"]), re.I)
        for f in d.iterdir():
            assert not bad.search(f.read_text()), f
        return "pins present, no env leaks, generic"

    if not APPIMAGE:
        print("SWALE_APPIMAGE not set - skipping the built-AppImage checks")
    else:
        ai = Path(APPIMAGE).resolve()
        ext = TMP / "extract"
        ext.mkdir()
        subprocess.run([str(ai), "--appimage-extract"], cwd=ext, check=True, capture_output=True,
                       env=clean_env(TMP / "h0"))
        root = ext / "squashfs-root"
        sp = next((root / "usr/python/lib").glob("python3.*")) / "site-packages"
        qt = sp / "PySide6/Qt"

        @check("AppImage file: ELF type-2 AppImage magic, executable, size")
        def _():
            head = ai.read_bytes()[:16]
            assert head[:4] == b"\x7fELF" and head[8:11] == b"AI\x02", head
            assert os.access(ai, os.X_OK)
            from swale.core.app_update import is_appimage_file
            assert is_appimage_file(ai)
            size = ai.stat().st_size
            return f"{size} bytes = {size / 2**20:.1f} MiB ({'under' if size < 100 * 2**20 else 'OVER'} 100 MiB)"

        @check("AppDir layout: AppRun, swale.desktop, icon + .DirIcon (Swale icon), AppStream, licence")
        def _():
            assert os.access(root / "AppRun", os.X_OK)
            assert os.readlink(root / ".DirIcon") == "swale.png"
            assert (root / "swale.png").read_bytes() == (ROOT / "swale/assets/swale.png").read_bytes()
            assert (root / "usr/share/icons/hicolor/scalable/apps/swale.svg").read_bytes() == \
                (ROOT / "swale/assets/swale.svg").read_bytes()
            desk = (root / "swale.desktop").read_text()
            assert "Exec=swale %U" in desk and "Icon=swale" in desk and f"X-AppImage-Version={V}" in desk
            if shutil.which("desktop-file-validate"):
                r = subprocess.run(["desktop-file-validate", str(root / "swale.desktop")], capture_output=True, text=True)
                assert r.returncode == 0 and "error" not in r.stdout.lower(), r.stdout
            meta = (root / "usr/share/metainfo/swale.appdata.xml").read_text()
            assert f'release version="{V}"' in meta and "<launchable type=\"desktop-id\">swale.desktop" in meta
            assert (root / "usr/share/LICENSE.swale").exists()
            return "OK (desktop-file-validate clean)"

        @check(f"bundle contents: Swale {V}, Python 3.14, PySide6 trimmed (QtMultimedia + FFmpeg plugin in; no WebEngine/3D/Designer), Pillow + pillow-heif, xcb+wayland+offscreen plugins, pip kept, no TTS baked in")
        def _():
            init = (sp / "swale/__init__.py").read_text()
            assert f'__version__ = "{V}"' in init
            libs = [p.name for p in (qt / "lib").iterdir()]
            big = [n for n in libs if any(b in n for b in BIG_QT)]
            assert not big, big
            for need in ("libQt6Core.so.6", "libQt6Gui.so.6", "libQt6Widgets.so.6", "libQt6Svg.so.6",
                         "libQt6XcbQpa.so.6", "libQt6WaylandClient.so.6", "libxcb-cursor.so.0"):
                assert need in libs, need
            plats = sorted(p.name for p in (qt / "plugins/platforms").iterdir())
            assert plats == ["libqminimal.so", "libqoffscreen.so", "libqwayland.so", "libqxcb.so"], plats
            assert (qt / "plugins/imageformats/libqsvg.so").exists() and (qt / "plugins/iconengines/libqsvgicon.so").exists()
            assert (qt / "plugins/wayland-shell-integration").is_dir()
            assert "libQt6Multimedia.so.6" in libs and (qt / "plugins/multimedia/libffmpegmediaplugin.so").exists()
            assert (sp / "PySide6/QtMultimedia.abi3.so").exists()
            assert (sp / "PySide6/QtNetwork.abi3.so").exists(), "QtMultimedia's binding imports QtNetwork"
            assert (qt / "plugins/imageformats/libqgif.so").exists() and (qt / "plugins/imageformats/libqwebp.so").exists()
            assert (sp / "PIL").is_dir() and (sp / "pillow_heif").is_dir()
            assert (sp / "pip").is_dir()
            for mod in ("onnxruntime", "kokoro_onnx", "numpy", "torch"):
                assert not (sp / mod).exists(), mod
            mods = sorted(p.name.split(".")[0] for p in (sp / "PySide6").glob("Qt*.abi3.so"))
            mb = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink()) / 2**20
            return f"PySide6 modules {mods}; platforms {plats}; AppDir {mb:.0f} MiB unpacked"

        @check("zero missing shared libraries (ldd on every ELF: Python, PySide6, Qt libs + all plugins)")
        def _():
            missing, n = [], 0
            env = {"PATH": "/usr/bin:/bin"}
            for f in elf_files(root):
                n += 1
                e = env
                if f.name == "playerctl":       # runs with LD_LIBRARY_PATH=<AppDir>/usr/lib (playerctl_bundle)
                    e = dict(env, LD_LIBRARY_PATH=str(root / "usr/lib"))
                r = subprocess.run(["ldd", str(f)], capture_output=True, text=True, env=e)
                for line in r.stdout.splitlines():
                    if "not found" in line:
                        missing.append(f"{f.relative_to(root)}: {line.strip()}")
            assert not missing, "\n".join(missing[:20])
            return f"{n} ELF files, 0 'not found'"

        @check("glibc: max GLIBC_* symbol version over every bundled ELF <= 2.35 (Ubuntu / Pop!_OS 22.04)")
        def _():
            worst, by = (0,), {}
            for f in elf_files(root):
                v = glibc_max(f)
                by[str(f.relative_to(root))] = v
                worst = max(worst, v)
            py = glibc_max(root / "usr/python/bin/python3.14")
            rt = subprocess.run(["file", str(ai)], capture_output=True, text=True).stdout
            assert "static" in rt, rt          # the type2 runtime needs no glibc at all
            assert worst <= (2, 35), [k for k, v in by.items() if v == worst][:5]
            top = sorted({k.split("/")[-1] for k, v in by.items() if v == worst})[:4]
            return (f"max GLIBC_{'.'.join(map(str, worst))} ({', '.join(top)}); python3.14 GLIBC_"
                    f"{'.'.join(map(str, py))}; runtime static (no glibc)")

        h = TMP / "home"

        @check("AppImage --version and --check (extract-and-run, clean HOME) exit 0")
        def _():
            r = subprocess.run([str(ai), "--appimage-extract-and-run", "--version"], capture_output=True, text=True,
                               env=clean_env(h), timeout=120)
            assert r.returncode == 0 and r.stdout.strip() == f"Swale {V}", (r.returncode, r.stdout, r.stderr)
            r2 = subprocess.run([str(ai), "--appimage-extract-and-run", "--check"], capture_output=True, text=True,
                                env=clean_env(h), timeout=120)
            assert r2.returncode == 0 and r2.stdout.startswith(f"Swale {V}") and "ffmpeg" in r2.stdout, r2
            return f"{r.stdout.strip()}; --check: {len(r2.stdout.splitlines())} lines"

        def launch(env, secs=8.0):
            import signal
            logf = TMP / f"launch-{time.time():.0f}.log"
            with open(logf, "w") as fh:
                p = subprocess.Popen([str(ai), "--appimage-extract-and-run"], stdout=fh, stderr=subprocess.STDOUT,
                                     env=env, start_new_session=True)
                time.sleep(secs)
                alive = p.poll() is None
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL); p.wait()
            out = "\n".join(l for l in logf.read_text(errors="replace").splitlines()
                            if not l.startswith(("Unknown property", "This plugin does not support")))
            return alive, p.returncode, out

        @check("AppImage starts the full GUI (offscreen), stays up, no traceback, stops on SIGTERM")
        def _():
            alive, rc, out = launch(clean_env(h))
            assert alive, out
            assert "Traceback" not in out and "Error" not in out, out
            assert (h / ".config/swale/settings.json").exists()
            return f"up for 8 s, rc after SIGTERM={rc}, settings.json written"

        @check("AppImage on a real X server (private Xvfb): xcb platform plugin loads")
        def _():
            if not shutil.which("Xvfb"):
                return "SKIPPED (no Xvfb)"
            disp = ":57"
            xv = subprocess.Popen(["Xvfb", disp, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                time.sleep(1.5)
                env = clean_env(h, DISPLAY=disp, QT_QPA_PLATFORM="xcb", QT_DEBUG_PLUGINS="0")
                alive, rc, out = launch(env)
                assert alive, out
                assert "Traceback" not in out and "Could not load the Qt platform plugin" not in out, out
                win = subprocess.run(["xwininfo", "-display", disp, "-root", "-tree"], capture_output=True,
                                     text=True).stdout if shutil.which("xwininfo") else ""
                seen = "Swale" in win
            finally:
                xv.terminate(); xv.wait()
            return "xcb OK" + (" - 'Swale' window mapped" if seen else "")

        inner = textwrap.dedent('''
            import os, sys
            from pathlib import Path
            from PySide6.QtWidgets import QApplication
            import PySide6, swale
            app = QApplication(["swale"])
            from swale.theme import apply_theme; apply_theme(app)
            from swale.app import MainWindow
            w = MainWindow(first_run_prompts=False); w.show()
            for _ in range(20): app.processEvents()
            print("TABS", w.tab_titles())
            print("VERSION", swale.__version__, w.windowTitle())
            print("PYSIDE", PySide6.__version__, PySide6.__file__)
            print("PY", sys.version.split()[0], sys.executable)
            from swale.core.app_update import install_method; print("METHOD", install_method())
            from swale.addons import official as o      # 0.7.0: add-ons are separate downloads
            print("ADDONS", sorted((a.id, type(a).__name__) for a in o.official_addons()))
            print("SHIPPED", [d for d in ("tts", "images") if (Path(o.__file__).parent / d).exists()])
            w.close(); app.quit()
        ''')
        script = TMP / "inner.py"
        script.write_text(inner)
        apy = root / "usr/python/bin/python3"

        @check(f"MainWindow in the AppImage's own Python: 6 tabs, v{V}, PySide6 from inside the AppDir, update method 'appimage'")
        def _():
            r = subprocess.run([str(apy), "-I", str(script)], capture_output=True, text=True, timeout=120,
                               env=clean_env(h, APPIMAGE=str(ai), APPDIR=str(root)))
            out = r.stdout
            assert r.returncode == 0, r.stdout + r.stderr
            tabs = eval(re.search(r"TABS (.*)", out).group(1))  # noqa: S307 - our own output
            assert tabs == ["Downloader", "Recorder", "Converter", "Add-ons", "Settings", "Notes"], tabs
            assert f"VERSION {V}" in out and str(root) in re.search(r"PYSIDE (.*)", out).group(1)
            assert "METHOD appimage" in out
            assert "ADDONS [('images', 'MissingAddon'), ('tts', 'MissingAddon')]" in out and "SHIPPED []" in out, out
            return f"tabs={tabs}; " + re.search(r"PY (\S+)", out).group(0)

        @check("GIF preview + Images section in the AppImage's own Python: QtMultimedia decodes frames, Pillow writes HEIC / AVIF / WebP")
        def _():
            clip = TMP / "clip.mp4"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                            "-t", "2", "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=60)
            mm = TMP / "mm.py"
            mm.write_text(textwrap.dedent(f'''
                from PySide6.QtWidgets import QApplication
                from PySide6.QtCore import QUrl, QTimer
                from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
                app = QApplication([])
                p = QMediaPlayer(); s = QVideoSink(); p.setVideoSink(s); got = []
                s.videoFrameChanged.connect(lambda f: got.append(f.toImage().width()))
                p.mediaStatusChanged.connect(lambda st: p.pause() if st == QMediaPlayer.MediaStatus.LoadedMedia else None)
                p.setSource(QUrl.fromLocalFile({str(clip)!r}))
                QTimer.singleShot(4000, app.quit); app.exec()
                print("FRAMES", len(got), got[:1], "DUR", p.duration())
                import swale.core.imageconv as ic, swale.ui.gif_section as gs
                print("CAPS", sorted(k for k, v in ic.capabilities().items() if v[0]), "PLAYER", gs.HAVE_MULTIMEDIA)
            '''))
            r = subprocess.run([str(apy), "-I", str(mm)], capture_output=True, text=True, timeout=120,
                               env=clean_env(h, QT_QPA_PLATFORM="offscreen", APPDIR=str(root)))
            out = r.stdout
            assert r.returncode == 0, r.stdout + r.stderr[-2000:]
            m = re.search(r"FRAMES (\d+) \[(\d+)\] DUR (\d+)", out)
            assert m and int(m.group(1)) >= 1 and m.group(2) == "320" and int(m.group(3)) >= 1900, out
            caps = eval(re.search(r"CAPS (\[.*?\])", out).group(1))  # noqa: S307 - our own output
            for f in ("png", "jpg", "webp", "avif", "heic", "bmp", "tiff", "ico", "gif"):
                assert f in caps, (f, caps)
            assert "PLAYER True" in out, out
            return f"{m.group(1)} frame(s) 320 px, {m.group(3)} ms; formats {len(caps)}"

        if os.environ.get("SWALE_APPIMAGE_ADDON") and os.environ.get("SWALE_KOKORO_DIR"):
            @check("TTS add-on installs inside the AppImage with its bundled pip (model reused from ~/TTS), then renders speech + ambience")
            def _():
                ah = TMP / "addon-home"
                (ah / "TTS").mkdir(parents=True)
                os.symlink(os.environ["SWALE_KOKORO_DIR"], ah / "TTS" / "kokoro")
                code = textwrap.dedent('''
                    import threading, sys
                    from swale.settings import Settings
                    from swale.paths import config_dir
                    from swale.addons.official.tts import TTSAmbienceAddon, models
                    models.bind_settings(Settings(config_dir() / "settings.json"))
                    a = TTSAmbienceAddon()
                    log = []
                    a.install(lambda p, m: None, log.append, threading.Event())
                    print("INSTALLED", a.runtime_installed(), a.models_installed())
                    print("MODELDIR", models.active_dir())
                    print("DOWNLOADS", [l for l in log if l.startswith("Downloading http")])
                    from swale.addons.official.tts import engine
                    out = sys.argv[1]
                    engine.render(engine.TTSJob("Hello from the AppImage.", out,
                        preset=engine.VoicePreset.from_mix([("af_heart", 0.7), ("am_michael", 0.3)]),
                        ambience=engine.Ambience(volume_db=-22, source="builtin", kind="pink")))
                    print("RENDERED", out)
                ''')
                s2 = TMP / "addon.py"; s2.write_text(code)
                out = TMP / "hello.mp3"
                env = clean_env(ah, APPIMAGE=str(ai))
                r = subprocess.run([str(apy), "-I", str(s2), str(out)], capture_output=True, text=True,
                                   timeout=900, env=env)
                assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
                assert "INSTALLED True True" in r.stdout and "DOWNLOADS []" in r.stdout, r.stdout
                assert "/TTS/kokoro" in r.stdout
                pylib = ah / ".local/share/swale/addons/tts/pylib"
                assert (pylib / "onnxruntime").is_dir() and (pylib / "kokoro_onnx").is_dir()
                dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                      str(out)], capture_output=True, text=True).stdout.strip()
                assert float(dur) > 1.0
                return f"pip --target into ~/.local/share/swale/addons/tts/pylib; model reused (0 downloads); hello.mp3 {float(dur):.1f}s"

    print(f"Swale AppImage tests (Python {sys.version.split()[0]})")
    ok = 0
    for name, passed, info in results:
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {info}")
        ok += passed
    print(f"{ok}/{len(results)} passed")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
