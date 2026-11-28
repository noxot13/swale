"""OS abstraction: pick the right backend for audio capture, media keys, etc."""
from __future__ import annotations

import sys
from functools import lru_cache

from swale.platform.base import AudioSource, PlatformBackend, TrackInfo


@lru_cache(maxsize=1)
def get_platform() -> PlatformBackend:
    if sys.platform == "win32":
        from swale.platform.windows import WindowsBackend
        return WindowsBackend()
    from swale.platform.linux import LinuxBackend
    return LinuxBackend()


__all__ = ["get_platform", "PlatformBackend", "AudioSource", "TrackInfo"]
