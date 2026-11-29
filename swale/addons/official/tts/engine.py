"""TTS & Ambience engine: script parsing, Kokoro ONNX synthesis, ffmpeg mixing.

Everything except `KokoroEngine` is plain Python so it can be tested without
the (large) model files.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from swale.core.audio import CHANNELS, DEFAULT_FORMAT, SAMPLE_RATE, ffmpeg_audio_args, format_ext
from swale.paths import config_dir
from swale.platform.base import popen_flags

from . import models
from .voices import DEFAULT_VOICE, lang_for_voice

KOKORO_RATE = 24000
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
MAX_CHUNK_CHARS = 350

PAUSE_RE = re.compile(r"\[\s*pause\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds)?\s*\]", re.I)


def model_dir() -> Path:
    """Folder the model is loaded from (a reused existing copy, or Swale's own)."""
    return models.active_dir()


def model_path() -> Path:
    return models.model_path()


def voices_path() -> Path:
    return models.voices_path()


# ---- script parsing -----------------------------------------------------------
def split_sentences(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?…;:])\s+", text)
    out: list[str] = []
    cur = ""
    for p in parts:
        while len(p) > max_chars:  # very long sentence: break at a comma or space
            cut = max(p.rfind(", ", 0, max_chars), p.rfind(" ", 0, max_chars))
            cut = cut if cut > 0 else max_chars
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
        if cur and len(cur) + 1 + len(p) > max_chars:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        out.append(cur)
    return [s for s in out if s]


def parse_script(text: str, paragraph_pause: float = 0.8) -> list[tuple[str, object]]:
    """-> [("text", "sentence…"), ("pause", 1.5), …]

    * `[pause 2]`, `[pause 1.5s]` insert silence.
    * A blank line between paragraphs inserts `paragraph_pause` seconds.
    """
    segs: list[tuple[str, object]] = []
    paragraphs = [p for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if p.strip()]
    for pi, para in enumerate(paragraphs):
        if pi > 0 and paragraph_pause > 0:
            segs.append(("pause", float(paragraph_pause)))
        pos = 0
        for m in PAUSE_RE.finditer(para):
            for s in split_sentences(para[pos:m.start()]):
                segs.append(("text", s))
            segs.append(("pause", float(m.group(1))))
            pos = m.end()
        for s in split_sentences(para[pos:]):
            segs.append(("text", s))
    # merge consecutive pauses
    merged: list[tuple[str, object]] = []
    for kind, val in segs:
        if kind == "pause" and merged and merged[-1][0] == "pause":
            merged[-1] = ("pause", float(merged[-1][1]) + float(val))  # type: ignore[arg-type]
        else:
            merged.append((kind, val))
    return merged


def script_text_chars(segs) -> int:
    return sum(len(v) for k, v in segs if k == "text")


# ---- pronunciations & presets -------------------------------------------------
def pronunciations_path() -> Path:
    return config_dir() / "tts_pronunciations.json"


def presets_path() -> Path:
    return config_dir() / "tts_presets.json"


