"""Signed files: everything Swale takes from the internet to change how it works (the online
config, hot-fixes, site plug-ins) must carry an Ed25519 signature made with the project's
private key. The matching public key is built in below; a file without a valid signature is
ignored, even when the download link itself was hijacked.

Signature files (``<name>.sig``) are one line: ``ed25519 <128 hex digits>``.
Sign with ``tools/swale-sign.py`` (see README > Publishing signed files).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from swale.core import ed25519

# Newest first. A new key is added here (in a normal release) if the private key is ever lost;
# old keys can then be dropped a release later.
PUBLIC_KEYS = ("1953a4eca4eb339ac806fd72ccc4044326cdc4be739307755fa47741ac7a081e",)


class SignatureError(RuntimeError):
    pass


def _keys() -> list[bytes]:
    keys = list(PUBLIC_KEYS)
    extra = os.environ.get("SWALE_TEST_PUBLIC_KEY")      # tests sign with a throw-away key
    if extra:
        keys.append(extra)
    return [bytes.fromhex(k) for k in keys]


def parse_sig(text: str | bytes) -> bytes:
    if isinstance(text, bytes):
        text = text.decode("ascii", "replace")
    parts = text.strip().split()
    if len(parts) == 2 and parts[0].lower() == "ed25519":
        parts = parts[1:]
    if len(parts) != 1:
        raise SignatureError("damaged signature file")
    try:
        sig = bytes.fromhex(parts[0])
    except ValueError as e:
        raise SignatureError("damaged signature file") from e
    if len(sig) != 64:
        raise SignatureError("damaged signature file")
    return sig


def format_sig(sig: bytes) -> str:
    return f"ed25519 {sig.hex()}\n"


def is_signed(data: bytes, sig_text: str | bytes) -> bool:
    try:
        sig = parse_sig(sig_text)
    except SignatureError:
        return False
    return any(ed25519.verify(k, data, sig) for k in _keys())


def check(data: bytes, sig_text: str | bytes, what: str = "file") -> None:
    if not is_signed(data, sig_text):
        raise SignatureError(f"The {what} isn't signed by the Swale project - ignored.")


def check_file(path: str | Path, sig_path: str | Path | None = None) -> bytes:
    p = Path(path)
    sp = Path(sig_path) if sig_path else p.with_name(p.name + ".sig")
    data = p.read_bytes()
    try:
        sig = sp.read_text(encoding="ascii")
    except OSError as e:
        raise SignatureError(f"{p.name} has no signature ({sp.name}).") from e
    check(data, sig, p.name)
    return data


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
