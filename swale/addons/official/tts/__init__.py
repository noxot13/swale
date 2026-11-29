"""TTS & Ambience: offline text-to-speech (Kokoro ONNX) with an optional ambience bed."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from swale.addons.official.base import ModelFile, OfficialAddon

from . import engine, models


def _manifest_version() -> str:
    try:
        return json.loads((Path(__file__).with_name("addon.json")).read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "0"


class TTSAmbienceAddon(OfficialAddon):
    id = "tts"
    version = _manifest_version()
    name = "TTS & Ambience"
    icon = "audio-input-microphone"
    description = "Turn scripts into natural speech offline (Kokoro, 54 voices), with optional background ambience."
    size_text = "~335 MB"
    order = 50
    import_check = "kokoro_onnx"
    pip_groups = [
        (["onnxruntime>=1.20.1", "numpy>=2.0.2", "soundfile>=0.12", "phonemizer>=3.4.0",
          "espeakng-loader>=0.2.4"], ["--only-binary=onnxruntime,numpy"]),
        # kokoro-onnx itself is pure Python; its metadata caps Python < 3.14,
        # so install it without re-resolving deps and without the version cap.
        (["kokoro-onnx>=0.4.9"], ["--no-deps", "--ignore-requires-python"]),
    ]

    def model_files(self):
        d = models.active_dir()
        return [
            ModelFile(engine.MODEL_URL, d / models.MODEL_NAME, models.MODEL_BYTES, min_bytes=models.MODEL_MIN),
            ModelFile(engine.VOICES_URL, d / models.VOICES_NAME, models.VOICES_BYTES, min_bytes=models.VOICES_MIN),
        ]

    def models_installed(self) -> bool:
        if models.models_ready():
            return True
        # Runtime present but no model where we expect it: maybe a copy exists elsewhere.
        return self.runtime_installed() and models.adopt_existing() is not None

    def install(self, progress, log, cancel) -> None:
        # Reuse model files that are already on this computer before downloading anything.
        if not models.models_ready():
            progress(0.5, "Looking for existing Kokoro model files…")
            models.clear_cache()
            found = models.adopt_existing(log=log)
            if found:
                progress(1, f"Reusing model files in {found}")
        super().install(progress, log, cancel)
        engine.KokoroEngine.reset()

    def remove(self) -> None:
        """Remove the Python packages and Swale's own model copy - never a reused copy elsewhere."""
        self.deactivate()
        shutil.rmtree(self.runtime_dir, ignore_errors=True)
        for p in models.local_files():
            p.unlink(missing_ok=True)
        try:
            models.local_dir().rmdir()
        except OSError:
            pass
        models.set_configured_dir("")
        models.clear_cache()
        engine.KokoroEngine.reset()

    def selftest(self) -> str:
        """Speak a short test clip with the installed runtime + model (run after every add-on
        or Kokoro runtime update; a failure makes Swale roll the update back)."""
        import tempfile

        import numpy as np
        import soundfile as sf
        from kokoro_onnx import Kokoro
        from .voices import DEFAULT_VOICE, lang_for_voice
        k = Kokoro(str(engine.model_path()), str(engine.voices_path()))
        samples, sr = k.create("This is a short Swale test clip.", voice=DEFAULT_VOICE, speed=1.0,
                               lang=lang_for_voice(DEFAULT_VOICE))
        samples = np.asarray(samples, dtype="float32").reshape(-1)
        secs = len(samples) / float(sr or 1)
        if secs < 0.5 or float(np.abs(samples).max(initial=0.0)) < 0.01:
            raise RuntimeError(f"the test clip came out empty ({secs:.2f} s)")
        with tempfile.TemporaryDirectory(prefix="swale-tts-test-") as td:
            out = Path(td) / "test.wav"
            sf.write(str(out), samples, sr)
            if out.stat().st_size < 1000:
                raise RuntimeError("the test clip couldn't be written")
        return f"test clip OK ({secs:.1f} s)"

    def on_close(self) -> None:
        engine.KokoroEngine.unload()

    def create_widget(self, ctx):
        from .widget import TTSWidget
        self.activate()
        models.bind_settings(ctx.settings)
        if not models.models_ready():
            models.adopt_existing(log=getattr(ctx, "log", None))
        return TTSWidget(ctx)