def load_pronunciations(path: Path | None = None) -> list[tuple[str, str]]:
    try:
        data = json.loads((path or pronunciations_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for row in data if isinstance(data, list) else []:
        if isinstance(row, (list, tuple)) and len(row) == 2 and str(row[0]).strip():
            out.append((str(row[0]).strip(), str(row[1])))
        elif isinstance(row, dict) and str(row.get("word", "")).strip():
            out.append((str(row["word"]).strip(), str(row.get("spoken", ""))))
    return out


def save_pronunciations(rows: list[tuple[str, str]], path: Path | None = None) -> None:
    clean = [[w.strip(), s] for w, s in rows if w.strip()]
    (path or pronunciations_path()).write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")


def _word_pattern(word: str) -> str:
    """Whole-word pattern: never matches inside a longer word (e.g. "cat" in "concatenate")."""
    return r"(?<!\w)" + re.escape(word) + r"(?!\w)"


def apply_pronunciations_count(text: str, rows: list[tuple[str, str]]) -> tuple[str, int]:
    """Apply pronunciation rules and return (new_text, number_of_replacements).

    * whole-word only, case-insensitive
    * one pass over the text, so a replacement is never replaced again by another rule
    * longer entries win ("New York" before "New"); for duplicate words the last row wins
    * everything else (newlines, spacing, punctuation, [pause] tags) is left untouched
    """
    table: dict[str, str] = {}
    for word, spoken in rows:
        word = (word or "").strip()
        if word:
            table[word.casefold()] = "" if spoken is None else str(spoken)
    if not table or not text:
        return text, 0
    words = sorted(table, key=len, reverse=True)
    rx = re.compile("|".join(_word_pattern(w) for w in words), re.I)
    count = 0

    def repl(m: re.Match) -> str:
        nonlocal count
        spoken = table.get(m.group(0).casefold())
        if spoken is None:            # case-folding edge cases (e.g. "ß"): keep the original
            return m.group(0)
        count += 1
        return spoken
    return rx.sub(repl, text), count


def apply_pronunciations(text: str, rows: list[tuple[str, str]]) -> str:
    return apply_pronunciations_count(text, rows)[0]


def cleaned_txt_name(loaded_path: str | Path | None = None) -> str:
    """Default file name for an exported cleaned script."""
    return f"{Path(loaded_path).stem}_tts.txt" if loaded_path else "cleaned_tts.txt"


def export_cleaned_txt(text: str, rows: list[tuple[str, str]], path: str | Path) -> int:
    """Apply the pronunciation rules to `text`, write it to `path` as UTF-8 .txt,
    and return how many replacements were made. Newlines are written as-is."""
    cleaned, n = apply_pronunciations_count(text, rows)
    p = Path(path)
    if not p.suffix:
        p = p.with_suffix(".txt")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(cleaned)
    return n


MAX_VOICES = 4


def normalize_mix(voices) -> list[tuple[str, float]]:
    """[(voice, weight), …] -> same voices with weights that sum to 1 (max 4, blanks dropped)."""
    rows = []
    for v in voices or []:
        if isinstance(v, (list, tuple)) and v and v[0]:
            w = float(v[1]) if len(v) > 1 and v[1] is not None else 1.0
            rows.append((str(v[0]), max(0.0, w)))
        elif isinstance(v, str) and v:
            rows.append((v, 1.0))
    rows = rows[:MAX_VOICES]
    total = sum(w for _, w in rows)
    if not rows:
        return [(DEFAULT_VOICE, 1.0)]
    if total <= 0:
        return [(v, 1.0 / len(rows)) for v, _ in rows]
    return [(v, w / total) for v, w in rows]


def percent_labels(weights: list[float]) -> list[int]:
    """Whole-number percentages that always add up to exactly 100."""
    total = sum(max(0.0, w) for w in weights)
    if not weights:
        return []
    if total <= 0:
        weights, total = [1.0] * len(weights), float(len(weights))
    raw = [max(0.0, w) / total * 100 for w in weights]
    out = [int(r) for r in raw]
    for i in sorted(range(len(raw)), key=lambda i: raw[i] - out[i], reverse=True)[:100 - sum(out)]:
        out[i] += 1
    return out


@dataclass
class VoicePreset:
    voice: str = DEFAULT_VOICE
    voice2: str = ""
    blend: float = 0.5          # share of voice 1 when voice2 is set (0..1) - kept for old presets
    speed: float = 1.0
    paragraph_pause: float = 0.8
    voices: list = field(default_factory=list)   # [[voice, weight], …] up to 4 (new in 0.3)
    ambience: dict | None = None                 # first ambience layer (kept so older Swale versions can read it)
    layers: list = field(default_factory=list)   # all ambience layers, [dict, ...] (new in 0.4)

    def mix(self) -> list[tuple[str, float]]:
        """Active voices with normalized weights (works for 1-, 2- and 4-voice presets)."""
        if self.voices:
            return normalize_mix(self.voices)
        if self.voice2 and self.voice2 != self.voice:
            b = min(1.0, max(0.0, float(self.blend)))
            return normalize_mix([(self.voice, b), (self.voice2, 1.0 - b)])
        return [(self.voice or DEFAULT_VOICE, 1.0)]

    def ambience_layers(self) -> "list[Ambience]":
        """Every saved ambience layer (inactive ones included). Presets from before 0.4 have
        a single ambience dict; it becomes layer 1."""
        out = []
        for d in self.layers or []:
            a = Ambience.from_dict(d)
            if a:
                out.append(a)
        if not out and self.ambience:
            a = Ambience.from_dict(self.ambience)
            if a:
                a.on = bool(self.ambience.get("on", True))
                out.append(a)
        return out

    @classmethod
    def from_mix(cls, mix, speed: float = 1.0, paragraph_pause: float = 0.8,
                 ambience: dict | None = None, layers: "list | None" = None) -> "VoicePreset":
        rows = normalize_mix(mix)
        if layers:
            layers = [l.to_dict() if hasattr(l, "to_dict") else dict(l) for l in layers]
            if ambience is None:
                ambience = dict(layers[0])
        v1 = rows[0][0]
        v2 = rows[1][0] if len(rows) > 1 else ""
        blend = rows[0][1] / (rows[0][1] + rows[1][1]) if len(rows) > 1 and rows[0][1] + rows[1][1] > 0 else 0.5
        return cls(voice=v1, voice2=v2, blend=round(blend, 4), speed=speed, paragraph_pause=paragraph_pause,
                   voices=[[v, round(w, 4)] for v, w in rows], ambience=ambience, layers=layers or [])


def load_presets(path: Path | None = None) -> dict[str, VoicePreset]:
    try:
        data = json.loads((path or presets_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    fields_ = set(VoicePreset.__dataclass_fields__)
    for name, d in (data.items() if isinstance(data, dict) else []):
        if isinstance(d, dict):
            p = VoicePreset(**{k: v for k, v in d.items() if k in fields_})
            p.voices = [[v, w] for v, w in normalize_mix(p.voices)] if p.voices else []
            if not isinstance(p.ambience, dict):
                p.ambience = None
            p.layers = [l for l in (p.layers if isinstance(p.layers, list) else []) if isinstance(l, dict)]
            out[str(name)] = p
    return out


def save_presets(presets: dict[str, VoicePreset], path: Path | None = None) -> None:
    data = {}
    for k, v in presets.items():
        d = asdict(v)
        if not d.get("ambience"):
            d.pop("ambience", None)
        if not d.get("layers"):
            d.pop("layers", None)
        data[k] = d
    (path or presets_path()).write_text(json.dumps(data, indent=2), encoding="utf-8")


# ---- mixing --------------------------------------------------------------------
@dataclass
class Ambience:
    """One ambience layer. A mix can have any number of them."""
    path: str = ""               # custom audio file (source == "file")
    volume_db: float = -18.0
    fade_in: float = 3.0
    fade_out: float = 4.0
    source: str = "file"         # file | builtin
    kind: str = "pink"           # built-in bed, see beds.BEDS
    carrier: float = 200.0       # Hz, binaural / isochronic
    beat: float = 6.0            # Hz, binaural beat or isochronic pulse
    on: bool = True              # False = the layer's sound is "None"
    match: bool = False          # isochronic only: copy carrier + pulse from the first binaural layer

    @property
    def is_builtin(self) -> bool:
        return self.source == "builtin"

    @property
    def active(self) -> bool:
        return bool(self.on and (self.is_builtin or self.path))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Ambience | None":
        if not isinstance(d, dict):
            return None
        f = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in f})


def resolve_layers(layers) -> list[Ambience]:
    """Active layers only, with 'Match isochronic to binaural' applied: a matched isochronic
    layer takes its carrier + pulse from the first active binaural layer."""
    if layers is None:
        return []
    if isinstance(layers, Ambience):
        layers = [layers]
    act = [l for l in layers if l and l.active]
    binaural = next((l for l in act if l.is_builtin and l.kind == "binaural"), None)
    out = []
    for l in act:
        if binaural and l.is_builtin and l.kind == "isochronic" and l.match:
            l = Ambience(**{**asdict(l), "carrier": binaural.carrier, "beat": binaural.beat})
        out.append(l)
    return out


def build_mix_command(voice_wav: str, out: str, duration: float, fmt: str = DEFAULT_FORMAT,
                      ambience: "Ambience | list[Ambience] | None" = None, rate: int = SAMPLE_RATE,
                      channels: int = CHANNELS) -> list[str]:
    """ffmpeg command: voice (+ any number of looped ambience layers with fades) -> output format.
    Layers must already be files (built-in beds are rendered first)."""
    layers = [l for l in (ambience if isinstance(ambience, list) else [ambience]) if l and l.path]
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", voice_wav]
    if layers:
        parts = [f"[0:a]aformat=sample_rates={rate}:channel_layouts=stereo[v]"]
        for i, a in enumerate(layers, 1):
            fi = max(0.0, min(a.fade_in, duration / 2))
            fo = max(0.0, min(a.fade_out, duration / 2))
            chain = [f"volume={a.volume_db:.2f}dB", f"aformat=sample_rates={rate}:channel_layouts=stereo"]
            if fi > 0:
                chain.append(f"afade=t=in:st=0:d={fi:.2f}")
            if fo > 0:
                chain.append(f"afade=t=out:st={max(0.0, duration - fo):.2f}:d={fo:.2f}")
            cmd += ["-stream_loop", "-1", "-i", a.path]
            parts.append(f"[{i}:a]{','.join(chain)}[b{i}]")
        ins = "[v]" + "".join(f"[b{i}]" for i in range(1, len(layers) + 1))
        parts.append(f"{ins}amix=inputs={len(layers) + 1}:duration=first:dropout_transition=0:normalize=0[m]")
        cmd += ["-filter_complex", ";".join(parts), "-map", "[m]", "-t", f"{duration:.3f}"]
    cmd += [*ffmpeg_audio_args(fmt, rate, channels), out]
    return cmd


def layer_file(layer: Ambience, td: str, n: int) -> Ambience:
    """A layer that points at an audio file (built-in beds are synthesized into td)."""
    if not layer.is_builtin:
        return layer
    from . import beds
    bed = str(Path(td) / f"bed{n}.wav")
    beds.write_bed(bed, layer.kind, carrier=layer.carrier, beat=layer.beat)
    return Ambience(bed, layer.volume_db, layer.fade_in, layer.fade_out)


def render_layer_preview(layer: Ambience, out_path: str, seconds: float = 10.0) -> Path:
    """A short solo sample of one ambience layer (at its own volume), as a WAV."""
    layers = resolve_layers([layer])
    if not layers:
        raise ValueError("This layer has no sound (choose a sound or a file first).")
    out = Path(out_path)
    with tempfile.TemporaryDirectory(prefix="swale-layer-") as td:
        src = layer_file(layers[0], td, 0)
        fade = min(0.5, seconds / 4)
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1", "-i", src.path,
               "-t", f"{seconds:.2f}", "-af",
               f"volume={layers[0].volume_db:.2f}dB,aformat=sample_rates=48000:channel_layouts=stereo,"
               f"afade=t=in:st=0:d={fade:.2f},afade=t=out:st={seconds - fade:.2f}:d={fade:.2f}", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True, **popen_flags())
        if r.returncode != 0:
            raise RuntimeError((r.stderr or "ffmpeg failed").strip().splitlines()[-1])
    return out


# ---- synthesis -----------------------------------------------------------------
def process_memory() -> int:
    """Resident memory of this process in bytes (0 if unknown)."""
    try:
        if sys.platform == "win32":  # pragma: no cover - Windows only
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            c = PMC()
            c.cb = ctypes.sizeof(PMC)
            k32 = ctypes.WinDLL("kernel32")
            psapi = ctypes.WinDLL("psapi")
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return int(c.WorkingSetSize)
            return 0
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError, IndexError):
        return 0


