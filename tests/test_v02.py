"""Swale v0.2 feature tests (headless) - kept as a regression suite for later versions.  QT_QPA_PLATFORM=offscreen python -m tests.test_v02

Runs in throw-away HOME / XDG dirs. Network is only used when SWALE_TEST_NETWORK=1
(fresh TTS add-on install). Set SWALE_TTS_DATA=<XDG_DATA_HOME with an installed
TTS add-on> to reuse an existing install for the synthesis tests.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v02-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
os.environ.pop("APPIMAGE", None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text(
    '# test\nXDG_DESKTOP_DIR="$HOME/Schreibtisch"\nXDG_MUSIC_DIR="$HOME/Musik"\nXDG_VIDEOS_DIR="$HOME/Filme"\n')

results: list[tuple[str, bool, str]] = []


def check(name):
    def deco(fn):
        t0 = time.time()
        try:
            info = fn()
            results.append((name, True, f"{info or ''} [{time.time() - t0:.1f}s]"))
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}"))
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


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_name,codec_type,sample_rate,channels,bit_rate:stream_disposition=attached_pic"
                        ":format=duration:format_tags=title,artist,album", "-of", "json", str(path)],
                       capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def serve_dir(path: Path):
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(path), **k)

        def log_message(self, *a):
            pass
    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QApplication, QListWidget
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale

    @check("version string is well-formed")
    def _():
        assert re.fullmatch(r"\d+\.\d+\.\d+", swale.__version__)
        return swale.__version__

    # ------------------------------------------------------------ 3. folders
    @check("OS user-dirs detection + Swale-named default folders")
    def _():
        from swale.paths import default_folders, desktop_dir, parse_user_dirs
        d = parse_user_dirs('XDG_MUSIC_DIR="$HOME/M"\nXDG_VIDEOS_DIR="/abs/V"\nXDG_DESKTOP_DIR="$HOME/"\n',
                            Path("/h"))
        assert d["XDG_MUSIC_DIR"] == Path("/h/M") and d["XDG_VIDEOS_DIR"] == Path("/abs/V")
        assert "XDG_DESKTOP_DIR" not in d  # == $HOME means disabled
        f = default_folders()
        exp = {"dl_audio_dir": HOME / "Musik/Swale", "dl_video_dir": HOME / "Filme/Swale",
               "rec_dir": HOME / "Musik/Swale/Recordings", "conv_out_dir": HOME / "Musik/Swale/Converted",
               "tts_out_dir": HOME / "Musik/Swale/TTS"}
        assert {k: Path(v) for k, v in f.items()} == exp, f
        assert desktop_dir() == HOME / "Schreibtisch"
        return "Musik/Swale, Musik/Swale/{Recordings,Converted,TTS}, Filme/Swale, Desktop=Schreibtisch"

    @check("folder defaults saved once, never re-detected; v0.1 settings migrated")
    def _():
        from swale.settings import Settings
        p = TMP / "s1.json"
        s = Settings(p)
        assert Path(s.get("dl_audio_dir")) == HOME / "Musik/Swale"
        saved = json.loads(p.read_text())
        assert saved["rec_dir"].endswith("Musik/Swale/Recordings")
        ud = HOME / ".config/user-dirs.dirs"
        old = ud.read_text()
        ud.write_text('XDG_MUSIC_DIR="$HOME/Elsewhere"\n')
        try:
            assert Path(Settings(p).get("dl_audio_dir")) == HOME / "Musik/Swale"
        finally:
            ud.write_text(old)
        p2 = TMP / "s_old.json"
        p2.write_text(json.dumps({"dl_audio_dir": str(HOME / "Music/Downloads"), "dl_video_dir": "/data/MyVids",
                                  "rec_dir": str(HOME / "Music/Recordings"), "conv_out_dir": "",
                                  "rec_split": True, "conv_mp3_quality": "192", "conv_mode": "mp3",
                                  "last_tab": 2}))
        s2 = Settings(p2)
        assert Path(s2.get("dl_audio_dir")) == HOME / "Musik/Swale"
        assert s2.get("dl_video_dir") == "/data/MyVids"
        assert Path(s2.get("rec_dir")) == HOME / "Musik/Swale/Recordings"
        assert s2.get("conv_same_dir") is True and s2.get("conv_format") == "mp3_192"
        assert s2.get("conv_mode") == "audio" and s2.get("settings_version") >= 2
        return "old defaults moved, custom paths kept"

    # ---------------------------------------------------------- 1. sidebar
    from swale.app import MainWindow
    win = MainWindow(first_run_prompts=False)
    win.show()
    pump(app, 0.5)

    @check("sidebar header is a plain label (no hover / not a nav item)")
    def _():
        nav_texts = [win.nav.item(i).text() for i in range(win.nav.count())]
        assert not any("Swale" in t for t in nav_texts), nav_texts
        assert win.brand.parent() is not win.nav and not isinstance(win.brand, QListWidget)
        assert "#brand:hover" not in app.styleSheet() and "QWidget#brand" in app.styleSheet()
        assert win.tab_titles()[:3] == ["Downloader", "Recorder", "Converter"]
        assert win.tab_titles()[-3:] == ["Add-ons", "Settings", "Notes"]
        return f"nav = {win.tab_titles()}"

    # ------------------------------------------------------ 2. shortcuts
    @check("desktop shortcut helper (Linux .desktop, executable, XDG desktop dir)")
    def _():
        from swale.platform import shortcuts
        path = shortcuts.create_desktop_shortcut()
        assert path == HOME / "Schreibtisch/swale.desktop", path
        txt = path.read_text()
        assert "Exec=" in txt and "Icon=" in txt and "Name=Swale" in txt
        assert path.stat().st_mode & stat.S_IXUSR
        path.unlink()
        return f"{path.name} with Exec={re.search(r'Exec=(.*)', txt).group(1)}"

    @check("first-run desktop shortcut prompt (Yes / Not now, asked once)")
    def _():
        from swale.platform import shortcuts
        win.s.set("shortcut_prompted", False)
        win.maybe_prompt_shortcut()
        box = win.shortcut_box
        assert box is not None and box.isVisible()
        labels = [b.text() for b in box.buttons()]
        assert "Yes, add it" in labels and "Not now" in labels, labels
        yes = next(b for b in box.buttons() if b.text() == "Yes, add it")
        yes.click()
        pump(app, 0.3)
        assert shortcuts.shortcut_exists()
        assert json.loads(win.s.path.read_text())["shortcut_prompted"] is True
        shortcuts.shortcut_path().unlink()
        win.shortcut_box = None
        win.maybe_prompt_shortcut()
        assert win.shortcut_box is None
        return "prompt shown once, Yes created the shortcut"

    @check("Create Desktop Shortcut button (now in Settings)")
    def _():
        from swale.platform import shortcuts
        win.settings_tab.btn_sc_create.click()
        pump(app, 0.1)
        assert shortcuts.shortcut_exists()
        shortcuts.shortcut_path().unlink()
        win.settings_tab.refresh_shortcut()
        return "Settings button works"

    # ------------------------------------------------------- 4. downloader
    from swale.core import queue_manager as qm

    @check("smart auto playlist delay ranges + large-playlist status line")
    def _():
        import random
        rng = random.Random(1)
        small = [qm.auto_delay(10, 1, rng) for _ in range(300)]
        large = [qm.auto_delay(40, 1, rng) for _ in range(300)]
        slow = [qm.auto_delay(40, 2, rng) for _ in range(300)]
        assert 2.0 <= min(small) and max(small) <= 4.0
        assert 5.0 <= min(large) and max(large) <= 8.0
        assert 10.0 <= min(slow) and max(slow) <= 16.0
        msgs = []
        q = qm.QueueManager(win.s, lambda: None)
        q.message.connect(msgs.append)
        q._announced = set()
        win.s.set("dl_delay_mode", "auto")
        d, note = q._delay_for(qm.QueueItem(url="u", playlist_size=30, subdir="Big"))
        pump(app, 0.1)
        assert 5 <= d <= 8 and any("Large playlist — pacing at ~6s" in m for m in msgs), msgs
        win.s.set("dl_delay_mode", "custom")
        win.s.set("dl_delay", 7.5)
        assert q._delay_for(qm.QueueItem(url="u", playlist_size=30))[0] == 7.5
        win.s.set("dl_delay_mode", "auto")
        return f"<25: {min(small):.1f}-{max(small):.1f}s, 25+: {min(large):.1f}-{max(large):.1f}s; '{msgs[0]}'"

    @check("auto back-off after a 429, then the rest of the playlist finishes")
    def _():
        fake = TMP / "fake-yt-dlp"
        state = TMP / "fake-state"
        fake.write_text(f"""#!{sys.executable}
