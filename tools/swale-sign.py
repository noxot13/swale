#!/usr/bin/env python3
"""Sign Swale's online files with the project's Ed25519 private key (the "wax seal").

    tools/swale-sign.py KEYFILE FILE [FILE ...]     -> writes FILE.sig next to each FILE
    tools/swale-sign.py KEYFILE --verify FILE ...   -> checks FILE.sig against the built-in public key
    tools/swale-sign.py --new-key KEYFILE           -> makes a new private key (keep it secret!)
                                                       and prints its public half for swale/core/trust.py

KEYFILE holds 64 hex digits (the 32-byte private key). Never commit it or upload it anywhere.
What to sign: remote/config.json after every edit, every hot-fix zip and every site plug-in zip.
Typical edit of the online config:

    $EDITOR remote/config.json            # bump "issued" (an ISO date/time) on every change
    tools/swale-sign.py ~/swale-keys/swale-ed25519-private.key remote/config.json
    git add remote/config.json remote/config.json.sig && git commit -m "remote config" && git push
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from swale.core import ed25519, trust  # noqa: E402


def load_key(p: str) -> bytes:
    k = bytes.fromhex(Path(p).expanduser().read_text().strip())
    if len(k) != 32:
        raise SystemExit("The key file must hold 64 hex digits.")
    return k


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "--new-key":
        dest = Path(argv[1]).expanduser()
        if dest.exists():
            raise SystemExit(f"{dest} exists already - not overwriting a key.")
        sk = os.urandom(32)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(sk.hex() + "\n")
        os.chmod(dest, 0o600)
        print("public key (add to PUBLIC_KEYS in swale/core/trust.py):", ed25519.public_key(sk).hex())
        return 0
    if len(argv) < 2:
        print(__doc__)
        return 2
    key = load_key(argv[0])
    pub = ed25519.public_key(key).hex()
    if pub not in trust.PUBLIC_KEYS:
        print(f"warning: this key's public half ({pub}) isn't built into this Swale (swale/core/trust.py).")
    files = argv[1:]
    verify = files and files[0] == "--verify"
    if verify:
        files = files[1:]
    rc = 0
    for f in files:
        p = Path(f)
        data = p.read_bytes()
        sp = p.with_name(p.name + ".sig")
        if verify:
            ok = sp.exists() and trust.is_signed(data, sp.read_text())
            print(f"{'OK ' if ok else 'BAD'} {p}")
            rc |= 0 if ok else 1
            continue
        sig = ed25519.sign(key, data)
        assert ed25519.verify(bytes.fromhex(pub), data, sig)
        sp.write_text(trust.format_sig(sig))
        print(f"signed {p} -> {sp.name}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
