"""Decrypt Suno's public playback stream (encoding 1.0.0).

The website player asks ``POST /api/mango/rights`` (no login) for a wrapped key
and IV plus a guest token (``glt``). The key and IV are AES-256-GCM envelopes
(12-byte nonce prefix, clip id as AAD); the wrapping key is SHA-256 of ``glt``.
The CloudFront body is then AES-CTR (usually AES-128, 128-bit big-endian counter).

This module uses the OpenSSL library already loaded by Python's ``ssl`` module
when it can, and a pure-Python fallback otherwise, so Swale does not grow a
new dependency.
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.util
import hashlib
import sys
from pathlib import Path

__all__ = ["decrypt_playback", "unwrap_secret"]


class SunoCryptoError(RuntimeError):
    pass


def decrypt_playback(data: bytes, clip_id: str, rights: dict, *, backend: str | None = None) -> bytes:
    """Return playable media bytes from an encoding=1.0.0 body."""
    if not data:
        raise SunoCryptoError("The Suno playback stream was empty.")
    glt = rights.get("glt") or ""
    if not (rights.get("key") and rights.get("iv") and glt):
        raise SunoCryptoError("Suno's rights response is missing key, IV or guest token data.")
    user_key = hashlib.sha256(glt.encode()).digest()
    key = unwrap_secret(rights["key"], clip_id, user_key)
    iv = unwrap_secret(rights["iv"], clip_id, user_key)
    if len(iv) != 16 or len(key) not in (16, 24, 32):
        raise SunoCryptoError("Suno's playback key or IV has an unexpected size.")
    return aes_ctr(key, iv, data, backend=backend)


def unwrap_secret(wrapped_b64: str, clip_id: str, user_key: bytes) -> bytes:
    try:
        w = base64.b64decode(wrapped_b64, validate=False)
    except Exception as e:  # noqa: BLE001
        raise SunoCryptoError("Suno's wrapped playback key could not be read.") from e
    if len(w) < 12 + 16:
        raise SunoCryptoError("Suno's wrapped playback key is incomplete.")
    return aes_gcm_decrypt(user_key, w[:12], w[12:-16], w[-16:], clip_id.encode())


# ---- AES-CTR backends -----------------------------------------------------------------

def aes_ctr(key: bytes, iv: bytes, data: bytes, *, backend: str | None = None) -> bytes:
    if len(iv) != 16:
        raise SunoCryptoError("Suno's playback IV must be 16 bytes.")
    order = (backend,) if backend else ("libcrypto", "cryptography", "python")
    last: Exception | None = None
    for name in order:
        try:
            if name == "libcrypto":
                return _ctr_libcrypto(key, iv, data)
            if name == "cryptography":
                return _ctr_cryptography(key, iv, data)
            if name == "python":
                return _ctr_python(key, iv, data)
        except SunoCryptoError:
            raise
        except Exception as e:  # noqa: BLE001 - try the next backend
            last = e
            continue
    raise SunoCryptoError(f"Couldn't decrypt the Suno playback stream ({last or 'no backend'}).")


def _ctr_cryptography(key: bytes, iv: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    return Cipher(algorithms.AES(key), modes.CTR(iv)).decryptor().update(data)


_LIBCRYPTO = None
_LIBCRYPTO_FAILED = False


def _load_libcrypto():
    global _LIBCRYPTO, _LIBCRYPTO_FAILED
    if _LIBCRYPTO is not None:
        return _LIBCRYPTO
    if _LIBCRYPTO_FAILED:
        raise OSError("libcrypto unavailable")
    cands: list[str] = []
    found = ctypes.util.find_library("crypto") or ctypes.util.find_library("libcrypto")
    if found:
        cands.append(found)
    roots = [Path(sys.base_prefix), Path(getattr(sys, "base_exec_prefix", sys.base_prefix))]
    try:
        roots.append(Path(sys.executable).resolve().parent)
    except OSError:
        pass
    for root in roots:
        for pat in ("libcrypto*.dll", "libcrypto*.so*", "libcrypto*.dylib",
                    "DLLs/libcrypto*.dll", "Library/bin/libcrypto*.dll", "lib/libcrypto*.so*"):
            cands += [str(p) for p in root.glob(pat)]
    try:
        import ssl  # noqa: F401 - load OpenSSL so it appears in /proc/self/maps
        if Path("/proc/self/maps").is_file():
            with open("/proc/self/maps", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "libcrypto" in line:
                        p = line.split()[-1]
                        if p.startswith("/") and p not in cands:
                            cands.append(p)
    except OSError:
        pass
    seen: set[str] = set()
    last = None
    for name in cands:
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            lib = ctypes.CDLL(name)
            lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
            lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
            lib.EVP_EncryptInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_char_p, ctypes.c_char_p]
            lib.EVP_EncryptInit_ex.restype = ctypes.c_int
            lib.EVP_EncryptUpdate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                              ctypes.c_char_p, ctypes.c_int]
            lib.EVP_EncryptUpdate.restype = ctypes.c_int
            lib.EVP_EncryptFinal_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
            lib.EVP_EncryptFinal_ex.restype = ctypes.c_int
            for fn in ("EVP_aes_128_ctr", "EVP_aes_192_ctr", "EVP_aes_256_ctr"):
                getattr(lib, fn).restype = ctypes.c_void_p
            _LIBCRYPTO = lib
            return lib
        except (OSError, AttributeError) as e:
            last = e
    _LIBCRYPTO_FAILED = True
    raise OSError(f"libcrypto not found ({last})")


def _ctr_libcrypto(key: bytes, iv: bytes, data: bytes) -> bytes:
    lib = _load_libcrypto()
    evp = {16: lib.EVP_aes_128_ctr, 24: lib.EVP_aes_192_ctr, 32: lib.EVP_aes_256_ctr}.get(len(key))
    if evp is None:
        raise SunoCryptoError("Suno's playback key has an unexpected size.")
    cipher = evp()
    if not cipher:
        raise OSError("EVP cipher missing")
    ctx = lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise OSError("EVP_CIPHER_CTX_new failed")
    try:
        if lib.EVP_EncryptInit_ex(ctx, cipher, None, key, iv) != 1:
            raise OSError("EVP_EncryptInit_ex failed")
        out = ctypes.create_string_buffer(len(data) + 16)
        outl = ctypes.c_int(0)
        if lib.EVP_EncryptUpdate(ctx, out, ctypes.byref(outl), data, len(data)) != 1:
            raise OSError("EVP_EncryptUpdate failed")
        n = outl.value
        finl = ctypes.c_int(0)
        if lib.EVP_EncryptFinal_ex(ctx, ctypes.byref(out, n), ctypes.byref(finl)) != 1:
            raise OSError("EVP_EncryptFinal_ex failed")
        return out.raw[:n + finl.value]
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


# ---- AES-GCM (unwrap only; payloads are tiny) -----------------------------------------

def aes_gcm_decrypt(key: bytes, nonce: bytes, ct: bytes, tag: bytes, aad: bytes = b"") -> bytes:
    if len(nonce) != 12:
        raise SunoCryptoError("Suno's wrapped key used an unexpected nonce size.")
    if len(tag) != 16:
        raise SunoCryptoError("Suno's wrapped key used an unexpected tag size.")
    rk = _expand(key)
    h = _encrypt_block(rk, b"\x00" * 16)
    j0 = nonce + b"\x00\x00\x00\x01"
    plain = _gctr32(rk, _inc32(j0), ct)
    expected = bytes(a ^ b for a, b in zip(_encrypt_block(rk, j0), _ghash(h, aad, ct)))[:len(tag)]
    if not _equal(expected, tag):
        raise SunoCryptoError("Couldn't unwrap this Suno song's playback key.")
    return plain


def _gctr32(rk: list[bytes], ctr: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    off = 0
    while off < len(data):
        block = _encrypt_block(rk, ctr)
        n = min(16, len(data) - off)
        for i in range(n):
            out[off + i] = data[off + i] ^ block[i]
        ctr = _inc32(ctr)
        off += 16
    return bytes(out)


def _inc32(block: bytes) -> bytes:
    b = bytearray(block)
    for i in range(15, 11, -1):
        b[i] = (b[i] + 1) & 0xFF
        if b[i]:
            break
    return bytes(b)


def _ghash(h: bytes, aad: bytes, ct: bytes) -> bytes:
    H = int.from_bytes(h, "big")
    y = 0

    def feed(buf: bytes):
        nonlocal y
        if len(buf) % 16:
            buf += b"\x00" * (16 - len(buf) % 16)
        for i in range(0, len(buf), 16):
            y = _gmul(y ^ int.from_bytes(buf[i:i + 16], "big"), H)

    feed(aad)
    feed(ct)
    lens = (len(aad) * 8).to_bytes(8, "big") + (len(ct) * 8).to_bytes(8, "big")
    y = _gmul(y ^ int.from_bytes(lens, "big"), H)
    return y.to_bytes(16, "big")


def _gmul(x: int, y: int) -> int:
    r, z = 0xE1000000000000000000000000000000, 0
    for i in range(127, -1, -1):
        if (y >> i) & 1:
            z ^= x
        x = (x >> 1) ^ r if x & 1 else x >> 1
    return z & ((1 << 128) - 1)


def _equal(a: bytes, b: bytes) -> bool:
    if len(a) != len(b):
        return False
    acc = 0
    for x, y in zip(a, b):
        acc |= x ^ y
    return acc == 0


# ---- Pure-Python AES (encrypt block + 128-bit CTR) ------------------------------------

_SBOX = bytes([
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
    0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
    0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
    0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
    0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
    0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
    0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
    0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
    0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
    0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
    0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16,
])
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1) & 0xFF


def _expand(key: bytes) -> list[bytes]:
    nk = len(key) // 4
    try:
        nr = {4: 10, 6: 12, 8: 14}[nk]
    except KeyError as e:
        raise SunoCryptoError("Suno's playback key has an unexpected size.") from e
    w = [key[i:i + 4] for i in range(0, len(key), 4)]
    for i in range(nk, 4 * (nr + 1)):
        temp = list(w[-1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        w.append(bytes(a ^ b for a, b in zip(w[i - nk], temp)))
    return [b"".join(w[4 * r:4 * r + 4]) for r in range(nr + 1)]


def _mix(c0, c1, c2, c3):
    t = c0 ^ c1 ^ c2 ^ c3
    return (c0 ^ t ^ _xtime(c0 ^ c1), c1 ^ t ^ _xtime(c1 ^ c2),
            c2 ^ t ^ _xtime(c2 ^ c3), c3 ^ t ^ _xtime(c3 ^ c0))


def _encrypt_block(rk: list[bytes], block: bytes) -> bytes:
    s = bytes(a ^ b for a, b in zip(block, rk[0]))
    for r in range(1, len(rk) - 1):
        s0, s1, s2, s3 = _SBOX[s[0]], _SBOX[s[5]], _SBOX[s[10]], _SBOX[s[15]]
        t0, t1, t2, t3 = _SBOX[s[4]], _SBOX[s[9]], _SBOX[s[14]], _SBOX[s[3]]
        u0, u1, u2, u3 = _SBOX[s[8]], _SBOX[s[13]], _SBOX[s[2]], _SBOX[s[7]]
        v0, v1, v2, v3 = _SBOX[s[12]], _SBOX[s[1]], _SBOX[s[6]], _SBOX[s[11]]
        s0, s1, s2, s3 = _mix(s0, s1, s2, s3)
        t0, t1, t2, t3 = _mix(t0, t1, t2, t3)
        u0, u1, u2, u3 = _mix(u0, u1, u2, u3)
        v0, v1, v2, v3 = _mix(v0, v1, v2, v3)
        k = rk[r]
        s = bytes((s0 ^ k[0], s1 ^ k[1], s2 ^ k[2], s3 ^ k[3],
                   t0 ^ k[4], t1 ^ k[5], t2 ^ k[6], t3 ^ k[7],
                   u0 ^ k[8], u1 ^ k[9], u2 ^ k[10], u3 ^ k[11],
                   v0 ^ k[12], v1 ^ k[13], v2 ^ k[14], v3 ^ k[15]))
    k = rk[-1]
    return bytes((
        _SBOX[s[0]] ^ k[0], _SBOX[s[5]] ^ k[1], _SBOX[s[10]] ^ k[2], _SBOX[s[15]] ^ k[3],
        _SBOX[s[4]] ^ k[4], _SBOX[s[9]] ^ k[5], _SBOX[s[14]] ^ k[6], _SBOX[s[3]] ^ k[7],
        _SBOX[s[8]] ^ k[8], _SBOX[s[13]] ^ k[9], _SBOX[s[2]] ^ k[10], _SBOX[s[7]] ^ k[11],
        _SBOX[s[12]] ^ k[12], _SBOX[s[1]] ^ k[13], _SBOX[s[6]] ^ k[14], _SBOX[s[11]] ^ k[15],
    ))


def _ctr_python(key: bytes, iv: bytes, data: bytes) -> bytes:
    rk = _expand(key)
    out = bytearray(len(data))
    ctr = bytearray(iv)
    off = 0
    while off < len(data):
        block = _encrypt_block(rk, bytes(ctr))
        n = min(16, len(data) - off)
        for i in range(n):
            out[off + i] = data[off + i] ^ block[i]
        for i in range(15, -1, -1):
            ctr[i] = (ctr[i] + 1) & 0xFF
            if ctr[i]:
                break
        off += 16
    return bytes(out)
