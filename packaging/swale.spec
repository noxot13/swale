# PyInstaller spec - one-folder build for Windows (and Linux AppImage staging).
#   pyinstaller packaging/swale.spec
# Ship ffmpeg.exe / ffprobe.exe / ffplay.exe and deno.exe next to swale.exe
# (packaging/bin/), Swale downloads its own yt-dlp on first use.
import os

block_cipher = None
here = os.path.abspath(os.path.join(SPECPATH, ".."))
bins = [(os.path.join(here, "packaging", "bin", f), ".") for f in
        ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe", "deno.exe")
        if os.path.exists(os.path.join(here, "packaging", "bin", f))]

a = Analysis(
    [os.path.join(here, "swale", "__main__.py")],
    pathex=[here],
    binaries=bins,
    datas=[(os.path.join(here, "swale", "assets"), "swale/assets")],
    hiddenimports=["swale.platform.linux", "swale.platform.windows", "swale.platform.shortcuts",
                   "swale.addons.official.tts", "swale.addons.official.tts.widget",
                   "swale.addons.official.tts.engine", "swale.addons.official.images",
                   "swale.addons.official.images.widget", "swale.addons.official.images.engine"],
    excludes=["tkinter"],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="swale", console=False,
          icon=os.path.join(here, "swale", "assets", "swale.ico")
          if os.path.exists(os.path.join(here, "swale", "assets", "swale.ico")) else None)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="swale")
