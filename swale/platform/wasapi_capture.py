"""WASAPI loopback -> raw s16le PCM on stdout (Windows).

    python -m swale.platform.wasapi_capture --device default --rate 48000 --channels 2

Run by the Windows backend as a hidden child process; the recorder reads its stdout
exactly like parec / pw-record output on Linux. Uses the ``soundcard`` package.

WASAPI loopback delivers *no* packets while nothing plays; ``soundcard`` fills those
gaps with zeros, so the stream stays continuous for the recorder's silence splitting and
track timing. Device sample rates are converted to 48 kHz by WASAPI itself
(AUTOCONVERTPCM). ``default`` follows the Windows default output: switch from speakers
to headphones and the capture moves with it.
"""
from __future__ import annotations

import argparse
import sys
import time
import warnings

CHUNK_SEC = 0.05          # read every 50 ms
FOLLOW_EVERY = 2.0        # re-check the default output this often


def to_s16le(block, channels: int) -> bytes:
    """float32 (-1..1) frames -> interleaved little-endian int16 bytes (any input channel count)."""
    import numpy as np
    a = np.asarray(block, dtype=np.float32)
    if a.ndim == 1:
        a = a[:, None]
    if a.shape[1] != channels:
        a = np.repeat(a[:, :1], channels, axis=1) if a.shape[1] == 1 else a[:, :channels]
    a = np.clip(a, -1.0, 1.0)
    return (a * 32767.0).astype("<i2").tobytes()


def _pick_speaker(sc, device: str):
    if device in ("", "default"):
        return sc.default_speaker()
    for sp in sc.all_speakers():
        if sp.id == device or sp.name == device:
            return sp
    return sc.default_speaker()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--device", default="default")
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--channels", type=int, default=2)
    args = ap.parse_args(argv)
    try:
        import soundcard as sc
    except Exception as e:  # noqa: BLE001
        print(f"WASAPI capture unavailable: {e}", file=sys.stderr)
        return 2
    warnings.filterwarnings("ignore")          # "data discontinuity" chatter while idle
    out = sys.stdout.buffer
    follow = args.device in ("", "default")
    block = max(1, int(args.rate * CHUNK_SEC))
    while True:
        speaker = _pick_speaker(sc, args.device)
        if speaker is None:
            print("No audio output device found.", file=sys.stderr)
            return 3
        mic = sc.get_microphone(id=str(speaker.id), include_loopback=True)
        current = speaker.id
        next_check = time.monotonic() + FOLLOW_EVERY
        with mic.recorder(samplerate=args.rate, channels=args.channels, blocksize=block) as rec:
            while True:
                data = rec.record(numframes=None)        # what arrived, or zeros while idle
                try:
                    if len(data):
                        out.write(to_s16le(data, args.channels))
                        out.flush()
                except (BrokenPipeError, OSError):
                    return 0                              # the recorder stopped reading
                if not len(data):
                    time.sleep(CHUNK_SEC / 2)
                if follow and time.monotonic() >= next_check:
                    next_check = time.monotonic() + FOLLOW_EVERY
                    try:
                        if sc.default_speaker().id != current:
                            break                         # default output changed: reopen
                    except Exception:  # noqa: BLE001
                        pass


if __name__ == "__main__":
    sys.exit(main())
