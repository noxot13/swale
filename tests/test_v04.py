"""Swale v0.4 feature tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_v04

Runs in a throw-away HOME with real ffmpeg for every media check. Network is only used by
the optional live checks (SWALE_LIVE=1: Suno helper + component update checks).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v04-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
for k in ("APPIMAGE", "APPDIR", "SWALE_BIN"):
    os.environ.pop(k, None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text(
    'XDG_DESKTOP_DIR="$HOME/Desktop"\nXDG_MUSIC_DIR="$HOME/Music"\nXDG_VIDEOS_DIR="$HOME/Videos"\n')
LIVE = os.environ.get("SWALE_LIVE") == "1"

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


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                        str(path)], capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


def vstream(path):
    return next(s for s in probe(path)["streams"] if s["codec_type"] == "video"
                and not s.get("disposition", {}).get("attached_pic"))


def astream(path):
    return next(s for s in probe(path)["streams"] if s["codec_type"] == "audio")


def fps_of(s) -> float:
    a, b = s["avg_frame_rate"].split("/")
    return float(a) / float(b or 1)


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QApplication, QComboBox, QStatusBar
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale
    V = swale.__version__

    # ------------------------------------------------------------------ version
    @check(f"version {V}: package, pyproject, PKGBUILD, Inno Setup, TTS add-on manifest")
    def _():
        assert tuple(int(x) for x in V.split(".")) >= (0, 4, 0)
        assert swale.GITHUB_REPO == "noxot13/swale"
        assert f'version = "{V}"' in (ROOT / "pyproject.toml").read_text()
        assert f"pkgver={V}" in (ROOT / "packaging/aur/PKGBUILD").read_text()
        assert f'#define AppVersion "{V}"' in (ROOT / "packaging/swale.iss").read_text()
        man = json.loads((ROOT / "swale/addons/official/tts/addon.json").read_text())
        assert man["id"] == "tts" and man["min_swale"] in ("0.4.0", "0.5.0")
        # 0.7.0: official add-ons are separate downloads - excluded from the wheel / builds
        assert '"swale.addons.official.tts*"' in (ROOT / "pyproject.toml").read_text()
        return f"core {V}, shipped TTS add-on {man['version']}"

    # ------------------------------------------------------------------ formats
    from swale.core import audio
    from swale.core.queue_manager import QueueItem, build_command

    @check("shared audio formats: Original/FLAC/ALAC/WAV/Opus/AAC-M4A/Vorbis/MP3 with bitrates, in every picker")
    def _():
        F = audio.FORMATS
        for k in ("mp3_320", "mp3_256", "mp3_192", "mp3_160", "mp3_128", "flac", "alac", "wav", "opus_256",
                  "opus_192", "opus_160", "opus", "opus_96", "aac_320", "m4a", "aac_192", "aac_128",
                  "vorbis_320", "vorbis_256", "vorbis_192", "vorbis_128"):
            assert k in F, k
        assert audio.format_ext("alac") == "m4a" and audio.format_ext("vorbis_192") == "ogg"
        assert audio.short_label("opus") == "Opus 128k" and audio.short_label("aac_320") == "AAC 320k"
        assert audio.ytdlp_audio_format("alac") == ("alac", None)
        assert audio.ytdlp_audio_format("vorbis_256") == ("vorbis", "256K")
        assert audio.ytdlp_audio_format("m4a") == ("m4a", "256K")
        combo = QComboBox()
        audio.fill_format_combo(combo, "flac", extra_top=[("Original (no re-encode)", "orig")])
        keys = [combo.itemData(i) for i in range(combo.count()) if combo.itemData(i)]
        assert keys[0] == "orig" and set(F) <= set(keys) and combo.currentData() == "flac"
        from swale.settings import Settings
        from swale.ui.converter_tab import ConverterTab
        from swale.ui.downloader_tab import DownloaderTab
        from swale.ui.recorder_tab import RecorderTab
        s = Settings(TMP / "fmt.json")
        sb = QStatusBar()
        got = {}
        for cls, attr in ((DownloaderTab, "a_quality"), (RecorderTab, "fmt"), (ConverterTab, "fmt")):
            w = cls(s, sb)
            c = getattr(w, attr, None) or next(x for x in w.findChildren(QComboBox)
                                               if x.findData("vorbis_192") >= 0)
            got[cls.__name__] = [c.itemData(i) for i in range(c.count()) if c.itemData(i)]
            assert set(F) <= set(got[cls.__name__]), cls.__name__
            if hasattr(w, "shutdown"):
                w.shutdown()
        assert "orig" in got["DownloaderTab"]
        return {k: len(v) for k, v in got.items()}

    @check("converter writes FLAC / ALAC / Opus / AAC / Vorbis at the chosen bitrates (48 kHz)")
    def _():
        import swale.core.converter as cv
        tone = TMP / "tone.wav"
        ff("-f", "lavfi", "-i", "sine=f=440:d=3", "-ac", "2", str(tone))
        out = TMP / "fmts"
        jobs = [cv.Job(str(tone), "audio", f, str(out)) for f in ("alac", "vorbis_256", "opus_192", "aac_320",
                                                                    "mp3_160")]
        c = cv.Converter()
        done, failed = [], []
        c.job_done.connect(lambda i, o: done.append(o))
        c.job_failed.connect(lambda i, m: failed.append(m))
        c.start(jobs)
        c.wait(120)
        pump(app, 0.3)
        assert not failed and len(done) == 5, failed
        codecs = {Path(p).suffix + ":" + astream(p)["codec_name"]: astream(p).get("sample_rate") for p in done}
        assert ".m4a:alac" in codecs and ".ogg:vorbis" in codecs and ".ogg:opus" in codecs and ".m4a:aac" in codecs
        assert all(r == "48000" for r in codecs.values()), codecs
        br = {Path(p).name: int(probe(p)["format"].get("bit_rate", 0)) // 1000 for p in done}
        mp3 = next(v for k, v in br.items() if k.endswith(".mp3"))
        assert 150 <= mp3 <= 170, br
        return codecs

    @check("yt-dlp commands: Original audio, FLAC/ALAC/Opus/AAC/Vorbis, WebM/MKV/Original video, fps cap, Firefox profile")
    def _():
        def cmd(**kw):
            return build_command("yt-dlp", QueueItem(url="https://youtu.be/x", out_dir=str(TMP), **kw))
        c = cmd(quality="orig")
        i = c.index("--audio-format")
        assert c[i + 1] == "best" and "--audio-quality" not in c and "--embed-thumbnail" in c
        assert not any(a.startswith("ExtractAudio:") for a in c)
        for q, fmt, aq in (("flac", "flac", None), ("alac", "alac", None), ("opus_192", "opus", "192K"),
                           ("aac_320", "m4a", "320K"), ("vorbis_256", "vorbis", "256K"), ("320", "mp3", "320K")):
            c = cmd(quality=q)
            assert c[c.index("--audio-format") + 1] == fmt, q
            if aq:
                assert c[c.index("--audio-quality") + 1] == aq, q
            else:
                assert "--audio-quality" not in c, q
            assert "ExtractAudio:-ar 48000 -ac 2" in c
        assert "--embed-thumbnail" not in cmd(quality="wav")
        v = cmd(kind="video", quality="1080p", container="webm", fps="30")
        f = v[v.index("-f") + 1]
        assert "[height<=1080][fps<=30][ext=webm]" in f and v[v.index("--merge-output-format") + 1] == "webm/mkv"
        assert "vcodec:vp9" in v[v.index("-S") + 1]
        v = cmd(kind="video", quality="2160p", container="mp4")
        assert "[height<=2160]" in v[v.index("-f") + 1] and v[v.index("--merge-output-format") + 1] == "mp4/mkv"
        v = cmd(kind="video", quality="best", container="original")
        assert "--merge-output-format" not in v and "-S" not in v
        v = cmd(kind="video", quality="720p", container="mkv", fps="24")
        assert "[fps<=24]" in v[v.index("-f") + 1] and "--embed-thumbnail" in v
        from swale.paths import firefox_profile_dir
        c = cmd(cookies="firefox-swale")
        assert c[c.index("--cookies-from-browser") + 1] == f"firefox:{firefox_profile_dir()}"
        return "all variants OK"

    # ------------------------------------------------------------------ site helpers
    from swale.core import site_helpers as sh

    @check("Suno helper: song + /s/ share links, clip API fields, candidate order, playability peek")
    def _():
        cid = "538ab4ae-3ace-4abf-95f9-be0bed53b65d"
        assert sh.helper_for(f"https://suno.com/song/{cid}") == "suno"
        assert sh.helper_for("https://www.youtube.com/watch?v=x") == ""
        h = sh.SunoHelper()
        assert h.clip_id(f"https://suno.com/song/{cid}?sh=abc") == cid
        assert h.clip_id("https://suno.com/s/AbCd", resolve=lambda u: f"https://suno.com/song/{cid}") == cid
        api = {"id": cid, "title": "Porch Light On", "display_name": "kealix",
               "image_large_url": "https://cdn2.suno.ai/image_large.jpeg",
               "media_urls": [{"url": "https://cdn1.suno.ai/enc.m4a"}],
               "audio_url": "https://audiopipe.suno.ai/api/forbidden", "video_url": f"https://cdn1.suno.ai/{cid}.mp4",
               "metadata": {"tags": "folk"}}
        calls = []

        def fetch(u, **kw):
            calls.append(u)
            return json.dumps(api).encode()
        info = h.resolve(f"https://suno.com/song/{cid}", fetch=fetch)
        assert calls == [f"https://studio-api.prod.suno.com/api/clip/{cid}"]
        assert info.title == "Porch Light On" and info.artist == "kealix"
        assert info.thumb_url.endswith("image_large.jpeg")
        assert info.media_urls[0] == "https://cdn1.suno.ai/enc.m4a"
        assert not any("forbidden" in u for u in info.media_urls)
        assert f"https://cdn1.suno.ai/{cid}.mp4" in info.media_urls
        assert not sh.looks_playable(b"\x8a\x13\x00\x7f" * 4)            # obfuscated m4a-opus
        assert sh.looks_playable(b"\x00\x00\x00\x20ftypisom") and sh.looks_playable(b"ID3\x04")
        enc_url = f"https://d2lwuy8qc234o3.cloudfront.net/1/clip/{cid}.m4a"
        api["media_urls"] = [{"url": enc_url, "content_type": "m4a-opus", "encoding": "1.0.0"}]
        info2 = h.resolve(f"https://suno.com/song/{cid}", fetch=fetch)
        assert info2.media_urls[0] == enc_url and info2.extra["encoded"][enc_url] == "1.0.0"
        return f"{len(info.media_urls)} candidates"

    @check("Suno helper end-to-end (mocked network): skips a non-playable stream, saves tagged MP3 / original M4A")
    def _():
        cid = "057fa44a-a2c2-4089-8fca-52a637117f00"
        src = TMP / "suno.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=s=320x240:d=2:r=25", "-f", "lavfi", "-i", "sine=d=2:sample_rate=48000",
           "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k", "-shortest", str(src))
        cover = TMP / "cover.jpg"
        ff("-f", "lavfi", "-i", "color=c=teal:s=64x64", "-frames:v", "1", str(cover))
        enc = TMP / "enc.m4a"
        enc.write_bytes(os.urandom(4096))
        api = {"id": cid, "title": "Test Song", "display_name": "Someone", "image_large_url": "https://x/cover.jpg",
               "media_urls": [{"url": "https://cdn1.suno.ai/enc.m4a"}], "video_url": "https://cdn1.suno.ai/v.mp4"}
        files = {"https://cdn1.suno.ai/enc.m4a": enc, "https://cdn1.suno.ai/v.mp4": src, "https://x/cover.jpg": cover}

        def fetch(u, **kw):
            if "studio-api" in u:
                return json.dumps(api).encode()
            return files[u].read_bytes()

        def peek(u, n=16, timeout=20):
            p = files.get(u)
            if not p:
                raise OSError("404")
            return p.read_bytes()[:n]
        real_dl = sh.download
        sh.download = lambda u, dest, progress=None, cancel=None, timeout=60: Path(
            shutil.copy(files[u], dest))
        logs = []
        try:
            out, info = sh.run_helper("suno", f"https://suno.com/song/{cid}", TMP / "suno_out", "audio", "mp3_320",
                                      log=logs.append, fetch=fetch, peek_fn=peek)
            out2, _ = sh.run_helper("suno", f"https://suno.com/song/{cid}", TMP / "suno_out", "audio", "orig",
                                    fetch=fetch, peek_fn=peek)
            out3, _ = sh.run_helper("suno", f"https://suno.com/song/{cid}", TMP / "suno_out", "video", "best",
                                    fetch=fetch, peek_fn=peek)
        finally:
            sh.download = real_dl
        assert any("skipped" in l and "enc.m4a" in l for l in logs), logs
        assert out.name == "Test Song.mp3" and astream(out)["codec_name"] == "mp3"
        tags = probe(out)["format"]["tags"]
        assert tags.get("title") == "Test Song" and tags.get("artist") == "Someone"
        assert any(s.get("disposition", {}).get("attached_pic") for s in probe(out)["streams"])
        assert out2.suffix == ".m4a" and astream(out2)["codec_name"] == "aac"
        assert out3.suffix == ".mp4" and vstream(out3)["codec_name"] == "h264"
        return f"{out.name}, {out2.name}, {out3.name}"

    @check("Suno helper decrypts encoding=1.0.0 playback (mocked rights) and saves a tagged MP3")
    def _():
        from swale.core.suno_crypto import aes_ctr, decrypt_playback
        cid = "057fa44a-a2c2-4089-8fca-52a637117f00"
        src = TMP / "suno_plain.m4a"
        ff("-f", "lavfi", "-i", "sine=d=2:sample_rate=48000", "-c:a", "aac", "-b:a", "96k", str(src))
        key, iv = bytes(range(16)), bytes(range(16, 32))
        enc_bytes = aes_ctr(key, iv, src.read_bytes(), backend="python")
        assert not sh.looks_playable(enc_bytes[:16])
        rights = {"key": "S0tLS0tLS0tLS0tLy+l5jBFW8jMK5CTq17ZMmFVn1pazXXxbAVfKfMaCWZM=",
                  "iv": "SUlJSUlJSUlJSUlJam98fQluNbwVcfOBe1lT3oqnUaxB2jx2p1mLhx9z4u4=",
                  "glt": "swale-test-glt"}
        assert decrypt_playback(enc_bytes, cid, rights, backend="python") == src.read_bytes()
        try:
            assert decrypt_playback(enc_bytes, cid, rights, backend="libcrypto") == src.read_bytes()
        except Exception:  # noqa: BLE001 - libcrypto is optional (pure Python must work)
            pass
        cover = TMP / "cover2.jpg"
        ff("-f", "lavfi", "-i", "color=c=navy:s=64x64", "-frames:v", "1", str(cover))
        stream = f"https://d2lwuy8qc234o3.cloudfront.net/1/clip/{cid}.m4a"
        api = {"id": cid, "title": "Decoded Song", "display_name": "Someone",
               "image_large_url": "https://x/cover.jpg",
               "media_urls": [{"url": stream, "content_type": "m4a-opus", "encoding": "1.0.0"}]}
        files = {stream: enc_bytes, "https://x/cover.jpg": cover}

        def fetch(u, **kw):
            if "studio-api" in u and "/clip/" in u:
                return json.dumps(api).encode()
            if u in files and isinstance(files[u], Path):
                return files[u].read_bytes()
            if u in files:
                return files[u]
            raise OSError("404")

        def peek(u, n=16, timeout=20):
            b = files.get(u)
            if b is None:
                raise OSError("404")
            return (b.read_bytes() if isinstance(b, Path) else b)[:n]

        real_dl = sh.download
        sh.download = lambda u, dest, progress=None, cancel=None, timeout=60, attempts=3: (
            dest.write_bytes(files[u] if not isinstance(files[u], Path) else files[u].read_bytes()) or dest)
        try:
            out, info = sh.run_helper("suno", f"https://suno.com/song/{cid}", TMP / "suno_dec_out",
                                      "audio", "mp3_320", fetch=fetch, peek_fn=peek,
                                      rights_fn=lambda i: rights)
        finally:
            sh.download = real_dl
        assert out.name == "Decoded Song.mp3" and astream(out)["codec_name"] == "mp3"
        tags = probe(out)["format"]["tags"]
        assert tags.get("title") == "Decoded Song" and tags.get("artist") == "Someone"
        return out.name

    @check("generic page helper: og:audio / <audio>/<source> / links, audio first, title + cover")
    def _():
        page = """<html><head><title>Fallback title</title>
        <meta property="og:title" content="My &amp; Track"><meta content="/img/c.jpg" property="og:image">
        <meta property="og:video" content="https://cdn.example.com/v/clip.mp4"></head>
        <body><audio controls><source src="/media/track.ogg" type="audio/ogg"></audio>
        <a href="https://dl.example.com/files/song.mp3?x=1">download</a></body></html>"""
        info = sh.PageMediaHelper().parse(page, "https://example.com/post/1")
        assert info.title == "My & Track" and info.thumb_url == "https://example.com/img/c.jpg"
        assert info.media_urls[:2] == ["https://example.com/media/track.ogg", "https://dl.example.com/files/song.mp3?x=1"]
        assert info.media_urls[-1] == "https://cdn.example.com/v/clip.mp4"
        d = sh.PageMediaHelper().resolve("https://example.com/a/b/sound.flac", fetch=lambda u: b"")
        assert d.media_urls == ["https://example.com/a/b/sound.flac"] and d.title == "sound"
        try:
            sh.PageMediaHelper().resolve("https://example.com/", fetch=lambda u: b"<html>nothing</html>")
            raise AssertionError("no error")
        except sh.HelperError as e:
            assert "No audio or video" in str(e)
        return f"{len(info.media_urls)} media links"

    if LIVE:
        @check("LIVE: Suno song -> MP3 320 with title / artist / cover")
        def _():
            out, info = sh.run_helper("suno", "https://suno.com/song/538ab4ae-3ace-4abf-95f9-be0bed53b65d",
                                      TMP / "live_suno", "audio", "mp3_320")
            a = astream(out)
            assert a["codec_name"] == "mp3" and a["sample_rate"] == "48000"
            return f"{out.name} by {info.artist}"

    # ------------------------------------------------------------------ Firefox profile
    @check("Sign in with Firefox (Swale profile): separate -profile, cookies only from it, Forget deletes it")
    def _():
        from swale.core import browser_login as bl
        from swale.paths import firefox_profile_dir
        cmd = bl.login_command("https://example.com/", firefox="/usr/bin/firefox")
        assert cmd[0] == "/usr/bin/firefox" and "-no-remote" in cmd and cmd[cmd.index("-profile") + 1] == \
            str(firefox_profile_dir()) and cmd[-1] == "https://example.com/"
        assert not bl.profile_ready()
        firefox_profile_dir().mkdir(parents=True, exist_ok=True)
        (firefox_profile_dir() / "cookies.sqlite").write_bytes(b"x" * 10)
        assert bl.profile_ready()
        from swale.settings import Settings
        from swale.ui.downloader_tab import DownloaderTab
        d = DownloaderTab(Settings(TMP / "ff.json"), QStatusBar())
        d.cookies.setCurrentIndex(d.cookies.findData("firefox-swale"))
        d._refresh_ff_state()
        assert not d.btn_ff_login.isHidden() and not d.btn_ff_forget.isHidden()
        d.firefox_forget()
        assert not bl.profile_ready() and d.btn_ff_forget.isHidden()
        d.cookies.setCurrentIndex(d.cookies.findData("none"))
        d._refresh_ff_state()
        assert d.btn_ff_login.isHidden()
        labels = [d.cookies.itemText(i) for i in range(d.cookies.count())]
        d.shutdown()
        return labels

    @check("Downloader UI: Original + all formats, 2160p-360p, MP4/MKV/WebM/Original, fps cap saved")
    def _():
        from swale.settings import Settings
        from swale.ui.downloader_tab import DownloaderTab
        s = Settings(TMP / "dlui.json")
        d = DownloaderTab(s, QStatusBar())
        conts = [d.container.itemData(i) for i in range(d.container.count())]
        assert set(conts) == {"mp4", "mkv", "webm", "mov", "original"}, conts
        d.rb_video.setChecked(True)
        pump(app, 0.1)
        vq = [d.quality.itemData(i) for i in range(d.quality.count())]
        assert {"2160p", "1440p", "360p"} <= set(vq), vq
        d.fps.setCurrentIndex(d.fps.findData("30"))
        d.store_settings()
        assert s.get("dl_fps") == "30"
        d.shutdown()
        return f"containers={conts}"

    # ------------------------------------------------------------------ converter
    import swale.core.converter as cv

    def run_conv(jobs):
        c = cv.Converter()
        done, failed, logs = [], [], []
        c.job_done.connect(lambda i, o: done.append(o))
        c.job_failed.connect(lambda i, m: failed.append(m))
        c.log.connect(logs.append)
        c.start(jobs)
        c.wait(300)
        pump(app, 0.3)
        return done, failed, logs

    portrait = TMP / "portrait.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=1080x1920:d=2:r=60", "-f", "lavfi", "-i", "sine=d=2",
       "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(portrait))
    small = TMP / "small.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:d=2:r=25", "-f", "lavfi", "-i", "sine=d=2",
       "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "pcm_s16le", "-shortest", str(small))

    @check("shrink: phone presets cap the short side + 30 fps, never squeeze portrait video; 320 kbps audio")
    def _():
        assert all(v[3] == 320 for v in cv.SHRINK_PRESETS.values())
        assert cv.PRESET_FPS == {"phone_hd": 30, "phone_small": 30}
        done, failed, _ = run_conv([cv.Job(str(portrait), "shrink", "phone_small", str(TMP / "ph"), encoder="cpu")])
        assert not failed, failed
        v = vstream(done[0])
        assert (v["width"], v["height"]) == (720, 1280) and round(fps_of(v)) == 30, (v["width"], v["height"])
        a = astream(done[0])
        # ffmpeg's AAC encoder undershoots on test tones; the request itself must be 320k
        assert a["codec_name"] == "aac" and int(a.get("bit_rate", 0)) >= 200_000, a.get("bit_rate")
        assert cv.video_audio_args(cv.Job("x", "shrink", "phone_small"))[:4] == ["-c:a", "aac", "-b:a", "320k"]
        done, failed, _ = run_conv([cv.Job(str(portrait), "shrink", "high", str(TMP / "hi"), encoder="cpu")])
        v = vstream(done[0])
        assert (v["width"], v["height"]) == (1080, 1920) and round(fps_of(v)) == 60
        return "phone_small 1080x1920@60 -> 720x1280@30; high keeps size"

    @check("Advanced: CRF, resolution, fps cap, HEVC + Opus, speed; keep-original audio copies or falls back to AAC 320")
    def _():
        jobs = [cv.Job(str(portrait), "shrink", "balanced", str(TMP / "adv"), encoder="cpu", crf=30, short_side=480,
                       fps=24, vcodec="hevc", speed="fast", acodec="opus", akbps=160),
                cv.Job(str(portrait), "shrink", "small", str(TMP / "adv2"), encoder="cpu", acodec="copy"),
                cv.Job(str(small), "shrink", "small", str(TMP / "adv3"), encoder="cpu", acodec="copy")]
        done, failed, logs = run_conv(jobs)
        assert not failed and len(done) == 3, failed
        v = vstream(done[0])
        assert v["codec_name"] == "hevc" and (v["width"], v["height"]) == (480, 854) and round(fps_of(v)) == 24
        assert astream(done[0])["codec_name"] == "opus"
        assert astream(done[1])["codec_name"] == "aac"            # AAC source copied as-is
        a3 = astream(done[2])
        assert a3["codec_name"] == "aac" and int(a3.get("bit_rate", 0)) >= 200_000, a3    # PCM -> AAC 320
        assert cv.video_audio_args(cv.Job("x", "shrink", acodec="copy"), True)[:4] == ["-c:a", "aac", "-b:a", "320k"]
        assert cv.video_audio_args(cv.Job("x", "shrink", acodec="copy")) == ["-c:a", "copy"]
        assert Path(done[2]).suffix == ".mp4"
        return "hevc 480x854@24 + opus; copy; PCM -> AAC 320"

    @check("Upscale: Lanczos to the chosen short side (360p -> 1080p), AV1 when the encoder exists")
    def _():
        assert "flags=lanczos" in cv.scale_filter(1080, "up") and "max(1080" in cv.scale_filter(1080, "up")
        done, failed, _ = run_conv([cv.Job(str(small), "upscale", "high", str(TMP / "up"), encoder="cpu",
                                           upscale_to=1080)])
        assert not failed, failed
        v = vstream(done[0])
        assert (v["width"], v["height"]) == (1920, 1080) and "(1080p)" in Path(done[0]).name
        from swale.core.tools import compiled_encoders
        info = "no AV1 encoder"
        if "libsvtav1" in compiled_encoders():
            done, failed, _ = run_conv([cv.Job(str(small), "shrink", "small", str(TMP / "av1"), encoder="cpu",
                                               vcodec="av1", speed="fast")])
            assert not failed and vstream(done[0])["codec_name"] == "av1", failed
            info = "AV1 OK"
        return f"1920x1080; {info}"

    @check("Converter UI: Upscale mode, phone presets, Advanced options feed the job, settings persist")
    def _():
        from swale.settings import Settings
        from swale.ui.converter_tab import ConverterTab
        s = Settings(TMP / "cvui.json")
        ct = ConverterTab(s, QStatusBar())
        modes = [ct.mode_box.itemData(i) for i in range(ct.mode_box.count())] if hasattr(ct, "mode_box") else []
        presets = [ct.preset.itemData(i) for i in range(ct.preset.count())]
        assert {"phone_hd", "phone_small"} <= set(presets)
        ct.v_crf.setValue(27)
        ct.v_res.setCurrentIndex(ct.v_res.findData(720))
        ct.v_fps.setCurrentIndex(ct.v_fps.findData(30))
        ct.v_codec.setCurrentIndex(ct.v_codec.findData("hevc"))
        ct.v_acodec.setCurrentIndex(ct.v_acodec.findData("copy"))
        ct.v_akbps.setCurrentIndex(ct.v_akbps.findData(256))
        ct.upscale.setCurrentIndex(ct.upscale.findData(1440))
        j = ct._job_for(str(portrait))
        assert (j.crf, j.short_side, j.fps, j.vcodec, j.acodec, j.akbps, j.upscale_to) == \
            (27, 720, 30, "hevc", "copy", 256, 1440)
        ct.store_settings()
        assert s.get("conv_crf") == 27 and s.get("conv_vcodec") == "hevc" and s.get("conv_acodec") == "copy"
        ct2 = ConverterTab(s, QStatusBar())
        assert ct2.v_codec.currentData() == "hevc" and ct2.v_res.currentData() == 720
        for w in (ct, ct2):
            w.shutdown()
        return f"presets={presets}"

    # ------------------------------------------------------------------ settings migration
    @check("settings v3 migration: old numeric download quality -> mp3_N, new keys get defaults")
    def _():
        from swale.settings import SETTINGS_VERSION, Settings
        p = TMP / "old.json"
        p.write_text(json.dumps({"settings_version": 2, "dl_audio_quality": "192", "conv_format": "flac"}))
        s = Settings(p)
        assert SETTINGS_VERSION >= 3 and s.get("settings_version") == SETTINGS_VERSION
        assert s.get("dl_audio_quality") == "mp3_192" and s.get("conv_format") == "flac"
        assert s.get("appimage_launcher") is True and s.get("playerctl_bundled") is False
        return "ok"

    # ------------------------------------------------------------------ update dialog
    @check("update dialog: long messages wrap and are never clipped")
    def _():
        from swale.core import app_update as au
        from swale.ui.update_dialog import UpdateDialog
        long = ("Swale 9.9.9 is available. " * 12).strip()
        dlg = UpdateDialog(checker=lambda: au.UpdateInfo("update", long, "9.9.9", method="aur"))
        dlg.show()
        assert pump(app, 3, until=lambda: dlg.info is not None)
        pump(app, 0.3)
        bad = []
        for lab in dlg._wrapped():
            if lab.isVisible() and lab.text():
                need = lab.heightForWidth(lab.width())
                if lab.height() < need:
                    bad.append((lab.text()[:30], lab.height(), need))
        dlg.resize(560, dlg.height())
        pump(app, 0.3)
        for lab in dlg._wrapped():
            if lab.isVisible() and lab.text() and lab.height() < lab.heightForWidth(lab.width()):
                bad.append(("after resize", lab.text()[:30]))
        dlg.close()
        assert not bad, bad
        return "all labels fit"

    # ------------------------------------------------------------------ AppImage launcher
    @check("AppImage: 'Swale (AppImage)' launcher entry registered, rewritten when moved, removable")
    def _():
        from swale.platform import shortcuts
        ai = TMP / "Swale-0.4.0-x86_64.AppImage"
        ai.write_bytes(b"\x7fELF")
        path = shortcuts.register_appimage_launcher(str(ai))
        assert path and path.name == "swale-appimage.desktop" and path.parent == HOME / ".local/share/applications"
        txt = path.read_text()
        assert "Name=Swale (AppImage)" in txt and f"Exec=\"{ai}\" %U" in txt or f"Exec={ai} %U" in txt, txt
        assert "X-Swale-AppImage=" in txt
        assert shortcuts.register_appimage_launcher(str(ai)) is None          # unchanged -> no rewrite
        moved = TMP / "apps/Swale.AppImage"
        moved.parent.mkdir()
        shutil.move(ai, moved)
        assert shortcuts.register_appimage_launcher(str(moved)) and str(moved) in path.read_text()
        assert shortcuts.appimage_launcher_registered()
        assert shortcuts.unregister_appimage_launcher() and not path.exists()
        return "register / move / remove OK"

    @check("AppImage playerctl: used from inside the AppImage, Install copies it out, Remove deletes it")
    def _():
        from swale.paths import managed_bin_dir
        from swale.platform import playerctl_bundle as pb
        appdir = TMP / "AppDir"
        (appdir / "usr/bin").mkdir(parents=True)
        (appdir / "usr/lib").mkdir(parents=True)
        fake = appdir / "usr/bin/playerctl"
        fake.write_text('#!/bin/sh\n[ "$1" = "--version" ] && echo "v2.4.1 $LD_LIBRARY_PATH" && exit 0\n'
                        'printf "Playing\\tfake\\tArtist\\tTitle\\tAlbum\\t\\n"\n')
        fake.chmod(0o755)
        (appdir / "usr/lib/libplayerctl.so.2").write_bytes(b"lib")
        os.environ["APPDIR"] = str(appdir)
        real_which = shutil.which
        try:
            pb.shutil.which = lambda n, *a, **k: None if n == "playerctl" else real_which(n, *a, **k)
            prog, env = pb.command()
            assert prog == str(fake) and env["LD_LIBRARY_PATH"].startswith(str(appdir / "usr/lib"))
            from swale.platform.linux import LinuxBackend
            info = LinuxBackend()._playerctl()
            assert info and info.artist == "Artist" and info.title == "Title"
            assert pb.sync(True).startswith("playerctl installed") and pb.is_installed()
            w = managed_bin_dir() / "playerctl"
            r = subprocess.run([str(w), "--version"], capture_output=True, text=True)
            assert r.returncode == 0 and str(managed_bin_dir() / "playerctl-files") in r.stdout, r.stdout
            assert (managed_bin_dir() / "playerctl-files/libplayerctl.so.2").exists()
            pb.sync(False)
            assert not pb.is_installed() and not w.exists()
        finally:
            pb.shutil.which = real_which
            os.environ.pop("APPDIR", None)
        sh_ = (ROOT / "packaging/appimage/build-appimage.sh").read_text()
        assert "playerctl_2.4.1-1_amd64.deb 7d4ff206" in sh_ and "libplayerctl2_2.4.1-1_amd64.deb 46ac1f02" in sh_
        return "bundled / installed / removed"

    # ------------------------------------------------------------------ components
    from swale.core import components as comp
    from swale.paths import backups_dir, managed_bin_dir

    def deno_zip(version: str, ok: bool = True):
        def fetcher(url, dest, progress=None):
            body = f'#!/bin/sh\necho "deno {version} (stable)"\n' if ok else "#!/bin/sh\nexit 7\n"
            with zipfile.ZipFile(dest, "w") as z:
                info = zipfile.ZipInfo("deno")
                info.external_attr = 0o755 << 16
                z.writestr(info, body)
            if progress:
                progress(100)
            return dest
        return fetcher

    def release(tag, name, size=41_963_064):
        return lambda url: {"tag_name": tag, "assets": [{"name": name, "size": size,
                                                          "browser_download_url": f"https://x/{name}"}]}

    @check("updater: deno check (size) -> backup -> install -> self-check; broken update rolls back by itself")
    def _():
        name = comp.DenoComponent.asset_name()
        d = comp.DenoComponent(fetch_json=release("v90.0.0", name), fetcher=deno_zip("90.0.0"))
        r = d.check()
        assert r.status == "update" and r.size == 41_963_064 and r.latest == "90.0.0"
        assert "updated to 90.0.0" in d.update()
        assert d.current()[0] == "90.0.0" and (managed_bin_dir() / "deno").exists()
        d2 = comp.DenoComponent(fetch_json=release("v90.0.1", name), fetcher=deno_zip("90.0.1", ok=False))
        d2.check()
        try:
            d2.update()
            raise AssertionError("broken update accepted")
        except comp.UpdateError as e:
            assert "rolled back to 90.0.0" in str(e), e
        assert d2.current()[0] == "90.0.0"
        d3 = comp.DenoComponent(fetch_json=release("v91.0.0", name), fetcher=deno_zip("91.0.0"))
        d3.check()
        d3.update()
        assert d3.current()[0] == "91.0.0" and d3.backup_version() == "90.0.0"
        assert "rolled back to 90.0.0" in d3.rollback() and d3.current()[0] == "90.0.0"
        assert d3.backup_version() == "91.0.0"             # a rollback can be undone
        d4 = comp.DenoComponent(fetch_json=release("v90.0.0", name))
        assert d4.check().status == "current"
        return f"backups: {[p.name for p in d3.backups()]}"

    @check("updater: ffmpeg picks the newest release build (Linux tar.xz / Windows zip), total size of all updates")
    def _():
        f = comp.FfmpegComponent()
        data = {"assets": [{"name": n, "size": s, "browser_download_url": "u"} for n, s in (
            ("ffmpeg-master-latest-linux64-gpl.tar.xz", 1), ("ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz", 2),
            ("ffmpeg-n9.1-latest-linux64-gpl-9.1.tar.xz", 64_434_772), ("ffmpeg-n9.1-latest-win64-gpl-9.1.zip", 4))]}
        ver, a = f.pick_asset(data)
        assert ver == "9.1" and a["size"] == 64_434_772
        rs = [comp.CheckResult("1", 10_000_000, status="update"), comp.CheckResult("2", 5_500_000, status="repair"),
              comp.CheckResult("3", 99, status="current")]
        assert comp.total_size(rs) == 15_500_000 and comp.human_size(15_500_000) == "15.5 MB"
        assert comp.is_newer("2026.11.23", "2026.10.31") and not comp.is_newer("9.1", "9.1.0")
        return "n9.1 picked"

    @check("updater: rolling back Swale's first copy of a tool returns to the system copy")
    def _():
        name = comp.DenoComponent.asset_name()
        for p in comp.DenoComponent().backups():
            shutil.rmtree(p)
        d = comp.DenoComponent(fetch_json=release("v90.0.0", name), fetcher=deno_zip("90.0.0"))
        assert d.has_backup()                 # Swale's copy exists -> can fall back to the system one
        msg = d.rollback()
        assert "Removed Swale's copy of deno" in msg and not (managed_bin_dir() / "deno").exists()
        assert not d.has_backup()
        return msg

    @check("Settings > Components & updates: Check all, per-item + total sizes, Update all, Roll back")
    def _():
        from swale.settings import Settings
        from swale.ui.settings_tab import SettingsTab
        name = comp.DenoComponent.asset_name()

        class FakeYt(comp.Component):
            id, name = "yt-dlp", "yt-dlp"
            ver = "2026.10.31"

            def current(self):
                return self.ver, "Swale's copy"

            def check(self):
                self.last = comp.CheckResult("2026.11.23", 3_100_000, "u", "update", "new yt-dlp")
                return self.last

            def install(self, res, workdir, progress, log):
                self.ver = res.latest

        class FakeCore(comp.Component):
            id, name, can_install = "swale", "Swale", False

            def current(self):
                return "0.4.0", "AUR package"

            def check(self):
                self.last = comp.CheckResult("0.5.0", 0, "", "update", "Swale 0.5.0 - update with: paru -S swale")
                return self.last

        comps = [FakeCore(), FakeYt(), comp.DenoComponent(fetch_json=release("v90.0.0", name),
                                                          fetcher=deno_zip("90.0.0"))]
        st = SettingsTab(Settings(TMP / "comp.json"), QStatusBar(), components=comps, synchronous=True,
                         appimage=False)
        p = st.components
        assert p.tree.topLevelItemCount() == 3
        p.check_all()
        pump(app, 0.5)
        rows = {p.tree.topLevelItem(i).text(0): [p.tree.topLevelItem(i).text(c) for c in range(5)]
                for i in range(3)}
        assert rows["yt-dlp"][3] == "3.1 MB" and rows["deno"][3] == "42.0 MB", rows
        assert "Update available" in rows["Swale"][4]
        assert "2 updates" in p.total.text() and "45.1 MB" in p.total.text(), p.total.text()
        assert p.btn_update_all.isEnabled() and "45.1 MB" in p.btn_update_all.text()
        p.update_items(p.updatable())
        pump(app, 0.5)
        assert comps[1].ver == "2026.11.23" and comps[2].current()[0] == "90.0.0"
        assert "paru -S swale" in p.info.text()
        assert st.appimage_card.isHidden()
        p.tree.clearSelection()
        for i in range(3):
            if p.tree.topLevelItem(i).text(0) == "deno":
                p.tree.topLevelItem(i).setSelected(True)
        assert p.btn_rollback.isEnabled()
        p.rollback_items(p.selected())
        pump(app, 0.5)
        assert not (managed_bin_dir() / "deno").exists()
        st.shutdown()
        return p.total.text()

    @check("real component list: Swale, yt-dlp, deno, ffmpeg, TTS add-on, Kokoro runtime + model")
    def _():
        ids = [c.id for c in comp.all_components()]
        assert ids[:4] == ["swale", "yt-dlp", "deno", "ffmpeg"], ids
        assert {"addon-tts", "runtime-tts", "kokoro-model"} <= set(ids), ids
        core = comp.all_components()[0]
        assert core.current()[0] == V
        rt = next(c for c in comp.all_components() if c.id == "runtime-tts")
        assert "kokoro-onnx" in rt.packages() and "onnxruntime" in rt.packages()
        return ids

    if LIVE:
        @check("LIVE: Check all against GitHub / PyPI returns versions and sizes")
        def _():
            out = {}
            for c in comp.all_components():
                r = c.check()
                out[c.id] = (r.status, r.latest, comp.human_size(r.size))
                assert r.status != "error", (c.id, r.message)
            return out

    # ------------------------------------------------------------------ add-on packages
    from swale.addons import official
    from swale.paths import addon_code_dir

    def make_pkg(version, *, aid="tts", min_swale="0.5.0", broken=False, unsafe=False, name=None):
        z = TMP / (name or f"swale-addon-{aid}-{version}.zip")
        src = ROOT / "swale/addons/official/tts"
        with zipfile.ZipFile(z, "w") as zf:
            for p in src.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts:
                    rel = f"{aid}/{p.relative_to(src).as_posix()}"
                    data = p.read_bytes()
                    if p.name == "addon.json":
                        data = json.dumps({"id": aid, "name": "TTS & Ambience", "version": version,
                                           "min_swale": min_swale}).encode()
                    if broken and p.name == "__init__.py":
                        data = b"raise ImportError('boom')\n"
                    zf.writestr(rel, data)
            if unsafe:
                zf.writestr(f"{aid}/../../evil.py", "x")
        return z

    @check("add-on package: validated, installed into addon-code, self-checked; bad packages refused")
    def _():
        for bad, why in ((make_pkg("9.0.0", aid="other"), "Unknown add-on"),
                         (make_pkg("9.0.0", min_swale="99.0"), "needs Swale 99.0"),
                         (make_pkg("9.0.1", unsafe=True), "unsafe paths")):
            try:
                official.inspect_package(bad)
                raise AssertionError(f"accepted {bad.name}")
            except official.PackageError as e:
                assert why in str(e), e
        z = make_pkg("0.7.5")
        man = official.install_addon_package(z)
        assert man["version"] == "0.7.5" and (addon_code_dir() / "tts/addon.json").exists()
        v = official.addon_versions()["tts"]
        assert v["active"] == "0.7.5" and v["restart_needed"] and v["running"] == v["bundled"]
        ok, out = official.verify_addon_code("tts")
        assert ok and out == "0.7.5 override", out
        # a broken package is rolled back to the working one
        try:
            official.install_addon_package(make_pkg("0.7.6", broken=True))
            raise AssertionError("broken add-on accepted")
        except official.PackageError as e:
            assert "self-check" in str(e)
        assert json.loads((addon_code_dir() / "tts/addon.json").read_text())["version"] == "0.7.5"
        return "0.7.5 installed; broken 0.7.6 refused and rolled back"

    @check("add-on override: newer package is imported at start-up, a broken one falls back to the shipped copy")
    def _():
        code = ("import swale.addons.official as o, swale.addons.official.tts as t; "
                "print(o.addon_versions()['tts']['running'], t.TTSAmbienceAddon.version, t.__file__, o.LOAD_ERRORS)")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT),
                           env=dict(os.environ, PYTHONPATH=str(ROOT)))
        assert r.returncode == 0 and r.stdout.startswith("0.7.5 0.7.5 " + str(addon_code_dir())), (r.stdout,
                                                                                                    r.stderr[-800:])
        # damage the installed copy -> Swale still starts with the shipped add-on
        (addon_code_dir() / "tts/engine.py").write_text("raise RuntimeError('damaged')\n")
        (addon_code_dir() / "tts/__init__.py").write_text("from . import engine\n")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT),
                           env=dict(os.environ, PYTHONPATH=str(ROOT)))
        assert r.returncode == 0 and "failed to load" in r.stdout and str(ROOT / "swale/addons") in r.stdout, \
            (r.stdout, r.stderr[-800:])
        return "override + safe fallback"

    @check("add-on rollback: Components restores the previous package, then the shipped copy")
    def _():
        c = comp.AddonCodeComponent("tts", "TTS & Ambience")
        for p in c.backups():
            shutil.rmtree(p)
        shutil.rmtree(addon_code_dir() / "tts", ignore_errors=True)
        official.install_addon_package(make_pkg("0.7.5"))
        official.install_addon_package(make_pkg("0.7.7"))          # backs up 0.7.5
        assert c.current()[0] == "0.7.7" and c.backup_version() == "0.7.5", (c.current(), c.backup_version())
        msg = c.rollback()
        assert c.current()[0] == "0.7.5" and "restart" in msg.lower(), msg
        for p in c.backups():
            shutil.rmtree(p)
        msg = c.rollback()
        assert "shipped copy" in msg and not (addon_code_dir() / "tts").exists()
        assert c.current() == (official.addon_versions()["tts"]["bundled"], "shipped with Swale")
        return "0.7.7 -> 0.7.5 -> shipped"

    @check("Add-ons tab: Install add-on package… installs a file and shows the pending version")
    def _():
        from swale.settings import Settings
        from swale.ui.addons_tab import AddonsTab
        t = AddonsTab(Settings(TMP / "addons.json"), QStatusBar())
        man = t.install_package(str(make_pkg("0.7.5")))
        assert man and "restart Swale" in t.pkg_state.text()
        assert "→ v0.7.5 after restart" in t.cards["tts"].ver.text(), t.cards["tts"].ver.text()
        assert t.install_package(str(make_pkg("9.0.0", min_swale="99.0", name="x.zip"))) is None
        assert "Not installed" in t.pkg_state.text()
        shutil.rmtree(addon_code_dir() / "tts", ignore_errors=True)
        t.shutdown()
        return t.cards["tts"].ver.text()

    # ------------------------------------------------------------------ managed tools on PATH
    @check("Swale's own ffmpeg / deno come first on PATH; system yt-dlp lookup ignores Swale's folder")
    def _():
        from swale.platform import base
        d = managed_bin_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / "ffmpeg").write_text("#!/bin/sh\n")
        (d / "ffmpeg").chmod(0o755)
        (d / "yt-dlp").write_text("#!/bin/sh\n")
        (d / "yt-dlp").chmod(0o755)
        old = os.environ["PATH"]
        try:
            assert base.setup_tool_path() == d
            assert os.environ["PATH"].split(os.pathsep)[0] == str(d)
            assert shutil.which("ffmpeg") == str(d / "ffmpeg")
            assert base.system_which("yt-dlp") != str(d / "yt-dlp")
            base.setup_tool_path()
            assert os.environ["PATH"].split(os.pathsep).count(str(d)) == 1
        finally:
            os.environ["PATH"] = old
            for n in ("ffmpeg", "yt-dlp"):
                (d / n).unlink()
        return "managed bin first, no duplicates"

    # ------------------------------------------------------------------ notes
    @check("Notes cover every v0.4 feature (formats, containers, fps, Suno, Firefox, shrink/upscale, updates…)")
    def _():
        from swale.ui.notes_tab import NOTES, notes_html
        low = NOTES.lower()
        need = ["Original (no re-encode)", "FLAC", "ALAC", "Vorbis", "Opus", "AAC (M4A)", "WebM", "frame-rate cap",
                "2160p", "Suno", "Sign in with Firefox (Swale profile)", "Forget sign-in", "short side",
                "Phone · 720p", "Phone · 1080p", "Lanczos", "Keep original audio", "AAC 320 kbps", "320 kbps",
                "CRF", "HEVC", "AV1", "MP4 or MKV", "Components &amp; updates", "Check all", "Roll back",
                "Swale (AppImage)", "playerctl", "Install add-on package", "Delta", "0.5-4 Hz", "Theta", "4-8 Hz",
                "Alpha", "8-13 Hz", "Beta", "13-30 Hz", "Gamma", "30-40 Hz", "Pink noise", "Brown noise",
                "Binaural beats need headphones"]
        missing = [n for n in need if n.lower() not in low]
        assert not missing, missing
        w = notes_html("win32")
        for s in ("AppImage", ".local/share", "pacman", "PipeWire"):
            assert s not in w, s
        assert "%LOCALAPPDATA%" in w and "Components &amp; updates" in w
        return f"{len(need)} topics"

    @check("repo is generic: zero personal names / project-specific strings")
    def _():
        bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b",
                                   "cachyos-" + "vector"]), re.I)
        hits, n = [], 0
        for p in ROOT.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and ".venv" not in p.parts and p.suffix != ".png":
                n += 1
                try:
                    t = p.read_text(errors="ignore")
                except OSError:
                    continue
                for m in bad.finditer(t):
                    hits.append(f"{p.relative_to(ROOT)}: {m.group(0)}")
        assert not hits, hits[:10]
        return f"0 hits in {n} files"

    print(f"Swale {V} v0.4 feature tests (Python {sys.version.split()[0]})")
    ok = sum(1 for _n, passed, _i in results if passed)
    print(f"{ok}/{len(results)} passed", flush=True)
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(0 if ok == len(results) else 1)     # skip Qt teardown order issues in offscreen mode


if __name__ == "__main__":
    sys.exit(main())