def human_bytes(n: int) -> str:
    if n >= 950e6:
        return f"{n / 1e9:.1f} GB"
    return f"{max(1, round(n / 1e6))} MB"


class KokoroEngine:
    """Thin, cached wrapper around kokoro_onnx.Kokoro.

    The TTS tab's single "Start TTS engine (Kokoro)" / "Stop TTS engine (Kokoro)" button
    loads it into memory and unloads it again (``get`` / ``unload``). Make audio and the
    previews start it when it isn't running yet; closing Swale always unloads it."""

    _lock = threading.Lock()
    _instance = None
    memory = 0                         # bytes the loaded model added to Swale's memory (approx.)

    def __init__(self):
        from kokoro_onnx import Kokoro  # imported lazily: only once the add-on is installed
        self.k = Kokoro(str(model_path()), str(voices_path()))

    @classmethod
    def get(cls) -> "KokoroEngine":
        with cls._lock:
            if cls._instance is None:
                before = process_memory()
                cls._instance = cls()
                cls.memory = max(0, process_memory() - before)
            return cls._instance

    @classmethod
    def loaded(cls) -> bool:
        return cls._instance is not None

    @classmethod
    def unload(cls) -> bool:
        """Stop the engine: drop the model and give the memory back. True if it was running."""
        with cls._lock:
            was = cls._instance is not None
            cls._instance = None
            cls.memory = 0
        if was:
            import gc
            gc.collect()
        return was

    @classmethod
    def status_text(cls) -> str:
        if not cls.loaded():
            return "Stopped"
        return f"Running · using {human_bytes(cls.memory)}" if cls.memory else "Running"

    def voices(self) -> list[str]:
        try:
            return sorted(self.k.get_voices())
        except Exception:  # noqa: BLE001
            from .voices import VOICES
            return list(VOICES)

    @classmethod
    def reset(cls) -> None:
        """Forget the loaded model (e.g. after the model folder changed)."""
        cls.unload()

    def style_mix(self, mix: list[tuple[str, float]]):
        """Weighted blend of up to 4 voices (a plain voice name when there's just one)."""
        mix = normalize_mix(mix)
        if len(mix) == 1 or max(w for _, w in mix) >= 0.999:
            return max(mix, key=lambda r: r[1])[0]
        out = None
        for v, w in mix:
            st = self.k.get_voice_style(v) * float(w)
            out = st if out is None else out + st
        return out

    def style(self, voice: str, voice2: str = "", blend: float = 1.0):
        if not voice2 or voice2 == voice or blend >= 0.999:
            return voice
        a = self.k.get_voice_style(voice)
        b = self.k.get_voice_style(voice2)
        return a * float(blend) + b * (1.0 - float(blend))

    def synth(self, text: str, style, speed: float, lang: str):
        samples, sr = self.k.create(text, voice=style, speed=float(speed), lang=lang)
        return samples, sr


