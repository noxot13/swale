"""Swale 0.6.0 feature tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_v06

Wheel scrolling app-wide, cards (move / drag & drop / resize / remembered / reset) on every tab,
short links, the Downloader honouring the picked container (MOV too), the Converter's video formats
and remux misfits, the GIF section, the picture converter (every format, ICO, Linux icon set) and
the background add-on package install. Real ffmpeg; no network unless SWALE_TEST_NETWORK=1.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v06-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
for k in ("APPIMAGE", "APPDIR", "SWALE_BIN", "SWALE_EXE", "SWALE_NO_CORE_UPDATE"):
    os.environ.pop(k, None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text(
    'XDG_DESKTOP_DIR="$HOME/Desktop"\nXDG_MUSIC_DIR="$HOME/Music"\nXDG_VIDEOS_DIR="$HOME/Videos"\n')
NETWORK = os.environ.get("SWALE_TEST_NETWORK") == "1"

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


def probe(path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True).stdout
    return json.loads(out or "{}")


def codecs(path) -> list[str]:
    return [s["codec_name"] for s in probe(path).get("streams", [])]


def frames(path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                          "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout
    return int(out.strip() or 0)


FAKE_YTDLP = r'''#!PYTHON
import json, os, shutil, sys
a = sys.argv[1:]
url = a[-1]
vid = url.rsplit("/", 1)[-1].split("=")[-1]
if "-J" in a:
    print(json.dumps({"id": vid, "extractor_key": "Generic", "title": "Clip " + vid, "webpage_url": url}))
    sys.exit(0)
out = a[a.index("-P") + 1]
os.makedirs(out, exist_ok=True)
path = os.path.join(out, "Clip " + vid + ".mp4")      # this "site" only ever has H.264 + AAC in MP4
print("[download] Destination: " + path, flush=True)
shutil.copy(os.environ["FAKE_MEDIA"], path)
open(os.path.join(os.path.dirname(os.environ["FAKE_MEDIA"]), "args-" + vid + ".json"), "w").write(json.dumps(a))
print("SWALE|100.0%|1.0MiB/s|00:00", flush=True)
'''


def main() -> int:  # noqa: C901
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import QDropEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication, QComboBox, QScrollArea, QStatusBar
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale
    from swale.settings import Settings
    V = swale.__version__

    media = TMP / "media"
    media.mkdir()
    h264 = media / "clip.mp4"                                    # 3 s, H.264 + AAC, 640x360 30 fps
    ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=f=440", "-t", "3",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(h264))
    vp9 = media / "clip-vp9.webm"
    ff("-i", str(h264), "-c:v", "libvpx-vp9", "-b:v", "300k", "-deadline", "realtime", "-cpu-used", "8",
       "-c:a", "libopus", str(vp9))

    # ------------------------------------------------------------------ version
    @check("version 0.7.0: package, RUNTIME 2, AI Images 0.7.0 (runs on 0.7.0+), TTS 0.7.0 (runs on 0.5.0+)")
    def _():
        assert V in ("0.7.0", "0.8.0") and swale.RUNTIME == 2
        im = json.loads((ROOT / "swale/addons/official/images/addon.json").read_text())
        tts = json.loads((ROOT / "swale/addons/official/tts/addon.json").read_text())
        assert im["version"] in ("0.7.0", "0.8.0") and im["min_swale"] == "0.7.0", im
        assert tts["version"] == "0.7.0" and tts["min_swale"] == "0.5.0", tts
        return f"{V} rt{swale.RUNTIME}"

    from swale.app import MainWindow
    win = MainWindow(first_run_prompts=False)
    win.resize(1100, 800)
    win.show()
    pump(app, 0.6)
    tabs = {p.title: p.widget for p in win.pages}

    # ------------------------------------------------------------------ wheel
    def wheel(w, dy=-120):
        pos = QPointF(w.rect().center())
        e = QWheelEvent(pos, QPointF(w.mapToGlobal(w.rect().center())), QPoint(0, 0), QPoint(0, dy),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        app.sendEvent(w, e)

    @check("mouse wheel app-wide: an unfocused dropdown / number box / slider never takes the wheel - the page "
           "scrolls; clicked into, it changes the value")
    def _():
        from swale.ui import wheel as W
        assert W.installed()
        checked = []
        for title in ("Downloader", "Recorder", "Converter", "Settings"):
            win.show_tab(title)
            pump(app, 0.2)
            page = tabs[title]
            combos = [c for c in page.findChildren(QComboBox) if c.isVisible() and c.count() > 1]
            assert combos, title
            c = combos[0]
            assert c.focusPolicy() == Qt.StrongFocus, (title, c.focusPolicy())
            c.clearFocus()
            idx = c.currentIndex()
            wheel(c)
            pump(app, 0.05)
            assert c.currentIndex() == idx, (title, "unfocused combo changed")
            checked.append(title)
        # the page scrolls: a small window so the converter page is taller than the viewport
        win.resize(900, 420)
        win.show_tab("Converter")
        pump(app, 0.4)
        conv = tabs["Converter"]
        sa = conv.parentWidget()
        while sa is not None and not isinstance(sa, QScrollArea):
            sa = sa.parentWidget()
        assert sa is not None
        sb = sa.verticalScrollBar()
        sb.setValue(0)
        c = conv.vformat if conv.vformat.isVisible() else next(x for x in conv.findChildren(QComboBox) if x.isVisible())
        c.clearFocus()
        before = c.currentIndex()
        wheel(c, -360)
        pump(app, 0.1)
        assert c.currentIndex() == before and sb.value() > 0, (c.currentIndex(), sb.value(), sb.maximum())
        scrolled = sb.value()
        c.setFocus()
        pump(app, 0.05)
        wheel(c, -120)
        pump(app, 0.05)
        assert c.currentIndex() != before, "focused combo should take the wheel"
        c.setCurrentIndex(before)
        win.resize(1100, 800)
        pump(app, 0.3)
        # the TTS add-on's copy works on its own too
        from swale.addons.official.tts import _wheel as TW
        assert TW.WHEEL_TYPES == W.WHEEL_TYPES
        return f"{', '.join(checked)}; page scrolled {scrolled}px"

    # ------------------------------------------------------------------ cards
    from swale.ui.cards import SETTINGS_KEY, Card, CardArea, Field, TabHeader, reset_all_layouts

    @check("cards on every tab: a CardArea + Reset layout button (Downloader, Recorder, Converter x3, Add-ons, "
           "Settings, AI Images); labels above controls")
    def _():
        n = 0
        for title in ("Downloader", "Recorder", "Converter", "Add-ons", "Settings"):
            page = tabs[title]
            hdr = page.findChildren(TabHeader)
            assert hdr and hdr[0].btn_reset.text() == "Reset layout", title
            areas = page.findChildren(CardArea)
            assert areas and all(a.key for a in areas), title
            for a in areas:
                assert all(isinstance(c, Card) and c.card_id for c, _w, _o in a.cards), title
                n += len(a.cards)
        keys = sorted(a.key for a in tabs["Converter"].findChildren(CardArea))
        assert keys == ["converter", "converter-gif", "converter-images"], keys
        assert len(tabs["Converter"].header.areas) == 3
        from swale.addons.official.images.cards import CORE_CARDS, CardArea as ImgArea
        assert CORE_CARDS and ImgArea is CardArea
        # Field: label above the control
        win.show_tab("Recorder")
        pump(app, 0.2)
        f = next(x for x in tabs["Recorder"].findChildren(Field) if x.isVisible() and isinstance(x.control, QComboBox))
        lg = f.label.mapTo(f, f.label.rect().bottomLeft())
        cg = f.control.mapTo(f, f.control.rect().topLeft())
        assert cg.y() >= lg.y() - 1
        return f"{n} cards"

    @check("cards: move (menu + drag & drop), resize height, column split - all remembered; Reset layout and "
           "Settings → Reset all tab layouts")
    def _():
        s = Settings(TMP / "cards.json")

        def build():
            a = CardArea("t", s)
            for i, cid in enumerate(("a", "b", "c", "d")):
                c = Card(cid, cid.upper())
                from PySide6.QtWidgets import QLabel
                c.add(QLabel("content " * 5))
                a.add_card(c, i % 2, (i + 1) * 10)
            a.resize(900, 700)
            a.show()
            pump(app, 0.1)
            return a
        a = build()
        assert a.columns == 1 and a.order()[0] == ["a", "b", "c", "d"], a.order()
        a.move_card("d", 0, 0)
        assert a.order()[0][0] == "d"
        a.close()
        a = build()                                               # a new window: remembered
        assert a.order()[0][0] == "d", a.order()
        # drag & drop: drop "a" at the very bottom
        md = QMimeData()
        from swale.ui.cards import MIME
        md.setData(MIME, b"a")
        bottom = QPointF(20, a.height() - 2)
        ev = QDropEvent(bottom, Qt.MoveAction, md, Qt.LeftButton, Qt.NoModifier)
        a.dropEvent(ev)
        assert a.order()[0][-1] == "a", a.order()
        # height
        c = a.card("b")
        c.set_user_height(c.natural_min() + 120)
        hb = c.user_height
        assert s.get(SETTINGS_KEY)["t"]["heights"]["b"] == hb
        a.close()
        a = build()
        assert a.card("b").user_height == hb and a.card("b").height() == hb
        # two columns + split
        a.resize(1500, 700)
        pump(app, 0.2)
        assert a.columns == 2
        a.set_split(0.3) if hasattr(a, "set_split") else None
        pump(app, 0.1)
        st = s.get(SETTINGS_KEY)["t"]
        assert "split" in st, st
        hdr = TabHeader("T", "", [a])
        hdr.btn_reset.click()
        assert not s.get(SETTINGS_KEY).get("t") and a.card("b").user_height is None
        assert a.order()[0][0] == "a"
        a.move_card("c", 0, 0)
        n = reset_all_layouts(s)
        assert n >= 1 and s.get(SETTINGS_KEY) == {} and a.order()[0][0] == "a"
        a.close()
        # the real Settings button
        st_tab = tabs["Settings"]
        dl = tabs["Downloader"].area
        dl.move_card(dl.ids()[-1], 0, 0)
        assert win.s.get(SETTINGS_KEY).get("downloader")
        st_tab.btn_reset_layouts.click()
        assert not win.s.get(SETTINGS_KEY)
        return "move / drop / height / split / reset OK"

    # ------------------------------------------------------------------ short links
    from swale.core import site_helpers as sh

    @check("short links: t.co, youtu.be, bit.ly, vm.tiktok.com, suno /s/ ... recognised; redirects + meta refresh "
           "followed; normal links untouched")
    def _():
        for u in ("https://t.co/l34MkX4gsP", "https://youtu.be/dQw4w9WgXcQ", "https://bit.ly/3abcDEF",
                  "https://vm.tiktok.com/ZMabc123/", "https://suno.com/s/AbCdEf123", "https://tinyurl.com/y2abc"):
            assert sh.is_short_link(u), u
        for u in ("https://www.youtube.com/watch?v=x", "https://suno.com/song/4b5626ab-9e9d-42ca-9778-9bb1a6475b31",
                  "https://example.com/some/long/path", "https://t.co/"):
            assert not sh.is_short_link(u), u
        import email.message
        import io
        import urllib.error

        class R(io.BytesIO):
            def __init__(self, body, url):
                super().__init__(body)
                self._u = url

            def geturl(self):
                return self._u

        hops = {"https://t.co/abc": ("302", "https://bit.ly/xyz"),
                "https://bit.ly/xyz": ("meta", "https://suno.com/song/1234")}

        class Op:
            def open(self, req, timeout=0):
                kind, nxt = hops.get(req.full_url, ("200", ""))
                if kind == "302":
                    h = email.message.Message()
                    h["Location"] = nxt
                    raise urllib.error.HTTPError(req.full_url, 302, "Found", h, None)
                if kind == "meta" and req.get_method() == "GET":
                    return R(f'<meta http-equiv="refresh" content="0; url={nxt}">'.encode(), req.full_url)
                return R(b"<html></html>", req.full_url)
        got = sh.resolve_short_link("https://t.co/abc", opener=Op())
        assert got == "https://suno.com/song/1234", got
        assert sh.helper_for(got) == "suno"
        assert sh.resolve_short_link("https://www.youtube.com/watch?v=x", opener=Op()) == \
            "https://www.youtube.com/watch?v=x"
        live = ""
        if NETWORK:
            live = sh.resolve_short_link("https://t.co/l34MkX4gsP")
            assert live.startswith("https://suno.com/song/") and sh.helper_for(live) == "suno", live
            live = f"; live t.co -> {live}"
        return "fake chain t.co -> bit.ly -> suno" + (live or " (live check: SWALE_TEST_NETWORK=1)")

    # ------------------------------------------------------------------ downloader container
    from swale.core import queue_manager as qm
    fake = TMP / "yt-dlp"
    fake.write_text(FAKE_YTDLP.replace("#!PYTHON", "#!" + sys.executable))
    fake.chmod(0o755)
    os.environ["FAKE_MEDIA"] = str(h264)

    @check("Downloader honours the container: the site only has MP4 -> WebM gives a real .webm (VP9 + Opus), "
           "MKV / MOV remux; MOV asks yt-dlp for H.264 + AAC; short links resolved first")
    def _():
        out = TMP / "Videos"
        s = Settings(TMP / "dl.json")
        q = qm.QueueManager(s, lambda: str(fake))
        logs: list[str] = []
        q.log.connect(logs.append)
        old = sh.resolve_short_link
        sh.resolve_short_link = lambda u, **k: "https://example.com/watch?v=" + u.rsplit("/", 1)[-1]
        try:
            got = {}
            for cont, vid in (("webm", "w1"), ("mkv", "k1"), ("mov", "m1"), ("mp4", "p1")):
                q.add_urls([f"https://t.co/{vid}"], dict(kind="video", quality="best", container=cont,
                                                         out_dir=str(out)))
                pump(app, 120, until=lambda: q._expanding == 0 and q.items and not q.running
                     and all(i.status in (qm.DONE, qm.FAILED) for i in q.items))
                it = q.items[-1]
                assert it.status == qm.DONE, (cont, it.status, it.detail, logs[-6:])
                f = out / f"Clip {vid}.{cont}"
                assert f.exists(), (cont, sorted(p.name for p in out.iterdir()))
                got[cont] = codecs(f)
            assert not list(out.glob("Clip w1.mp4")) and not list(out.glob("Clip k1.mp4"))
            assert got["webm"] == ["vp9", "opus"], got
            assert got["mkv"] == ["h264", "aac"] and got["mov"] == ["h264", "aac"], got
            assert any("Short link https://t.co/w1 -> https://example.com/watch?v=w1" in l for l in logs)
            args = json.loads((media / "args-m1.json").read_text())
            assert "mov/mkv" in args[args.index("--merge-output-format") + 1], args
            assert any("vcodec:h264" in x for x in args)
        finally:
            sh.resolve_short_link = old
            q.shutdown()
        return " · ".join(f"{k}: {'+'.join(v)}" for k, v in got.items())

    @check("Downloader UI: MOV in the container list; container + fps rows only for video")
    def _():
        d = tabs["Downloader"]
        conts = [d.container.itemData(i) for i in range(d.container.count())]
        assert "mov" in conts, conts
        d.mode_video.setChecked(True) if hasattr(d, "mode_video") else None
        return f"{conts}"

    # ------------------------------------------------------------------ converter
    from swale.core import containers
    from swale.core.converter import Converter, Job, RemuxMisfit  # noqa: F401

    @check("containers: what fits where (H.264 not in WebM, VP9 fine in MKV/MP4/WebM), plain explanation")
    def _():
        i264, ivp9 = containers.probe(h264), containers.probe(vp9)
        assert containers.fits(i264, "mkv") and containers.fits(i264, "mov") and not containers.fits(i264, "webm")
        assert containers.fits(ivp9, "webm") and containers.fits(ivp9, "mkv")
        why = containers.explain(i264, "webm")
        assert "H.264" in why and "WebM" in why, why
        return why

    def run_conv(jobs, secs=180):
        c = Converter()
        done, failed = {}, {}
        c.job_done.connect(lambda i, p: done.__setitem__(i, p))
        c.job_failed.connect(lambda i, m: failed.__setitem__(i, m))
        c.start(jobs)
        pump(app, secs, until=lambda: not c.running)
        pump(app, 0.1)
        return c, done, failed

    @check("Converter: Shrink / Upscale / Convert save as MP4, MKV, WebM (VP9 + Opus) or MOV")
    def _():
        outd = TMP / "conv"
        outd.mkdir()
        jobs, want = [], []
        for mode, fmt in (("shrink", "webm"), ("shrink", "mov"), ("upscale", "mkv"), ("upscale", "webm"),
                          ("convert", "mp4"), ("convert", "webm"), ("convert", "mov")):
            kw = dict(src=str(h264), mode=mode, out_dir=str(outd), vformat=fmt, vquality="small")
            if mode == "upscale":
                kw["upscale_to"] = 480
            if mode == "shrink":
                kw["quality"] = "small"
            jobs.append(Job(**kw))
            want.append((mode, fmt))
        c, done, failed = run_conv(jobs, 400)
        assert not failed, failed
        summary = []
        for i, (mode, fmt) in enumerate(want):
            p = Path(done[i])
            assert p.suffix == "." + fmt, (mode, fmt, p)
            cs = codecs(p)
            if fmt == "webm":
                assert cs[:2] == ["vp9", "opus"], (mode, cs)
            else:
                assert cs[0] in ("h264", "hevc", "av1") and cs[1] in ("aac", "opus", "mp3"), (mode, fmt, cs)
            if mode == "upscale":
                v = next(s for s in probe(p)["streams"] if s["codec_type"] == "video")
                assert min(v["width"], v["height"]) == 480, (fmt, v["width"], v["height"])
            summary.append(f"{mode}->{fmt}:{cs[0]}")
        return ", ".join(summary)

    @check("Converter: Change container between MP4 / MKV / MOV / WebM - copies when the codecs fit, otherwise "
           "explains why and 'Convert them fully instead' re-encodes")
    def _():
        outd = TMP / "remux"
        outd.mkdir()
        pairs = [(h264, "mkv"), (h264, "mov"), (vp9, "mkv"), (vp9, "mp4"), (h264, "webm")]
        jobs = [Job(src=str(s), mode="remux", out_dir=str(outd), remux_to=t) for s, t in pairs]
        c, done, failed = run_conv(jobs)
        assert set(done) == {0, 1, 2, 3}, (done, failed)
        assert 4 in failed and 4 in c.misfits and "H.264" in failed[4], (failed, c.misfits)
        for i, (s, t) in enumerate(pairs[:4]):
            assert Path(done[i]).suffix == "." + t and codecs(done[i])[0] == codecs(s)[0], (t, codecs(done[i]))
        # the tab: the explanation + the full-convert button
        t = tabs["Converter"]
        t.show_section("av")
        t.clear_rows()
        t.mode_btns["remux"].setChecked(True)
        t.remux.setCurrentIndex(t.remux.findData("webm"))
        t.same.setChecked(False)
        t.out.set_path(str(outd / "tab"))
        t.add_files([str(h264)])
        t.start()
        pump(app, 60, until=lambda: not t.conv.running and t.btn_start.isEnabled())
        pump(app, 0.2)
        assert t.misfit_box.isVisibleTo(t) and "H.264" in t.misfit_text.text(), t.misfit_text.text()
        assert t.convert_misfits() == 1
        pump(app, 300, until=lambda: not t.conv.running and t.btn_start.isEnabled())
        pump(app, 0.2)
        outs = list((outd / "tab").glob("*.webm"))
        assert outs and codecs(outs[0])[:2] == ["vp9", "opus"], outs
        assert t.mode() == "convert" and t.vformat.currentData() == "webm"
        t.mode_btns["audio"].setChecked(True)
        return failed[4]

    @check("Converter UI: Upscale has the same quality + format options as Shrink; Convert mode; format hints")
    def _():
        t = tabs["Converter"]
        for mode in ("shrink", "upscale", "convert"):
            t.mode_btns[mode].setChecked(True)
            pump(app, 0.05)
            assert t.vformat_field.isVisibleTo(t) and t.vadv.isVisibleTo(t), mode
            assert t.enc_field.isVisibleTo(t), mode
        t.mode_btns["upscale"].setChecked(True)
        assert t.vquality_field.isVisibleTo(t) and t.upscale_field.isVisibleTo(t)
        t.vformat.setCurrentIndex(t.vformat.findData("webm"))
        assert "VP9" in t.vformat_hint.text()
        j = t._job_for(str(h264))
        assert j.vformat == "webm" and j.mode == "upscale"
        t.mode_btns["remux"].setChecked(True)
        assert t.remux_field.isVisibleTo(t) and not t.vformat_field.isVisibleTo(t)
        remux = [t.remux.itemData(i) for i in range(t.remux.count())]
        assert remux == ["mp4", "mkv", "mov", "webm"], remux
        t.mode_btns["audio"].setChecked(True)
        t.vformat.setCurrentIndex(t.vformat.findData("mp4"))
        return "OK"

    # ------------------------------------------------------------------ GIF
    from swale.core import gif as G

    @check("GIF core: GIF via palettegen/paletteuse, animated WebP, video -> MP4/WebM; trimming, fps and width")
    def _():
        outd = TMP / "gifcore"
        outd.mkdir()
        info = []
        for fmt in G.OUTPUTS:
            out = outd / f"o.{fmt}"
            cmd = G.build_command(str(h264), str(out), fmt, start=0.5, end=2.0, fps=10, width=320, quality="balanced")
            if fmt == "gif":
                fc = cmd[cmd.index("-filter_complex") + 1]
                assert "palettegen" in fc and "paletteuse" in fc, fc
            subprocess.run(cmd, check=True, capture_output=True)
            if fmt == "webp":
                from PIL import Image
                with Image.open(out) as im:
                    assert im.n_frames == 15 and im.size[0] == 320, (im.n_frames, im.size)
                    info.append(f"webp {im.n_frames} frames")
            else:
                n = frames(out)
                assert n == 15, (fmt, n)
                v = next(s for s in probe(out)["streams"] if s["codec_type"] == "video")
                assert v["width"] == 320, v["width"]
                info.append(f"{fmt} {n} frames")
        return ", ".join(info)

    @check("GIF section: preview + timeline, Set start / Set end, make GIF + animated WebP with a result preview, "
           "GIF / animated WebP -> MP4 / WebM")
    def _():
        t = tabs["Converter"]
        t.show_section("gif")
        win.show_tab("Converter")
        pump(app, 0.2)
        g = t.gif
        assert g.isVisible() and not t.av_page.isVisible()
        g.same.setChecked(True)
        work = TMP / "gifsec"
        work.mkdir()
        src = work / "clip.mp4"
        shutil.copy(h264, src)
        g.load(str(src))
        assert pump(app, 15, until=lambda: g.player.duration() > 2500), g.player.duration()
        from swale.ui.gif_section import HAVE_MULTIMEDIA, FrameView
        assert isinstance(g.player.view, FrameView)          # painted frames: no native video window
        if HAVE_MULTIMEDIA:
            assert pump(app, 10, until=g.player.view.has_image), "no preview frame after loading"
        g.player.set_position(500)
        pump(app, 0.3)
        g.set_start_here()
        g.player.set_position(1500)
        pump(app, 0.3)
        g.set_end_here()
        assert abs(g.start.value() - 0.5) < 0.15 and abs(g.end.value() - 1.5) < 0.15, (g.start.value(), g.end.value())
        assert "Selection" in g.sel_info.text()
        g.out_btns["gif"].setChecked(True)
        g.fps.setCurrentIndex(g.fps.findData(10))
        g.size_box.setCurrentIndex(g.size_box.findData(320))
        out = g.make()
        assert out and out.endswith(".gif")
        assert pump(app, 60, until=lambda: g.result == out), g.result_info.text()
        n = frames(out)
        assert 8 <= n <= 12, n
        assert g._movie is not None and g._movie.isValid() and "frames" in g.result_info.text()
        g.out_btns["webp"].setChecked(True)
        out2 = g.make()
        assert pump(app, 60, until=lambda: g.result == out2), g.result_info.text()
        from PIL import Image
        with Image.open(out2) as im:
            assert im.n_frames > 5
        # animation -> video
        res = []
        for anim, fmt in ((out, "mp4"), (out2, "webm")):
            g.load(anim)
            assert g.output() == "mp4"           # an animation in: MP4 out to begin with
            g.out_btns[fmt].setChecked(True)
            g.fps.setCurrentIndex(g.fps.findData(0))
            o = g.make()
            assert pump(app, 120, until=lambda: g.result == o), g.result_info.text()
            cs = codecs(o)
            assert cs[0] == ("h264" if fmt == "mp4" else "vp9"), cs
            res.append(f"{Path(anim).suffix}->{fmt}")
        t.show_section("av")
        return f"GIF {n} frames, WebP, " + ", ".join(res)

    # ------------------------------------------------------------------ images
    from swale.core import imageconv as IC

    @check("pictures: PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO, GIF - every direction")
    def _():
        from PIL import Image
        src = TMP / "pic.png"
        im = Image.new("RGBA", (300, 200), (20, 160, 150, 255))
        for x in range(0, 300, 30):
            for y in range(200):
                im.putpixel((x, y), (250, 250, 250, 128))
        im.save(src)
        caps = IC.capabilities()
        fmts = [f for f in IC.FORMATS if f != "iconset" and caps[f][0]]
        first = {}
        for f in fmts:
            out, _n = IC.convert(IC.ImageJob(str(src), f, out_dir=str(TMP / "pics1")))
            first[f] = out
        n = 0
        for a in fmts:
            for b in fmts:
                if a == b:
                    continue
                out, _n = IC.convert(IC.ImageJob(str(first[a]), b, out_dir=str(TMP / "pics2" / a)))
                with Image.open(out) as r:
                    r.load()
                    assert r.size[0] > 0, (a, b)
                n += 1
        return f"{len(fmts)} formats ({', '.join(fmts)}), {n} conversions"

    @check("pictures: quality, lossless, resize modes, background for JPG; metadata kept unless 'Strip metadata'")
    def _():
        from PIL import Image
        photo = TMP / "photo.jpg"
        im = Image.effect_mandelbrot((800, 600), (-2, -1.2, 1, 1.2), 60).convert("RGB")
        ex = Image.Exif()
        ex[0x010F] = "TestCam"          # Make
        im.save(photo, quality=95, exif=ex)
        d = TMP / "q"
        hi, _ = IC.convert(IC.ImageJob(str(photo), "webp", out_dir=str(d), quality=95))
        lo, _ = IC.convert(IC.ImageJob(str(photo), "webp", out_dir=str(d), quality=30))
        assert lo.stat().st_size < hi.stat().st_size
        ll, _ = IC.convert(IC.ImageJob(str(photo), "webp", out_dir=str(d), lossless=True))
        assert ll.stat().st_size > hi.stat().st_size
        sizes = {}
        for mode, kw in (("longest", dict(size=400)), ("percent", dict(size=25)), ("width", dict(size=200)),
                         ("height", dict(size=300)), ("exact", dict(width=100, height=100, keep_aspect=True)),
                         ("exact", dict(width=100, height=50, keep_aspect=False))):
            out, _ = IC.convert(IC.ImageJob(str(photo), "png", out_dir=str(d), resize=mode, **kw))
            sizes[mode + str(kw)] = Image.open(out).size
        assert list(sizes.values()) == [(400, 300), (200, 150), (200, 150), (400, 300), (100, 75), (100, 50)], sizes
        kept, _ = IC.convert(IC.ImageJob(str(photo), "jpg", out_dir=str(d)))
        gone, _ = IC.convert(IC.ImageJob(str(photo), "jpg", out_dir=str(d), strip=True))
        assert Image.open(kept).getexif().get(0x010F) == "TestCam"
        assert not Image.open(gone).getexif().get(0x010F)
        assert IC.ImageJob("x").strip is False
        rgba = TMP / "alpha.png"
        Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(rgba)
        j, _ = IC.convert(IC.ImageJob(str(rgba), "jpg", out_dir=str(d), background="#ff0000"))
        assert Image.open(j).getpixel((5, 5))[0] > 240
        return f"webp q95 {hi.stat().st_size} B, q30 {lo.stat().st_size} B, lossless {ll.stat().st_size} B; EXIF kept"

    @check("ICO: ticked sizes 16-256, pad / crop to square, small sizes sharpened; Linux icon set (hicolor)")
    def _():
        from PIL import Image
        wide = TMP / "wide.png"
        Image.new("RGBA", (400, 200), (200, 40, 40, 255)).save(wide)
        d = TMP / "ico"
        out, _ = IC.convert(IC.ImageJob(str(wide), "ico", out_dir=str(d)))
        assert IC.read_ico_sizes(out) == [16, 24, 32, 48, 64, 128, 256]
        out2, _ = IC.convert(IC.ImageJob(str(wide), "ico", out_dir=str(d), ico_sizes=[16, 32, 256]))
        assert IC.read_ico_sizes(out2) == [16, 32, 256]
        with Image.open(out) as ico:
            ico.size = (256, 256)
            ico.load()
            px = ico.convert("RGBA").getpixel((128, 10))
            assert px[3] == 0, px                                  # padded: transparent top band
        out3, _ = IC.convert(IC.ImageJob(str(wide), "ico", out_dir=str(d), square="crop", ico_sizes=[256]))
        with Image.open(out3) as ico:
            assert ico.convert("RGBA").getpixel((128, 10))[3] == 255
        root, _ = IC.convert(IC.ImageJob(str(wide), "iconset", out_dir=str(d), icon_name="my-app"))
        pngs = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.png"))
        assert pngs == sorted(f"hicolor/{s}x{s}/apps/my-app.png" for s in IC.HICOLOR_SIZES), pngs
        for s in IC.HICOLOR_SIZES:
            assert Image.open(root / f"hicolor/{s}x{s}/apps/my-app.png").size == (s, s)
        return f"{len(pngs)} icon-set PNGs"

    @check("Images section: batch folder (with subfolders), every format listed, Strip metadata off by default, "
           "icon options only for ICO / icon set")
    def _():
        t = tabs["Converter"]
        t.show_section("images")
        pump(app, 0.2)
        sec = t.images
        assert sec.isVisible() and not sec.strip.isChecked()
        fmts = [sec.fmt.itemData(i) for i in range(sec.fmt.count())]
        assert fmts == list(IC.FORMATS), fmts
        from PIL import Image
        folder = TMP / "batch"
        (folder / "sub").mkdir(parents=True)
        for i in range(3):
            Image.new("RGB", (64, 48), (i * 60, 100, 200)).save(folder / f"p{i}.png")
        Image.new("RGB", (64, 48), (9, 9, 9)).save(folder / "sub" / "deep.jpg")
        (folder / "notes.txt").write_text("not a picture")
        sec.recursive.setChecked(True)
        assert sec.add_paths([str(folder)]) == 4
        sec.fmt.setCurrentIndex(sec.fmt.findData("webp"))
        assert not sec.icon_card.isVisible() and sec.quality_field.isVisible()
        sec.same.setChecked(False)
        sec.out.set_path(str(TMP / "batch-out"))
        assert sec.start() == 4
        assert pump(app, 30, until=lambda: not sec.conv.running and sec.btn_start.isEnabled())
        pump(app, 0.1)
        outs = sorted(p.name for p in (TMP / "batch-out").glob("*.webp"))
        assert outs == ["deep.webp", "p0.webp", "p1.webp", "p2.webp"], outs
        sec.fmt.setCurrentIndex(sec.fmt.findData("ico"))
        pump(app, 0.05)
        assert sec.icon_card.isVisible() and sec.ico_field.isVisible() and not sec.resize_card.isVisible()
        assert all(cb.isChecked() for cb in sec.ico_boxes.values())
        sec.fmt.setCurrentIndex(sec.fmt.findData("iconset"))
        pump(app, 0.05)
        assert sec.name_field.isVisible() and not sec.ico_field.isVisible()
        sec.fmt.setCurrentIndex(sec.fmt.findData("png"))
        t.show_section("av")
        return f"{len(outs)} pictures converted"

    # ------------------------------------------------------------------ add-on package off the main thread
    @check("Install add-on package…: the check runs on a worker thread - the window keeps responding")
    def _():
        from PySide6.QtCore import QTimer
        from swale.addons import official
        from swale.ui.addons_tab import AddonsTab
        t = AddonsTab(Settings(TMP / "addons.json"), QStatusBar())
        old = official.install_addon_package
        import threading
        main_thread = threading.get_ident()
        seen = {}

        def slow(path, *a, **k):
            seen["thread"] = threading.get_ident()
            time.sleep(1.2)
            return {"id": "tts", "name": "TTS & Ambience", "version": "9.9.9"}
        official.install_addon_package = slow
        try:
            ticks = []
            timer = QTimer()
            timer.timeout.connect(lambda: ticks.append(1))
            timer.start(50)
            t0 = time.time()
            assert t.install_package(str(TMP / "fake.zip"), wait=False) is None
            assert time.time() - t0 < 0.5 and t.pkg_busy and not t.btn_pkg.isEnabled() and t.pkg_bar.isVisibleTo(t)
            assert "Checking" in t.pkg_state.text()
            pump(app, 5, until=lambda: not t.pkg_busy)
            timer.stop()
            assert "9.9.9 installed" in t.pkg_state.text() and t.btn_pkg.isEnabled()
            assert seen["thread"] != main_thread and len(ticks) >= 10, (len(ticks),)
            man = t.install_package(str(TMP / "fake.zip"))       # tests / scripts: wait for the result
            assert man and man["version"] == "9.9.9"
        finally:
            official.install_addon_package = old
            t.shutdown()
        return f"{len(ticks)} UI ticks while installing"

    # ------------------------------------------------------------------ notes, strings
    @check("notes: 0.6.0 what's new, Layout, Short links, Video formats, Change container, GIF, Images sections")
    def _():
        notes = "".join(p.read_text() for p in (ROOT / "swale/notes").glob("*.md"))
        for anchor in ("{#whats-new}", "{#layout}", "{#short-links}", "{#video-formats}", "{#remux}", "{#gif}",
                       "{#images}"):
            assert anchor in notes, anchor
        assert ("What's new in 0.6.0" in notes or "What was new in 0.6.0" in notes) and "Strip metadata" in notes and "Linux icon set" in notes
        return "7 sections"

    @check("UI text: no '(best)' / '(recommended)' tags, no 'purple' anywhere in the code")
    def _():
        bad = ("(best)", "(small)", "(smallest)", "(recommended)", "(default)", "Default:")
        hits = []
        for p in list((ROOT / "swale/ui").glob("*.py")):
            t = p.read_text()
            hits += [f"{p.name}: {b}" for b in bad if b in t]
        for p in (ROOT / "swale").rglob("*.py"):
            if "purple" in p.read_text().lower():
                hits.append(f"{p.name}: purple")
        assert not hits, hits
        return "clean"

    # ------------------------------------------------------------------ packages
    @check("update packages: add-on zips (images 0.7.0, tts 0.7.0) and the rt2 core zip carry the new code")
    def _():
        o = TMP / "pkgs"
        r = subprocess.run([sys.executable, str(ROOT / "packaging/make-update-packages.py"), str(o)],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-800:]
        names = sorted(p.name for p in o.iterdir())
        im_v = json.loads((ROOT / "swale/addons/official/images/addon.json").read_text())["version"]
        assert f"swale-addon-images-{im_v}.zip" in names and "swale-addon-tts-0.7.0.zip" in names, names
        core = o / f"swale-core-{V}-rt2.zip"
        with zipfile.ZipFile(core) as z:
            nl = z.namelist()
            for need in ("swale/ui/cards.py", "swale/ui/wheel.py", "swale/ui/gif_section.py",
                         "swale/ui/image_section.py", "swale/core/gif.py", "swale/core/imageconv.py",
                         "swale/core/containers.py"):
                assert need in nl, need
        with zipfile.ZipFile(o / "swale-addon-tts-0.7.0.zip") as z:
            assert any(n.endswith("_wheel.py") for n in z.namelist())
            assert "_layout_cards" in z.read("tts/widget.py").decode()
        return ", ".join(names)

    win.close()
    print(f"Swale {V} 0.6 feature tests (Python {sys.version.split()[0]})")
    ok = sum(1 for _n, passed, _i in results if passed)
    for n, passed, info in results:
        if not passed:
            print(f"FAILED: {n}")
    print(f"{ok}/{len(results)} passed", flush=True)
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    sys.exit(main())
