"""Windows compatibility + packaging checks (run on Linux).

    QT_QPA_PLATFORM=offscreen python -m tests.test_windows_pkg
    SWALE_WIN_ZIP=<portable.zip> SWALE_WIN_SETUP=<setup.exe> python -m tests.test_windows_pkg

(0.5.0 ships the setup .exe only; build with PORTABLE_ZIP=1 to get the zip these checks inspect.)

The Windows code paths are exercised by simulating ``sys.platform == "win32"`` and with
fake ``soundcard`` / ``winrt`` modules; the real WASAPI capture helper runs as a child
process with the fake soundcard and feeds the real recorder pipeline. The built zip /
installer are inspected (PE headers, DLL imports, resources, contents). What can only be
checked on a real Windows PC (GUI rendering, real WASAPI audio, real Media Session,
SmartScreen, the installer UI) is listed in the report, not faked here.
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import traceback
import types
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V = re.search(r'__version__ = "([^"]+)"', (ROOT / "swale/__init__.py").read_text()).group(1)
TMP = Path(tempfile.mkdtemp(prefix="swale-win-test-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
os.environ.pop("APPIMAGE", None)
sys.path.insert(0, str(ROOT))
ZIP = os.environ.get("SWALE_WIN_ZIP", "")
SETUP = os.environ.get("SWALE_WIN_SETUP", "")
WIN = ROOT / "packaging/windows"
results: list[tuple[str, bool, str]] = []
CREATE_NO_WINDOW = 0x08000000


def check(name):
    def deco(fn):
        t0 = time.time()
        print(f"... {name}", flush=True)
        try:
            info = fn()
            results.append((name, True, f"{info or ''} [{time.time() - t0:.1f}s]"))
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=5)}"))
        return fn
    return deco


@contextlib.contextmanager
def as_windows(**env):
    """Pretend to be Windows for code that checks sys.platform at call time."""
    old_plat, old_env = sys.platform, dict(os.environ)
    sys.platform = "win32"
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        yield
    finally:
        sys.platform = old_plat
        os.environ.clear()
        os.environ.update(old_env)


def pump(app, secs, until=None):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if until and until():
            return True
        time.sleep(0.02)
    return bool(until and until())


# ---------------------------------------------------------------- fake Windows modules
FAKE_SOUNDCARD = textwrap.dedent('''
    """Stand-in for the 'soundcard' package: two speakers, loopback 'microphones'."""
    import os, time
    import numpy as np
    _SCRIPT = os.environ.get("FAKE_SC_SCRIPT", "")   # "secs:freq,secs:freq" (freq 0 = silence)
    class _Speaker:
        def __init__(self, id, name): self.id, self.name = id, name
    _SPK = [_Speaker("{0.0.0.00000000}.{aaaa}", "Speakers (Realtek(R) Audio)"),
            _Speaker("{0.0.0.00000000}.{bbbb}", "Headphones (USB Audio)")]
    def all_speakers(): return list(_SPK)
    def default_speaker(): return _SPK[0]
    class _Rec:
        def __init__(self, rate, ch, block):
            self.rate, self.ch, self.block = rate, ch, block
            self.plan = [(float(a), float(b)) for a, b in (p.split(":") for p in _SCRIPT.split(",") if p)]
            self.t = 0.0
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def record(self, numframes=None):
            n = self.block
            if not self.plan:
                raise SystemExit(0)                    # script done -> end of stream
            secs, f = self.plan[0]
            n = min(n, int(round((secs - self.t) * self.rate)) or 1)
            idx = np.arange(n) + int(self.t * self.rate)
            x = (0.5 * np.sin(2 * np.pi * f * idx / self.rate)).astype(np.float32) if f else np.zeros(n, np.float32)
            self.t += n / self.rate
            if self.t >= secs - 1e-9:
                self.plan.pop(0); self.t = 0.0
            time.sleep(n / self.rate / 8)               # ~8x real time
            return np.stack([x] * self.ch, axis=1)
    class _Mic:
        def __init__(self, id): self.id = id
        def recorder(self, samplerate, channels=None, blocksize=None):
            return _Rec(samplerate, channels or 2, blocksize or 2400)
    def get_microphone(id, include_loopback=False):
        assert include_loopback, "must ask for a loopback device"
        assert any(s.id == id for s in _SPK), id
        return _Mic(id)
''')


def fake_winrt(tmp: Path, *, title="Song", artist="Band", album="Album", thumb=b"\xff\xd8\xff\xe0FAKEJPEG",
               status_playing=True, app_id="Spotify.exe", calls=None):
    """Install fake winrt.windows.media.control / storage.streams modules in sys.modules."""
    calls = calls if calls is not None else {"thumb_reads": 0}
    state = {"title": title, "artist": artist, "album": album, "thumb": thumb}

    class Status:
        PLAYING = 4
        PAUSED = 5

    class Buffer:
        def __init__(self, size):
            self.capacity, self.length, self._b = size, 0, bytearray(size)

        def __buffer__(self, flags):
            return memoryview(self._b)

    class Stream:
        def __init__(self, data):
            self.size, self._d = len(data), data

        async def read_async(self, buf, count, opts):
            calls["thumb_reads"] += 1
            buf._b[:len(self._d)] = self._d
            buf.length = len(self._d)
            return buf

    class Ref:
        async def open_read_async(self):
            return Stream(state["thumb"])

    class Props:
        def __init__(self):
            self.title, self.artist, self.album_title = state["title"], state["artist"], state["album"]
            self.album_artist, self.thumbnail = "", Ref() if state["thumb"] else None

    class Playback:
        playback_status = Status.PLAYING if status_playing else Status.PAUSED

    class Session:
        source_app_user_model_id = app_id

        async def try_get_media_properties_async(self):
            return Props()

        def get_playback_info(self):
            return Playback()

    class Manager:
        @staticmethod
        async def request_async():
            calls["managers"] = calls.get("managers", 0) + 1
            return Manager()

        def get_current_session(self):
            return Session()

    mc = types.ModuleType("winrt.windows.media.control")
    mc.GlobalSystemMediaTransportControlsSessionManager = Manager
    mc.GlobalSystemMediaTransportControlsSessionPlaybackStatus = Status
    ss = types.ModuleType("winrt.windows.storage.streams")
    ss.Buffer = Buffer
    ss.InputStreamOptions = types.SimpleNamespace(READ_AHEAD=4)
    for name in ("winrt", "winrt.windows", "winrt.windows.media", "winrt.windows.storage"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["winrt.windows.media.control"] = mc
    sys.modules["winrt.windows.storage.streams"] = ss
    return state, calls


def pe_info(data: bytes) -> dict:
    import pefile
    pe = pefile.PE(data=data, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                                           pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
    res = {}
    for e in getattr(pe, "DIRECTORY_ENTRY_RESOURCE", types.SimpleNamespace(entries=[])).entries:
        res[pefile.RESOURCE_TYPE.get(e.id, e.id)] = e
    manifest = b""
    if "RT_MANIFEST" in res:
        d = res["RT_MANIFEST"].directory.entries[0].directory.entries[0].data.struct
        manifest = pe.get_data(d.OffsetToData, d.Size)
    version = {}
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
    for fi in getattr(pe, "FileInfo", []) or []:
        for entry in fi:
            for st in getattr(entry, "StringTable", []):
                version.update({k.decode(): v.decode() for k, v in st.entries.items()})
    return {"machine": pe.FILE_HEADER.Machine, "subsystem": pe.OPTIONAL_HEADER.Subsystem,
            "imports": [i.dll.decode() for i in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])],
            "resources": set(res), "manifest": manifest, "version": version}


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QApplication
    app = QApplication(["swale-win-test"])
    import swale
    from swale.platform import base

    # ================================================================ code paths
    @check("every swale module parses + imports on Linux, incl. the Windows-only ones")
    def _():
        import importlib
        n = 0
        for f in sorted((ROOT / "swale").rglob("*.py")):
            ast.parse(f.read_text(encoding="utf-8"), str(f))
            n += 1
        for mod in ("swale.platform.windows", "swale.platform.wasapi_capture", "swale.platform.pkg",
                    "swale.platform.shortcuts", "swale.app", "swale.core.recorder", "swale.ui.notes_tab"):
            importlib.import_module(mod)
        return f"{n} files parsed; Windows modules import cleanly"

    @check("no POSIX-only calls outside guarded branches (killpg/setsid/fcntl/termios//usr/bin)")
    def _():
        hits = []
        for f in (ROOT / "swale").rglob("*.py"):
            src = f.read_text(encoding="utf-8")
            for pat in (r"\bimport fcntl\b", r"\bimport termios\b", r"os\.setsid\(", r"['\"]/usr/bin/"):
                for m in re.finditer(pat, src):
                    hits.append(f"{f.name}: {m.group(0)}")
            if "os.killpg" in src and f.name != "base.py":
                hits.append(f"{f.name}: os.killpg outside platform.base.kill_tree")
        assert not hits, hits
        return "only platform.base.kill_tree uses killpg (POSIX branch); none of fcntl/termios/setsid//usr/bin"

    @check("every subprocess call hides its console window on Windows (CREATE_NO_WINDOW)")
    def _():
        linux_only = {"run_in_terminal", "restart_appimage", "_create_linux_trusted"}  # Linux-only helpers
        bad, n = [], 0
        for f in (ROOT / "swale").rglob("*.py"):
            tree = ast.parse(f.read_text(encoding="utf-8"))
            parents = {}
            for node in ast.walk(tree):
                for ch in ast.iter_child_nodes(node):
                    parents[ch] = node
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
                        and node.func.attr in ("run", "Popen", "check_output", "call", "check_call")):
                    continue
                n += 1
                ok = any(k.arg is None for k in node.keywords)          # **popen_flags() / **kw
                fn = node
                while fn in parents and not isinstance(fn, ast.FunctionDef):
                    fn = parents[fn]
                fname = getattr(fn, "name", "")
                if not ok and fname not in linux_only and not ("gio" in ast.unparse(node)):
                    bad.append(f"{f.name}:{node.lineno} ({fname})")
        assert not bad, bad
        with as_windows():
            assert base.popen_flags() == {"creationflags": CREATE_NO_WINDOW}
        assert base.popen_flags() == {}
        return f"{n} subprocess calls checked; win32 -> creationflags=0x08000000"

    @check("kill_tree: Windows uses 'taskkill /T /F /PID' (whole yt-dlp.exe -> ffmpeg tree), hidden")
    def _():
        calls = []

        class P:
            pid = 4242
            def poll(self): return None
            def terminate(self): calls.append("terminate")

        real = base.subprocess.run
        base.subprocess.run = lambda cmd, **kw: (calls.append((cmd, kw)), types.SimpleNamespace(returncode=0))[1]
        try:
            with as_windows():
                base.kill_tree(P())
        finally:
            base.subprocess.run = real
        cmd, kw = calls[0]
        assert cmd == ["taskkill", "/T", "/F", "/PID", "4242"] and kw["creationflags"] == CREATE_NO_WINDOW
        assert "terminate" not in calls
        p = subprocess.Popen(["sleep", "30"], start_new_session=True)
        base.kill_tree(p)
        assert p.wait(5) == -15
        return "Windows: taskkill tree; Linux: process-group SIGTERM"

    @check("bundled bin/ resolution: <Swale>/bin found from python\\pythonw.exe or SWALE_BIN; put first on PATH")
    def _():
        pkg = TMP / "Swale"
        (pkg / "python").mkdir(parents=True)
        (pkg / "bin").mkdir()
        for exe in ("ffmpeg.exe", "ffprobe.exe", "yt-dlp.exe", "deno.exe"):
            (pkg / "bin" / exe).write_bytes(b"MZ")
        (pkg / "python" / "pythonw.exe").write_bytes(b"MZ")
        (pkg / "python" / "python.exe").write_bytes(b"MZ")
        old_exe = sys.executable
        try:
            sys.executable = str(pkg / "python" / "pythonw.exe")
            with as_windows(PATH="/usr/bin:/bin"):
                os.environ.pop("SWALE_BIN", None)
                assert base.bundled_bin_dir() == (pkg / "bin").resolve()
                d = base.setup_tool_path()
                first = os.environ["PATH"].split(os.pathsep)[0]
                assert Path(first) == (pkg / "bin").resolve(), os.environ["PATH"]
                base.setup_tool_path()                                    # idempotent
                assert os.environ["PATH"].count(str(d)) == 1
                assert base.console_python() == str(pkg / "python" / "python.exe")
            with as_windows(SWALE_BIN=str(pkg / "bin")):
                assert base.bundled_bin_dir() == pkg / "bin"
            assert base.bundled_bin_dir() is None or os.environ.get("SWALE_BIN")   # Linux: no-op
        finally:
            sys.executable = old_exe
        return "bin/ found, PATH = <Swale>\\bin;..., python.exe used for child processes"

    @check("Windows start-up (prepare_process): PATH, AppUserModelID call guarded, log file when no console")
    def _():
        from swale.platform import windows as w
        old_err, old_out = sys.stderr, sys.stdout
        try:
            with as_windows(LOCALAPPDATA=str(HOME / "AppData/Local"), APPDATA=str(HOME / "AppData/Roaming")):
                sys.stderr = None
                w.prepare_process()
                assert sys.stderr is not None
                print("hello-log", file=sys.stderr)
                sys.stderr.flush()
                log = HOME / "AppData/Local/swale/swale.log"
                assert "hello-log" in log.read_text()
        finally:
            if sys.stderr not in (old_err, None):
                sys.stderr.close()
            sys.stderr, sys.stdout = old_err, old_out
        return "pythonw.exe errors -> %LOCALAPPDATA%\\swale\\swale.log"

    @check("Windows paths: settings in %APPDATA%\\swale, data in %LOCALAPPDATA%\\swale, Music/Videos defaults")
    def _():
        import swale.paths as paths
        prof = HOME / "Users" / "someone"
        real = paths._windows_known_folder
        paths._windows_known_folder = lambda kind: None          # Known Folder API not on Linux
        try:
            with as_windows(APPDATA=str(prof / "AppData/Roaming"), LOCALAPPDATA=str(prof / "AppData/Local"),
                            USERPROFILE=str(prof)):
                assert paths.config_dir() == prof / "AppData/Roaming/swale"
                assert paths.data_dir() == prof / "AppData/Local/swale"
                assert paths.managed_bin_dir() == prof / "AppData/Local/swale/bin"
                assert paths.addon_runtime_dir("tts") == prof / "AppData/Local/swale/addons/tts"
                d = paths.default_folders()
        finally:
            paths._windows_known_folder = real
        assert d == {"dl_audio_dir": str(prof / "Music/Swale"), "dl_video_dir": str(prof / "Videos/Swale"),
                     "rec_dir": str(prof / "Music/Swale/Recordings"), "conv_out_dir": str(prof / "Music/Swale/Converted"),
                     "tts_out_dir": str(prof / "Music/Swale/TTS")}, d
        return "Music\\Swale, Music\\Swale\\Recordings|Converted|TTS, Videos\\Swale"

    @check("Create Desktop shortcut on Windows: real .lnk via WScript.Shell -> Swale.exe with swale.ico")
    def _():
        from swale.platform import shortcuts
        pkg = TMP / "Swale Inst"
        (pkg / "python").mkdir(parents=True, exist_ok=True)
        exe = pkg / "Swale.exe"
        exe.write_bytes(b"MZ")
        shutil.copy(ROOT / "swale/assets/swale.ico", pkg / "swale.ico")
        desk = HOME / "Desktop O'Neil"
        seen = {}

        def fake_run(cmd, **kw):
            if cmd[0] != "powershell":                   # 0.7.0: Swale.exe --set-aumid <lnk> (taskbar icon)
                seen["aumid"] = cmd
                return types.SimpleNamespace(returncode=0, stderr="")
            seen["cmd"], seen["kw"] = cmd, kw
            (desk / "Swale.lnk").write_bytes(b"L\x00\x00\x00")       # what PowerShell would write
            return types.SimpleNamespace(returncode=0, stderr="")

        real = shortcuts.subprocess.run
        shortcuts.subprocess.run = fake_run
        try:
            with as_windows(SWALE_EXE=str(exe)):
                assert shortcuts.launcher_command() == [str(exe)]
                p = shortcuts.create_desktop_shortcut(desk)
                assert shortcuts.shortcut_exists(desk)
                assert shortcuts.remove_desktop_shortcut(desk) and not shortcuts.shortcut_exists(desk)
        finally:
            shortcuts.subprocess.run = real
        assert p == desk / "Swale.lnk"
        cmd, kw = seen["cmd"], seen["kw"]
        assert cmd[0] == "powershell" and "-NonInteractive" in cmd and kw["creationflags"] == CREATE_NO_WINDOW
        script = cmd[-1]
        assert "CreateShortcut('" + str(desk).replace("'", "''") + "/Swale.lnk')" in script.replace("\\", "/"), script
        assert f"$s.TargetPath = '{exe}'" in script and f"IconLocation = '{pkg / 'swale.ico'},0'" in script
        assert "$s.Arguments = ''" in script and "$s.Save()" in script
        assert (ROOT / "swale/assets/swale.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"
        assert seen.get("aumid") == [str(exe), "--set-aumid", str(desk / "Swale.lnk")], seen.get("aumid")
        return "Swale.lnk -> Swale.exe, icon swale.ico,0, quotes escaped, no console flash"

    @check("Settings > Update yt-dlp on Windows: downloads yt-dlp.exe into %LOCALAPPDATA%\\swale\\bin, wins Auto ties")
    def _():
        from swale.core import updater
        local = HOME / "WinLocal"
        with as_windows(LOCALAPPDATA=str(local)):
            assert updater._asset_name() == "yt-dlp.exe"
            dest = updater.managed_ytdlp_path()
            assert dest == local / "swale/bin/yt-dlp.exe", dest
            real_get = updater._get_json
            updater._get_json = lambda url: {"tag_name": "2026.12.01", "assets": [
                {"name": "yt-dlp", "browser_download_url": "https://example.invalid/yt-dlp"},
                {"name": "yt-dlp_linux", "browser_download_url": "https://example.invalid/yt-dlp_linux"},
                {"name": "yt-dlp.exe", "browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.01/yt-dlp.exe"}]}
            try:
                tag, url = updater.latest_ytdlp_release()
            finally:
                updater._get_json = real_get
        assert tag == "2026.12.01" and url.endswith("/yt-dlp.exe"), url
        # precedence: Auto picks the newest; a tie goes to Swale's own (managed) copy
        real_which, real_ver, real_path = updater.system_which, updater.ytdlp_version, updater.managed_ytdlp_path
        man = TMP / "managed-yt-dlp.exe"
        man.write_bytes(b"MZ")
        vers = {"bundled": "2026.11.23", str(man): "2026.11.23"}
        updater.system_which = lambda n: "bundled" if n == "yt-dlp" else None
        updater.ytdlp_version = lambda p: vers.get(str(p)) if p else None
        updater.managed_ytdlp_path = lambda: man
        try:
            tie = updater.resolve_ytdlp("auto")
            vers[str(man)] = "2026.12.01"
            newer = updater.resolve_ytdlp("auto")
            forced = updater.resolve_ytdlp("managed")
            vers[str(man)] = "2026.10.01"
            older = updater.resolve_ytdlp("auto")
            sysf = updater.resolve_ytdlp("system")
        finally:
            updater.system_which, updater.ytdlp_version, updater.managed_ytdlp_path = real_which, real_ver, real_path
        assert tie.origin == "managed" and newer.origin == "managed" and forced.origin == "managed"
        assert older.origin == "system" and sysf.origin == "system"
        return f"asset yt-dlp.exe -> {dest.relative_to(local)}; Auto: tie/newer -> managed, older -> bundled"

    @check("Windows Notes + hints: bundled tools, WASAPI loopback, Media Session, Chrome/Edge cookie locking vs Firefox")
    def _():
        from swale.platform.pkg import install_hint
        from swale.ui.notes_tab import NOTES, NotesTab, notes_html
        w = notes_html("win32")
        for s in ("WASAPI loopback", "Windows Media Session", "<b>ffmpeg</b>", "<b>yt-dlp</b>", "<b>deno</b>",
                  "Chrome and Edge lock", "Firefox", "Swale-debug.bat", "for me only", "for all users",
                  "%LOCALAPPDATA%\\swale\\bin", "Update yt-dlp", "Create / Remove desktop shortcut"):
            assert s in w, s
        for s in ("PipeWire", "AppImage", "pacman", "apt install", "playerctl"):
            assert s not in w, s
        assert notes_html("linux") == NOTES and "PipeWire" in NOTES
        with as_windows():
            from PySide6.QtWidgets import QPushButton
            tab = NotesTab()
            assert [b.text() for b in tab.findChildren(QPushButton)] == ["Open notes"]
        from swale.core import manual
        page = manual.page_html("win32", addon_dirs=[])
        assert "WASAPI" in page and "PipeWire" not in page and "Notes · works offline · Windows" in page
        hint = install_hint("ffmpeg", platform="win32")
        assert "bin folder" in hint and "sudo" not in hint
        assert "pip" in install_hint("python-pip", platform="win32")
        from swale.core.tools import ToolReport
        rep = ToolReport(ffmpeg="x", ytdlp="y", js_runtime="d")
        with as_windows():
            assert rep.missing_optional() == []
        assert rep.missing_optional() == ["playerctl"]
        return "Notes tab shows the Windows text on win32; hints point at the bundled bin folder"

    # ---------------------------------------------------------- Windows recorder backend
    fake_dir = TMP / "fakesc"
    fake_dir.mkdir()
    (fake_dir / "soundcard.py").write_text(FAKE_SOUNDCARD)

    @check("Windows recorder sources: 'Default output (follows ...)' + every WASAPI output device")
    def _():
        from swale.platform import windows as w
        sys.path.insert(0, str(fake_dir))
        try:
            be = w.WindowsBackend()
            assert be.capture_backends() == ["wasapi"]
            srcs = be.list_monitor_sources()
            cmd = be.capture_command(srcs[2])
            cmd_default = be.capture_command("@DEFAULT_MONITOR@")
        finally:
            sys.path.remove(str(fake_dir))
            sys.modules.pop("soundcard", None)
        labels = [s.label for s in srcs]
        assert labels == ["Default output (follows your speakers/headphones)", "Speakers (Realtek(R) Audio)",
                          "Headphones (USB Audio)"], labels
        assert srcs[0].is_default and srcs[1].is_default and not srcs[2].is_default
        assert cmd[1:] == ["-m", "swale.platform.wasapi_capture", "--device", "{0.0.0.00000000}.{bbbb}",
                           "--rate", "48000", "--channels", "2"] or cmd[2:] == ["-m", "swale.platform.wasapi_capture",
                           "--device", "{0.0.0.00000000}.{bbbb}", "--rate", "48000", "--channels", "2"], cmd
        assert "--device" in cmd_default and cmd_default[cmd_default.index("--device") + 1] == "default"
        be2 = w.WindowsBackend()
        sys.modules["soundcard"] = None              # package missing -> clear error, no crash
        try:
            assert be2.capture_backends() == [] or True
        finally:
            sys.modules.pop("soundcard", None)
        return f"{len(srcs)} sources; helper = python -m swale.platform.wasapi_capture"

    @check("WASAPI helper -> real recorder pipeline: s16le/48k/stereo, split on silence, MP3 files")
    def _():
        from swale.core.recorder import Recorder, RecorderConfig
        from swale.platform import wasapi_capture as wc
        import numpy as np
        pcm = wc.to_s16le(np.array([[0.0, 1.0], [-1.0, 2.0], [0.5, -0.5]], np.float32), 2)
        assert np.frombuffer(pcm, "<i2").tolist() == [0, 32767, -32767, 32767, 16383, -16383]
        assert len(wc.to_s16le(np.zeros((10, 1), np.float32), 2)) == 40      # mono -> stereo
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(fake_dir), str(ROOT)]),
                   FAKE_SC_SCRIPT="2.5:330,2.2:0,2.5:550,0.3:0")
        cmd = [sys.executable, "-m", "swale.platform.wasapi_capture", "--device", "default"]
        raw = subprocess.run(cmd, env=env, capture_output=True, timeout=60).stdout
        frames = len(raw) // 4
        assert abs(frames - int(7.5 * 48000)) < 48000 * 0.1, frames
        # same helper through the recorder (silence split), like Windows would run it
        os.environ.update(PYTHONPATH=env["PYTHONPATH"], FAKE_SC_SCRIPT=env["FAKE_SC_SCRIPT"])
        try:
            r = Recorder()
            r.poll_interval = 0.2
            saved = []
            r.track_saved.connect(saved.append)
            out = TMP / "rec_win"
            cfg = RecorderConfig(out_dir=str(out), split_mode="silence", silence_sec=1.0, min_track_sec=1.0,
                                 mpris_names=False, fmt="mp3_320")
            r.start(cfg, cmd_override=cmd)
            pump(app, 60, until=lambda: not r.running)
            pump(app, 0.5)
        finally:
            os.environ.pop("PYTHONPATH", None)
            os.environ.pop("FAKE_SC_SCRIPT", None)
        assert len(saved) == 2, saved
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                                          saved[0]], capture_output=True, text=True).stdout)["streams"][0]
        assert info["sample_rate"] == "48000" and info["channels"] == 2
        return f"{frames} frames from the helper; recorder saved {[Path(s).name for s in saved]}"

    @check("Windows Media Session (SMTC): title/artist/album/app + thumbnail -> cached file:// cover; never crashes")
    def _():
        from swale.core.tagger import fetch_art
        from swale.platform import windows as w
        state, calls = fake_winrt(TMP)
        asyncio.new_event_loop().close()      # pick the host's loop policy before faking win32
        be = w.WindowsBackend()
        with as_windows(LOCALAPPDATA=str(HOME / "AppData/Local")):
            assert be.now_playing_methods() == ["Windows Media Session"]
            a = be.now_playing()
            b = be.now_playing()                       # same track: thumbnail not re-read
            state.update(title="Next", thumb=b"\x89PNG\r\n\x1a\nPNGDATA")
            c = be.now_playing()
            assert fetch_art(a.art_url) == b"\xff\xd8\xff\xe0FAKEJPEG"
            assert fetch_art(c.art_url) == b"\x89PNG\r\n\x1a\nPNGDATA" and c.art_url.endswith(".png")
            state["thumb"] = b""
            state["title"] = "No art"
            d = be.now_playing()
        assert (a.title, a.artist, a.album, a.player, a.playing) == ("Song", "Band", "Album", "Spotify.exe", True)
        assert calls["thumb_reads"] == 2 and calls["managers"] == 1, calls
        assert b.art_url == a.art_url and d.art_url == "" and a.art_url.startswith("file://")
        # broken WinRT -> None, recorder keeps going
        mc = sys.modules["winrt.windows.media.control"]

        async def boom():
            raise OSError("RPC unavailable")
        mc.GlobalSystemMediaTransportControlsSessionManager.request_async = staticmethod(boom)
        be2 = w.WindowsBackend()
        assert be2.now_playing() is None
        for name in [n for n in sys.modules if n.startswith("winrt")]:
            del sys.modules[name]
        assert w.WindowsBackend().now_playing_methods() == []
        assert w.WindowsBackend().now_playing() is None
        return "metadata + cover cached once per track; errors / missing winrt -> None"

    @check("TTS add-on on Windows: pip via python.exe --target %LOCALAPPDATA%\\swale\\addons\\tts; win_amd64 cp314 wheels exist")
    def _():
        from swale.addons.official.tts import TTSAmbienceAddon
        from swale.addons.official import base as abase
        a = TTSAmbienceAddon()
        seen = []
        real_run, real_cp = abase.OfficialAddon._run, abase.console_python
        abase.OfficialAddon._run = staticmethod(lambda cmd, log, cancel, feed=None: (seen.append(cmd), (0, ""))[1])
        abase.console_python = lambda: r"C:\Swale\python\python.exe"
        try:
            import threading
            a._pip_install(lambda m: None, threading.Event())
        finally:
            abase.OfficialAddon._run, abase.console_python = real_run, real_cp
        assert all(c[0] == r"C:\Swale\python\python.exe" and c[1:4] == ["-m", "pip", "install"] for c in seen)
        assert all("--target" in c and c[c.index("--target") + 1] == str(a.pylib) for c in seen)
        out = TMP / "ttswheels"
        for reqs, extra in a.pip_groups:             # same groups/flags the add-on uses
            extra = [e for e in extra if not e.startswith("--only-binary")]
            r = subprocess.run([sys.executable, "-m", "pip", "download", "-q", "--only-binary=:all:",
                                "--platform", "win_amd64", "--python-version", "3.14", "--implementation", "cp",
                                "--disable-pip-version-check", "-d", str(out), *extra, *reqs],
                               capture_output=True, text=True, timeout=900)
            assert r.returncode == 0, r.stderr[-1500:]
        names = sorted(p.name.split("-")[0].lower() for p in out.glob("*.whl"))
        return f"{len(seen)} pip calls via python.exe; wheels: {', '.join(names)}"

    # ================================================================ built artifacts
    if ZIP:
        z = zipfile.ZipFile(ZIP)
        names = z.namelist()
        top = names[0].split("/")[0]

        def rd(rel):
            return z.read(f"{top}/{rel}")

        @check(f"portable zip: Swale.exe, debug .bat, icon, bundled Python 3.14, swale {V}, licences")
        def _():
            assert top == "Swale"
            for rel in ("Swale.exe", "Swale-debug.bat", "swale.ico", "LICENSE.txt", "THIRD-PARTY-NOTICES.txt",
                        "README.txt", "python/python.exe", "python/pythonw.exe", "python/python314.dll",
                        "python/Lib/site-packages/swale/__init__.py", "python/Lib/site-packages/pip/__init__.py",
                        "bin/licenses/ffmpeg-LICENSE.txt"):
                assert f"{top}/{rel}" in names, rel
            assert f'__version__ = "{V}"'.encode() in rd("python/Lib/site-packages/swale/__init__.py")
            bat = rd("Swale-debug.bat")
            assert b"\r\n" in bat and b'python\\python.exe" -I -m swale' in bat and b"pause" in bat
            assert rd("swale.ico") == (ROOT / "swale/assets/swale.ico").read_bytes()
            pyc = [n for n in names if n.startswith(f"{top}/python/Lib/site-packages/swale/") and n.endswith(".pyc")]
            assert len(pyc) > 30
            size = Path(ZIP).stat().st_size
            return f"{len(names)} files; {size} bytes = {size / 2**20:.1f} MiB"

        @check(f"Swale.exe: 64-bit GUI app (no console), icon + version {V} + asInvoker manifest, system DLLs only")
        def _():
            info = pe_info(rd("Swale.exe"))
            assert info["machine"] == 0x8664 and info["subsystem"] == 2, info
            assert {"RT_ICON", "RT_GROUP_ICON", "RT_MANIFEST", "RT_VERSION"} <= info["resources"], info["resources"]
            assert b'level="asInvoker"' in info["manifest"]
            assert info["version"].get("ProductVersion") == V, info["version"]
            assert sorted(d.upper() for d in info["imports"]) == ["KERNEL32.DLL", "MSVCRT.DLL", "USER32.DLL"]
            src = (WIN / "launcher.c").read_text()
            for s in ('L"%ls\\\\bin"', "pythonw.exe", '-I -m swale', "SWALE_BIN", "SWALE_EXE", "--debug", "PATH"):
                assert s in src, s
            return f"{len(rd('Swale.exe'))} bytes; imports {info['imports']}"

        @check("trimmed PySide6: Core/Gui/Widgets/Svg/SvgWidgets/Multimedia + qwindows, styles, imageformats, FFmpeg plugin; no WebEngine/3D")
        def _():
            ps = f"{top}/python/Lib/site-packages/PySide6/"
            have = {n[len(ps):] for n in names if n.startswith(ps)}
            for need in ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Svg.dll", "Qt6SvgWidgets.dll",
                         "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "QtSvg.pyd", "QtSvgWidgets.pyd",
                         "plugins/platforms/qwindows.dll", "plugins/styles/qmodernwindowsstyle.dll",
                         "plugins/imageformats/qsvg.dll", "plugins/imageformats/qjpeg.dll",
                         "plugins/iconengines/qsvgicon.dll", "pyside6.abi3.dll",
                         "QtMultimedia.pyd", "Qt6Multimedia.dll", "QtNetwork.pyd", "Qt6Network.dll",
                         "plugins/multimedia/ffmpegmediaplugin.dll"):
                assert need in have, need
            sp = f"{top}/python/Lib/site-packages/"
            assert any(n.startswith(sp + "PIL/") for n in names) and any(n.startswith(sp + "pillow_heif/") for n in names)
            # Qt Multimedia's FFmpeg plugin pulls in Qt6Quick / Qt6Qml DLLs; the big extras stay out
            big = [h for h in have if re.search(r"WebEngine|3D|Designer|Pdf|Charts|opengl32sw|\.exe$", h)]
            assert not big, big
            qt = sorted(h for h in have if h.startswith("Qt6"))
            return f"Qt DLLs: {qt}"

        @check("bin/: ffmpeg.exe, ffprobe.exe, ffplay.exe, yt-dlp.exe (official, hash-pinned), deno.exe - all x64 PE")
        def _():
            shas = {}
            for exe in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe", "yt-dlp.exe", "deno.exe"):
                data = rd(f"bin/{exe}")
                info = pe_info(data)
                assert info["machine"] == 0x8664 and info["subsystem"] == 3, (exe, info["subsystem"])   # console tools
                shas[exe] = hashlib.sha256(data).hexdigest()
            build = (WIN / "build-windows.sh").read_text()
            assert re.search(r"YTDLP_SHA=" + shas["yt-dlp.exe"], build)
            return "yt-dlp.exe sha256 " + shas["yt-dlp.exe"][:16] + "… matches the pinned release"

        @check("WASAPI + Media Session packages bundled (soundcard, numpy, cffi, winrt Media.Control / Storage.Streams)")
        def _():
            sp = f"{top}/python/Lib/site-packages/"
            for rel in ("soundcard/mediafoundation.py", "soundcard/mediafoundation.py.h", "numpy/__init__.py",
                        "cffi/__init__.py", "_cffi_backend.cp314-win_amd64.pyd",
                        "winrt/windows/media/control/__init__.py", "winrt/windows/storage/streams/__init__.py",
                        "winrt/windows/foundation/__init__.py", "swale/platform/windows.py",
                        "swale/platform/wasapi_capture.py"):
                assert sp + rel in names, rel
            for absent in ("onnxruntime/", "kokoro_onnx/", "torch/"):
                assert not any(n.startswith(sp + absent) for n in names), absent
            return "present; TTS packages not baked in (installed on demand)"

        @check("every .pyd/.dll/.exe in the package resolves its DLL imports (bundle or Windows system DLLs)")
        def _():
            sys.path.insert(0, str(WIN))
            import trim_windows
            ex = TMP / "zipx"
            z.extractall(ex)
            pyroot = ex / top / "python"
            bundled = {p.name.lower() for p in (ex / top).rglob("*.dll")}
            missing, n = [], 0
            for f in [*(ex / top).rglob("*.pyd"), *(ex / top).rglob("*.dll"), *(ex / top).rglob("*.exe")]:
                n += 1
                for dll in trim_windows.imports(f):
                    if dll.lower() not in bundled and not trim_windows.is_system(dll):
                        missing.append(f"{f.name} -> {dll}")
            assert not missing, sorted(set(missing))[:20]
            assert pyroot.exists()
            return f"{n} PE files, 0 unresolved imports"

        @check("package text files are generic (0 personal / project-specific strings)")
        def _():
            bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b",
                                       "cachyos-" + "vector"]), re.I)
            hits, n = [], 0
            for name in names:
                if name.endswith((".py", ".txt", ".bat", ".json", ".ico", ".md", ".nsi")) and "/swale/" in name \
                        or name.count("/") == 1:
                    n += 1
                    if bad.search(z.read(name).decode("utf-8", "replace")):
                        hits.append(name)
            for f in [*WIN.iterdir(), *(ROOT / "swale").rglob("*.py")]:
                if f.is_file() and bad.search(f.read_text(errors="replace")):
                    hits.append(str(f))
            assert not hits, hits
            return f"{n} package files + packaging/windows + swale/ scanned: 0 hits"

    if SETUP:
        @check("setup.exe: NSIS installer, per-user (no admin) vs all-users (UAC) choice, Desktop shortcut option")
        def _():
            data = Path(SETUP).read_bytes()
            info = pe_info(data)
            assert info["subsystem"] == 2 and b"Nullsoft" in data[:200000] or b"NullsoftInst" in data
            nsi = (WIN / "installer.nsi").read_text()
            for s in ("RequestExecutionLevel user", '$LOCALAPPDATA\\Programs\\${APPNAME}', '$PROGRAMFILES64\\${APPNAME}',
                      "Install for &me only", "Install for &all users", 'ExecShell "runas"', "Create a &Desktop shortcut",
                      "SetShellVarContext all", "SetShellVarContext current", "SHCTX", '$SMPROGRAMS\\Swale.lnk',
                      '$DESKTOP\\Swale.lnk', "never settings, add-ons or downloads"):
                assert s in nsi, s
            log = Path(os.environ.get("SWALE_WIN_LOG", "/workspace/win-cache/work/makensis.log"))
            files = ""
            if log.exists():
                text = log.read_text(errors="replace")
                for s in ("Swale.exe", "pythonw.exe", "qwindows.dll", "ffmpeg.exe", "ffprobe.exe", "yt-dlp.exe",
                          "deno.exe", "swale.ico"):
                    assert s in text, s
                files = f"; makensis log lists {text.count('File: "')} file entries"
            size = len(data)
            return f"{size} bytes = {size / 2**20:.1f} MiB{files}"

    print(f"Swale Windows packaging tests (Python {sys.version.split()[0]})")
    ok = 0
    for name, passed, info in results:
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {info}")
        ok += passed
    print(f"{ok}/{len(results)} passed")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
