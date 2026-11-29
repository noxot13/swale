"""The settings of a picture, kept inside the picture itself.

Every picture Swale makes carries its prompt, seed and settings in a PNG text chunk (keyword
``swale-ai-images``, UTF-8 JSON in an iTXt chunk), so "Reuse settings" works even after the
picture was moved, renamed or the Results list was cleared. ComfyUI's own "prompt" chunk stays.
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

KEY = "swale-ai-images"
SIG = b"\x89PNG\r\n\x1a\n"


def _chunk(typ: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)


def _chunks(data: bytes):
    i = len(SIG)
    while i + 8 <= len(data):
        n, typ = struct.unpack(">I4s", data[i:i + 8])
        yield i, typ, data[i + 8:i + 8 + n], i + 12 + n
        i += 12 + n


def embed(data: bytes, info: dict) -> bytes:
    """``data`` (PNG bytes) with ``info`` stored in it (replacing an older copy). Not a PNG -> unchanged."""
    if not data.startswith(SIG):
        return data
    text = json.dumps(info, ensure_ascii=False).encode("utf-8")
    new = _chunk(b"iTXt", KEY.encode("latin-1") + b"\x00\x00\x00\x00\x00" + text)
    out = bytearray(SIG)
    for _start, typ, body, _end in _chunks(data):
        if typ == b"iTXt" and body.startswith(KEY.encode("latin-1") + b"\x00"):
            continue
        if typ == b"IEND":
            out += new
        out += _chunk(typ, body)
    return bytes(out)


def read(path: str | Path) -> dict | None:
    """The settings stored in a picture by :func:`embed`, or None."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if not data.startswith(SIG):
        return None
    k = KEY.encode("latin-1") + b"\x00"
    for _start, typ, body, _end in _chunks(data):
        if typ == b"iTXt" and body.startswith(k):
            rest = body[len(k):]
            comp, _method = rest[0], rest[1]
            rest = rest[2:]
            _lang, rest = rest.split(b"\x00", 1)
            _tkey, text = rest.split(b"\x00", 1)
            try:
                if comp:
                    text = zlib.decompress(text)
                v = json.loads(text.decode("utf-8"))
            except (ValueError, zlib.error):
                return None
            return v if isinstance(v, dict) else None
        if typ == b"IEND":
            break
    return None
