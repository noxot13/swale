"""Built-in background sounds, synthesized with numpy (no bundled audio files).

Each bed is a seamless loop (LOOP_SEC long): noise is shaped in the frequency domain, which is
naturally circular, and every tone frequency is snapped to a multiple of 1/LOOP_SEC Hz
(0.033 Hz steps - inaudible), so the loop point never clicks. The mixer loops it under the voice.
"""
from __future__ import annotations

import wave
from pathlib import Path

RATE = 48000
LOOP_SEC = 30
PEAK = 0.98

BEDS: dict[str, str] = {
    "pink": "Pink noise",
    "brown": "Brown noise",
    "rain": "Soft rain",
    "drone": "Warm drone",
    "binaural": "Binaural beats",
    "isochronic": "Isochronic tones",
}
TONE_KINDS = {"binaural", "isochronic"}
# kind -> (carrier Hz, beat/pulse Hz)
TONE_DEFAULTS = {"binaural": (200.0, 6.0), "isochronic": (200.0, 10.0)}
CARRIER_RANGE = (40.0, 1500.0)
BEAT_RANGE = (0.5, 40.0)
BANDS = [(4.0, "Delta"), (8.0, "Theta"), (13.0, "Alpha"), (30.0, "Beta"), (1e9, "Gamma")]


def band_name(hz: float) -> str:
    for top, name in BANDS:
        if hz < top:
            return name
    return "Gamma"


def snap(hz: float, loop_sec: float = LOOP_SEC) -> float:
    """Nearest frequency that fits a whole number of cycles in the loop."""
    return max(1, round(float(hz) * loop_sec)) / loop_sec


def _clamp(v: float, lo_hi: tuple[float, float]) -> float:
    return min(lo_hi[1], max(lo_hi[0], float(v)))


def _rms_normalize(x, target_db: float):
    import numpy as np
    rms = float(np.sqrt(np.mean(np.square(x)))) or 1.0
    x = x * (10 ** (target_db / 20) / rms)
    peak = float(np.max(np.abs(x))) or 1.0
    return x * (PEAK / peak) if peak > PEAK else x


def _shaped_noise(n: int, rate: int, exponent: float, rng, lo: float = 20.0, hi: float | None = None):
    """Noise with power ~ 1/f^exponent between lo and hi Hz (circular, so it loops cleanly)."""
    import numpy as np
    spec = rng.standard_normal(n // 2 + 1) + 1j * rng.standard_normal(n // 2 + 1)
    f = np.fft.rfftfreq(n, 1.0 / rate)
    gain = np.zeros_like(f)
    band = f >= lo
    if hi:
        band &= f <= hi
    gain[band] = 1.0 / np.power(f[band], exponent / 2.0)
    out = np.fft.irfft(spec * gain, n)
    return out / (np.max(np.abs(out)) or 1.0)


def synth(kind: str, carrier: float = 200.0, beat: float = 6.0, seconds: int = LOOP_SEC, rate: int = RATE,
          seed: int = 7):
    """-> float32 array, shape (frames, 2), values in [-1, 1]."""
    import numpy as np
    if kind not in BEDS:
        raise ValueError(f"Unknown built-in sound: {kind}")
    n = int(seconds * rate)
    t = np.arange(n, dtype=np.float64) / rate
    rng = np.random.default_rng(seed)
    if kind == "pink":
        left, right = (_shaped_noise(n, rate, 1.0, rng) for _ in range(2))
        st = np.stack([left, right], 1)
        st = _rms_normalize(st, -14)
    elif kind == "brown":
        left, right = (_shaped_noise(n, rate, 2.0, rng, lo=25.0) for _ in range(2))
        st = _rms_normalize(np.stack([left, right], 1), -14)
    elif kind == "rain":
        chans = []
        for _ in range(2):
            hiss = _shaped_noise(n, rate, 0.6, rng, lo=400.0, hi=9000.0)
            # slow, gentle swell (circular low-frequency noise -> loops cleanly)
            swell = _shaped_noise(n, rate, 2.0, rng, lo=0.05, hi=0.6)
            env = 0.8 + 0.2 * swell
            drops = np.zeros(n)
            count = int(seconds * 22)
            pos = rng.integers(0, n, count)
            amp = rng.uniform(0.15, 0.6, count)
            dlen = int(0.012 * rate)
            k = np.arange(dlen)
            for p, a in zip(pos, amp):
                tone = np.sin(2 * np.pi * rng.uniform(2500, 6000) * k / rate) * np.exp(-k / (dlen / 5))
                idx = (p + k) % n          # wrap around: seamless loop
                drops[idx] += a * tone
            chans.append(hiss * env + 0.35 * drops)
        st = _rms_normalize(np.stack(chans, 1), -16)
    elif kind == "drone":
        base = snap(110.0, seconds)
        parts = [(1, 1.0), (1.5, 0.5), (2, 0.45), (3, 0.2), (4, 0.1), (5, 0.06)]
        lfo = 0.75 + 0.25 * np.sin(2 * np.pi * snap(0.1, seconds) * t)
        chans = []
        for detune in (0.0, snap(0.2, seconds)):
            x = np.zeros(n)
            for mult, a in parts:
                x += a * np.sin(2 * np.pi * (snap(base * mult, seconds) + detune) * t)
            chans.append(x * lfo)
        st = _rms_normalize(np.stack(chans, 1), -15)
    elif kind == "binaural":
        fc = snap(_clamp(carrier, CARRIER_RANGE), seconds)
        fb = snap(_clamp(beat, BEAT_RANGE), seconds)
        st = 0.3 * np.stack([np.sin(2 * np.pi * fc * t), np.sin(2 * np.pi * (fc + fb) * t)], 1)
    else:  # isochronic
        fc = snap(_clamp(carrier, CARRIER_RANGE), seconds)
        fp = snap(_clamp(beat, BEAT_RANGE), seconds)
        gate = (np.tanh(6 * np.sin(2 * np.pi * fp * t)) + 1) / 2   # soft-edged on/off pulses
        x = 0.35 * np.sin(2 * np.pi * fc * t) * gate
        st = np.stack([x, x], 1)
    return np.clip(st, -1, 1).astype(np.float32)


def write_bed(path: str | Path, kind: str, carrier: float = 200.0, beat: float = 6.0,
              seconds: int = LOOP_SEC, rate: int = RATE) -> Path:
    """Render a built-in bed to a 16-bit stereo WAV loop."""
    import numpy as np
    data = synth(kind, carrier, beat, seconds, rate)
    pcm = (data * 32767).astype("<i2")
    path = Path(path)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.ascontiguousarray(pcm).tobytes())
    return path


def describe(kind: str, carrier: float = 0.0, beat: float = 0.0) -> str:
    if kind == "binaural":
        return (f"{carrier:g} Hz carrier, {beat:g} Hz beat ({band_name(beat)}). "
                "Binaural beats only work with headphones.")
    if kind == "isochronic":
        return f"{carrier:g} Hz tone pulsing {beat:g}× a second ({band_name(beat)}). Works on speakers too."
    return {"pink": "Soft, even hiss - like distant wind or a waterfall.",
            "brown": "Deep, rumbly noise - like a far-off river.",
            "rain": "Gentle rain with light droplets.",
            "drone": "A slow, warm hum (A2 with soft harmonics)."}.get(kind, "")
