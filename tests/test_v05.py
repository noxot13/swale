"""Swale 0.5.0 feature tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_v05

Re-downloads (fresh single links, no overwrites, playlist-only history, Download again, Clear all),
new defaults / labels, update cache + cool-down, small core updates, add-on self-test + roll-back +
proven backups, the Kokoro Start / Stop toggle and the Markdown manual. A fake yt-dlp stands in
for the network. SWALE_TTS_DATA=<XDG_DATA_HOME with an installed TTS add-on> adds the real
Kokoro test-clip check.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v05-"))
HOME = TMP / "home"
HOME.mkdir()
TTS_DATA = os.environ.get("SWALE_TTS_DATA")
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
for k in ("APPIMAGE", "APPDIR", "SWALE_BIN", "SWALE_EXE", "SWALE_NO_CORE_UPDATE"):
    os.environ.pop(k, None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text(
    'XDG_DESKTOP_DIR="$HOME/Desktop"\nXDG_MUSIC_DIR="$HOME/Music"\nXDG_VIDEOS_DIR="$HOME/Videos"\n')

results: list[tuple[str, bool, str]] = []


def check(name):
    def deco(fn):
        t0 = time.time()
        try:
            info = fn()
            results.append((name, True, f"{info or ''} [{time.time() - t0:.1f}s]"))
            print(f"[PASS] {name}: {results[-1][2]}", flush=True)
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=6)}"))
            print(f"[FAIL] {name}: {results[-1][2]}", flush=True)
        return fn
    return deco


def pump(app, secs=0.3, until=None):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if until and until():
            return True
        time.sleep(0.02)
    return bool(until and until())


# A tiny stand-in for yt-dlp: -J describes a single video or a playlist; a download writes
# "<title>.<ext>" (+ .en.srt with --write-subs) into the -P folder. "slow" links sit on a .part.
FAKE_YTDLP = r'''#!PYTHON
import json, os, sys, time
a = sys.argv[1:]
url = a[-1]
vid = url.rsplit("=", 1)[-1]
if "-J" in a:
    if "playlist" in url:
        print(json.dumps({"_type": "playlist", "title": "My List", "extractor_key": "Youtube",
                          "entries": [{"id": "v1", "ie_key": "Youtube", "title": "Song"},
                                      {"id": "p2", "ie_key": "Youtube", "title": "Other"}]}))
    else:
        print(json.dumps({"id": vid, "extractor_key": "Youtube", "title": "Song" if vid == "v1" else vid,
                          "webpage_url": url}))
    sys.exit(0)
if "--download-archive" in a:
    arch = a[a.index("--download-archive") + 1]
    try:
        seen = open(arch).read().split("\n")
    except OSError:
        seen = []
    if "youtube " + vid in seen:
        print("[download] " + vid + ": has already been recorded in the archive"); sys.exit(0)
out = a[a.index("-P") + 1]
title = {"v1": "Song", "p2": "Other"}.get(vid, vid)
if "-x" in a:
    fmt = a[a.index("--audio-format") + 1]
    ext = {"best": "opus", "mp3": "mp3", "flac": "flac", "m4a": "m4a"}.get(fmt, fmt)
elif "--merge-output-format" in a:
    ext = a[a.index("--merge-output-format") + 1].split("/")[0]
else:
    ext = "webm"
os.makedirs(out, exist_ok=True)
path = os.path.join(out, title + "." + ext)
print("[download] Destination: " + path, flush=True)
if os.path.exists(path):        # like yt-dlp: an existing file is never overwritten
    print("[download] " + path + " has already been downloaded"); sys.exit(0)
if "slow" in url:
    open(path + ".part", "w").write("partial")
    for i in range(600):
        print("SWALE|%5.1f%%|1.0MiB/s|00:10" % (i / 10), flush=True)
        time.sleep(0.05)
    sys.exit(1)
open(path, "w").write("media " + vid + " " + ext)
if "--download-archive" in a:
    open(a[a.index("--download-archive") + 1], "a").write("youtube " + vid + "\n")
if "--write-subs" in a:
    open(os.path.join(out, title + ".en.srt"), "w").write("1\n")
print("SWALE|100.0%|1.0MiB/s|00:00", flush=True)
'''


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QStatusBar
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale
    from swale.core import queue_manager as qm
    from swale.settings import Settings
    V = swale.__version__

    fake = TMP / "yt-dlp"
    fake.write_text(FAKE_YTDLP.replace("#!PYTHON", "#!" + sys.executable))
    fake.chmod(0o755)

    NX = ".".join(V.split(".")[:2] + [str(int(V.split(".")[2]) + 1)])     # "the next version" for update tests

    @check("version 0.7.x everywhere (package, pyproject, PKGBUILD, Inno Setup, README, changelog; TTS add-on 0.7.0)")
    def _():
        assert V.startswith(("0.7.", "0.8."))
        assert f'version = "{V}"' in (ROOT / "pyproject.toml").read_text()
        assert f"pkgver={V}" in (ROOT / "packaging/aur/PKGBUILD").read_text()
        assert f'#define AppVersion "{V}"' in (ROOT / "packaging/swale.iss").read_text()
        man = json.loads((ROOT / "swale/addons/official/tts/addon.json").read_text())
        assert man["version"] == "0.7.0" and man["min_swale"] == "0.5.0"      # still runs on 0.5.x / 0.6
        assert f"Version {V}" in (ROOT / "README.md").read_text()
        assert f"## {V}" in (ROOT / "CHANGELOG.md").read_text()
        return V

    # ================================================================ re-downloads
    out = TMP / "Music"

    def make_qm():
        s = Settings(TMP / "dl-settings.json")
        q = qm.QueueManager(s, lambda: str(fake))
        return q

    def run(q, urls, opts, secs=30):
        q.add_urls(urls, opts)
        pump(app, secs, until=lambda: q._expanding == 0 and q.items and not q.running
             and all(i.status in (qm.DONE, qm.FAILED) for i in q.items))

    aopts = dict(kind="audio", quality="orig", out_dir=str(out), subtitles=True)

    @check("a link added by hand always downloads again; names never collide: Song, Song (original), Song (2)")
    def _():
        q = make_qm()
        for _n in range(3):
            run(q, ["https://www.youtube.com/watch?v=v1"], aopts)
        names = sorted(p.name for p in out.iterdir())
        assert names == ["Song (2).en.srt", "Song (2).opus", "Song (original).en.srt", "Song (original).opus",
                         "Song.en.srt", "Song.opus"], names
        assert all(i.status == qm.DONE and i.fresh and i.detail != "Already downloaded" for i in q.items)
        assert not [p for p in out.rglob(qm.WORK_PREFIX + "*")], "work folder left behind"
        assert (out / "Song.opus").read_text() == "media v1 opus"      # first file untouched
        cmd = qm.build_command("yt-dlp", q.items[0])
        assert "--download-archive" not in cmd and qm.WORK_PREFIX in cmd[cmd.index("-P") + 1]
        q.shutdown()
        return ", ".join(names)

    @check("settings tag in the name when taken: Title (720p).mp4, Title (MP3 320k).mp3, then (2)")
    def _():
        d = TMP / "tags"
        d.mkdir()
        (d / "Title.mp4").write_text("x")
        it = qm.QueueItem(url="u", kind="video", quality="720p", fps="")
        assert qm.settings_tag(it) == "720p"
        assert qm.unique_stem(d, "Title", [".mp4"], qm.settings_tag(it)) == "Title (720p)"
        (d / "Title (720p).mp4").write_text("x")
        assert qm.unique_stem(d, "Title", [".mp4"], "720p") == "Title (2)"
        assert qm.unique_stem(d, "Title", [".mkv"], "720p") == "Title"
        assert qm.settings_tag(qm.QueueItem(url="u", quality="mp3_320")) == "MP3 320k"
        assert qm.settings_tag(qm.QueueItem(url="u", kind="video", quality="1080p", fps="60")) == "1080p 60fps"
        return "ok"

    @check("history only resumes playlists; single links are recorded for it; Forget download history")
    def _():
        q = make_qm()
        assert qm.history_count() == 1 and "youtube v1" in qm.archive_path("audio").read_text()
        run(q, ["https://www.youtube.com/playlist?list=PL1"], aopts)
        by = {i.video_id: i for i in q.items}
        assert by["v1"].detail == "Already downloaded" and not by["v1"].fresh
        assert by["p2"].status == qm.DONE and (out / "My List" / "Other.opus").exists()
        assert qm.history_count() == 2
        # the same single link still downloads even though the history knows it
        q.clear_done()
        run(q, ["https://www.youtube.com/watch?v=v1"], aopts)
        assert q.items[-1].status == qm.DONE and (out / "Song (3).opus").exists()
        from swale.ui.settings_tab import SettingsTab
        st = SettingsTab(Settings(TMP / "st.json"), QStatusBar(), desktop=TMP / "Desktop",
                         components=[], synchronous=True)
        assert st.btn_forget.text() == "Forget download history" and st.btn_forget.isEnabled()
        assert "2 downloads remembered" in st.history_state.text()
        asked = []
        st.confirm = lambda t, m: asked.append(m) or False
        assert st.forget_history() == 0 and qm.history_count() == 2
        st.confirm = lambda t, m: True
        assert st.forget_history() == 2 and qm.history_count() == 0
        assert not st.btn_forget.isEnabled() and "No downloaded files are deleted" in asked[0]
        assert (out / "Song.opus").exists()
        q.clear_done()
        run(q, ["https://www.youtube.com/playlist?list=PL1"], aopts)
        assert all(i.status == qm.DONE and i.detail != "Already downloaded" for i in q.items)
        assert (out / "My List" / "Song.opus").exists()          # the playlist's own copy of v1
        assert (out / "My List" / "Other.opus").read_text() == "media p2 opus"   # existing file left alone
        assert not list((out / "My List").glob("* (*")), list((out / "My List").iterdir())
        q.shutdown()
        st.shutdown()
        return "playlist skip -> forget -> full playlist again"

    @check("Download again: button only on finished rows, uses the current settings, keeps the playlist folder")
    def _():
        from swale.ui.downloader_tab import DownloaderTab
        s = Settings(TMP / "tab.json")
        s.set("dl_audio_dir", str(out))
        s.set("dl_video_dir", str(TMP / "Videos"))
        t = DownloaderTab(s, QStatusBar())
        t.queue._resolve = lambda: str(fake)
        t.queue.items = [qm.QueueItem(url="https://www.youtube.com/watch?v=v1", title="Song", video_id="v1",
                                      extractor="Youtube", out_dir=str(TMP / "Videos"), status=qm.DONE),
                         qm.QueueItem(url="https://www.youtube.com/watch?v=x", title="x", status=qm.FAILED)]
        t._rebuild_rows()
        t.resize(1000, 700)
        t.show()
        pump(app, 0.3)
        btns = [t.again_button(t.tree.topLevelItem(i)) for i in range(2)]
        assert all(isinstance(b, QPushButton) and b.text() == "Download again" for b in btns)
        assert btns[0].isVisible() and not btns[1].isVisible()          # shown on the window, only when Done
        t.rb_video.setChecked(True)
        t.quality.setCurrentIndex(t.quality.findData("720p"))
        t.container.setCurrentIndex(t.container.findData("mp4"))
        btns[0].click()
        pump(app, 20, until=lambda: len(t.queue.items) == 3 and t.queue.items[-1].status == qm.DONE)
        new = t.queue.items[-1]
        assert new.kind == "video" and new.quality == "720p" and new.container == "mp4" and new.fresh
        assert Path(new.filename).name == "Song.mp4", new.filename
        t.download_again([t.queue.items[0].id])
        pump(app, 20, until=lambda: len(t.queue.items) == 4 and t.queue.items[-1].status == qm.DONE)
        assert Path(t.queue.items[-1].filename).name == "Song (720p).mp4", t.queue.items[-1].filename
        t.queue.shutdown()
        return "Song.mp4, then Song (720p).mp4"

    @check("Clear all: asks only when something is pending, stops it, deletes .part files, keeps finished files")
    def _():
        from swale.ui.downloader_tab import DownloaderTab
        s = Settings(TMP / "tab2.json")
        t = DownloaderTab(s, QStatusBar())
        t.queue._resolve = lambda: str(fake)
        asked = []
        t.confirm = lambda title, text: asked.append(text) or True
        assert t.btn_clear_all.text() == "Clear all"
        # only finished rows: no question
        t.queue.items = [qm.QueueItem(url="u", title="done", out_dir=str(out), status=qm.DONE)]
        t._rebuild_rows()
        assert t.clear_all() and not asked and t.queue.items == []
        t.queue.add_urls(["https://www.youtube.com/watch?v=slow"], dict(aopts, subtitles=False))
        it = None
        pump(app, 15, until=lambda: t.queue.items and t.queue.items[0].status == qm.DOWNLOADING
             and list(out.rglob("slow.opus.part")))
        it = t.queue.items[0]
        part = next(out.rglob("slow.opus.part"))
        assert t.queue.pending()
        t.confirm = lambda title, text: asked.append(text) or False
        assert not t.clear_all() and t.queue.items                    # "No" keeps everything
        t.confirm = lambda title, text: asked.append(text) or True
        assert t.clear_all()
        assert asked[0].startswith("Stop and clear everything?")
        assert t.queue.items == [] and not t.queue.running and not part.exists()
        assert not qm.work_dir(it).exists()
        assert (out / "Song.opus").exists() and (out / "Song (2).opus").exists()
        assert t.tree.topLevelItemCount() == 0
        # Clear Done is unchanged: only finished rows go
        t.queue.items = [qm.QueueItem(url="a", status=qm.DONE), qm.QueueItem(url="b", status=qm.FAILED)]
        t.queue.clear_done()
        assert [i.url for i in t.queue.items] == ["b"]
        return "asked once, stopped, .part deleted, finished files kept"

    # ================================================================ defaults + labels
    @check("Downloader defaults: video Best available + Original (as served); audio Original (no re-encode)")
    def _():
        from swale.settings import DEFAULTS, SETTINGS_VERSION
        from swale.ui.downloader_tab import DownloaderTab
        assert SETTINGS_VERSION == 4
        assert DEFAULTS["dl_video_quality"] == "best" and DEFAULTS["dl_container"] == "original"
        assert DEFAULTS["dl_audio_quality"] == "orig"
        t = DownloaderTab(Settings(TMP / "fresh.json"), QStatusBar())
        assert t.quality.currentText() == "Original (no re-encode)"
        t.rb_video.setChecked(True)
        assert t.quality.currentText() == "Best available" and t.container.currentText() == "Original (as served)"
        # 0.4 users on the old defaults move to the new ones; real choices are kept
        p = TMP / "old04.json"
        p.write_text(json.dumps({"settings_version": 3, "dl_audio_quality": "mp3_320", "dl_container": "mp4"}))
        s = Settings(p)
        assert s.get("dl_audio_quality") == "orig" and s.get("dl_container") == "original"
        p.write_text(json.dumps({"settings_version": 3, "dl_audio_quality": "flac", "dl_container": "mkv"}))
        s = Settings(p)
        assert s.get("dl_audio_quality") == "flac" and s.get("dl_container") == "mkv"
        t.queue.shutdown()
        return "defaults + v4 migration"

    from swale.app import MainWindow
    win = MainWindow(first_run_prompts=False)
    win.show()
    pump(app, 0.5)

    @check("no '(best)' / '(small)' / '(smallest)' labels in any dropdown and no 'Default: …' hints")
    def _():
        bad = re.compile(r"\((best|small|smallest|recommended|default)\)", re.I)
        hits, n = [], 0
        for page in [win.downloader, win.converter, win.recorder, win.settings_tab, *win.official_tabs.values()]:
            w = page if hasattr(page, "findChildren") else None
            if w is None:
                continue
            for c in w.findChildren(QComboBox):
                for i in range(c.count()):
                    n += 1
                    if bad.search(c.itemText(i)):
                        hits.append(c.itemText(i))
            for lbl in w.findChildren(QLabel):
                if re.search(r"\bDefault:", lbl.text()):
                    hits.append(lbl.text()[:60])
        from swale.core.audio import FORMATS
        hits += [v[0] for v in FORMATS.values() if bad.search(v[0])]
        src = "\n".join(p.read_text() for p in (ROOT / "swale/ui").glob("*.py"))
        hits += bad.findall(src)
        assert not hits, hits
        return f"{n} dropdown entries clean"

    # ================================================================ updates
    @check("update checks: 15-minute cache, GitHub rate limit -> cool-down (no further requests until reset)")
    def _():
        from swale.core import netcache
        path = TMP / "cache.json"
        calls = []

        def ok(url, headers, timeout):
            calls.append(url)
            return json.dumps({"tag_name": "v0.5.0"}).encode()
        u = "https://api.github.com/repos/x/y/releases/latest"
        assert netcache.get_json(u, path=path, opener=ok)["tag_name"] == "v0.5.0"
        assert netcache.get_json(u, path=path, opener=ok)["tag_name"] == "v0.5.0"
        assert len(calls) == 1 and netcache.age(u, path) < 5
        netcache.get_json(u, path=path, opener=ok, force=True)
        assert len(calls) == 2

        def limited(url, headers, timeout):
            calls.append(url)
            hdr = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 1200)}
            raise urllib.error.HTTPError(url, 403, "rate limit", hdr, io.BytesIO(b"{}"))
        u2 = "https://api.github.com/repos/x/y/releases"
        for _n in range(3):
            try:
                netcache.get_json(u2, path=path, opener=limited)
                raise AssertionError("no cool-down")
            except netcache.CoolingDown as e:
                assert "github.com" in str(e) or "api.github.com" in e.host
        assert calls.count(u2) == 1, calls                   # asked GitHub once, then waited
        assert netcache.cooldown_until(u2, path) > time.time() + 1000
        from swale.core import app_update as au

        def cool(url, timeout=15):
            raise netcache.CoolingDown("api.github.com", time.time() + 600)
        info = au.check_for_update("x/y", fetch=cool)
        assert info.status == "error" and "slow down" in info.message
        return "1 request per 15 min; 403 -> 20 min cool-down"

    @check("Windows updates pick the setup .exe (no portable zip); build script makes no zip by default")
    def _():
        from swale.core import app_update as au
        assets = [{"name": "Swale-0.5.0-windows-x86_64-portable.zip", "browser_download_url": "z"},
                  {"name": "Swale-0.5.0-windows-x86_64-setup.exe", "browser_download_url": "e"}]
        assert au.pick_asset(assets, "windows")["name"].endswith("setup.exe")
        assert au.pick_asset(assets[:1], "windows") is None
        sh = (ROOT / "packaging/windows/build-windows.sh").read_text()
        assert 'PORTABLE_ZIP:-0' in sh or "PORTABLE_ZIP" in sh
        assert "portable" not in (ROOT / "README.md").read_text().lower().split("## windows")[1][:1500] \
            or "no portable" in (ROOT / "README.md").read_text().lower()
        return "setup.exe only"

    @check("Windows: no in-app shortcut offer (the installer's is the only one); installer keeps one shortcut")
    def _():
        src = (ROOT / "swale/app.py").read_text()
        assert 'sys.platform != "win32":\n            QTimer.singleShot(900, self.maybe_prompt_shortcut)' in src
        nsi = (ROOT / "packaging/windows/installer.nsi").read_text()
        assert "PUBLIC" in nsi or "$DESKTOP" in nsi
        assert "Upgrade" in nsi and "Swale.lnk" in nsi
        from swale.platform import shortcuts
        assert hasattr(shortcuts, "public_shortcut_path")
        return "ok"

    @check("small core update: package -> verified install -> next start runs it -> 2 failed starts fall back")
    def _():
        from swale.core import core_update as cu
        src = TMP / "core-src" / "swale"
        shutil.copytree(ROOT / "swale", src, ignore=shutil.ignore_patterns("__pycache__"))
        init = src / "__init__.py"
        init.write_text(init.read_text().replace(f'__version__ = "{V}"', f'__version__ = "{NX}"'))
        z = cu.build_package(src, TMP, NX, swale.RUNTIME, 1700000000)
        assert z.name == f"swale-core-{NX}-rt{swale.RUNTIME}.zip" and cu.inspect_package(z)["version"] == NX
        assert cu.build_package(src, TMP / "again", NX, swale.RUNTIME, 1700000000).read_bytes() == \
            z.read_bytes() if (TMP / "again").mkdir() is None else True      # reproducible
        assert cu.find_core_asset([{"name": z.name}], NX) and not cu.find_core_asset(
            [{"name": f"swale-core-{NX}-rt99.zip"}], NX)
        # wrong runtime is refused
        bad = TMP / "bad.zip"
        with zipfile.ZipFile(z) as a, zipfile.ZipFile(bad, "w") as b:
            for n in a.namelist():
                data = a.read(n)
                if n == "core.json":
                    data = json.dumps({"version": NX, "runtime": 99}).encode()
                b.writestr(n, data)
        try:
            cu.install_package(bad, m="appimage")
            raise AssertionError("runtime mismatch accepted")
        except cu.CoreUpdateError as e:
            assert "full download" in str(e)
        assert cu.install_package(z, m="appimage") == NX
        assert cu.installed_version("appimage") == NX
        env = dict(os.environ, APPIMAGE=str(TMP / "Swale.AppImage"), PYTHONPATH=str(ROOT))
        code = "import swale; print(swale.__version__, swale.BUNDLED_VERSION, bool(swale.CORE_OVERLAY), " \
               "swale.CORE_UPDATE_FAILED or '-'); import swale.app"
        quick = [subprocess.run([sys.executable, "-c", code, "--version"], capture_output=True, text=True,
                                env=env, cwd=str(TMP)).stdout.strip() for _n in range(3)]
        assert set(quick) == {f"{NX} {V} True -"}, quick            # --version / --check never count
        assert json.loads((cu.core_root("appimage") / "state.json").read_text()).get("starts", 0) == 0
        outs = [subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                               cwd=str(TMP)).stdout.strip() for _n in range(3)]
        assert outs[0] == f"{NX} {V} True -" and outs[1] == outs[0], outs
        assert outs[2] == f"{V} {V} False {NX}", outs                 # third start: back to bundled
        # a core that confirms a good start keeps being used
        assert cu.install_package(z, m="appimage") == NX
        st = json.loads((cu.core_root("appimage") / "state.json").read_text())
        st["status"] = "good"
        (cu.core_root("appimage") / "state.json").write_text(json.dumps(st))
        outs = [subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                               cwd=str(TMP)).stdout.strip() for _n in range(3)]
        assert set(outs) == {f"{NX} {V} True -"}, outs
        # AUR / source installs never use an overlay
        env.pop("APPIMAGE")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(TMP))
        assert r.stdout.strip() == f"{V} {V} False -", r.stdout
        msg = cu.rollback("appimage")             # same version reinstalled -> no backup -> bundled
        assert cu.installed_version("appimage") is None and "bundled" in msg, msg
        return f"{z.stat().st_size / 1e6:.2f} MB package; overlay used, bad core skipped, rollback ok"

    @check("update dialog offers the small core download with a 'Full download instead' choice")
    def _():
        from swale.core import app_update as au
        from swale.ui.update_dialog import UpdateDialog
        info = au.UpdateInfo("update", "Swale 0.5.1 is available (you have 0.5.0).", latest="0.5.1",
                             method="appimage", core_asset={"name": "swale-core-0.5.1-rt1.zip", "size": 900_000},
                             assets=[{"name": "Swale-0.5.1-x86_64.AppImage", "size": 120_000_000}])
        d = UpdateDialog(checker=lambda: info)
        d.method = "appimage"
        pump(app, 3, until=lambda: d.info is not None)
        # "&&" is how Qt shows one "&" (0.7.0 fix: it used to vanish as a shortcut marker)
        texts = [b.text().replace("&&", "&") for b in d.findChildren(QPushButton) if b.isVisibleTo(d)]
        assert any(t.startswith("Download & install (") for t in texts), texts
        assert "Full download instead" in texts and d.use_core, texts
        assert "Small update" in d.note.text()
        d.close()
        return ", ".join(texts)

    # ================================================================ add-ons
    @check("add-on updates: self-test runs after install; a failing test rolls back and says so")
    def _():
        from swale.addons import official
        from swale.addons.official.base import OfficialAddon
        from swale.paths import addon_code_dir
        assert hasattr(OfficialAddon, "selftest") and hasattr(OfficialAddon, "notes_dir")
        ok, why = official.run_addon_selftest("tts")
        assert ok, why                                     # not installed here -> skipped, fine

        def make_pkg(version, selftest_body=None):
            z = TMP / f"swale-addon-tts-{version}.zip"
            src = ROOT / "swale/addons/official/tts"
            with zipfile.ZipFile(z, "w") as zf:
                for p in src.rglob("*"):
                    if p.is_file() and "__pycache__" not in p.parts:
                        data = p.read_bytes()
                        if p.name == "addon.json":
                            data = json.dumps({"id": "tts", "name": "TTS & Ambience", "version": version,
                                               "min_swale": V}).encode()
                        if selftest_body and p.relative_to(src).as_posix() == "__init__.py":
                            data = data.replace(b"    def selftest(self) -> str:",
                                                b"    def is_installed(self):\n        return True\n\n"
                                                b"    def activate(self):\n        pass\n\n"
                                                b"    def selftest(self) -> str:\n" + selftest_body + b"\n"
                                                b"    def _old_selftest(self) -> str:")
                        zf.writestr(f"tts/{p.relative_to(src).as_posix()}", data)
            return z
        man = official.install_addon_package(make_pkg("0.7.5", b"        return 'test clip OK (1.0 s)'"))
        assert man["version"] == "0.7.5"
        try:
            official.install_addon_package(make_pkg("0.7.6", b"        raise RuntimeError('silent clip')"))
            raise AssertionError("failing self-test accepted")
        except official.PackageError as e:
            assert "silent clip" in str(e) and "kept" in str(e).lower(), e
        assert json.loads((addon_code_dir() / "tts/addon.json").read_text())["version"] == "0.7.5"
        shutil.rmtree(addon_code_dir() / "tts", ignore_errors=True)
        return "0.7.5 passed; 0.7.6 failed its clip and was rolled back"

    @check("Components: a rolled-back update pops up an alert; add-ons keep one backup, pruned once proven")
    def _():
        from swale.core import components as comp
        from swale.paths import backups_dir
        from swale.ui.components_panel import ComponentsPanel

        class Bad(comp.Component):
            id, name = "fake", "Fake tool"

            def current(self):
                return ("1.0", "")

            def update(self, progress=None, log=print, res=None):
                raise comp.UpdateError("Fake tool 2.0 failed its self-check (boom) - rolled back to 1.0.")
        p = ComponentsPanel([Bad()], synchronous=True)
        seen = []
        p.alert = seen.append
        p.results["fake"] = comp.CheckResult("2.0", 1, "", "update", "")
        p.updatable = lambda: ["fake"]
        p.update_items(["fake"])
        pump(app, 0.3)
        assert seen and "rolled back to 1.0" in seen[0], seen
        assert comp.AddonCodeComponent("tts", "TTS").keep_backups == 1
        assert comp.AddonCodeComponent("tts", "TTS").prune_proven
        # proven-backup pruning
        comp.note_installed("addon-tts", "0.5.5")
        (backups_dir("addon-tts") / "0.5.4").mkdir(parents=True, exist_ok=True)
        now = time.time()
        assert comp.prune_proven_backups(now + 8 * 86400) == []           # time, but no uses yet
        for _n in range(3):
            comp.note_success("runtime-tts", "addon-tts")
        assert comp.prune_proven_backups(now + 86400) == []               # uses, but too soon
        assert comp.prune_proven_backups(now + 8 * 86400) == ["addon-tts"]
        assert not backups_dir("addon-tts").exists() or not any(backups_dir("addon-tts").iterdir())
        comp.note_installed("runtime-tts", "1")
        assert comp.prune_proven_backups(now + 31 * 86400) == ["runtime-tts"]   # 30 days, whatever happens
        return "alert + 1 backup + prune after 7 days & 3 uses (or 30 days)"

    @check("TTS engine: one Start / Stop toggle with a status line; Make audio starts it; closing always stops it")
    def _():
        from swale.addons.official.tts import engine
        from swale.ui.engine_toggle import EngineToggle
        loaded = {"on": False}

        class FakeEngine:
            pass

        def start():
            loaded["on"] = True

        def stop():
            loaded["on"] = False
        t = EngineToggle("TTS engine (Kokoro)", start, stop, lambda: loaded["on"],
                         lambda: "Running · using 0.8 GB" if loaded["on"] else "Stopped", synchronous=True)
        assert t.button.text() == "Start TTS engine (Kokoro)" and t.state.text() == "Stopped"
        t.button.click()
        pump(app, 0.2)
        assert loaded["on"] and t.button.text() == "Stop TTS engine (Kokoro)"
        assert t.state.text() == "Running · using 0.8 GB"
        t.button.click()
        pump(app, 0.2)
        assert not loaded["on"] and t.button.text() == "Start TTS engine (Kokoro)"
        t.start()
        pump(app, 0.2)
        t.shutdown()
        assert not loaded["on"]
        # the real engine class
        engine.KokoroEngine._instance = FakeEngine()
        engine.KokoroEngine.memory = 1_230_000_000
        assert engine.KokoroEngine.loaded() and engine.KokoroEngine.status_text() == "Running · using 1.2 GB"
        engine.KokoroEngine.memory = 460_000_000
        assert engine.KokoroEngine.status_text() == "Running · using 460 MB"
        assert engine.KokoroEngine.unload() and engine.KokoroEngine.status_text() == "Stopped"
        assert engine.process_memory() > 1_000_000
        # the TTS tab carries the toggle and stops the engine on shutdown
        from swale.addons import AddonContext
        from swale.addons.official.tts.widget import TTSWidget
        w = TTSWidget(AddonContext(settings=Settings(TMP / "tts.json")))
        assert w.engine_toggle.button.text() == "Start TTS engine (Kokoro)"
        engine.KokoroEngine._instance = FakeEngine()
        w.engine_toggle.refresh()
        assert w.engine_toggle.button.text() == "Stop TTS engine (Kokoro)"
        w.shutdown()
        assert not engine.KokoroEngine.loaded()
        src = (ROOT / "swale/addons/official/tts/__init__.py").read_text()
        assert "onnxruntime>=" in src and "==" not in re.sub(r"[!=]=\s*\"", "", src.split("pip_groups")[1][:600])
        return "toggle, status, unload on close; requirements unpinned (>=)"

    @check("TTS self-test speaks a real clip with the installed Kokoro (SWALE_TTS_DATA)")
    def _():
        if not TTS_DATA:
            return "skipped (set SWALE_TTS_DATA)"
        from swale.addons import official
        env_backup = os.environ["XDG_DATA_HOME"]
        os.environ["XDG_DATA_HOME"] = TTS_DATA
        try:
            ok, msg = official.run_addon_selftest("tts")
        finally:
            os.environ["XDG_DATA_HOME"] = env_backup
        assert ok and msg.startswith("test clip OK"), msg
        return msg

    # ================================================================ notes / manual
    @check("Markdown renderer: headings + ids, lists, tables, code, links, inline HTML, platform blocks")
    def _():
        from swale.core.markdown import for_platform, front_matter, render
        src = ("---\ntitle: T\norder: 3\n---\n# Top\n\nText **b** *i* `<c>` [l](https://x.y?a=1&b=2) "
               "<span class=\"k\">raw</span> & more\n\n- a\n  - a1\n- b\n\n1. one\n2. two\n\n"
               "> **Tip:** q\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```\nx < y\n```\n"
               "<!-- windows -->\nWIN\n<!-- /windows -->\n<!-- linux -->\nLIN\n<!-- /linux -->\n## Two {#custom}\n")
        meta, body = front_matter(src)
        assert meta == {"title": "T", "order": "3"}
        h, heads = render(for_platform(body, "linux"))
        for s in ('<h1 id="top">', "<b>b</b>", "<i>i</i>", "<code>&lt;c&gt;</code>",
                  '<a href="https://x.y?a=1&amp;b=2">l</a>', '<span class="k">raw</span>', "&amp; more",
                  "<ul><li>a<ul><li>a1</li></ul></li><li>b</li></ul>", "<ol><li>one</li>", "<blockquote>",
                  "<th>A</th>", "<td>2</td>", "<pre><code>x &lt; y</code></pre>", "LIN", '<h2 id="custom">'):
            assert s in h, (s, h)
        assert "WIN" not in h and "WIN" in render(for_platform(body, "win32"))[0]
        assert [x[1] for x in heads] == ["top", "custom"]
        return "ok"

    @check("manual: one Markdown file per topic, every 0.5.0 change, the Recorder ad tip verbatim, theme colours")
    def _():
        from swale import theme
        from swale.core import manual
        topics = sorted(p.name for p in (ROOT / "swale/notes").glob("*.md"))
        assert len(topics) >= 6, topics
        page = manual.page_html("linux", addon_dirs=[])
        tip = ("Ads: The Recorder captures everything your computer plays, ads included. If you're recording from "
               "a browser (YouTube, Spotify Web, etc.), use an ad blocker like uBlock Origin so ads don't end up in "
               "your files. For YouTube, the Downloader is usually better anyway: it grabs the original audio with "
               "no ads.")
        plain = re.sub(r"<[^>]+>", "", page).replace("&#x27;", "'").replace("&amp;", "&")
        assert tip in plain, "ad tip"
        low = plain.lower()
        for s in ("download again", "clear all", "stop and clear everything?", "forget download history",
                  "(720p).mp4", "(2).mp4", "best available", "original (as served)", "original (no re-encode)",
                  "small core updates", "15 minutes", "full download instead", "start tts engine (kokoro)",
                  "rolled back", "uBlock Origin".lower(), f"v{V}"):
            assert s in low or s in page.lower(), s
        assert theme.ACCENT in page and theme.BG in page and "#8b5cf6" not in page.lower()
        assert "position: sticky" in page and 'id="q"' in page and "<details open>" in page
        assert 'href="#download-again"' in page and 'id="download-again"' in page
        assert "<script" in page and "http://" not in page.split("<script")[1].split("</script>")[0]
        w = manual.page_html("win32", addon_dirs=[])
        assert "WASAPI" in w and "PipeWire" not in w and "AppImage" not in w and "pacman" not in w
        return f"{len(topics)} topics; {len(page) // 1024} KB page"

    @check("add-ons bring their own pages (only while installed); a third-party add-on can add pages too")
    def _():
        from swale.addons.official import official_addons
        from swale.core import manual
        tts = next(a for a in official_addons() if a.id == "tts")
        assert tts.notes_dir() and (tts.notes_dir() / "10-tts.md").exists()
        assert not tts.is_installed()
        assert manual.addon_note_dirs([tts]) == []                    # not installed -> no pages
        tts.is_installed = lambda: True
        dirs = manual.addon_note_dirs([tts])
        assert dirs and dirs[0][0] == "TTS & Ambience"
        page = manual.page_html("linux", addon_dirs=dirs)
        assert "Start TTS engine (Kokoro)" in page and "Brainwave bands" in page and "Add-ons</li>" in page
        d = TMP / "myaddon-notes"
        d.mkdir()
        (d / "a.md").write_text("---\ntitle: Hello add-on\n---\n# Hello add-on {#hello}\n\nIt **works**.\n")

        class Third:
            name = "Hello"

            def notes_dir(self):
                return d
        page = manual.page_html("linux", addon_dirs=manual.addon_note_dirs([Third()]))
        assert 'id="hello"' in page and "It <b>works</b>." in page
        # the old NOTES_HTML name still works for older callers
        from swale.addons.official.tts import notes
        assert "Start TTS engine (Kokoro)" in notes.NOTES_HTML
        return f"{len(list(tts.notes_dir().glob('*.md')))} TTS pages"

    @check("Notes tab: big Open notes button builds the manual and opens it in the default browser")
    def _():
        from swale.ui.notes_tab import NotesTab
        opened = []
        t = NotesTab(opener=opened.append, addons=lambda: [])
        assert [b.text() for b in t.findChildren(QPushButton)] == ["Open notes"]
        assert t.btn_open.objectName() == "bigbutton" and t.btn_open.minimumHeight() >= 50
        t.btn_open.click()
        assert opened and opened[0].isLocalFile() and opened[0].toLocalFile().endswith("manual/index.html")
        assert Path(opened[0].toLocalFile()).exists() and t.last_path
        t.tip_labels[0].linkActivated.emit("#download-again")
        assert opened[-1].fragment() == "download-again"
        assert win.notes.btn_open.text() == "Open notes"
        assert "QWebEngine" not in "".join(p.read_text() for p in (ROOT / "swale").rglob("*.py"))
        return opened[0].toLocalFile()

    @check("update packages: swale-core + swale-addon-tts + swale-addon-images zips build and validate")
    def _():
        o = TMP / "pkgs"
        r = subprocess.run([sys.executable, str(ROOT / "packaging/make-update-packages.py"), str(o)],
                           capture_output=True, text=True, env=dict(os.environ, SOURCE_DATE_EPOCH="1700000000"))
        assert r.returncode == 0, r.stderr[-1500:]
        names = sorted(p.name for p in o.iterdir())
        tv = json.loads((ROOT / "swale/addons/official/tts/addon.json").read_text())["version"]
        iv = json.loads((ROOT / "swale/addons/official/images/addon.json").read_text())["version"]
        assert names == [f"swale-addon-images-{iv}.zip", f"swale-addon-tts-{tv}.zip",
                         f"swale-core-{V}-rt{swale.RUNTIME}.zip"], names
        with zipfile.ZipFile(o / f"swale-addon-images-{iv}.zip") as z:
            assert "images/notes/30-ai-images-models.md" in z.namelist() and "images/addon.json" in z.namelist()
        with zipfile.ZipFile(o / f"swale-addon-tts-{tv}.zip") as z:
            assert "tts/notes/10-tts.md" in z.namelist() and "tts/addon.json" in z.namelist()
        with zipfile.ZipFile(o / f"swale-core-{V}-rt{swale.RUNTIME}.zip") as z:
            assert "swale/notes/30-recorder.md" in z.namelist()
        return ", ".join(names)

    @check("repo is generic: zero personal names / project-specific strings")
    def _():
        bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b",
                                   "cachyos-" + "vector"]), re.I)
        hits, n = [], 0
        for p in ROOT.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and ".git" not in p.parts and p.suffix != ".png":
                n += 1
                try:
                    t = p.read_text(errors="ignore")
                except OSError:
                    continue
                for m in bad.finditer(t):
                    hits.append(f"{p.relative_to(ROOT)}: {m.group(0)}")
        assert not hits, hits[:10]
        return f"0 hits in {n} files"

    print(f"Swale {V} 0.5 feature tests (Python {sys.version.split()[0]})")
    ok = sum(1 for _n, passed, _i in results if passed)
    print(f"{ok}/{len(results)} passed", flush=True)
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    sys.exit(main())
