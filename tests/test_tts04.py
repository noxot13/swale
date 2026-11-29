"""TTS & Ambience add-on 0.4 tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_tts04

Throw-away HOME, real ffmpeg, a fake speech engine (no model needed).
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-tts04-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
sys.path.insert(0, str(ROOT))
TTS_DATA = os.environ.get("SWALE_TTS_DATA", "")
if TTS_DATA:   # the add-on's own numpy / soundfile packages
    sys.path.insert(0, str(Path(TTS_DATA) / "swale/addons/tts/pylib"))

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


def pcm_stereo(path, rate=48000):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "2", "-ar", str(rate), "-"],
                       capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype="<i2").reshape(-1, 2).astype("float64") / 32768


def peaks_hz(x, n=3, rate=48000, lo=20, hi=2000):
    import numpy as np
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / rate)
    band = (f >= lo) & (f <= hi)
    idx = np.argsort(spec[band])[::-1]
    return f[band][idx][:n]


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                        str(path)], capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


class FakeEngine:
    def __init__(self):
        self.mixes = []

    def style_mix(self, mix):
        self.mixes.append(mix)
        return mix

    def synth(self, text, style, speed, lang):
        import numpy as np
        return np.zeros(24000, dtype=np.float32), 24000


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QApplication
    app = QApplication(["swale-tts-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    from swale.addons import AddonContext
    from swale.addons.official.tts import engine, notes
    from swale.addons.official.tts import widget as wmod
    from swale.addons.official.tts.widget import TTSWidget
    from swale.settings import Settings

    man = json.loads((ROOT / "swale/addons/official/tts/addon.json").read_text())
    tset = Settings(TMP / "s.json")
    w = TTSWidget(AddonContext(settings=tset))
    w.resize(1000, 1500)
    w.show()
    app.processEvents()

    @check("manifest 0.6.0 (min_swale 0.5.0)")
    def _():
        assert man["version"] == "0.6.0" and man["min_swale"] == "0.5.0"

    @check("TTS tab uses Swale's cards: Reset layout, 5 movable / resizable cards, labels above controls, "
           "layout remembered and reset")
    def _():
        from PySide6.QtWidgets import QComboBox
        from swale.ui.cards import Card, CardArea, Field, TabHeader
        assert isinstance(w.header, TabHeader) and w.header.btn_reset.text() == "Reset layout"
        assert isinstance(w.area, CardArea) and w.area.key == "tts" and w.area in w.header.areas
        ids = [c.card_id for c, _w, _o in w.area.cards]
        assert ids == ["tts-script", "tts-voice", "tts-pron", "tts-ambience", "tts-output"], ids
        assert all(isinstance(c, Card) and c.handle.isVisibleTo(c) for c, _w, _o in w.area.cards)
        assert w.cards_by_id["tts-script"].grow
        fields = {f.label.text(): f for f in w.findChildren(Field)}
        for name in ("Preset", "Voices", "Speed", "Paragraph pause", "Fade in / out", "Save as", "Folder",
                     "File name"):
            assert name in fields, (name, sorted(fields))
        f = fields["Save as"]
        assert f.control is not None and isinstance(w.fmt, QComboBox)
        lg = f.label.mapTo(w, f.label.rect().bottomLeft())
        cg = w.fmt.mapTo(w, w.fmt.rect().topLeft())
        assert cg.y() >= lg.y() - 1, (lg, cg)
        # every control still lives in exactly one card
        for x in (w.script, w.preset, w.voice_count, w.solo_box, w.speed, w.pron, w.btn_add_layer, w.fade_in,
                  w.fmt, w.out_dir, w.out_name, w.btn_make, w.btn_play, w.btn_open, *w.voice_rows, *w.layer_rows):
            p = x.parentWidget()
            while p is not None and not isinstance(p, Card):
                p = p.parentWidget()
            assert p is not None, x
        # move a card, remembered in the settings; Reset layout puts it back
        w.area.move_card("tts-output", 0, 0)
        app.processEvents()
        before = dict(tset.get("card_layouts") or {})
        assert before.get("tts"), before
        w.header.reset()
        app.processEvents()
        assert "tts" not in (tset.get("card_layouts") or {}), tset.get("card_layouts")
        return f"cards {ids}; move saved under card_layouts['tts'], Reset layout clears it"

    @check("TTS add-on on Swale 0.5.x (no swale.ui.cards): the earlier forms, same controls, still works")
    def _():
        from PySide6.QtWidgets import QFormLayout
        from swale.ui.widgets import Collapsible
        saved = sys.modules.get("swale.ui.cards")
        sys.modules["swale.ui.cards"] = None          # import fails like on Swale 0.5.x
        try:
            lw = TTSWidget(AddonContext(settings=Settings(TMP / "legacy.json")))
        finally:
            if saved is not None:
                sys.modules["swale.ui.cards"] = saved
            else:
                sys.modules.pop("swale.ui.cards", None)
        lw.resize(1000, 1400)
        lw.show()
        app.processEvents()
        assert lw.area is None and isinstance(lw.pron_section, Collapsible)
        assert len(lw.findChildren(QFormLayout)) >= 3
        assert lw.layer_rows and lw.voice_rows[0].isVisibleTo(lw)
        lw.script.setPlainText("Hello there.")
        assert lw.chars.text() == "12 characters"
        lw.voice_count.setCurrentIndex(lw.voice_count.findData(2))
        app.processEvents()
        assert lw.solo_box.isVisibleTo(lw)
        lw.shutdown() if hasattr(lw, "shutdown") else None
        lw.close()
        return "forms layout builds and wires up"

    @check("Voice 2 defaults to af_bella; solo Preview 1-4 sit beside the mix Preview, only with 2+ voices")
    def _():
        assert wmod.ROW_DEFAULT_VOICES[1] == "af_bella"
        w.voice_count.setCurrentIndex(w.voice_count.findData(2))
        assert w.voice_rows[1].voice() == "af_bella", w.voice_rows[1].voice()
        w.voice_count.setCurrentIndex(w.voice_count.findData(1))
        assert not w.solo_box.isVisibleTo(w)
        order = [w.voice_count, w.btn_preview, w.solo_box]
        lay = w.solo_box.parentWidget().layout() if False else None
        xs = [x.mapTo(w, x.rect().topLeft()).x() for x in (w.voice_count, w.btn_preview)]
        w.voice_count.setCurrentIndex(w.voice_count.findData(4))
        app.processEvents()
        assert w.solo_box.isVisibleTo(w) and len(w.solo_btns) == 4
        assert [b.text() for b in w.solo_btns] == ["▶ 1", "▶ 2", "▶ 3", "▶ 4"]
        px = w.btn_preview.mapTo(w, w.btn_preview.rect().topLeft())
        sx = w.solo_box.mapTo(w, w.solo_box.rect().topLeft())
        assert xs[0] < xs[1] < sx.x() and abs(px.y() - sx.y()) < 40, (xs, px, sx)
        w.voice_count.setCurrentIndex(w.voice_count.findData(3))
        w.voice_count.setCurrentIndex(w.voice_count.findData(1))
        return "af_bella + solo group right after Preview"

    @check("solo voice Preview speaks just that slot (speed kept); layer Preview renders just that layer")
    def _():
        w.voice_count.setCurrentIndex(w.voice_count.findData(3))
        w.set_voice_mix([("af_heart", 5), ("bf_emma", 3), ("am_adam", 2)])
        w.speed.setValue(120)
        seen = []
        played = []
        orig_render, orig_cmd = wmod.engine.render, w._preview_command
        orig_layer = wmod.engine.render_layer_preview

        def fake_render(job, progress=None, cancel=None, engine=None):
            seen.append(job)
            Path(job.out_path).write_bytes(b"x")
            return Path(job.out_path)

        def fake_layer(layer, out, seconds=10.0):
            seen.append(layer)
            Path(out).write_bytes(b"x")
            return Path(out)
        wmod.engine.render, wmod.engine.render_layer_preview = fake_render, fake_layer
        w._preview_command = lambda p: ["sleep", "0.5"]
        try:
            w.solo_btns[1].click()
            assert pump(app, 10, until=lambda: w.preview_playing)
            job = seen[-1]
            assert job.preset.mix() == [("bf_emma", 1.0)] and abs(job.preset.speed - 1.2) < 1e-6, job.preset.mix()
            assert w.solo_btns[1].text() == "■ 2" and w.solo_btns[0].text() == "▶ 1"
            assert w.btn_preview.text() == wmod.PREVIEW_IDLE
            w.solo_btns[1].click()                     # same button again stops it
            assert not w.preview_playing and w.solo_btns[1].text() == "▶ 2"
            w.btn_preview.click()
            assert pump(app, 10, until=lambda: w.preview_playing)
            assert len(seen[-1].preset.mix()) == 3
            w.stop_preview()
            r = w.layer_rows[0]
            w.set_layers([engine.Ambience(source="builtin", kind="rain", on=True, volume_db=-12)])
            r.btn_preview.click()
            assert pump(app, 10, until=lambda: w.preview_playing)
            assert seen[-1].kind == "rain" and seen[-1].volume_db == -12 and r.btn_preview.text() == "■"
            w.stop_preview()
            w.set_layers([engine.Ambience(source="builtin", kind="rain", on=False)])
            n = len(seen)
            r.btn_preview.click()
            app.processEvents()
            assert len(seen) == n and not r.btn_preview.isEnabled()      # None layer: nothing to preview
        finally:
            wmod.engine.render, wmod.engine.render_layer_preview = orig_render, orig_layer
            w._preview_command = orig_cmd
            w.stop_preview()
        return "voice slot 2 + mix + layer previews OK"

    @check("layers UI: row 1 can be None but not removed; + Add layer; unlimited; remove; renumber")
    def _():
        w.set_layers([engine.Ambience(source="builtin", kind="pink", on=True)])
        assert len(w.layer_rows) == 1 and not w.layer_rows[0].btn_remove.isVisibleTo(w)
        assert w.btn_add_layer.text() == "+ Add layer"
        r1 = w.layer_rows[0]
        r1.sound.setCurrentIndex(r1.sound.findData("none"))
        assert not r1.layer().on and w.active_layers() == []
        assert not w.remove_layer(r1) and len(w.layer_rows) == 1
        for _i in range(11):
            w.btn_add_layer.click()
        assert len(w.layer_rows) == 12
        app.processEvents()
        assert all(r.btn_remove.isVisibleTo(w) for r in w.layer_rows[1:])
        assert [r.label.text() for r in w.layer_rows[:3]] == ["Layer 1", "Layer 2", "Layer 3"]
        for attr in ("sound", "vol", "btn_preview", "btn_remove"):
            assert getattr(w.layer_rows[1], attr)
        w.layer_rows[1].btn_remove.click()
        assert len(w.layer_rows) == 11 and w.layer_rows[1].label.text() == "Layer 2"
        w.set_layers([engine.Ambience(source="builtin", kind="rain", on=True)])
        assert len(w.layer_rows) == 1
        return "1 -> 12 -> 11 -> 1"

    @check("Match isochronic to binaural: follows the binaural layer in the UI and in the engine")
    def _():
        w.set_layers([engine.Ambience(source="builtin", kind="isochronic", on=True, carrier=300, beat=9, match=True)])
        r1 = w.layer_rows[0]
        assert r1.match.isVisibleTo(w) and not r1.match.isEnabled()      # no binaural layer yet
        b = w.add_layer(engine.Ambience(source="builtin", kind="binaural", on=True, carrier=180, beat=4.5))
        assert r1.match.isEnabled() and (r1.carrier.value(), r1.beat.value()) == (180, 4.5)
        assert not r1.carrier.isEnabled() and not r1.beat.isEnabled()
        lay = w.active_layers()
        assert [(l.kind, l.carrier, l.beat) for l in lay] == [("isochronic", 180, 4.5), ("binaural", 180, 4.5)]
        b.carrier.setValue(220)
        b.beat.setValue(7)
        assert (r1.carrier.value(), r1.beat.value()) == (220, 7)
        r1.match.setChecked(False)
        assert r1.carrier.isEnabled() and (r1.carrier.value(), r1.beat.value()) == (300, 9)
        assert w.active_layers()[0].carrier == 300
        r1.match.setChecked(True)
        w.remove_layer(b)
        assert not r1.match.isEnabled() and (r1.carrier.value(), r1.beat.value()) == (300, 9)
        # engine side (preset applied without the UI)
        ls = engine.resolve_layers([engine.Ambience(source="builtin", kind="isochronic", match=True, carrier=1, beat=2),
                                    engine.Ambience(source="builtin", kind="binaural", carrier=150, beat=5)])
        assert (ls[0].carrier, ls[0].beat) == (150, 5)
        ls = engine.resolve_layers([engine.Ambience(source="builtin", kind="isochronic", match=True, carrier=1, beat=2)])
        assert (ls[0].carrier, ls[0].beat) == (1, 2)
        return "synced + unsynced + no-binaural fallback"

    @check("presets: layers saved + restored; older presets and 0.3 settings still load")
    def _():
        w.set_layers([engine.Ambience(source="builtin", kind="binaural", on=True, carrier=210, beat=5.5, volume_db=-20),
                      engine.Ambience(source="builtin", kind="rain", on=True, volume_db=-30),
                      engine.Ambience(source="builtin", kind="isochronic", on=True, match=True)])
        w.save_preset("Layered")
        data = json.loads(engine.presets_path().read_text())["Layered"]
        assert len(data["layers"]) == 3 and data["ambience"]["kind"] == "binaural"   # layer 1 kept for 0.3
        w.set_layers([engine.Ambience(source="builtin", kind="pink", on=False)])
        w.presets = engine.load_presets()
        w.apply_preset("Layered")
        got = w.ambience_layers()
        assert [l.kind for l in got] == ["binaural", "rain", "isochronic"] and got[2].match
        assert got[0].carrier == 210 and got[1].volume_db == -30
        # a 0.3 preset: just "ambience"
        engine.presets_path().write_text(json.dumps({"Old": {
            "voice": "af_heart", "voice2": "", "blend": 0.5, "speed": 1.0, "paragraph_pause": 1.0,
            "ambience": {"on": True, "source": "builtin", "kind": "drone", "volume_db": -15, "fade_in": 1,
                         "fade_out": 2, "carrier": 200, "beat": 6, "path": ""}},
            "NoAmb": {"voice": "af_heart", "speed": 1.0}}))
        w.presets = engine.load_presets()
        w._refresh_presets()
        w.apply_preset("Old")
        ls = w.ambience_layers()
        assert len(ls) == 1 and ls[0].kind == "drone" and ls[0].on and ls[0].volume_db == -15
        assert (w.fade_in.value(), w.fade_out.value()) == (1, 2)
        # 0.3 settings keys (single ambience)
        s2 = Settings(TMP / "old03.json")
        s2.set("tts_amb_on", True)
        s2.set("tts_amb_source", "builtin")
        s2.set("tts_amb_kind", "binaural")
        s2.set("tts_amb_db", -21)
        w2 = TTSWidget(AddonContext(settings=s2))
        l2 = w2.ambience_layers()
        assert len(l2) == 1 and l2[0].kind == "binaural" and l2[0].on and l2[0].volume_db == -21, l2
        # layers survive a settings round trip
        w.set_layers([engine.Ambience(kind="rain"), engine.Ambience(kind="drone", volume_db=-27)])
        w.store_settings()
        w3 = TTSWidget(AddonContext(settings=tset))
        assert [l.kind for l in w3.ambience_layers()] == ["rain", "drone"] and w3.layer_rows[1].layer().volume_db == -27
        engine.presets_path().unlink()
        return "round-trips + 0.3 compat"

    @check("render: every layer is mixed (3 layers: binaural + isochronic matched + rain) with real ffmpeg")
    def _():
        out = TMP / "multi" / "m.mp3"
        layers = [engine.Ambience(source="builtin", kind="binaural", on=True, carrier=200, beat=6, volume_db=-6,
                                  fade_in=0.2, fade_out=0.2),
                  engine.Ambience(source="builtin", kind="isochronic", on=True, carrier=500, beat=3, match=True,
                                  volume_db=-30, fade_in=0.2, fade_out=0.2),
                  engine.Ambience(source="builtin", kind="rain", on=True, volume_db=-40, fade_in=0.2, fade_out=0.2)]
        job = engine.TTSJob("One. Two. Three. Four.", str(out), layers=layers)
        engine.render(job, engine=FakeEngine())
        x = pcm_stereo(out)
        mid = x[len(x) // 2 - 24000: len(x) // 2 + 24000]
        pl, pr = peaks_hz(mid[:, 0], 1)[0], peaks_hz(mid[:, 1], 1)[0]
        assert abs(pl - 200) < 2 and abs(pr - 206) < 2, (pl, pr)
        # the matched isochronic layer uses carrier 200 (not 500): energy near 200Hz, none near 500Hz
        import numpy as np
        spec = np.abs(np.fft.rfft(mid[:, 0] * np.hanning(len(mid))))
        f = np.fft.rfftfreq(len(mid), 1 / 48000)
        near = lambda hz: spec[(f > hz - 3) & (f < hz + 3)].max()  # noqa: E731
        assert near(500) < near(200) * 0.01, (near(500), near(200))
        # a layer set to None / an empty file layer adds nothing
        solo = TMP / "multi" / "solo.flac"
        engine.render(engine.TTSJob("One. Two.", str(solo), fmt="flac", layers=[
            engine.Ambience(source="builtin", kind="rain", on=False), engine.Ambience(source="file", path="", on=True)]),
            engine=FakeEngine())
        y = pcm_stereo(solo)
        assert abs(y).max() < 1e-4
        # single-ambience jobs from 0.3 code still work
        old = TMP / "multi" / "old.wav"
        engine.render(engine.TTSJob("One.", str(old), fmt="wav", ambience=engine.Ambience(source="builtin", kind="drone", volume_db=-10)),
                      engine=FakeEngine())
        assert abs(pcm_stereo(old)).max() > 0.01
        # layer preview is a ~10s WAV at the layer's volume
        pv = engine.render_layer_preview(engine.Ambience(source="builtin", kind="pink", volume_db=-12), str(TMP / "multi/pv.wav"))
        d = float(probe(pv)["format"]["duration"])
        assert 9.5 < d < 10.5, d
        try:
            engine.render_layer_preview(engine.Ambience(source="builtin", kind="pink", on=False), str(TMP / "multi/no.wav"))
            raise AssertionError("should refuse an empty layer")
        except ValueError:
            pass
        return "multi-layer mix, matched carrier, empty layers ignored, 10s layer preview"

    @check("export format picker: every shared format, hint line, preset-less job uses the chosen format")
    def _():
        from swale.core import audio
        keys = [w.fmt.itemData(i) for i in range(w.fmt.count()) if w.fmt.itemData(i)]
        assert set(audio.FORMATS) <= set(keys), set(audio.FORMATS) - set(keys)
        assert w.fmt.currentData() == audio.DEFAULT_FORMAT
        w._select(w.fmt, "opus_192")
        assert "opus" in w.fmt_hint.text().lower() and "lossy" in w.fmt_hint.text()
        w._select(w.fmt, "flac")
        assert "lossless" in w.fmt_hint.text()
        w.script.setPlainText("One. Two.")
        w.out_dir.set_path(str(TMP / "fmt"))
        w.out_name.setText("pick")
        w.set_layers([engine.Ambience(kind="rain", on=False)])
        assert w.make_job().out_path.endswith("pick.flac") and w.make_job().fmt == "flac"
        w._select(w.fmt, "alac")
        assert w.make_job().out_path.endswith("pick.m4a")
        w.store_settings()
        assert TTSWidget(AddonContext(settings=tset)).fmt.currentData() == "alac"
        out = TMP / "fmt" / "x.ogg"
        engine.render(engine.TTSJob("One.", str(out), fmt="vorbis_192"), engine=FakeEngine())
        assert probe(out)["streams"][0]["codec_name"] == "vorbis"
        return "picker + extensions + persistence"

    @check("Notes tab text covers the 0.4 TTS features (and the 0.3 phrases)")
    def _():
        t = notes.NOTES_HTML
        for s in ("Add layer", "Preview", "Match isochronic to binaural", "export format", "af_bella",
                  "Built-in ambience / tone", "Binaural beats", "Isochronic tones", "Pink noise"):
            assert s.lower() in t.lower(), s

    print(f"TTS add-on {man['version']} tests (Python {sys.version.split()[0]})")
    ok = sum(1 for _n, p, _i in results if p)
    print(f"{ok}/{len(results)} passed", flush=True)
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    sys.exit(main())
