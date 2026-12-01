"""Swale v0.3 feature tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_v03

Runs in a throw-away HOME. Real ffmpeg is used for every media check. The Kokoro synthesis
checks need SWALE_TTS_DATA=<XDG_DATA_HOME with an installed TTS add-on> (its packages are
put on sys.path and its model folder is *reused*, exactly like a user's existing copy).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v03-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
os.environ.pop("APPIMAGE", None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text(
    'XDG_DESKTOP_DIR="$HOME/Desktop"\nXDG_MUSIC_DIR="$HOME/Music"\nXDG_VIDEOS_DIR="$HOME/Videos"\n')
TTS_DATA = os.environ.get("SWALE_TTS_DATA", "")
if TTS_DATA:   # the add-on's own numpy / soundfile / kokoro-onnx
    sys.path.insert(0, str(Path(TTS_DATA) / "swale/addons/tts/pylib"))

results: list[tuple[str, bool, str]] = []


def check(name):
    def deco(fn):
        t0 = time.time()
        try:
            info = fn()
            results.append((name, True, f"{info or ''} [{time.time() - t0:.1f}s]"))
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=5)}"))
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


def streams(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                        str(path)], capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


def cover_stream(path):
    for s in streams(path).get("streams", []):
        if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic"):
            return s
    return None


def cover_bytes(path) -> bytes:
    s = cover_stream(path)
    assert s, f"no cover in {path}"
    out = TMP / f"x-{time.time_ns()}.img"
    ff("-i", str(path), "-map", f"0:{s['index']}", "-c", "copy", "-frames:v", "1", "-f", "image2", str(out))
    return out.read_bytes()


def pcm_stereo(path, rate=48000):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "2", "-ar", str(rate), "-"],
                       capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype="<i2").reshape(-1, 2).astype("float64") / 32768


def peak_hz(x, rate=48000, lo=20, hi=2000):
    import numpy as np
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / rate)
    band = (f >= lo) & (f <= hi)
    return float(f[band][np.argmax(spec[band])])


def has_numpy() -> bool:
    try:
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


def main() -> int:  # noqa: C901
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView, QApplication, QPushButton, QStatusBar
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale
    from swale.addons import AddonContext
    from swale.addons.official.tts import beds, engine, models
    from swale.settings import DEFAULTS, Settings

    V = swale.__version__
    # ------------------------------------------------------------------ 1. version
    @check(f"version {V} everywhere (package, pyproject, README, AUR PKGBUILD, Inno Setup)")
    def _():
        assert swale.__version__ == V
        assert re.search(rf'^version = "{re.escape(V)}"$', (ROOT / "pyproject.toml").read_text(), re.M)
        assert V in (ROOT / "README.md").read_text()
        assert f"pkgver={V}" in (ROOT / "packaging/aur/PKGBUILD").read_text()
        assert f'#define AppVersion "{V}"' in (ROOT / "packaging/swale.iss").read_text()
        assert not (ROOT / "packaging/PKGBUILD").exists()
        return V

    from swale.app import MainWindow
    win = MainWindow(first_run_prompts=False)
    win.show()
    pump(app, 0.5)

    # ------------------------------------------------------------------ 2. Settings tab
    @check("Settings tab in the sidebar; sidebar footer + Notes have no duplicate app-wide buttons")
    def _():
        t = win.tab_titles()
        assert t[-3:] == ["Add-ons", "Settings", "Notes"], t
        side = win.nav.parentWidget()
        side_btns = [b.text() for b in side.findChildren(QPushButton)]
        assert side_btns == [], side_btns
        # 0.5.0: the Notes tab has exactly one button - Open notes (the manual opens in the browser)
        assert [b.text() for b in win.notes.findChildren(QPushButton)] == ["Open notes"]
        assert not hasattr(win, "btn_shortcut") and not hasattr(win.notes, "btn_update")
        assert "⚙" in win.nav.item(t.index("Settings")).text()
        assert win.show_tab("Settings") and win.stack.currentWidget().widget() is win.settings_tab
        return f"nav={t}"

    @check("Settings: desktop shortcut create / remove")
    def _():
        from swale.platform import shortcuts
        st = win.settings_tab
        p = HOME / "Desktop/swale.desktop"
        assert not p.exists() and not st.btn_sc_remove.isEnabled()
        st.btn_sc_create.click()
        pump(app, 0.1)
        assert p.exists() and os.access(p, os.X_OK) and st.btn_sc_remove.isEnabled()
        assert "On your desktop" in st.sc_state.text()
        st.btn_sc_remove.click()
        pump(app, 0.1)
        assert not p.exists() and not shortcuts.shortcut_exists() and not st.btn_sc_remove.isEnabled()
        return "created, then removed"

    @check("Settings: Check for updates opens the update dialog")
    def _():
        hits = []
        win.settings_tab.request_update.connect(lambda: hits.append(1))
        win.settings_tab.btn_app_update.click()
        pump(app, 0.3)
        assert hits and getattr(win, "_update_dialog", None) is not None and win._update_dialog.isVisible()
        win._update_dialog.close()
        return "dialog opened"

    @check("Settings: yt-dlp source + Update yt-dlp (Downloader follows; banner button routes here)")
    def _():
        import swale.ui.settings_tab as stmod
        st = win.settings_tab
        calls = []
        orig = stmod.update_ytdlp
        stmod.update_ytdlp = lambda src, progress=None: (calls.append(src), "yt-dlp is up to date (test)")[1]
        try:
            assert not hasattr(win.downloader, "yt_src") and not hasattr(win.downloader, "btn_update")
            win.downloader._yt_cache = ("auto", "/x/yt-dlp")
            st.yt_src.setCurrentIndex(st.yt_src.findData("managed"))
            assert win.s.get("ytdlp_source") == "managed" and win.downloader._yt_cache is None
            win.downloader._yt_cache = ("managed", "/x/yt-dlp")
            st.btn_ytdlp.click()
            assert pump(app, 10, until=lambda: st.btn_ytdlp.isEnabled() and calls)
            pump(app, 0.2)
            assert calls == ["managed"] and win.downloader._yt_cache is None
            win.downloader.b_update.click()          # friendly-error banner button
            assert pump(app, 10, until=lambda: len(calls) == 2 and st.btn_ytdlp.isEnabled())
            assert win.tab_titles()[win.nav.currentRow()] == "Settings"
        finally:
            stmod.update_ytdlp = orig
            st.yt_src.setCurrentIndex(st.yt_src.findData("auto"))
        return f"update called for {calls}"

    @check("per-tab folder pickers stay on their tabs")
    def _():
        from swale.ui.widgets import FolderPicker
        assert isinstance(win.downloader.audio_dir, FolderPicker) and isinstance(win.downloader.video_dir, FolderPicker)
        assert win.recorder.findChildren(FolderPicker) and isinstance(win.converter.out, FolderPicker)
        assert not win.settings_tab.findChildren(FolderPicker)
        return "Downloader / Recorder / Converter (TTS checked below)"

    # ------------------------------------------------------------------ 3a. Kokoro model reuse
    def fake_models(d: Path, exact=True):
        d.mkdir(parents=True, exist_ok=True)
        for name, size in ((models.MODEL_NAME, models.MODEL_BYTES if exact else models.MODEL_MIN + 5),
                           (models.VOICES_NAME, models.VOICES_BYTES if exact else models.VOICES_MIN + 5)):
            with open(d / name, "wb") as f:
                f.truncate(size)          # sparse: real size, no disk use
        return d

    ext_tts = HOME / "TTS/voicepack"
    hf = HOME / ".cache/huggingface/hub/models--some--kokoro/snapshots/abc123"

    @check("Kokoro model search: ~/TTS/*, Hugging Face cache, exact-size copies first, Swale's own excluded")
    def _():
        models.bind_settings(win.s)
        models.clear_cache()
        assert models.find_existing(use_cache=False) == []
        fake_models(ext_tts)
        fake_models(hf, exact=False)
        (HOME / "TTS/broken").mkdir(parents=True)
        (HOME / "TTS/broken" / models.MODEL_NAME).write_bytes(b"tiny")       # too small: ignored
        (HOME / "TTS/broken" / models.VOICES_NAME).write_bytes(b"tiny")
        found = models.find_existing(use_cache=False)
        assert found == [ext_tts, hf], found
        fake_models(models.local_dir())
        assert models.local_dir() not in models.find_existing(use_cache=False)
        assert models.local_dir() in models.find_existing(use_cache=False, include_local=True)
        for p in models.local_files():
            p.unlink()
        return f"found {[str(p.relative_to(HOME)) for p in found]}"

    @check("TTS install reuses existing model files (no 335 MB download) and saves the folder in settings")
    def _():
        from swale.addons.official.tts import TTSAmbienceAddon
        tts = TTSAmbienceAddon()
        models.set_configured_dir("")
        models.clear_cache()
        tts.pylib.mkdir(parents=True, exist_ok=True)                  # tiny runtime already present
        (tts.pylib / tts.import_check).mkdir(exist_ok=True)
        (tts.pylib / ".swale-python").write_text(tts._py_tag())
        downloads, logs, prog = [], [], []
        orig = TTSAmbienceAddon._download
        TTSAmbienceAddon._download = staticmethod(lambda *a, **k: downloads.append(a))
        try:
            tts.install(lambda p, t: prog.append(t), logs.append, threading.Event())
        finally:
            TTSAmbienceAddon._download = orig
        assert downloads == [], "should not download"
        assert models.configured_dir() == str(ext_tts) and json.loads(
            (HOME / ".config/swale/settings.json").read_text())["tts_model_dir"] == str(ext_tts)
        assert any("Reusing the Kokoro model files" in l for l in logs), logs
        assert tts.is_installed() and engine.model_path() == ext_tts / models.MODEL_NAME
        # removing the add-on never touches the reused copy
        tts.remove()
        assert (ext_tts / models.MODEL_NAME).exists() and not tts.runtime_dir.exists()
        assert models.configured_dir() == ""
        return f"reused {ext_tts.relative_to(HOME)}; remove kept it"

    @check("Settings: Kokoro model folder - auto-detect, Browse… (valid / invalid)")
    def _():
        import swale.ui.settings_tab as stmod
        st = win.settings_tab
        warned = []
        orig = stmod.QMessageBox.warning
        stmod.QMessageBox.warning = lambda *a, **k: warned.append(a[2] if len(a) > 2 else "")
        try:
            assert st.auto_detect_model() == ext_tts
            assert str(ext_tts) in st.model_path.text() and "Reusing" in st.model_state.text()
            assert not st.browse_model_dir(str(HOME / "TTS/broken")) and warned
            assert st.browse_model_dir(str(hf)) and models.configured_dir() == str(hf)
            assert str(hf) in st.model_path.text()
        finally:
            stmod.QMessageBox.warning = orig
        return "auto-detect -> ~/TTS copy; bad folder rejected; Browse sets HF copy"

    @check("Settings: 'Delete local duplicate…' asks Yes/No with exact path + size, deletes only Swale's copy")
    def _():
        st = win.settings_tab
        models.set_configured_dir("")                 # Swale's own copy active + another copy on disk
        fake_models(models.local_dir())
        models.clear_cache()
        st.refresh_model()
        assert st.btn_model_delete.isEnabled() and models.active_dir() == models.local_dir()
        asked = []
        st.confirm = lambda title, text: (asked.append(text), False)[1]        # "No"
        assert st.delete_local_duplicate() == 0 and models.local_present()
        txt = asked[0]
        assert str(models.local_dir()) in txt and str(models.local_dir() / models.MODEL_NAME) in txt
        assert "354 MB" in txt and "335 MB" in txt and str(ext_tts) in txt, txt
        st.confirm = lambda title, text: True                                      # "Yes"
        freed = st.delete_local_duplicate()
        assert freed == models.MODEL_BYTES + models.VOICES_BYTES
        assert not models.local_present() and (ext_tts / models.MODEL_NAME).exists() and (hf / models.MODEL_NAME).exists()
        assert models.configured_dir() == str(ext_tts) and models.models_ready()
        st.refresh_model()
        assert not st.btn_model_delete.isEnabled()
        st.confirm = st._confirm_dialog
        return f"No kept it; Yes freed {freed / 1e6:.0f} MB; add-on now uses {ext_tts.relative_to(HOME)}"

    def cleanup_fake_models():
        shutil.rmtree(HOME / "TTS", ignore_errors=True)
        shutil.rmtree(HOME / ".cache/huggingface", ignore_errors=True)
        models.set_configured_dir("")
        models.clear_cache()

    cleanup_fake_models()

    # ------------------------------------------------------------------ 3b. TTS widget (no model needed)
    from swale.addons.official.tts.widget import PREVIEW_IDLE, PREVIEW_STOP, TTSWidget
    tset = Settings(TMP / "tts_settings.json")
    sb = QStatusBar()
    w = TTSWidget(AddonContext(settings=tset, log=lambda m: sb.showMessage(str(m))))
    w.resize(900, 1400)
    w.show()
    pump(app, 0.2)

    @check("TTS: 1-4 voice selector shows only the active rows; weights shown as normalized %")
    def _():
        vis = []
        for n in (1, 2, 3, 4):
            w.voice_count.setCurrentIndex(w.voice_count.findData(n))
            pump(app, 0.05)
            shown = [r.isVisibleTo(w) for r in w.voice_rows]
            assert shown == [i < n for i in range(4)], (n, shown)
            vis.append(sum(shown))
        for r, v in zip(w.voice_rows, (60, 20, 15, 5)):
            r.weight.setValue(v)
        pcts = [r.pct.text() for r in w.voice_rows]
        assert pcts == ["60%", "20%", "15%", "5%"], pcts
        for r, v in zip(w.voice_rows, (50, 50, 50, 1)):
            r.weight.setValue(v)
        pcts = [int(r.pct.text()[:-1]) for r in w.voice_rows]
        assert sum(pcts) == 100 and pcts[3] == 1, pcts
        w.voice_count.setCurrentIndex(w.voice_count.findData(3))
        pcts3 = [r.pct.text() for r in w.voice_rows[:3]]
        assert pcts3 == ["34%", "33%", "33%"], pcts3
        assert engine.percent_labels([1, 1, 1]) == [34, 33, 33] and engine.percent_labels([0, 0]) == [50, 50]
        w.voice_count.setCurrentIndex(0)
        assert w.voice_rows[0].pct.text() == "100%" and not w.voice_rows[0].weight.isEnabled()
        return f"visible rows {vis}; % always sums to 100"

    @check("TTS presets: 4 voices + weights + ambience saved to tts_presets.json and restored")
    def _():
        w.set_voice_mix([("af_heart", 4), ("am_michael", 3), ("bf_emma", 2), ("jf_alpha", 1)])
        w.speed.setValue(110)
        w.set_ambience_settings(engine.Ambience(volume_db=-22, fade_in=2, fade_out=5, source="builtin",
                                                kind="binaural", carrier=210, beat=5.5))
        w.save_preset("Four voices")
        data = json.loads(engine.presets_path().read_text())["Four voices"]
        assert [v for v, _ in data["voices"]] == ["af_heart", "am_michael", "bf_emma", "jf_alpha"], data
        assert [round(x, 2) for _, x in data["voices"]] == [0.4, 0.3, 0.2, 0.1]
        assert data["voice"] == "af_heart" and data["voice2"] == "am_michael"       # older Swale can still read it
        assert data["ambience"]["kind"] == "binaural" and data["ambience"]["carrier"] == 210
        assert data["ambience"]["source"] == "builtin" and data["ambience"]["on"] is True
        w.set_voice_mix([("af_sky", 1)])
        w.speed.setValue(100)
        w.set_ambience_settings(engine.Ambience(source="file", kind="pink"), on=False)
        w.presets = engine.load_presets()
        w.apply_preset("Four voices")
        assert w.voice_count.currentData() == 4
        assert [r.voice() for r in w.voice_rows] == ["af_heart", "am_michael", "bf_emma", "jf_alpha"]
        assert [r.pct.text() for r in w.voice_rows] == ["40%", "30%", "20%", "10%"]
        assert w.speed.value() == 110 and w.layer_rows[0].layer().on
        a = w.ambience()
        assert a.source == "builtin" and a.kind == "binaural" and a.carrier == 210 and a.beat == 5.5
        assert a.volume_db == -22 and a.fade_in == 2 and a.fade_out == 5
        w.delete_preset("Four voices")
        return "round-trip OK (voices, weights, speed, ambience)"

    @check("TTS presets: old 1-voice and 2-voice presets (0.2 format) still load")
    def _():
        engine.presets_path().write_text(json.dumps({
            "Solo": {"voice": "bf_emma", "voice2": "", "blend": 0.5, "speed": 0.9, "paragraph_pause": 1.0},
            "Duo": {"voice": "af_heart", "voice2": "am_adam", "blend": 0.7, "speed": 1.2, "paragraph_pause": 0.8},
        }))
        ps = engine.load_presets()
        assert ps["Solo"].mix() == [("bf_emma", 1.0)]
        assert [(v, round(x, 3)) for v, x in ps["Duo"].mix()] == [("af_heart", 0.7), ("am_adam", 0.3)]
        w.presets = ps
        w._refresh_presets()
        w.apply_preset("Duo")
        assert w.voice_count.currentData() == 2 and [r.pct.text() for r in w.voice_rows[:2]] == ["70%", "30%"]
        w.apply_preset("Solo")
        assert w.voice_count.currentData() == 1 and w.voice.currentData() == "bf_emma" and w.speed.value() == 90
        # 0.2 settings keys (tts_voice / tts_voice2 / tts_blend) still restore the blend
        s2 = Settings(TMP / "old_tts.json")
        s2.set("tts_voice", "af_bella")
        s2.set("tts_voice2", "am_eric")
        s2.set("tts_blend", 0.25)
        w2 = TTSWidget(AddonContext(settings=s2))
        assert w2.voice_count.currentData() == 2 and [r.voice() for r in w2.voice_rows[:2]] == ["af_bella", "am_eric"]
        assert [r.pct.text() for r in w2.voice_rows[:2]] == ["25%", "75%"]
        engine.presets_path().unlink()
        return "Solo + Duo + 0.2 settings OK"

    @check("ambience UI: one sound dropdown per layer; tone controls only for tones; Custom file")
    def _():
        r = w.layer_rows[0]
        w.set_layers([engine.Ambience(source="builtin", kind="rain", on=True)])
        labels = [r.sound.itemText(i) for i in range(r.sound.count())]
        assert labels[0] == "None" and labels[-1] == "Custom audio file…", labels
        assert labels[1:-1] == ["Pink noise", "Brown noise", "Soft rain", "Warm drone", "Binaural beats",
                                "Isochronic tones"], labels
        assert not r.tone_box.isVisibleTo(w) and not r.file_box.isVisibleTo(w)
        r.tone_values = {k: list(v) for k, v in beds.TONE_DEFAULTS.items()}
        r.sound.setCurrentIndex(r.sound.findData("binaural"))
        assert r.tone_box.isVisibleTo(w) and (r.carrier.value(), r.beat.value()) == (200, 6)
        assert r.beat_lbl.text() == "Beat" and "Theta" in r.desc.text() and "headphones" in r.desc.text()
        r.sound.setCurrentIndex(r.sound.findData("isochronic"))
        assert (r.carrier.value(), r.beat.value()) == (200, 10) and r.beat_lbl.text() == "Pulse"
        assert "Alpha" in r.desc.text()
        r.beat.setValue(12.5)
        r.sound.setCurrentIndex(r.sound.findData("binaural"))
        r.sound.setCurrentIndex(r.sound.findData("isochronic"))
        assert r.beat.value() == 12.5                       # per-kind values remembered
        r.sound.setCurrentIndex(r.sound.findData("file"))
        assert r.file_box.isVisibleTo(w) and not r.tone_box.isVisibleTo(w)
        assert w.active_layers() == []                      # file sound with no file chosen makes no layer... 
        r.sound.setCurrentIndex(r.sound.findData("isochronic"))
        a = w.ambience_settings()
        assert a.is_builtin and a.kind == "isochronic" and a.beat == 12.5
        w.store_settings()
        w3 = TTSWidget(AddonContext(settings=tset))
        b = w3.ambience_settings()
        assert b.active and b.kind == "isochronic" and b.beat == 12.5 and b.source == "builtin"
        return "dropdown + per-kind tone values + settings persistence OK"

    @check("built-in beds synthesized with numpy: 6 kinds, seamless loops, binaural L/R + isochronic pulse")
    def _():
        import numpy as np
        info = []
        for kind in beds.BEDS:
            x = beds.synth(kind, *beds.TONE_DEFAULTS.get(kind, (200, 6)), seconds=4)
            assert x.shape == (4 * 48000, 2) and x.dtype == np.float32 and np.max(np.abs(x)) <= 1.0
            rms = 20 * np.log10(np.sqrt(np.mean(x.astype("float64") ** 2)))
            assert -22 < rms < -10, (kind, rms)
            # seamless: the loop seam is no bigger than a typical sample-to-sample step
            seam = np.abs(x[0] - x[-1]).max()
            step = np.percentile(np.abs(np.diff(x, axis=0)), 99.9)
            assert seam <= step * 1.5 + 1e-4, (kind, seam, step)
            info.append(f"{kind} {rms:.0f}dB")
        b = beds.synth("binaural", 200, 6, seconds=4).astype("float64")
        assert abs(peak_hz(b[:, 0]) - 200) < 0.5 and abs(peak_hz(b[:, 1]) - 206) < 0.5
        iso = beds.synth("isochronic", 200, 10, seconds=4)[:, 0].astype("float64")
        env = np.abs(iso)
        assert abs(peak_hz(env - env.mean(), lo=2, hi=40) - 10) < 0.5
        assert abs(peak_hz(beds.synth("drone", seconds=4)[:, 0].astype("float64"), lo=60) - 110) < 1
        assert beds.snap(7.83, 30) == round(7.83 * 30) / 30
        p = beds.write_bed(TMP / "bed.wav", "rain")
        s = streams(p)["streams"][0]
        assert s["channels"] == 2 and s["sample_rate"] == "48000" and abs(float(s["duration"]) - 30) < 0.01
        return "; ".join(info)

    class FakeEngine:
        """Stands in for Kokoro: 'speaks' silence so the ambience bed can be measured."""
        def __init__(self):
            self.mixes = []

        def style_mix(self, mix):
            self.mixes.append(mix)
            return mix

        def synth(self, text, style, speed, lang):
            import numpy as np
            return np.zeros(24000, dtype=np.float32), 24000

    @check("render with built-in ambience: binaural/isochronic through Volume dB + fades (real ffmpeg)")
    def _():
        import numpy as np
        out = TMP / "tts_bed" / "bin.mp3"
        job = engine.TTSJob("One. Two. Three. Four.", str(out),
                            preset=engine.VoicePreset.from_mix([("af_heart", 1), ("am_michael", 1)]),
                            ambience=engine.Ambience(volume_db=-6, fade_in=0.5, fade_out=0.5, source="builtin",
                                                     kind="binaural", carrier=200, beat=6))
        fe = FakeEngine()
        engine.render(job, engine=fe)
        x = pcm_stereo(out)
        mid = x[len(x) // 2 - 24000: len(x) // 2 + 24000]
        assert abs(peak_hz(mid[:, 0]) - 200) < 1.5 and abs(peak_hz(mid[:, 1]) - 206) < 1.5
        lvl = 20 * np.log10(np.sqrt(np.mean(mid ** 2)))
        start = 20 * np.log10(np.sqrt(np.mean(x[:2400] ** 2)) + 1e-9)
        assert -25 < lvl < -14 and start < lvl - 6, (lvl, start)                 # -6 dB applied, fade-in
        p = streams(out)
        a = p["streams"][0]
        assert a["sample_rate"] == "48000" and a["channels"] == 2 and a["bit_rate"] == "320000"
        assert fe.mixes and len(fe.mixes[0]) == 2
        louder = TMP / "tts_bed" / "iso.flac"
        engine.render(engine.TTSJob("One. Two. Three.", str(louder), fmt="flac",
                                    ambience=engine.Ambience(volume_db=0, fade_in=0, fade_out=0, source="builtin",
                                                             kind="isochronic", carrier=300, beat=10)), engine=fe)
        y = pcm_stereo(louder)
        assert abs(peak_hz(y[:, 0]) - 300) < 1.5
        lvl2 = 20 * np.log10(np.sqrt(np.mean(y ** 2)))
        assert lvl2 > lvl + 3, (lvl2, lvl)
        return f"binaural L=200/R=206 Hz at {lvl:.1f} dB RMS; isochronic 300 Hz at {lvl2:.1f} dB"

    @check("pronunciations: single-click editing, Tab Word->Spoken as, Add reuses blank row, empty rows pruned")
    def _():
        w.pron.setRowCount(0)
        w.save_pronunciations()
        assert w.pron.editTriggers() == QAbstractItemView.AllEditTriggers and w.pron.tabKeyNavigation()
        r = w.add_pron_row()
        pump(app, 0.05)
        assert w.pron.rowCount() == 1 and r == 0 and w.pron.state() == QAbstractItemView.EditingState
        w.add_pron_row()
        w.add_pron_row()
        assert w.pron.rowCount() == 1, w.pron.rowCount()                    # no pile of blank rows
        w.pron.item(0, 0).setText("GUI")
        w.pron.setCurrentCell(0, 0)
        QTest.keyClick(w.pron.viewport() if False else w.pron, Qt.Key_Tab)
        pump(app, 0.05)
        assert (w.pron.currentRow(), w.pron.currentColumn()) == (0, 1), (w.pron.currentRow(), w.pron.currentColumn())
        w.pron.item(0, 1).setText("gooey")
        w.add_pron_row()
        assert w.pron.rowCount() == 2 and w.pron.currentRow() == 1
        # a stray empty row left behind is pruned on save (but not the one being edited)
        w._add_pron_row("", "", save=False, edit=False)
        w.pron.setCurrentCell(1, 0)
        w.save_pronunciations()
        assert w.pron.rowCount() == 2, w.pron.rowCount()
        w.prune_empty_rows(keep_current=False)
        assert w.pron.rowCount() == 1
        assert engine.load_pronunciations() == [("GUI", "gooey")]
        # single click starts editing
        w.pron.clearSelection()
        rect = w.pron.visualItemRect(w.pron.item(0, 1))
        QTest.mouseClick(w.pron.viewport(), Qt.LeftButton, pos=rect.center())
        pump(app, 0.05)
        assert w.pron.state() == QAbstractItemView.EditingState
        return "AllEditTriggers + Tab + no blank pile-up + prune OK"

    @check("Export Cleaned .txt… still applies the table rules")
    def _():
        w.script.setPlainText("The GUI is great.\nA gui-less day.")
        n = w.export_cleaned_txt(str(TMP / "clean_tts.txt"))
        assert n == 2 and (TMP / "clean_tts.txt").read_text(encoding="utf-8") == "The gooey is great.\nA gooey-less day."
        assert "2 replacements" in w.state.text()
        return w.state.text()

    @check("progress bar hidden while idle, shown only while rendering")
    def _():
        import swale.addons.official.tts.widget as wmod
        assert not w.bar.isVisibleTo(w)
        orig = wmod.engine.render

        def slow_render(job, progress=None, cancel=None, engine=None):
            for i in range(5):
                progress(i * 20, "Speaking…")
                time.sleep(0.15)
            progress(100, "Done")
            Path(job.out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(job.out_path).write_bytes(b"x")
            return Path(job.out_path)
        wmod.engine.render = slow_render
        try:
            w.out_dir.set_path(str(TMP / "tts_ui"))
            w.out_name.setText("bar_test")
            w.layer_rows[0].sound.setCurrentIndex(w.layer_rows[0].sound.findData('none'))
            w.make()
            seen_visible = pump(app, 5, until=lambda: w.bar.isVisibleTo(w) and w.bar.value() > 0)
            assert seen_visible
            assert pump(app, 10, until=lambda: w.btn_make.isEnabled())
            pump(app, 0.1)
            assert not w.bar.isVisibleTo(w) and w.state.text().startswith("Saved")
        finally:
            wmod.engine.render = orig
        return "hidden -> visible while working -> hidden"

    @check("preview: status resets when playback ends; 'Stop preview' stops it early")
    def _():
        wav = TMP / "pv.wav"
        ff("-f", "lavfi", "-i", "sine=d=0.3", str(wav))
        w._preview_command = lambda path: ["sleep", "0.6"]
        w._play_preview(str(wav))
        assert w.state.text() == "Playing preview" and w.btn_preview.text() == PREVIEW_STOP and w.preview_playing
        assert pump(app, 5, until=lambda: w.btn_preview.text() == PREVIEW_IDLE)
        assert w.state.text() == "Preview finished" and not w.preview_playing
        w._preview_command = lambda path: ["sleep", "30"]
        w._play_preview(str(wav))
        proc = w._preview_proc
        assert w.preview_playing
        w.btn_preview.click()                                   # acts as "Stop preview"
        pump(app, 0.2)
        assert proc.poll() is not None and w.state.text() == "Preview stopped"
        assert w.btn_preview.text() == PREVIEW_IDLE and not w.preview_playing
        if shutil.which("ffplay"):
            del w._preview_command                              # real ffplay, no audio device needed
            w._play_preview(str(wav))
            assert pump(app, 10, until=lambda: w.btn_preview.text() == PREVIEW_IDLE)
            assert w.state.text() in ("Preview finished",), w.state.text()
        return "auto-reset + early stop OK"

    # ------------------------------------------------------------------ 3c. real Kokoro synthesis
    @check("Kokoro: 4-voice weighted blend (real model, reused from an existing folder)")
    def _():
        if not TTS_DATA:
            raise RuntimeError("set SWALE_TTS_DATA to run real synthesis")
        import numpy as np
        mdir = Path(TTS_DATA) / "swale/models/kokoro"
        models.set_configured_dir(mdir)
        engine.KokoroEngine.reset()
        assert engine.model_path() == mdir / models.MODEL_NAME
        eng = engine.KokoroEngine.get()
        mix = [("af_heart", 0.4), ("am_michael", 0.3), ("bf_emma", 0.2), ("af_nicole", 0.1)]
        st = eng.style_mix(mix)
        manual = sum(eng.k.get_voice_style(v) * w_ for v, w_ in mix)
        assert np.allclose(st, manual) and eng.style_mix([("af_heart", 1.0)]) == "af_heart"
        out = TMP / "tts_real" / "four.mp3"
        engine.render(engine.TTSJob("Four voices, one calm narrator. [pause 1] With soft rain behind.", str(out),
                                    preset=engine.VoicePreset.from_mix(mix, speed=1.05),
                                    ambience=engine.Ambience(volume_db=-20, fade_in=0.5, fade_out=0.5,
                                                             source="builtin", kind="rain"),
                                    pronunciations=[("calm", "kahm")]))
        a = streams(out)["streams"][0]
        dur = float(streams(out)["format"]["duration"])
        assert a["sample_rate"] == "48000" and a["channels"] == 2 and a["bit_rate"] == "320000" and dur > 3
        return f"style = weighted sum of 4 voices; {out.name} {dur:.1f}s with soft rain"

    # ------------------------------------------------------------------ 4. recorder cover art
    from swale.core.recorder import Recorder, RecorderConfig, _Track
    from swale.platform.base import TrackInfo

    def synth_tone(secs, f=330):
        return ["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", f"sine=f={f}:d={secs}:r=48000", "-ac", "2",
                "-ar", "48000", "-f", "s16le", "-"]

    @check("recorder: late artUrl for the same track is fetched + cached at once (file deleted before close)")
    def _():
        thumb = TMP / "browser-tmp" / "thumb.png"
        thumb.parent.mkdir()
        ff("-f", "lavfi", "-i", "color=c=orange:s=80x80:d=1", "-frames:v", "1", str(thumb))
        original = thumb.read_bytes()
        t0 = [None]
        deleted = []

        def provider():
            if t0[0] is None:
                t0[0] = time.time()
            el = time.time() - t0[0]
            if el > 3.0 and not deleted:
                thumb.unlink()                         # the browser moved on and removed its temp file
                deleted.append(el)
            art = thumb.as_uri() if el >= 1.2 else ""  # cover URL shows up late
            return TrackInfo("Late Cover", "Band", "fake", True, "Shorts", art)
        r = Recorder()
        r.poll_interval = 0.1
        saved = []
        r.track_saved.connect(saved.append)
        r.start(RecorderConfig(out_dir=str(TMP / "rec_late"), split_mode="title", min_track_sec=1),
                cmd_override=synth_tone(5), meta_provider=provider)
        pump(app, 40, until=lambda: not r.running)
        pump(app, 0.3)
        assert deleted and not thumb.exists()
        assert [Path(p).name for p in saved] == ["Band - Late Cover.mp3"], saved
        assert cover_bytes(saved[0]) == original
        tags = streams(saved[0])["format"]["tags"]
        assert tags.get("album") == "Shorts"
        return f"art arrived at ~1.2s, temp file deleted at {deleted[0]:.1f}s, cover still embedded"

    @check("recorder track: changed artUrl re-fetched; close uses cache, falls back to fetch only if empty")
    def _():
        import swale.core.recorder as recmod
        a1, a2 = TMP / "a1.png", TMP / "a2.png"
        ff("-f", "lavfi", "-i", "color=c=red:s=16x16:d=1", "-frames:v", "1", str(a1))
        ff("-f", "lavfi", "-i", "color=c=blue:s=16x16:d=1", "-frames:v", "1", str(a2))
        cfg = RecorderConfig(out_dir=str(TMP / "rec_unit"))
        t = _Track(cfg, TrackInfo("T", "A", "p", True, "", ""), 1)
        assert t.update_meta(TrackInfo("T", "A", "p", True, "Alb", a1.as_uri()))
        assert not t.update_meta(TrackInfo("T", "A", "p", True, "Alb", a1.as_uri()))      # same URL: once
        assert t.cover_art() == a1.read_bytes() and t.info.album == "Alb"
        assert t.update_meta(TrackInfo("T", "A", "p", True, "Alb", a2.as_uri()))
        assert t.cover_art() == a2.read_bytes()
        calls = []
        orig = recmod.fetch_art
        recmod.fetch_art = lambda u, *a, **k: (calls.append(u), None)[1]
        try:
            assert t.cover_art() == a2.read_bytes() and calls == []                       # cached: no refetch
            t2 = _Track(cfg, TrackInfo("U", "A", "p", True, "", ""), 2)
            t2.info.art_url = a1.as_uri()                                                  # never requested
            t2.cover_art()
            assert calls == [a1.as_uri()]                                                  # fallback fetch
        finally:
            recmod.fetch_art = orig
        t.finish(False)
        t2.finish(False)
        return "re-fetch on change, cache on close, fallback fetch"

    @check("recorder: Opus/OGG recordings get cover art too (METADATA_BLOCK_PICTURE)")
    def _():
        art = TMP / "ogg_art.png"
        ff("-f", "lavfi", "-i", "color=c=green:s=32x32:d=1", "-frames:v", "1", str(art))
        r = Recorder()
        r.poll_interval = 0.1
        saved = []
        r.track_saved.connect(saved.append)
        r.start(RecorderConfig(out_dir=str(TMP / "rec_ogg"), fmt="opus", split_mode="title", min_track_sec=1),
                cmd_override=synth_tone(2.5), meta_provider=lambda: TrackInfo("Green", "Band", "p", True, "Al",
                                                                              art.as_uri()))
        pump(app, 30, until=lambda: not r.running)
        pump(app, 0.3)
        assert saved and saved[0].endswith(".ogg")
        assert cover_bytes(saved[0]) == art.read_bytes()
        st = streams(saved[0])["streams"][0]["tags"]
        assert st.get("title") == "Green" and st.get("artist") == "Band"
        return Path(saved[0]).name

    # ------------------------------------------------------------------ 5. converter
    from swale.core import converter as cv

    src_dir = TMP / "conv_src"
    src_dir.mkdir()
    cover = src_dir / "cover.jpg"
    ff("-f", "lavfi", "-i", "testsrc2=s=300x300:d=1", "-frames:v", "1", str(cover))
    mp3_art = src_dir / "song.mp3"
    ff("-f", "lavfi", "-i", "sine=f=440:d=3", "-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:a", "libmp3lame",
       "-c:v", "copy", "-disposition:v:0", "attached_pic", "-metadata", "title=Song", "-metadata", "artist=Band",
       str(mp3_art))
    plain_mp4 = src_dir / "clip.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:d=6:r=25", "-f", "lavfi", "-i", "sine=d=6", "-c:v", "libx264",
       "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(plain_mp4))
    short_mp4 = src_dir / "short.mp4"
    ff("-f", "lavfi", "-i", "color=c=purple:s=320x240:d=1.5:r=25", "-f", "lavfi", "-i", "sine=d=1.5", "-c:v",
       "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(short_mp4))
    art_mp4 = src_dir / "withcover.mp4"
    ff("-i", str(plain_mp4), "-i", str(cover), "-map", "0:v", "-map", "0:a", "-map", "1:v", "-c", "copy",
       "-disposition:v:1", "attached_pic", str(art_mp4))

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

    @check("converter audio->audio: embedded cover preserved byte-for-byte (MP3, M4A, FLAC, OGG); WAV skips it")
    def _():
        fmts = ["mp3_320", "m4a", "flac", "opus", "wav"]
        done, failed, logs = run_conv([cv.Job(str(mp3_art), "audio", f, str(TMP / "c_aa")) for f in fmts])
        assert not failed and len(done) == 5, failed
        src_cover = cover_bytes(mp3_art)
        for out in done[:4]:
            assert cover_bytes(out) == src_cover, out
            assert "-vn" not in next(l for l in logs if l.startswith("$") and out in l)
        assert cover_stream(done[4]) is None and done[4].endswith(".wav")
        tag_ogg = streams(done[3])["streams"][0]["tags"]
        assert tag_ogg.get("title") == "Song" and tag_ogg.get("artist") == "Band", tag_ogg
        assert streams(done[0])["format"]["tags"]["title"] == "Song"
        return [Path(d).name for d in done]

    @check("converter video->audio: a ~2 s frame becomes the cover (first frame for short clips); "
           "embedded video cover wins")
    def _():
        import numpy as np
        done, failed, logs = run_conv([cv.Job(str(plain_mp4), "audio", f, str(TMP / "c_va"))
                                       for f in ("mp3_320", "m4a", "flac", "opus")])
        assert not failed and len(done) == 4, failed
        for out in done:
            s = cover_stream(out)
            assert s and s["codec_name"] == "mjpeg" and s["width"] == 640, (out, s)
        assert sum("made from a video frame" in l for l in logs) == 4
        # frame really is from ~2 s in: testsrc2 changes every frame, compare against a fresh grab
        ref = TMP / "ref2s.jpg"
        ff("-ss", "2", "-i", str(plain_mp4), "-frames:v", "1", "-q:v", "2", str(ref))
        got = TMP / "got.jpg"
        got.write_bytes(cover_bytes(done[0]))
        a, b = (pcm for pcm in (subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-f", "rawvideo", "-pix_fmt",
                                                "gray", "-s", "64x36", "-"], capture_output=True).stdout
                                for p in (ref, got)))
        diff = np.mean(np.abs(np.frombuffer(a, np.uint8).astype(int) - np.frombuffer(b, np.uint8).astype(int)))
        assert diff < 6, diff
        d2, f2, _ = run_conv([cv.Job(str(short_mp4), "audio", "mp3_320", str(TMP / "c_va"))])
        assert not f2 and cover_stream(d2[0]) and cover_stream(d2[0])["width"] == 320
        d3, f3, l3 = run_conv([cv.Job(str(art_mp4), "audio", "m4a", str(TMP / "c_va2"))])
        assert not f3 and cover_bytes(d3[0]) == cover.read_bytes() and any("kept from the source" in l for l in l3)
        return f"frame@2s diff={diff:.1f}; short clip OK; embedded cover preferred"

    @check("converter shrink + remux keep embedded cover art (MP4 -> MKV attachment -> MP4)")
    def _():
        done, failed, _ = run_conv([cv.Job(str(art_mp4), "shrink", "small", str(TMP / "c_vid"), encoder="cpu"),
                                    cv.Job(str(art_mp4), "remux", out_dir=str(TMP / "c_vid"), remux_to="mkv")])
        assert not failed and len(done) == 2, failed
        small, mkv = done
        ss = streams(small)["streams"]
        assert [s["codec_name"] for s in ss if s["codec_type"] == "video" and not s["disposition"]["attached_pic"]] \
            == ["h264"]
        assert cover_bytes(small) == cover.read_bytes()
        assert cover_bytes(mkv) == cover.read_bytes()
        mk = streams(mkv)["streams"]
        assert sum(1 for s in mk if s["codec_type"] == "video" and not s["disposition"]["attached_pic"]) == 1
        back, f2, _ = run_conv([cv.Job(mkv, "remux", out_dir=str(TMP / "c_vid2"), remux_to="mp4")])
        assert not f2 and cover_bytes(back[0]) == cover.read_bytes()
        vids = [s for s in streams(back[0])["streams"] if s["codec_type"] == "video"]
        assert [bool(s["disposition"]["attached_pic"]) for s in vids] == [False, True]
        return f"{Path(small).name}, {Path(mkv).name}, {Path(back[0]).name}: cover kept"

    @check("converter rows: every conversion keeps its own row (.flac AND .ogg, then .ogg again -> (2))")
    def _():
        ct = win.converter
        ct.clear_rows()
        ct.mode_btns["audio"].setChecked(True)
        ct.same.setChecked(False)
        ct.out.set_path(str(TMP / "c_rows"))
        ct.add_files([str(mp3_art)])
        ct.add_files([str(mp3_art)])                           # same pending file isn't doubled
        assert ct.tree.topLevelItemCount() == 1

        def run(fmt):
            ct.fmt.setCurrentIndex(ct.fmt.findData(fmt))
            ct.start()
            assert pump(app, 60, until=lambda: not ct.conv.running and ct.btn_start.isEnabled())
            pump(app, 0.2)
        run("flac")
        run("opus")
        run("opus")
        rows = ct.rows()
        res = [r.text(2) for r in rows]
        assert res == ["✔ song.flac", "✔ song.ogg", "✔ song (2).ogg"], res
        assert [r.text(0) for r in rows] == ["song.mp3  →  FLAC", "song.mp3  →  Opus 128k", "song.mp3  →  Opus 128k"]
        assert all(Path(r.data(2, Qt.UserRole)).exists() for r in rows)
        ct.add_files([str(mp3_art)])                           # done before -> new pending row
        assert ct.tree.topLevelItemCount() == 4 and ct.row_state(ct.rows()[3]) == "pending"
        ct.tree.clearSelection()
        ct.rows()[3].setSelected(True)
        ct.btn_remove.click()
        assert ct.tree.topLevelItemCount() == 3 and [r.text(2) for r in ct.rows()] == res
        ct.btn_clear.click()
        assert ct.tree.topLevelItemCount() == 0
        return res

    @check("converter: 'Save next to the original' defaults to off and persists across restarts")
    def _():
        from swale.ui.converter_tab import ConverterTab
        assert DEFAULTS["conv_same_dir"] is False
        p = TMP / "conv_settings.json"
        s1 = Settings(p)
        c1 = ConverterTab(s1, QStatusBar())
        assert not c1.same.isChecked() and s1.get("conv_same_dir") is False
        c1.same.setChecked(True)
        assert s1.get("conv_same_dir") is True
        s1.save()
        c2 = ConverterTab(Settings(p), QStatusBar())
        assert c2.same.isChecked() and not c2.out.isEnabled()
        c2.same.setChecked(False)
        c2.s.save()
        assert ConverterTab(Settings(p), QStatusBar()).same.isChecked() is False
        c1.conv.cancel()
        return "off by default; on/off both survive a restart"

    # ------------------------------------------------------------------ 6. notes
    @check(f"Notes describe v{V} and no longer point at moved buttons")
    def _():
        from swale.ui.notes_tab import NOTES
        need = [f"v{V}" if f"v{V}" in NOTES else f"v{swale.__version__}", "Settings", "1, 2, 3 or 4 voices",
                "Built-in ambience / tone", "Binaural beats", "Isochronic tones", "Pink noise".lower(),
                "brown noise", "soft rain", "warm drone", "click a cell to edit", "Export Cleaned .txt",
                "reuses them", "Delete local duplicate", "Cover art is grabbed the moment",
                "Every conversion gets its own row", "Cover art comes along", "Stop preview",
                "Update yt-dlp", "Check for updates", "Create / Remove desktop shortcut"]
        low = NOTES.lower()
        missing = [n for n in need if n.lower() not in low]
        assert not missing, missing
        assert swale.__version__ == V and "{__version__}" not in NOTES
        for stale in ("Downloader → Advanced", "Desktop shortcut</b> puts", "Desktop shortcut button"):
            assert stale not in NOTES, stale
        return f"{len(need)} topics present"

    # ------------------------------------------------------------------ 7. AUR bundle
    @check("AUR bundle: tarball + PKGBUILD with exact sha256 + .SRCINFO; makepkg build()/package() simulated")
    def _():
        out = TMP / "aur_out"
        out.mkdir()
        r = subprocess.run([str(ROOT / "packaging/aur/make-aur-bundle.sh"), str(out)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        tb = out / f"swale-{V}.tar.gz"
        aur = out / f"swale-aur-{V}"
        sha = hashlib.sha256(tb.read_bytes()).hexdigest()
        pk = (aur / "PKGBUILD").read_text()
        src_url = f"https://github.com/noxot13/swale/releases/download/v{V}/swale-{V}.tar.gz"
        assert f"sha256sums=('{sha}')" in pk and f"pkgver={V}" in pk
        assert 'source=("https://github.com/noxot13/swale/releases/download/v$pkgver/$pkgname-$pkgver.tar.gz")' in pk
        assert (aur / f"swale-{V}.tar.gz").read_bytes() == tb.read_bytes()
        si = (aur / ".SRCINFO").read_text()
        for line in ("pkgbase = swale", f"\tpkgver = {V}", "\tpkgrel = 1", "\tarch = any",
                     "\turl = https://github.com/noxot13/swale",
                     f"\tsource = {src_url}", f"\tsha256sums = {sha}", "\tdepends = pyside6",
                     "\tdepends = playerctl", "\tdepends = deno", "\tmakedepends = python-installer", "pkgname = swale"):
            assert line in si, line
        with tarfile.open(tb) as t:
            names = t.getnames()
        assert all(n == f"swale-{V}" or n.startswith(f"swale-{V}/") for n in names)
        assert not any("__pycache__" in n or "/.venv" in n for n in names)
        for need in (f"swale-{V}/pyproject.toml", f"swale-{V}/swale/addons/official/tts/beds.py",
                     f"swale-{V}/swale/ui/settings_tab.py", f"swale-{V}/packaging/swale.desktop",
                     f"swale-{V}/swale/assets/swale.svg", f"swale-{V}/LICENSE"):
            assert need in names, need
        # simulate makepkg: extract into srcdir, run build() and package() from the PKGBUILD
        src, pkg = TMP / "mk/src", TMP / "mk/pkg"
        src.mkdir(parents=True)
        pkg.mkdir()
        with tarfile.open(aur / f"swale-{V}.tar.gz") as t:
            t.extractall(src, filter="data")
        env = dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ['PATH']}", HOME=str(HOME))
        script = (f'set -e; source "{aur}/PKGBUILD"; srcdir="{src}"; pkgdir="{pkg}"; '
                  f'cd "$srcdir"; build; cd "$srcdir"; package')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=300)
        assert r.returncode == 0, (r.stdout[-1500:], r.stderr[-1500:])
        files = [p for p in pkg.rglob("*") if p.is_file()]
        rel = [str(p.relative_to(pkg)) for p in files]
        assert "usr/share/applications/swale.desktop" in rel and "usr/share/licenses/swale/LICENSE" in rel
        assert "usr/share/icons/hicolor/scalable/apps/swale.svg" in rel
        assert any(x.endswith("bin/swale") for x in rel), rel[:20]
        assert any(x.endswith("site-packages/swale/assets/swale.svg") for x in rel)
        # 0.7.0: official add-ons are downloaded separately, never installed by pacman
        assert not any("site-packages/swale/addons/official/tts/" in x or
                       "site-packages/swale/addons/official/images/" in x for x in rel)
        assert any(x.endswith("site-packages/swale/remote_default.json") for x in rel)
        dist = next(p for p in files if p.name == "METADATA" and f"swale-{V}.dist-info" in str(p))
        assert f"Version: {V}" in dist.read_text()
        # installed copy runs
        sp = next(p.parent.parent for p in files if str(p).endswith("site-packages/swale/__init__.py"))
        r = subprocess.run([sys.executable, "-c", "import swale, swale.app; print(swale.__version__)"],
                           capture_output=True, text=True, env=dict(env, PYTHONPATH=str(sp)), cwd=str(TMP))
        assert r.stdout.strip() == V, r.stderr[-500:]
        return f"sha256 {sha[:16]}…; {len(rel)} files packaged"

    @check("repo + bundle are generic: zero personal names / project-specific strings")
    def _():
        bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b",
                                   "cachyos-" + "vector"]), re.I)
        hits = []
        roots = [ROOT, TMP / f"aur_out/swale-aur-{V}"]
        ex = TMP / "aur_extract"
        if (TMP / f"aur_out/swale-{V}.tar.gz").exists():
            with tarfile.open(TMP / f"aur_out/swale-{V}.tar.gz") as t:
                t.extractall(ex, filter="data")
            roots.append(ex)
        n = 0
        for root in roots:
            for p in root.rglob("*"):
                if p.is_dir() or any(x in p.parts for x in (".venv", "__pycache__", ".git")) or \
                        p.suffix in (".png", ".gz"):
                    continue
                try:
                    txt = p.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                n += 1
                for i, line in enumerate(txt.splitlines(), 1):
                    if bad.search(line):
                        hits.append(f"{p}:{i}")
        assert not hits, hits
        return f"0 hits in {n} files"

    for t in (w,):
        t.shutdown()
    win.close()
    pump(app, 0.3)
    print(f"Swale {swale.__version__} v0.3 feature tests (Python {sys.version.split()[0]})")
    ok = True
    for name, passed, info in results:
        ok &= passed
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {info}")
    print(f"{sum(r[1] for r in results)}/{len(results)} passed")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