@dataclass
class TTSJob:
    text: str
    out_path: str
    preset: VoicePreset = field(default_factory=VoicePreset)
    fmt: str = DEFAULT_FORMAT
    ambience: Ambience | None = None             # one layer (as in 0.3) ...
    pronunciations: list[tuple[str, str]] = field(default_factory=list)
    layers: list[Ambience] = field(default_factory=list)   # ... or any number of layers (0.4)

    def all_layers(self) -> list[Ambience]:
        return resolve_layers(list(self.layers) if self.layers else self.ambience)


class Cancelled(Exception):
    pass


def render(job: TTSJob, progress=None, cancel: threading.Event | None = None, engine=None) -> Path:
    """Synthesize the script and write the final file. progress(pct, text)."""
    import numpy as np
    import soundfile as sf

    cancel = cancel or threading.Event()
    progress = progress or (lambda *_: None)
    segs = parse_script(apply_pronunciations(job.text, job.pronunciations), job.preset.paragraph_pause)
    total = max(1, script_text_chars(segs))
    progress(1, "Loading voice model…")
    eng = engine or KokoroEngine.get()
    p = job.preset
    mix = p.mix()
    style = eng.style_mix(mix) if hasattr(eng, "style_mix") else eng.style(p.voice, p.voice2, p.blend)
    lang = lang_for_voice(max(mix, key=lambda r: r[1])[0])
    pieces = []
    done = 0
    sr = KOKORO_RATE
    for kind, val in segs:
        if cancel.is_set():
            raise Cancelled()
        if kind == "pause":
            pieces.append(np.zeros(int(sr * float(val)), dtype=np.float32))
            continue
        audio, sr = eng.synth(str(val), style, p.speed, lang)
        pieces.append(np.asarray(audio, dtype=np.float32))
        pieces.append(np.zeros(int(sr * 0.12), dtype=np.float32))  # tiny breath between sentences
        done += len(str(val))
        progress(2 + 88 * done / total, f"Speaking… {done}/{total} characters")
    if not pieces:
        raise ValueError("The script is empty.")
    audio = np.concatenate(pieces)
    duration = len(audio) / sr
    out = Path(job.out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="swale-tts-") as td:
        wav = str(Path(td) / "voice.wav")
        sf.write(wav, audio, sr, subtype="PCM_16")
        if cancel.is_set():
            raise Cancelled()
        layers = job.all_layers()
        files = []
        for n, layer in enumerate(layers):
            if layer.is_builtin:
                progress(91, "Making the background sound…" if len(layers) == 1 else
                         f"Making background sound {n + 1} of {len(layers)}…")
            files.append(layer_file(layer, td, n))
        progress(92, "Mixing & encoding…")
        cmd = build_mix_command(wav, str(out), duration, job.fmt, files)
        r = subprocess.run(cmd, capture_output=True, text=True, **popen_flags())
        if r.returncode != 0:
            raise RuntimeError((r.stderr or "ffmpeg failed").strip().splitlines()[-1])
    progress(100, "Done")
    return out


def default_out_name(text: str, fmt: str = DEFAULT_FORMAT) -> str:
    words = re.findall(r"[\w'-]+", PAUSE_RE.sub(" ", text))[:6]
    stem = "_".join(words)[:60] or "speech"
    return f"{stem}.{format_ext(fmt)}"