import sys, pathlib
st = pathlib.Path({str(state)!r}); n = int(st.read_text()) if st.exists() else 0; st.write_text(str(n + 1))
url = sys.argv[-1]
if url.endswith('ratelimit') and n == 0:
    print('ERROR: [youtube] abc: HTTP Error 429: Too Many Requests'); sys.exit(1)
print('SWALE|  50.0%|1.0MiB/s|00:01'); print('[download] Destination: /tmp/' + url[-6:] + '.mp3'); sys.exit(0)
""")
        fake.chmod(0o755)
        old = (qm.COOLDOWN_SEC, qm.AUTO_SMALL)
        qm.COOLDOWN_SEC, qm.AUTO_SMALL = 0.2, (0.01, 0.02)
        try:
            cfgdir = TMP / "q"
            cfgdir.mkdir()
            q = qm.QueueManager(win.s, lambda: str(fake))
            q.path = cfgdir / "queue.json"
            q.items = []
            msgs = []
            q.message.connect(msgs.append)
            for u in ("https://x/v=1-ratelimit", "https://x/v=2-aaaaaa", "https://x/v=3-bbbbbb"):
                q.items.append(qm.QueueItem(url=u, title=u, from_playlist=True, playlist_size=3,
                                            out_dir=str(TMP / "dl")))
            q.start()
            ok = pump(app, 15, until=lambda: not q.running)
            pump(app, 0.2)
            st = [i.status for i in q.items]
            assert ok and st == ["Done"] * 3, st
            assert q.backoff == 2.0, q.backoff
            assert any("slow down" in m for m in msgs), msgs
        finally:
            qm.COOLDOWN_SEC, qm.AUTO_SMALL = old
        return f"statuses={st}, backoff x{q.backoff:g}"

    @check("subtitles: --embed-subs for video + --write-auto-subs fallback; delay selector UI")
    def _():
        v = qm.QueueItem(url="u", kind="video", subtitles=True, auto_subs=True, out_dir="/tmp")
        cmd = qm.build_command("yt-dlp", v)
        assert "--embed-subs" in cmd and "--write-auto-subs" in cmd and "--write-subs" in cmd
        v.auto_subs = False
        assert "--write-auto-subs" not in qm.build_command("yt-dlp", v)
        a = qm.QueueItem(url="u", kind="audio", quality="320", out_dir="/tmp")
        ac = qm.build_command("yt-dlp", a)
        for need in ("320K", "--embed-thumbnail", "--add-metadata", "ExtractAudio:-ar 48000 -ac 2"):
            assert need in ac, need
        d = win.downloader
        d.adv.set_open(True)
        d.delay_mode.setCurrentIndex(d.delay_mode.findData("custom"))
        assert d.delay.isVisibleTo(d) and not d.delay_hint.isVisibleTo(d)
        d.delay_mode.setCurrentIndex(d.delay_mode.findData("auto"))
        assert not d.delay.isVisibleTo(d) and d.delay_hint.isVisibleTo(d)
        assert d.delay_mode.currentText() == "Auto (smart)"
        d.subs.setChecked(True)
        assert d.auto_subs.isEnabled() and d.auto_subs.isChecked()
        return "flags OK; Auto/Custom selector toggles the seconds box"

    # -------------------------------------------------------- 5. recorder
    from swale.core.recorder import Recorder, RecorderConfig
    from swale.platform.base import TrackInfo

    def synth_capture(spec):
        parts, labels = [], []
        for i, (d, f) in enumerate(spec):
            src = f"sine=f={f}:d={d}:r=48000" if f else f"anullsrc=r=48000:cl=mono,atrim=0:{d}"
            parts.append(f"{src}[a{i}]")
            labels.append(f"[a{i}]")
        graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(spec)}:v=0:a=1"
        return ["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", graph, "-ac", "2", "-ar", "48000",
                "-f", "s16le", "-"]

    art = TMP / "cover.png"
    ff("-f", "lavfi", "-i", "color=c=teal:s=64x64:d=1", "-frames:v", "1", str(art))

    def run_rec(cfg, cmd, provider=None, poll=0.1):
        r = Recorder()
        r.poll_interval = poll
        saved, hints = [], []
        r.track_saved.connect(saved.append)
        r.hint.connect(hints.append)
        r.start(cfg, cmd_override=cmd, meta_provider=provider)
        pump(app, 40, until=lambda: not r.running)
        pump(app, 0.3)
        return sorted(saved), hints

    @check("recorder: split on title change, never on quiet passages; tags + cover art embedded")
    def _():
        import swale.core.recorder as recmod
        recmod.NAME_GRACE_SEC = 1.0
        t0 = [None]

        def provider():
            if t0[0] is None:
                t0[0] = time.time()
            el = time.time() - t0[0]
            if el < 4.5:
                return TrackInfo("Song One", "Band", "fake", True, "Album X", art.as_uri())
            return TrackInfo("Song Two", "Band", "fake", True, "Album X", art.as_uri())
        cmd = synth_capture([(2, 330), (2, 0), (0.5, 330), (2.5, 550)])
        out = TMP / "rec_title"
        files, _ = run_rec(RecorderConfig(out_dir=str(out), split_mode="title", min_track_sec=1), cmd, provider)
        names = [Path(f).name for f in files]
        assert names == ["Band - Song One.mp3", "Band - Song Two.mp3"], names
        p = probe(files[0])
        tags = p["format"].get("tags", {})
        assert tags.get("title") == "Song One" and tags.get("artist") == "Band" and tags.get("album") == "Album X", tags
        assert any(s.get("disposition", {}).get("attached_pic") == 1 for s in p["streams"]), p["streams"]
        a = next(s for s in p["streams"] if s["codec_type"] == "audio")
        assert a["sample_rate"] == "48000" and a["channels"] == 2 and a["bit_rate"] == "320000"
        return f"{names}; tags+cover OK; 320k/48k/stereo"

    @check("recorder: no player title -> one continuous file + muted hint")
    def _():
        cmd = synth_capture([(1.5, 330), (2.5, 0), (1.5, 550)])
        files, hints = run_rec(RecorderConfig(out_dir=str(TMP / "rec_notitle"), split_mode="title"), cmd,
                               provider=lambda: None)
        assert len(files) == 1, files
        assert any("No player title detected" in h for h in hints), hints
        return Path(files[0]).name

    @check("recorder: 'Split on silence' and 'One continuous file' modes")
    def _():
        cmd = synth_capture([(1.5, 330), (2, 0), (1.5, 550)])
        f1, _ = run_rec(RecorderConfig(out_dir=str(TMP / "rec_sil"), split_mode="silence", silence_sec=1.0,
                                       min_track_sec=1, mpris_names=False), cmd)
        f2, _ = run_rec(RecorderConfig(out_dir=str(TMP / "rec_none"), split_mode="none", mpris_names=False), cmd)
        assert len(f1) == 2 and len(f2) == 1, (f1, f2)
        return f"silence -> {len(f1)} files, continuous -> {len(f2)} file"

    @check("recorder: the shared formats (MP3/FLAC/WAV/Opus/AAC; v0.4 adds more) + 44.1 kHz / mono advanced options")
    def _():
        from swale.core.audio import FORMATS
        expect = {"mp3_320": ("mp3", "320000"), "mp3_192": ("mp3", "192000"), "mp3_128": ("mp3", "128000"),
                  "flac": ("flac", None), "wav": ("pcm_s16le", None), "opus": ("opus", None), "m4a": ("aac", None)}
        assert all(k in FORMATS for k in expect) and list(FORMATS)[0] == "mp3_320"
        labels = [v[0] for v in FORMATS.values()]
        assert labels[0] == "MP3 — 320 kbps" and not any("(best)" in l or "(small" in l for l in labels) and "Opus (OGG) — 128 kbps" in labels and "AAC (M4A) — 256 kbps" in labels
        got = []
        for fmt, (codec, br) in expect.items():
            files, _ = run_rec(RecorderConfig(out_dir=str(TMP / f"rf_{fmt}"), fmt=fmt, split_mode="none",
                                              mpris_names=False), synth_capture([(1.2, 440)]))
            s = probe(files[0])["streams"][0]
            assert s["codec_name"] == codec and (br is None or s.get("bit_rate") == br), (fmt, s)
            got.append(Path(files[0]).suffix)
        files, _ = run_rec(RecorderConfig(out_dir=str(TMP / "rf_adv"), rate=44100, channels=1, split_mode="none",
                                          mpris_names=False), synth_capture([(1.2, 440)]))
        s = probe(files[0])["streams"][0]
        assert s["sample_rate"] == "44100" and s["channels"] == 1, s
        rt = win.recorder
        assert rt.split_mode.currentText() == "Split when song title changes"
        assert not rt.silence_box.isVisibleTo(rt)
        rt.split_mode.setCurrentIndex(rt.split_mode.findData("silence"))
        assert rt.silence_box.isVisibleTo(rt) and rt.sil_db.value() == -50 and rt.sil_sec.value() == 1.5 \
            and rt.min_len.value() == 5
        rt.split_mode.setCurrentIndex(rt.split_mode.findData("title"))
        return f"extensions {got}; 44.1k mono OK; split dropdown OK"

    @check("MPRIS helpers read artist/title/album/artUrl (playerctl + gdbus parsing)")
    def _():
        from swale.platform import linux
        sample = ("(<{'mpris:trackid': <objectpath '/org/mpris/MediaPlayer2/x'>, 'xesam:title': <'It\\'s Song'>, "
                  "'xesam:artist': <['Band B']>, 'xesam:album': <'Album C'>, "
                  "'mpris:artUrl': <'https://example.com/a.jpg'>}>,)")
        assert linux._gv_string(sample, "xesam:title") == "It's Song"
        assert linux._gv_first(sample, "xesam:artist") == "Band B"
        assert linux._gv_string(sample, "xesam:album") == "Album C"
        assert linux._gv_string(sample, "mpris:artUrl") == "https://example.com/a.jpg"
        be = linux.LinuxBackend()
        orig = linux.run_quiet
        linux.run_quiet = lambda cmd, timeout=5: subprocess.CompletedProcess(
            cmd, 0, "Playing\tfirefox\tBand\tSong\tAlbum\tfile:///tmp/a.png\n", "")
        try:
            info = be._playerctl()
        finally:
            linux.run_quiet = orig
        assert (info.artist, info.title, info.album, info.art_url, info.playing) == \
            ("Band", "Song", "Album", "file:///tmp/a.png", True)
        return "both parsers return album + artUrl"

    @check("cover art fetch: file:// and http:// (short timeout, size cap)")
    def _():
        from swale.core.tagger import fetch_art
        assert fetch_art(art.as_uri())[:4] == b"\x89PNG"
        srv, port = serve_dir(TMP)
        try:
            assert fetch_art(f"http://127.0.0.1:{port}/cover.png")[:4] == b"\x89PNG"
            assert fetch_art(f"http://127.0.0.1:{port}/missing.png") is None
        finally:
            srv.shutdown()
        assert fetch_art("ftp://x/y") is None
        return "ok"

    # -------------------------------------------------------- 6. converter
    from swale.core import converter as cv
    from swale.core import tools

    tone = TMP / "tone44.wav"
    ff("-f", "lavfi", "-i", "sine=f=440:d=2:sample_rate=44100", "-ac", "1", str(tone))
    mkv = TMP / "clip.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:d=2:r=25", "-f", "lavfi", "-i", "sine=d=2",
       "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(mkv))

    def run_conv(jobs):
        c = cv.Converter()
        done, failed, logs = [], [], []
        c.job_done.connect(lambda i, o: done.append(o))
        c.job_failed.connect(lambda i, m: failed.append(m))
        c.log.connect(logs.append)
        c.start(jobs)
        c.wait(180)
        pump(app, 0.3)
        return done, failed, logs, c

    @check("converter: every shared format, 48k/stereo default, 'Keep original' option")
    def _():
        out = TMP / "conv"
        from swale.core.audio import FORMATS
        done, failed, _, _ = run_conv([cv.Job(str(tone), "audio", f, str(out)) for f in FORMATS])
        assert not failed and len(done) == len(FORMATS), failed
        mp3 = probe(done[0])["streams"][0]
        assert mp3["bit_rate"] == "320000" and mp3["sample_rate"] == "48000" and mp3["channels"] == 2, mp3
        from swale.settings import DEFAULTS
        assert DEFAULTS["conv_rate"] == 48000 and DEFAULTS["conv_channels"] == 2
        done2, failed2, _, _ = run_conv([cv.Job(str(tone), "audio", "mp3_320", str(out / "keep"), rate=0, channels=0)])
        s = probe(done2[0])["streams"][0]
        assert s["sample_rate"] == "44100" and s["channels"] == 1
        return f"{[Path(d).suffix for d in done]}; default=48k stereo; keep original=44.1k mono"

    @check("converter: change container MKV -> MP4 -> MKV with -c copy (no re-encode)")
    def _():
        done, failed, logs, _ = run_conv([cv.Job(str(mkv), "remux", "", str(TMP / "remux"), remux_to="mp4")])
        assert not failed, failed
        mp4 = Path(done[0])
        assert mp4.suffix == ".mp4" and any("-c copy" in l for l in logs)
        codecs = sorted(s["codec_name"] for s in probe(mp4)["streams"])
        assert codecs == ["aac", "h264"], codecs
        done2, failed2, _, _ = run_conv([cv.Job(str(mp4), "remux", "", str(TMP / "remux2"), remux_to="mkv")])
        assert not failed2 and done2[0].endswith(".mkv")
        return f"{mkv.name} -> {mp4.name} -> {Path(done2[0]).name}, streams {codecs}"

    @check("converter: hardware encoder detection + Encoder picker + clean CPU fallback")
    def _():
        hw = tools.hardware_encoders()
        assert tools.pick_encoder("cpu") == "libx264"
        assert tools.pick_encoder("auto") == (hw[0] if hw else "libx264")
        for enc in ("h264_nvenc", "h264_vaapi", "h264_amf", "h264_qsv", "h264_videotoolbox", "libx264"):
            pre, args = cv._video_encoder_args(enc, 28, 24, 720)
            assert enc in args, enc
            if enc == "h264_vaapi":
                assert pre[0] == "-vaapi_device" and "hwupload" in args[args.index("-vf") + 1]
        orig = cv.resolve_encoder
        cv.resolve_encoder = lambda c: "h264_nvenc" if c == "gpu" else orig(c)
        try:
            done, failed, logs, c = run_conv([cv.Job(str(mkv), "shrink", "small", str(TMP / "shrink"),
                                                     encoder="gpu")])
        finally:
            cv.resolve_encoder = orig
        if "h264_nvenc" in hw:
            assert not failed and c.used_encoders == ["h264_nvenc"]
        else:
            assert not failed and c.used_encoders == ["libx264"], (failed, c.used_encoders)
            assert any("retrying on the CPU" in l for l in logs)
        pump(app, 3, until=lambda: win.converter.gpu_name is not None or "none" in win.converter.encoder.itemText(1))
        items = [win.converter.encoder.itemText(i) for i in range(win.converter.encoder.count())]
        assert items[0] == "Auto (GPU if available)" and items[2] == "CPU (libx264)" and items[1].startswith("GPU")
        return f"detected={list(hw) or 'none (box has no GPU)'}; fallback -> {c.used_encoders}; picker={items}"

    @check("converter UI: mode switching shows the right controls")
    def _():
        t = win.converter
        t.mode_btns["remux"].setChecked(True)
        assert t.remux.isVisibleTo(t) and not t.fmt.isVisibleTo(t) and not t.adv.isVisibleTo(t)
        t.mode_btns["shrink"].setChecked(True)
        assert t.encoder.isVisibleTo(t) and t.preset.isVisibleTo(t)
        t.mode_btns["audio"].setChecked(True)
        assert t.fmt.isVisibleTo(t) and t.fmt.currentData() == "mp3_320"
        rates = [t.rate.itemText(i) for i in range(t.rate.count())]
        chans = [t.channels.itemText(i) for i in range(t.channels.count())]
        assert rates == ["Keep original", "48 kHz", "44.1 kHz"] and chans == ["Keep original", "Stereo", "Mono"]
        return "ok"

    # -------------------------------------------------------- 7. updates
    from swale.core import app_update as au

    @check("update checker: install method, unpublished / 404 / newer / current")
    def _():
        assert au.install_method() == "source"
        os.environ["APPIMAGE"] = str(TMP / "Swale.AppImage")
        assert au.install_method() == "appimage"
        del os.environ["APPIMAGE"]
        # no-repo path still reports unpublished (don't call the live API)
        old_repo, old_env = swale.GITHUB_REPO, os.environ.pop("SWALE_GITHUB_REPO", None)
        swale.GITHUB_REPO = None
        try:
            assert au.check_for_update(None).status == "unpublished"
        finally:
            swale.GITHUB_REPO = old_repo
            if old_env is not None:
                os.environ["SWALE_GITHUB_REPO"] = old_env
        assert swale.GITHUB_REPO == "noxot13/swale"

        def f404(url):
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        i = au.check_for_update("o/r", fetch=f404)
        assert i.status == "unpublished" and "No Swale releases" in i.message
        assert au.check_for_update("o/r", fetch=lambda u: {"tag_name": "v9.9.9", "html_url": "h"}).status == "update"
        assert au.check_for_update("o/r", fetch=lambda u: {"tag_name": "v" + swale.__version__}).status == "current"
        return "friendly messages for every case"

    @check("AUR update: helper detection + Run Update in Terminal")
    def _():
        fake_bin = TMP / "bin"
        fake_bin.mkdir()
        log = TMP / "term-args.txt"
        for name in ("paru", "konsole"):
            p = fake_bin / name
            p.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$0\" \"$@\" > {log}\n")
            p.chmod(0o755)
        old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{fake_bin}:{old_path}"
        os.environ.pop("TERMINAL", None)
        try:
            assert au.aur_update_command() == "paru -Syu swale"
            term = au.run_in_terminal(au.aur_update_command())
            assert pump(app, 3, until=lambda: log.exists() and log.read_text().strip())
            args = log.read_text().splitlines()
            assert Path(term).name == "konsole" and args[1:3] == ["-e", "bash"] and "paru -Syu swale" in args[-1]
        finally:
            os.environ["PATH"] = old_path
        forms = {t: au.terminal_command(t, "X")[:3] for t in au.TERMINALS}
        assert forms["gnome-terminal"][1] == "--" and forms["xfce4-terminal"][1] == "-x"
        return f"konsole args {args[1:4]}"

    @check("update dialog shows command + Copy + Run in Terminal for AUR installs")
    def _():
        from swale.ui import update_dialog as ud
        orig = au.install_method
        ud.au.install_method = lambda: "aur"
        try:
            dlg = ud.UpdateDialog(win, checker=lambda: au.UpdateInfo("update", "Swale 9.9 is available", "9.9",
                                                                       "https://example.invalid", "aur"))
            pump(app, 1, until=lambda: dlg.info is not None)
            assert dlg.cmd.isVisibleTo(dlg) and dlg.btn_copy.isVisibleTo(dlg) and dlg.btn_term.isVisibleTo(dlg)
            assert dlg.cmd.text().endswith("-Syu swale")
            dlg.close()
            dlg2 = ud.UpdateDialog(win, checker=lambda: au.UpdateInfo(
                "unpublished", "No Swale releases have been published yet."))
            pump(app, 1, until=lambda: dlg2.info is not None)
            assert "published" in dlg2.head.text()
            dlg2.close()
        finally:
            ud.au.install_method = orig
        return "ok"

    @check("AppImage self-update: download, verify (magic + size + sha256), swap in place")
    def _():
        import hashlib
        rel = TMP / "rel"
        rel.mkdir()
        payload = b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\x00" * 5000
        (rel / "Swale-0.3.0-x86_64.AppImage").write_bytes(payload)
        (rel / "SHA256SUMS").write_text(hashlib.sha256(payload).hexdigest() + "  Swale-0.3.0-x86_64.AppImage\n")
        (rel / "bad.AppImage").write_bytes(b"not an appimage")
        srv, port = serve_dir(rel)
        cur = TMP / "Swale.AppImage"
        cur.write_bytes(b"\x7fELF old")
        base = f"http://127.0.0.1:{port}"
        try:
            info = au.UpdateInfo("update", "", "0.3.0", method="appimage", assets=[
                {"name": "Swale-0.3.0-x86_64.AppImage", "browser_download_url": f"{base}/Swale-0.3.0-x86_64.AppImage",
                 "size": len(payload)},
                {"name": "SHA256SUMS", "browser_download_url": f"{base}/SHA256SUMS"}])
            au.update_appimage(info, current=str(cur))
            assert cur.read_bytes() == payload and os.access(cur, os.X_OK)
            bad = au.UpdateInfo("update", "", "0.3.0", method="appimage", assets=[
                {"name": "bad.AppImage", "browser_download_url": f"{base}/bad.AppImage"}])
            try:
                au.update_appimage(bad, current=str(cur))
                raise AssertionError("bad AppImage accepted")
            except RuntimeError as e:
                assert "valid AppImage" in str(e)
            assert cur.read_bytes() == payload
            assert not list(TMP.glob(".swale-update-*"))
        finally:
            srv.shutdown()
        return "swapped + executable; invalid file rejected, original kept"

    # ------------------------------------------------------- 8. add-ons + TTS
    from swale.addons.official import official_addons
    from swale.addons.official.tts import engine

    @check("TTS script parsing: [pause Xs] tags + paragraph pauses")
    def _():
        segs = engine.parse_script("Hello there. How are you? [pause 1.5s] Fine.\n\nNext [PAUSE 2] end", 0.8)
        assert segs == [("text", "Hello there. How are you?"), ("pause", 1.5), ("text", "Fine."),
                        ("pause", 0.8), ("text", "Next"), ("pause", 2.0), ("text", "end")], segs
        long = engine.split_sentences("word " * 400)
        assert all(len(s) <= engine.MAX_CHUNK_CHARS + 1 for s in long)
        return f"{len(segs)} segments"

    @check("TTS pronunciation table: whole-word, case-insensitive, saved to JSON")
    def _():
        rows = [("SQL", "sequel"), ("GIF", "jif"), ("New York", "noo york")]
        assert engine.apply_pronunciations("sql and SQLite, a gif. New York!", rows) == \
            "sequel and SQLite, a jif. noo york!"
        engine.save_pronunciations(rows)
        assert engine.load_pronunciations() == rows
        assert engine.pronunciations_path() == HOME / ".config/swale/tts_pronunciations.json"
        return "ok"

    @check("TTS ambience mix command (loop, volume dB, fades, voice length)")
    def _():
        cmd = engine.build_mix_command("v.wav", "o.mp3", 30.0, "mp3_320",
                                       engine.Ambience("rain.ogg", -20, 3, 4))
        s = " ".join(cmd)
        assert "-stream_loop -1" in s and "volume=-20.00dB" in s and "afade=t=in:st=0:d=3.00" in s
        assert "afade=t=out:st=26.00:d=4.00" in s and "duration=first" in s and "320k" in s and "-ar 48000" in s
        return "ok"

    tts = official_addons()[0]
    tts_data = os.environ.get("SWALE_TTS_DATA")
    network = os.environ.get("SWALE_TEST_NETWORK") == "1"

    @check("Add-ons: runtime built for another Python version is flagged 'Needs reinstall'")
    def _():
        from swale.addons.official.base import OfficialAddon
        root = TMP / "stale_addon"

        class Fake(OfficialAddon):
            id = "fake"
            name = "Fake"
            import_check = "fakemod"

            @property
            def runtime_dir(self):
                return root
        f = Fake()
        (root / "pylib" / "fakemod").mkdir(parents=True, exist_ok=True)
        assert f.runtime_installed() and not f.runtime_stale()          # legacy: no marker
        (root / "pylib" / ".swale-python").write_text(f._py_tag())
        assert f.runtime_installed()
        (root / "pylib" / ".swale-python").write_text("2.7")
        assert f.runtime_stale() and not f.runtime_installed() and not f.is_installed()
        return "marker match -> installed; mismatch -> needs reinstall"

    @check("Add-ons tab: TTS & Ambience card (size, status, Install button) + add-ons folder")
    def _():
        t = win.addons_tab
        card = t.cards["tts"]
        assert tts.name == "TTS & Ambience" and tts.size_text == "~335 MB"
        assert card.btn.text() == "Install" and "Not installed" in card.badge.text()
        assert "TTS & Ambience" not in win.tab_titles()
        assert (HOME / ".config/swale/addons").is_dir()
        assert [m.path.name for m in tts.model_files()] == ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
        assert all(str(m.path).startswith(str(HOME / ".local/share/swale/models/kokoro")) for m in tts.model_files())
        return "Not installed, Install button shown"

    def link_existing_install():
        src = Path(tts_data) / "swale"
        dst = HOME / ".local/share/swale"
        (dst / "addons/tts").mkdir(parents=True, exist_ok=True)
        (dst / "models/kokoro").mkdir(parents=True, exist_ok=True)
        os.symlink(src / "addons/tts/pylib", dst / "addons/tts/pylib")
        for f in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
            os.symlink(src / "models/kokoro" / f, dst / "models/kokoro" / f)

    @check("Add-ons: Install TTS & Ambience -> tab appears dynamically")
    def _():
        card = win.addons_tab.cards["tts"]
        if network:
            card.install()
            assert pump(app, 700, until=lambda: card.job is None), "install timed out"
            how = "fresh install (pip + 335 MB models)"
        elif tts_data:
            link_existing_install()
            win.addons_tab.installed.emit(tts)
            pump(app, 0.5)
            how = "reused existing install"
        else:
            raise RuntimeError("set SWALE_TEST_NETWORK=1 or SWALE_TTS_DATA to test the TTS add-on")
        pump(app, 0.5)
        assert tts.is_installed(), card.state.text()
        card.refresh()
        assert card.btn.text() == "Remove" and "Installed" in card.badge.text()
        assert "TTS & Ambience" in win.tab_titles()
        assert win.tab_titles().index("TTS & Ambience") < win.tab_titles().index("Add-ons")
        return how + f"; nav={win.tab_titles()}"

    def tts_widget():
        return next(p.widget for p in win.pages if p.title == "TTS & Ambience")

    @check("TTS tab: voices, blend, speed, presets save/load/delete (tts_presets.json)")
    def _():
        w = tts_widget()
        assert w.voice.count() == 54 and w.voice.findData("af_heart") >= 0
        w.set_voice_mix([("bf_emma", 0.7), ("am_adam", 0.3)])
        w.speed.setValue(125)
        w.save_preset("Calm narrator")
        data = json.loads(engine.presets_path().read_text())
        assert data["Calm narrator"]["voice"] == "bf_emma" and data["Calm narrator"]["voice2"] == "am_adam"
        assert abs(data["Calm narrator"]["blend"] - 0.7) < 1e-6 and abs(data["Calm narrator"]["speed"] - 1.25) < 1e-6
        w.set_voice_mix([("af_sky", 1.0)])
        w.speed.setValue(100)
        w.apply_preset("Calm narrator")
        assert w.voice.currentData() == "bf_emma" and w.voice_count.currentData() == 2 and w.speed.value() == 125
        w.delete_preset("Calm narrator")
        assert "Calm narrator" not in json.loads(engine.presets_path().read_text())
        assert w.speed.minimum() == 50 and w.speed.maximum() == 200
        return "54 voices; preset round-trip OK"

    @check("pronunciation helper: whole words, any case, multiple rules, count, formatting kept")
    def _():
        rows = [("cat", "kat"), ("GIF", "jif"), ("New York", "noo york"), ("New", "nyoo"), ("kat", "SHOULD-NOT")]
        src = "The Cat sat.\n\nconcatenate CATS cat! gif, GIF.\r\n  New York is new.\t[pause 1] cat"
        out, n = engine.apply_pronunciations_count(src, rows)
        assert out == ("The kat sat.\n\nconcatenate CATS kat! jif, jif.\r\n  noo york is nyoo.\t[pause 1] kat"), out
        assert n == 7, n                                   # 3x cat, 2x gif, New York, new
        assert engine.apply_pronunciations(src, rows) == out
        assert engine.apply_pronunciations_count(src, []) == (src, 0)
        assert engine.apply_pronunciations_count("", rows) == ("", 0)
        # duplicates: last row wins; blank words ignored; regex characters are literal
        out2, n2 = engine.apply_pronunciations_count("a.b and aXb, C++ rocks", [("a.b", "A dot B"), ("  ", "x"),
                                                                                ("c++", "see plus plus"),
                                                                                ("A.B", "ay bee")])
        assert out2 == "ay bee and aXb, see plus plus rocks" and n2 == 2, (out2, n2)
        # unicode words + boundaries
        out3, n3 = engine.apply_pronunciations_count("Café cafés CAFÉ", [("café", "ka-fay")])
        assert out3 == "ka-fay cafés ka-fay" and n3 == 2, out3
        return f"{n} replacements, substrings untouched, newlines kept"

    @check("export cleaned .txt helper: UTF-8 file, newlines preserved, replacement count, default names")
    def _():
        rows = [("naïve", "nah-eev"), ("Swale", "swail")]
        text = "A naïve plan —\n\nSWALE and swales.\n“Quotes” 日本語\n"
        dst = TMP / "export" / "out_tts.txt"
        n = engine.export_cleaned_txt(text, rows, dst)
        assert n == 2
        raw = dst.read_bytes()
        assert raw.decode("utf-8") == "A nah-eev plan —\n\nswail and swales.\n“Quotes” 日本語\n"
        assert b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf")
        n0 = engine.export_cleaned_txt("nothing here", rows, TMP / "export" / "noext")
        assert n0 == 0 and (TMP / "export" / "noext.txt").read_text(encoding="utf-8") == "nothing here"
        assert engine.cleaned_txt_name("/x/My Script.txt") == "My Script_tts.txt"
        assert engine.cleaned_txt_name(None) == "cleaned_tts.txt" and engine.cleaned_txt_name("") == "cleaned_tts.txt"
        return "UTF-8, LF kept, no BOM, 2 replacements"

    @check("TTS tab: 'Export Cleaned .txt' button beside 'Load .txt' (default name, rules applied, count shown)")
    def _():
        from PySide6.QtWidgets import QPushButton
        w = tts_widget()
        lay = w.btn_load.parentWidget().layout()
        btns = []
        def walk(l):
            for i in range(l.count()):
                it = l.itemAt(i)
                if it.widget() and isinstance(it.widget(), QPushButton):
                    btns.append(it.widget().text())
                elif it.layout():
                    walk(it.layout())
        walk(lay)
        i = btns.index("Load .txt…")
        assert btns[i + 1] == "Export Cleaned .txt…", btns
        # nothing loaded -> cleaned_tts.txt in the TTS output folder
        w.script.setPlainText("")
        w._loaded_path = ""
        assert w.export_cleaned_txt(str(TMP / "never.txt")) is None and not (TMP / "never.txt").exists()
        w.out_dir.set_path(str(TMP / "ttsout"))
        assert w.default_export_path().name == "cleaned_tts.txt"
        assert w.default_export_path().parent == Path(w.out_dir.path() or str(Path.home())).expanduser()
        # loaded file -> <stem>_tts.txt next to it
        src = TMP / "chapter one.txt"
        src.write_text("Read the README.\nThe readme is short; readmes are not.\n", encoding="utf-8")
        w.load_txt(str(src))
        assert w.default_export_path() == TMP / "chapter one_tts.txt"
        w.pron.setRowCount(0)
        w._add_pron_row("readme", "read me")
        n = w.export_cleaned_txt(str(TMP / "chapter one_tts.txt"))
        assert n == 2, n
        assert (TMP / "chapter one_tts.txt").read_text(encoding="utf-8") == \
            "Read the read me.\nThe read me is short; readmes are not.\n"
        assert "2 replacements" in w.state.text(), w.state.text()
        assert w.script.toPlainText().startswith("Read the README.")     # script box itself unchanged
        w.pron.setRowCount(0)
        w.save_pronunciations()
        w.out_name.clear()
        w.script.clear()
        return f"buttons={btns}; '{w.state.text()}'"

    @check("TTS default voice is a female voice (af_heart)")
    def _():
        from swale.addons.official.tts.voices import DEFAULT_VOICE, VOICES
        assert DEFAULT_VOICE == "af_heart" and DEFAULT_VOICE in VOICES
        assert engine.VoicePreset().voice == "af_heart"
        from swale.settings import DEFAULTS
        assert DEFAULTS.get("tts_voice", "af_heart") == "af_heart"
        w = tts_widget()
        return f"default={DEFAULT_VOICE}; widget shows {w.voice.currentData()}"

    @check("TTS tab: Load/Save .txt + pronunciation editor rows")
    def _():
        w = tts_widget()
        p = TMP / "script.txt"
        p.write_text("Line one.\n\nLine two [pause 1].")
        w.load_txt(str(p))
        assert w.script.toPlainText().startswith("Line one.") and w.out_name.text() == "script"
        w.save_txt(str(TMP / "saved.txt"))
        assert (TMP / "saved.txt").read_text() == p.read_text()
        w._add_pron_row("Kokoro", "koh koh roh")
        assert ("Kokoro", "koh koh roh") in engine.load_pronunciations()
        w.pron.selectRow(w.pron.rowCount() - 1)
        w._del_pron_rows()
        assert ("Kokoro", "koh koh roh") not in engine.load_pronunciations()
        return "ok"

    @check("TTS render: blended voice + speed + ambience bed -> MP3 320k/48k stereo (+ other formats)")
    def _():
        amb = TMP / "rain.ogg"
        ff("-f", "lavfi", "-i", "anoisesrc=color=pink:d=3:r=48000", "-c:a", "libopus", str(amb))
        out = TMP / "tts" / "speech.mp3"
        job = engine.TTSJob(text="Welcome to Swale. [pause 0.5] This is the text to speech add-on.\n\nGoodbye.",
                            out_path=str(out),
                            preset=engine.VoicePreset("af_heart", "am_michael", 0.6, 1.15, 0.6),
                            ambience=engine.Ambience(str(amb), -18, 1, 1),
                            pronunciations=[("Swale", "swail")])
        prog = []
        engine.render(job, lambda p, t: prog.append(p))
        pr = probe(out)
        a = pr["streams"][0]
        assert a["codec_name"] == "mp3" and a["bit_rate"] == "320000" and a["sample_rate"] == "48000" \
            and a["channels"] == 2, a
        dur = float(pr["format"]["duration"])
        assert dur > 3 and prog[-1] == 100
        for fmt in ("flac", "opus", "m4a", "wav"):
            o = TMP / "tts" / f"speech.{fmt}"
            engine.render(engine.TTSJob(text="Short test.", out_path=str(o), fmt=fmt))
            assert o.exists() and o.stat().st_size > 1000
        return f"{dur:.1f}s voice with looped 3s ambience; flac/opus/m4a/wav OK"

    @check("TTS tab: Make audio (progress, Play enabled) + Cancel + Preview")
    def _():
        w = tts_widget()
        w.script.setPlainText("This is a generic test script. " * 3)
        w.out_dir.set_path(str(TMP / "tts_ui"))
        w.out_name.setText("ui_test")
        w._select(w.fmt, "mp3_320")
        w.layer_rows[0].sound.setCurrentIndex(w.layer_rows[0].sound.findData('none'))
        w.make()
        assert pump(app, 120, until=lambda: w.btn_make.isEnabled())
        assert w.last_output.endswith("ui_test.mp3") and Path(w.last_output).exists(), w.state.text()
        assert w.btn_play.isEnabled() and w.bar.value() == 1000
        w.script.setPlainText("A much longer script to cancel. " * 80)
        w.make()
        w.btn_cancel.click()
        assert pump(app, 120, until=lambda: w.btn_make.isEnabled())
        assert w.state.text() == "Cancelled", w.state.text()
        shown = []
        w.previewer.done.disconnect()
        w.previewer.done.connect(shown.append)
        w.preview()
        assert pump(app, 60, until=lambda: bool(shown))
        assert Path(shown[0]).exists()
        return f"made {Path(w.last_output).name}; cancel OK; preview OK"

    @check("Add-ons: Remove TTS & Ambience -> files deleted, tab removed")
    def _():
        card = win.addons_tab.cards["tts"]
        orig = win.addons_tab.confirm_remove
        win.addons_tab.confirm_remove = lambda a: True
        try:
            card.btn.click()
        finally:
            win.addons_tab.confirm_remove = orig
        pump(app, 0.5)
        assert not tts.is_installed()
        assert not (HOME / ".local/share/swale/models/kokoro").exists()
        assert not tts.runtime_dir.exists()
        assert "TTS & Ambience" not in win.tab_titles()
        assert card.btn.text() == "Install"
        if tts_data:
            assert (Path(tts_data) / "swale/models/kokoro/kokoro-v1.0.onnx").exists()
        return f"nav={win.tab_titles()}"

    # ------------------------------------------------------ 9. notes + packaging
    @check("Notes tab content + Check for Updates / shortcut buttons")
    def _():
        from swale.ui.notes_tab import NOTES
        for s in ("uses your GPU when it can", "NVIDIA, AMD or Intel", "otherwise the CPU",
                  "ffmpeg, yt-dlp, deno and playerctl", "gdbus", "Add-ons", "desktop shortcut",
                  "Check for updates", "What is DRM?", "Settings"):
            assert s in NOTES, s
        return "ok"

    @check("packaging: PKGBUILD deps, PyInstaller spec, Inno Setup script")
    def _():
        pk = (ROOT / "packaging/aur/PKGBUILD").read_text()
        assert f"pkgver={swale.__version__}" in pk and "depends=('python' 'pyside6' 'qt6-multimedia' 'qt6-multimedia-ffmpeg' 'python-pillow' 'python-pillow-heif' 'ffmpeg' 'yt-dlp' 'deno' 'playerctl')" in pk
        iss = (ROOT / "packaging/swale.iss").read_text()
        assert "PrivilegesRequiredOverridesAllowed=dialog" in iss and "Create a desktop shortcut" in iss
        assert f'#define AppVersion "{swale.__version__}"' in iss
        spec = (ROOT / "packaging/swale.spec").read_text()
        compile(spec, "swale.spec", "exec")
        # 0.7.0: official add-ons are separate downloads, the built-in online list is bundled
        assert "swale.addons.official.tts" not in spec and "remote_default.json" in spec
        return "ok"

    @check("repo is generic: no personal names / project-specific strings")
    def _():
        bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b", "cachyos-" + "vector"]),
                         re.I)
        hits = []
        for p in ROOT.rglob("*"):
            if p.is_dir() or any(x in p.parts for x in (".venv", "__pycache__", ".git")) or p.suffix == ".png":
                continue
            try:
                txt = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for n, line in enumerate(txt.splitlines(), 1):
                if bad.search(line):
                    hits.append(f"{p.relative_to(ROOT)}:{n}")
        assert not hits, hits
        return "0 hits"

    win.close()
    pump(app, 0.3)
    print(f"Swale {swale.__version__} v0.2 feature tests (Python {sys.version.split()[0]})")
    ok = True
    for name, passed, info in results:
        ok &= passed
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {info}")
    print(f"{sum(r[1] for r in results)}/{len(results)} passed")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
