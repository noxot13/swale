"""Swale 0.7.0 feature tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_v07

Signing (Ed25519), the signed online config, hot-fixes, site plug-ins with their fallbacks, generic
redirects, add-ons as separate downloads (fetch, migration, one backup, blocklist), AI Images 0.7
(model filters, prediction, GGUF, live preview, Get models, starter tiers, AMD Windows / Linux iGPU,
pip progress + scratch folders) and the small UI fixes. Everything is local - no network.
Signed files are made with a throw-away test key (SWALE_TEST_PUBLIC_KEY); the project key's
private half is never needed here.
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v07-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1",
                  SWALE_NO_AUTOUPDATE="1", SWALE_NO_REMOTE="1")
for k in ("APPIMAGE", "APPDIR", "SWALE_BIN", "SWALE_EXE", "SWALE_NO_CORE_UPDATE", "SWALE_REMOTE_URL"):
    os.environ.pop(k, None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text(
    'XDG_DESKTOP_DIR="$HOME/Desktop"\nXDG_MUSIC_DIR="$HOME/Music"\nXDG_VIDEOS_DIR="$HOME/Videos"\n')

# a throw-away signing key for the tests (never the project's key)
TEST_SECRET = bytes(range(1, 33))
from swale.core import ed25519 as _ed  # noqa: E402

os.environ["SWALE_TEST_PUBLIC_KEY"] = _ed.public_key(TEST_SECRET).hex()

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


def sig_of(data: bytes) -> str:
    from swale.core import trust
    return trust.format_sig(_ed.sign(TEST_SECRET, data))


def py(code: str, env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300,
                          cwd=str(cwd or ROOT), env=dict(os.environ, PYTHONPATH=str(cwd or ROOT), **(env or {})))


class _Server:
    """A small local web server: routes = {path: (status, headers, body)}; records request headers."""

    def __init__(self, routes):
        self.routes = routes
        self.seen: list[tuple[str, dict]] = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _go(self, body=True):
                outer.seen.append((self.path, dict(self.headers)))
                st, hd, b = outer.routes.get(self.path.split("?")[0], (404, {}, b"nope"))
                if callable(b):
                    b = b(outer)
                self.send_response(st)
                for k, v in hd.items():
                    self.send_header(k, v.replace("PORT", str(outer.port)))
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                if body:
                    self.wfile.write(b)

            def do_GET(self):
                self._go()

            def do_HEAD(self):
                self._go(False)

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QAbstractButton, QApplication, QStatusBar
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale
    from swale.core import remote, trust
    from swale.paths import data_dir, overrides_dir, remote_dir
    V = swale.__version__

    def set_override(d: dict | None):
        p = overrides_dir() / "config.json"
        if d is None:
            p.unlink(missing_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(d))
        remote.config(refresh=True)

    # ================================================================ version
    AV = {a: json.loads((ROOT / f"swale/addons/official/{a}/addon.json").read_text())["version"] for a in ("tts", "images")}
    @check("version 0.7.0 everywhere (package, pyproject, PKGBUILD, Inno Setup, add-ons, README, changelog)")
    def _():
        assert V in ("0.7.0", "0.8.0")          # 0.8.0: bug-fix release on the same base
        assert f'version = "{V}"' in (ROOT / "pyproject.toml").read_text()
        assert f"pkgver={V}" in (ROOT / "packaging/aur/PKGBUILD").read_text()
        assert f'#define AppVersion "{V}"' in (ROOT / "packaging/swale.iss").read_text()
        for aid, ms in (("tts", "0.5.0"), ("images", "0.7.0")):
            man = json.loads((ROOT / f"swale/addons/official/{aid}/addon.json").read_text())
            assert man["version"] == {"tts": "0.7.0", "images": "0.8.0"}[aid] and man["min_swale"] == ms, man
        assert f"Version {V}" in (ROOT / "README.md").read_text()
        assert (ROOT / "CHANGELOG.md").read_text().split("\n## ")[1].startswith(f"{V} ")
        return V

    # ================================================================ signing
    @check("Ed25519: RFC 8032 test vectors; wrong message / key / signature rejected")
    def _():
        sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pk = _ed.public_key(sk)
        assert pk.hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
        sig = _ed.sign(sk, b"")
        assert sig.hex() == ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e"
                             "39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        assert _ed.verify(pk, b"", sig) and not _ed.verify(pk, b"x", sig)
        sk2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
        assert _ed.public_key(sk2).hex() == "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
        assert _ed.sign(sk2, b"\x72").hex().startswith("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223")
        bad = bytearray(sig)
        bad[5] ^= 1
        assert not _ed.verify(pk, b"", bytes(bad)) and not _ed.verify(_ed.public_key(sk2), b"", sig)
        return "2 vectors"

    @check("the shipped online config is signed with the project key; the built-in copy is the same file")
    def _():
        data = (ROOT / "remote/config.json").read_bytes()
        sig = trust.parse_sig((ROOT / "remote/config.json.sig").read_text())
        assert _ed.verify(bytes.fromhex(trust.PUBLIC_KEYS[0]), data, sig)
        assert (ROOT / "swale/remote_default.json").read_bytes() == data
        assert not trust.is_signed(data + b" ", (ROOT / "remote/config.json.sig").read_text())
        cfg = json.loads(data)
        assert cfg["schema"] == 1 and cfg["issued"] and cfg["min_swale"] == "0.7.0"   # one online list for 0.7.0 and 0.8.0
        for k in ("starter_models", "gpu", "addons", "tips", "snippets", "site_rules", "features"):
            assert k in cfg, k
        for aid in ("tts", "images"):
            a = cfg["addons"][aid]
            assert a["version"] == AV[aid] and len(a["sha256"]) == 64 and \
                a["url"].endswith(f"/v{AV[aid]}/swale-addon-{aid}-{AV[aid]}.zip"), a
        assert cfg["addons"]["images"]["min_version"] == "0.7.0"
        import re as _re
        for h in cfg["hotfixes"]:          # 0.7.0-1: the Add-ons tab Update button
            assert h["swale"] == "0.7.0" and int(h["id"]) >= 1 and _re.fullmatch(r"[0-9a-f]{64}", h["sha256"]), h
            assert h["url"] == f"https://github.com/noxot13/swale/releases/download/v0.7.0/swale-hotfix-0.7.0-{h['id']}.zip"
        assert cfg["issued"] > "2026-12-01T00:00:00Z"
        # the private key is never in the repository
        hits = [p for p in ROOT.rglob("*private*.key")] + [p for p in ROOT.rglob("*.key") if ".git" not in p.parts]
        assert not hits, hits
        return f"issued {cfg['issued']}, key {trust.PUBLIC_KEYS[0][:12]}…"

    @check("tools/swale-sign.py: makes keys, signs and verifies (a changed file fails)")
    def _():
        d = TMP / "sign"
        d.mkdir()
        key = d / "k.key"
        r = subprocess.run([sys.executable, str(ROOT / "tools/swale-sign.py"), "--new-key", str(key)],
                           capture_output=True, text=True)
        assert r.returncode == 0 and key.exists(), (r.stdout, r.stderr)
        if sys.platform != "win32":
            assert (key.stat().st_mode & 0o077) == 0, oct(key.stat().st_mode)
        f = d / "x.json"
        f.write_text("{}")
        r = subprocess.run([sys.executable, str(ROOT / "tools/swale-sign.py"), str(key), str(f)],
                           capture_output=True, text=True)
        assert r.returncode == 0 and (d / "x.json.sig").read_text().startswith("ed25519 "), r.stderr
        f.write_text("{ }")
        r = subprocess.run([sys.executable, str(ROOT / "tools/swale-sign.py"), str(key), "--verify", str(f)],
                           capture_output=True, text=True)
        assert r.returncode != 0
        return "ok"

    # ================================================================ online config
    @check("online config: signed fetch used, older / unsigned / too-new ones ignored, overrides win, switch off")
    def _():
        os.environ.pop("SWALE_NO_REMOTE", None)
        srv = TMP / "srv"
        srv.mkdir()
        cfg = srv / "config.json"
        os.environ["SWALE_REMOTE_URL"] = "file://" + str(cfg)

        def publish(d, signed=True):
            b = json.dumps(d).encode()
            cfg.write_bytes(b)
            (srv / "config.json.sig").write_text(sig_of(b) if signed else sig_of(b"other"))
        try:
            base = remote.builtin()
            publish({"schema": 1, "issued": "2099-01-01T00:00:00Z", "min_swale": "0.7.0", "tips": ["T-online"],
                     "features": {"site:x": {"on": False, "message": "off for now"}},
                     "update_message": {"text": "Hello", "url": "https://example.invalid", "below": "9.0"}})
            msg = remote.fetch()
            assert "2099" in msg and remote.tips() == ["T-online"] and remote.status()["source"] == "online"
            assert remote.feature("site:x") == (False, "off for now") and remote.feature("other") == (True, "")
            assert remote.update_message() == {"text": "Hello", "url": "https://example.invalid"}
            publish({"schema": 1, "issued": "2098-01-01T00:00:00Z", "tips": ["T-old"]})
            try:
                remote.fetch()
                raise AssertionError("older config accepted")
            except ValueError as e:
                assert "older" in str(e)
            publish({"schema": 1, "issued": "2100-01-01T00:00:00Z", "tips": ["T-fake"]}, signed=False)
            try:
                remote.fetch()
                raise AssertionError("unsigned config accepted")
            except trust.SignatureError:
                pass
            assert remote.tips() == ["T-online"]
            # a tampered cached copy is ignored at the next start
            (remote_dir() / "config.json").write_text((remote_dir() / "config.json").read_text().replace("T-online", "T-evil"))
            assert remote.config(refresh=True).get("tips") == base.get("tips")
            publish({"schema": 1, "issued": "2099-06-01T00:00:00Z", "min_swale": "0.7.0", "tips": ["T-online"]})
            remote.fetch()
            set_override({"tips": ["mine"], "features": {"site:y": False}})
            assert remote.tips() == ["mine"] and remote.feature("site:y")[0] is False
            assert "your overrides" in remote.status()["source"]
            set_override(None)
            remote.set_enabled(False)
            assert remote.tips() == base.get("tips") and remote.fetch_in_background(force=True) is None
            remote.set_enabled(True)
            assert remote.tips() == ["T-online"]
            publish({"schema": 1, "issued": "2099-07-01T00:00:00Z", "min_swale": "99.0", "tips": ["T-future"]})
            remote.fetch()
            assert remote.config(refresh=True).get("tips") == base.get("tips")    # made for a newer Swale
            assert remote.due(time.time()) is False and remote.due(time.time() + 13 * 3600)
        finally:
            os.environ.pop("SWALE_REMOTE_URL", None)
            os.environ["SWALE_NO_REMOTE"] = "1"
            shutil.rmtree(remote_dir(), ignore_errors=True)
            remote.set_enabled(True)
            set_override(None)
        return "fetch, anti-rollback, signature, overrides, off switch, min_swale"

    # ================================================================ hot-fixes
    from swale.core import hotfix
    _n = [0]

    def make_hotfix(hid, *, swale_v=V, rel="swale/core/markdown.py", extra=b"\nHOTFIX_MARK = 7\n", sign=True,
                    damage=False, broken=False):
        _n[0] += 1
        (TMP / f"hf{_n[0]}").mkdir()
        z = TMP / f"hf{_n[0]}" / f"swale-hotfix-{swale_v}-{hid}.zip"
        code = (ROOT / rel).read_bytes() + extra if (ROOT / rel).exists() else extra
        if broken:
            code = b"raise ImportError('broken fix')\n"
        man = {"swale": swale_v, "id": hid, "about": "test fix", "files": {rel: trust.sha256(code)},
               "check": [rel[:-3].replace("/", ".")]}
        raw = json.dumps(man).encode()
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("hotfix.json", raw)
            zf.writestr("hotfix.json.sig", sig_of(raw) if sign else sig_of(b"x"))
            zf.writestr("files/" + rel, code + (b"#" if damage else b""))
        return z

    @check("hot-fix: signed + checksummed + self-checked; bad ones refused")
    def _():
        for z, why in ((make_hotfix(1, sign=False), "isn't signed"), (make_hotfix(1, damage=True), "damaged"),
                       (make_hotfix(1, swale_v="0.6.0"), "is for Swale 0.6.0"),
                       (make_hotfix(1, rel="swale/__init__.py"), "may not"),
                       (make_hotfix(1, broken=True), "self-check")):
            try:
                hotfix.install(z)
                raise AssertionError(f"accepted ({why})")
            except hotfix.HotfixError as e:
                assert why in str(e), (why, e)
        assert not hotfix.installed()
        man = hotfix.install(make_hotfix(1))
        assert man["id"] == 1 and hotfix.active()["status"] == "trial"
        return "5 bad packages refused, 1 installed"

    @check("hot-fix: used from the next start; skipped by itself when Swale doesn't open cleanly (2 tries)")
    def _():
        code = "import swale, swale.core.markdown as m; print(swale.HOTFIX, swale.HOTFIX_FAILED, getattr(m, 'HOTFIX_MARK', 0))"
        runs = [py(code).stdout.strip() for _ in range(3)]
        assert runs == ["1 0 7", "1 0 7", "0 1 0"], runs
        assert hotfix.installed()[0]["status"] == "bad" and hotfix.active() is None
        # a good start confirms the next one
        hotfix.remove(1) if hotfix.active() else shutil.rmtree(hotfix.version_root(), ignore_errors=True)
        hotfix.install(make_hotfix(2))
        r = py("import swale; from swale.core import hotfix; hotfix.mark_good(); print(swale.HOTFIX)")
        assert r.stdout.strip() == "2", r.stderr[-500:]
        runs = [py(code).stdout.strip() for _ in range(3)]
        assert runs == ["2 0 7"] * 3, runs
        assert "removed" in hotfix.remove()
        assert py(code).stdout.strip() == "0 0 0"
        # other versions' fixes are cleaned up
        (hotfix.hotfix_dir() / "0.6.9" / "1").mkdir(parents=True)
        hotfix.housekeeping()
        assert not (hotfix.hotfix_dir() / "0.6.9").exists()
        assert py(code, {"SWALE_NO_HOTFIX": "1"}).stdout.strip() == "0 0 0"
        return "trial ×2 then skipped; confirmed fix stays; remove; housekeeping"

    # ================================================================ site plug-ins
    from swale.core import site_helpers, site_plugins

    def make_plugin(name="suno", version=2, code=None, sign=True):
        code = (code or (
            "class Helper:\n"
            f"    name = {name!r}\n    label = 'Test plug-in'\n"
            "    def matches(self, url):\n        return 'suno.com' in url\n"
            "    def resolve(self, url, fetch=None):\n        raise RuntimeError('plug-in says no')\n"
            "def run(url, out_dir, kind, quality, progress=None, log=None, cancel=None):\n"
            "    raise RuntimeError('plug-in says no')\n")).encode()
        man = json.dumps({"name": name, "version": version, "min_swale": "0.7.0", "file": "plugin.py",
                          "sha256": trust.sha256(code)}).encode()
        _n[0] += 1
        (TMP / f"sp{_n[0]}").mkdir()
        z = TMP / f"sp{_n[0]}" / f"swale-site-{name}-{version}.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("plugin.json", man)
            zf.writestr("plugin.json.sig", sig_of(man) if sign else sig_of(b"x"))
            zf.writestr("plugin.py", code)
        return z

    SUNO = "https://suno.com/song/12345678-1234-1234-1234-123456789abc"

    @check("site plug-ins: signed update replaces the shipped helper; switch-off, roll back, bad ones refused")
    def _():
        assert site_plugins.helper("suno").__class__.__name__ == "SunoHelper"
        for z, why in ((make_plugin(sign=False), "isn't signed"),
                       (make_plugin(code="raise RuntimeError('x')\n"), "didn't load")):
            try:
                site_plugins.install(z)
                raise AssertionError("accepted")
            except site_plugins.PluginError as e:
                assert why in str(e), e
        site_plugins.install(make_plugin())
        h = site_plugins.helper("suno")
        assert getattr(h, "source", "") == "updated plug-in" and str(h.version) == "2"
        assert site_helpers.helper_for(SUNO) == "suno"
        set_override({"features": {"site:suno": {"on": False, "message": "Suno helper paused"}}})
        try:
            assert all(getattr(x, "name", "") != "suno" for x in site_plugins.first_try())
            assert site_plugins.switched_off_message(SUNO) == "Suno helper paused"
        finally:
            set_override(None)
        return "update, switch-off, refusals"

    FAKE_YTDLP = r'''#!PYTHON
import json, os, sys
a = sys.argv[1:]
url = a[-1]
if "-J" in a:
    print(json.dumps({"id": "s1", "extractor_key": "Generic", "title": "Fallback Song", "webpage_url": url})); sys.exit(0)
out = a[a.index("-P") + 1]
os.makedirs(out, exist_ok=True)
path = os.path.join(out, "Fallback Song.opus")
print("[download] Destination: " + path, flush=True)
open(path, "w").write("media")
print("SWALE|100.0%|1.0MiB/s|00:00", flush=True)
'''

    @check("Downloader: a failing site plug-in falls back to yt-dlp (then the page grabber)")
    def _():
        from swale.core import queue_manager as qm
        from swale.settings import Settings
        fake = TMP / "yt-dlp"
        fake.write_text(FAKE_YTDLP.replace("#!PYTHON", "#!" + sys.executable))
        fake.chmod(0o755)
        out = TMP / "dl"
        q = qm.QueueManager(Settings(TMP / "dl.json"), lambda: str(fake))
        logs = []
        q.log.connect(logs.append)
        q.add_urls([SUNO], dict(kind="audio", quality="orig", out_dir=str(out), subtitles=False))
        pump(app, 30, until=lambda: q._expanding == 0 and q.items and not q.running
             and all(i.status in (qm.DONE, qm.FAILED) for i in q.items))
        it = q.items[0]
        q.shutdown()
        assert it.status == qm.DONE, (it.status, it.detail, logs[-8:])
        assert any("plug-in couldn't get this link" in m and "plug-in says no" in m for m in logs), logs[-8:]
        assert (out / "Fallback Song.opus").exists() or list(out.rglob("Fallback Song*")), list(out.rglob("*"))
        assert "rolled" not in site_plugins.rollback("suno")       # back to the shipped helper
        assert site_plugins.helper("suno").__class__.__name__ == "SunoHelper"
        return "plug-in → yt-dlp"

    # ================================================================ redirects
    @check("any link that forwards (HTTP 30x, meta refresh, tiny JavaScript page) is followed to the real page")
    def _():
        s = _Server({
            "/a": (302, {"Location": "/b"}, b""),
            "/b": (200, {"Content-Type": "text/html"}, b'<html><meta http-equiv="refresh" content="0; url=/c"></html>'),
            "/c": (200, {"Content-Type": "text/html"}, b"<script>window.location.href = 'http://127.0.0.1:PORT/d';</script>"),
            "/d": (200, {"Content-Type": "text/html"}, b"<html>" + b"real page " * 600 + b"</html>"),
        })
        # the JS page carries the port in its body
        s.routes["/c"] = (200, {"Content-Type": "text/html"},
                          f"<script>window.location.href = 'http://127.0.0.1:{s.port}/d';</script>".encode())
        try:
            base = f"http://127.0.0.1:{s.port}"
            assert site_helpers.follow_redirects(base + "/a") == base + "/d"
            assert site_helpers.follow_redirects(base + "/d") == base + "/d"
            assert site_helpers.resolve_short_link(base + "/a") == base + "/a"    # not a known short host
            assert site_helpers.follow_redirects(base + "/missing") == base + "/missing"
        finally:
            s.close()
        return "302 → meta refresh → JS → page"

    # ================================================================ add-ons as separate downloads
    from swale.addons import official

    pk = TMP / "pkgs"
    r = subprocess.run([sys.executable, str(ROOT / "packaging/make-update-packages.py"), str(pk)],
                       capture_output=True, text=True, cwd=str(ROOT))
    PKG_ERR = "" if r.returncode == 0 else (r.stdout + r.stderr)[-800:]

    @check("builds carry no add-on code: core update zip and wheel config leave the add-ons out")
    def _():
        assert not PKG_ERR, PKG_ERR
        core = next(pk.glob(f"swale-core-{V}-rt*.zip"))
        with zipfile.ZipFile(core) as z:
            names = z.namelist()
        assert not [n for n in names if "/addons/official/tts/" in n or "/addons/official/images/" in n], names[:5]
        assert any(n.endswith("swale/remote_default.json") for n in names)
        assert any(n.endswith("swale/core/hotfix.py") for n in names)
        for aid in ("tts", "images"):
            assert (pk / f"swale-addon-{aid}-{AV[aid]}.zip").exists()
        pp = (ROOT / "pyproject.toml").read_text()
        assert '"swale.addons.official.tts*"' in pp and '"swale.addons.official.images*"' in pp
        spec = (ROOT / "packaging/swale.spec").read_text()
        assert "official.tts" not in spec and "official.images" not in spec
        return f"{core.name}: {len(names)} files"

    @check("without shipped add-ons: placeholders, download + checksum + install + load, migration, one backup, blocklist")
    def _():
        assert not PKG_ERR, PKG_ERR
        tree = TMP / "tree"
        shutil.copytree(ROOT / "swale", tree / "swale",
                        ignore=lambda d, names: [n for n in names if n == "__pycache__" or
                                                 (Path(d).name == "official" and n in ("tts", "images"))])
        home = TMP / "home2"
        (home / ".config").mkdir(parents=True)
        data = home / ".local/share/swale"
        (data / "overrides").mkdir(parents=True)
        z = {aid: pk / f"swale-addon-{aid}-{AV[aid]}.zip" for aid in ("tts", "images")}
        cfg = {"addons": {aid: {"version": AV[aid], "url": "file://" + str(p), "sha256": trust.sha256(p.read_bytes()),
                                "size": p.stat().st_size, "min_swale": "0.5.0"} for aid, p in z.items()}}
        bad = json.loads(json.dumps(cfg))
        bad["addons"]["tts"]["sha256"] = "0" * 64
        (data / "overrides/config.json").write_text(json.dumps(bad))
        script = r'''
import json, os, shutil, sys
from pathlib import Path
from swale.addons import official as o
from swale.core import remote
from swale.paths import addon_code_dir, addon_runtime_dir, backups_dir, overrides_dir
fetch = lambda u, d, p=None: shutil.copy(u[len("file://"):], d)
out = []
A = {a.id: a for a in o.official_addons()}
assert all(isinstance(a, o.MissingAddon) for a in A.values()), A
assert not o.available("tts") and o.bundled_manifest("tts") is None and not A["tts"].is_installed()
try:
    o.fetch_addon("tts", fetcher=fetch); raise SystemExit("bad checksum accepted")
except o.PackageError as e:
    assert "checksum" in str(e), e
assert not (addon_code_dir() / "tts").exists()
(overrides_dir() / "config.json").write_text(os.environ["GOOD_CFG"]); remote.config(refresh=True)
man = o.fetch_addon("tts", fetcher=fetch)
assert man["version"] == "0.7.0" and o.available("tts")
real = {a.id: a for a in o.official_addons()}["tts"]
assert not isinstance(real, o.MissingAddon) and real.name == "TTS & Ambience"
import swale.addons.official.tts as t
assert str(addon_code_dir()) in t.__file__, t.__file__
out.append("fetched")
# migration: images was set up by an older Swale (its packages are still there) -> fetched again
addon_runtime_dir("images").mkdir(parents=True); (addon_runtime_dir("images") / "config.json").write_text("{}")
msgs = o.restore_missing_addons(fetcher=fetch)
assert o.available("images") and any("downloaded again" in m for m in msgs), msgs
out.append("migrated")
# one backup only
root = backups_dir("addon-tts"); root.mkdir(parents=True, exist_ok=True)
for i in range(3):
    d = root / f"old{i}"; (d / "tts").mkdir(parents=True); (d / "tts/addon.json").write_text('{"id":"tts","version":"0.6.%d"}' % i)
    os.utime(d, (1000 + i, 1000 + i))
o.housekeeping()
left = [p.name for p in root.iterdir() if p.is_dir()]
assert len(left) == 1, left
out.append("1 backup")
# withdrawn version: removed (no backup to go back to) and refused
for p in list(root.iterdir()): shutil.rmtree(p) if p.is_dir() else p.unlink()
c = json.loads(os.environ["GOOD_CFG"]); c["addons"]["blocklist"] = [{"id": "tts", "version": "0.7.0", "why": "test"}]
(overrides_dir() / "config.json").write_text(json.dumps(c)); remote.config(refresh=True)
notes = o.housekeeping()
assert not (addon_code_dir() / "tts").exists() and any("withdrawn" in n for n in notes), notes
try:
    o.install_addon_package(os.environ["TTS_ZIP"]); raise SystemExit("blocked version installed")
except o.PackageError:
    pass
out.append("blocklist")
print("OK", ",".join(out))
'''
        env = dict(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"),
                   GOOD_CFG=json.dumps(cfg), TTS_ZIP=str(z["tts"]))
        r = py(script, env, cwd=tree)
        assert r.returncode == 0 and r.stdout.startswith("OK"), (r.stdout[-500:], r.stderr[-1500:])
        # a fresh start finds the downloaded add-on on its own
        (data / "overrides/config.json").write_text(json.dumps(cfg))
        r = py("from swale.addons import official as o; print(sorted((a.id, type(a).__name__) for a in o.official_addons()))",
               env, cwd=tree)
        assert "('images', 'AIImagesAddon')" in r.stdout and "('tts', 'MissingAddon')" in r.stdout, \
            (r.stdout, r.stderr[-800:])
        return r.stdout.strip()

    @check("Add-ons tab: a not-downloaded add-on says so and Install fetches it first")
    def _():
        from swale.settings import Settings
        from swale.ui.addons_tab import AddonsTab
        import swale.ui.addons_tab as atab
        old = official.official_addons
        atab.official_addons = lambda: [official.MissingAddon("tts"), *[a for a in old() if a.id != "tts"]]
        try:
            t = AddonsTab(Settings(TMP / "addons.json"), QStatusBar())
            card = t.cards["tts"]
            assert "Not downloaded" in card.badge.text(), card.badge.text()
            btns = [b.text() for b in card.findChildren(QAbstractButton)]
            assert "Install" in btns, btns
            t.shutdown()
        finally:
            atab.official_addons = old
        return "ok"

    @check("Add-on update: card shows 'Update available (x → y)' + Update button; update runs off the UI thread, "
           "keeps one backup, bad checksum keeps the old version; no offer when current / blocked")
    def _():
        assert not PKG_ERR, PKG_ERR
        tree = TMP / "tree-upd"
        shutil.copytree(ROOT / "swale", tree / "swale",
                        ignore=lambda d, names: [n for n in names if n == "__pycache__" or
                                                 (Path(d).name == "official" and n in ("tts", "images"))])
        home = TMP / "home3"
        (home / ".config").mkdir(parents=True)
        data = home / ".local/share/swale"
        (data / "overrides").mkdir(parents=True)
        zipf = pk / "swale-addon-tts-0.7.0.zip"
        old = TMP / "old-tts" / "swale-addon-tts-0.6.0.zip"
        old.parent.mkdir()
        with zipfile.ZipFile(zipf) as zi, zipfile.ZipFile(old, "w") as zo:
            for n in zi.namelist():
                b = zi.read(n)
                if n.endswith("addon.json"):
                    b = json.dumps({**json.loads(b), "version": "0.6.0"}).encode()
                zo.writestr(n, b)
        good = {"addons": {"blocklist": [], "tts": {"version": "0.7.0", "min_swale": "0.5.0",
                                                    "url": "file://" + str(zipf),
                                                    "sha256": trust.sha256(zipf.read_bytes()),
                                                    "size": zipf.stat().st_size}}}
        script = r"""
import json, os, sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication, QStatusBar
app = QApplication(["t"])
from swale.addons import official as o
from swale.core import remote
from swale.paths import addon_code_dir, backups_dir, overrides_dir
from swale.settings import Settings
from swale.ui import addons_tab as at
def pump(s, until):
    end = time.time() + s
    while time.time() < end:
        app.processEvents()
        if until(): return True
        time.sleep(0.02)
    return until()
def cfg(d): (overrides_dir() / "config.json").write_text(json.dumps(d)); remote.config(refresh=True)
good = json.loads(os.environ["GOOD_CFG"])
o.install_addon_package(os.environ["OLD_ZIP"])            # "installed 0.6.0", as on a 0.6 -> 0.7 machine
assert json.loads((addon_code_dir() / "tts/addon.json").read_text())["version"] == "0.6.0"
o.load_addon("tts")
from swale.addons.official.tts import TTSAmbienceAddon
TTSAmbienceAddon.is_installed = lambda self: True                 # as if its Kokoro runtime were set up
cfg(good)
st = QStatusBar()
tab = at.AddonsTab(Settings(Path(os.environ["HOME"]) / "s.json"), st)
c = tab.cards["tts"]
assert type(c.addon).__name__ == "TTSAmbienceAddon", type(c.addon)
assert "Update available (v0.6.0 → v0.7.0)" in c.badge.text(), c.badge.text()
assert c.btn_update.isVisibleTo(c) and c.btn.text() == "Remove" and "update available" in st.currentMessage(), st.currentMessage()
assert tab.check_updates() == ["tts"]
# a bad checksum: nothing changes, old version kept
bad = json.loads(json.dumps(good)); bad["addons"]["tts"]["sha256"] = "0" * 64
cfg(bad); c.refresh()
c.update()
assert c.job is not None and not c.btn_update.isVisibleTo(c)       # runs on a worker thread, UI stays alive
assert pump(60, lambda: c.job is None)
assert "Not updated" in c.state.text() and "checksum" in c.state.text(), c.state.text()
assert json.loads((addon_code_dir() / "tts/addon.json").read_text())["version"] == "0.6.0"
# the real update
cfg(good); c.refresh()
assert c.btn_update.isVisibleTo(c)
c.update()
assert pump(120, lambda: c.job is None)
assert c.state.text().startswith("✔") and "restart" in c.state.text().lower(), c.state.text()
assert json.loads((addon_code_dir() / "tts/addon.json").read_text())["version"] == "0.7.0"
bk = [p for p in backups_dir("addon-tts").iterdir() if p.is_dir()]
assert len(bk) == 1 and bk[0].name == "0.6.0", bk                  # exactly one backup: the old version
assert "after restart" in c.ver.text() and "Update available" not in c.badge.text() and not c.btn_update.isVisibleTo(c), (c.ver.text(), c.badge.text())
# a second update (still 0.6.0 running, 0.7.0 installed) is not offered; blocked / newer-Swale entries aren't either
assert at.update_offer("tts", "0.7.0") is None and at.update_offer("tts", "0.7.1") is None
assert at.update_offer("tts", "0.6.0")["version"] == "0.7.0"
b2 = json.loads(json.dumps(good)); b2["addons"]["blocklist"] = [{"id": "tts", "version": "0.7.0", "why": "x"}]
cfg(b2); assert at.update_offer("tts", "0.6.0") is None
b3 = json.loads(json.dumps(good)); b3["addons"]["tts"]["min_swale"] = "99.0"
cfg(b3); assert at.update_offer("tts", "0.6.0") is None
assert at.update_offer("nope", "0.1") is None and at.update_offer("tts", None) is None
tab.shutdown()
print("OK")
"""
        env = dict(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(data.parent),
                   GOOD_CFG=json.dumps(good), OLD_ZIP=str(old), QT_QPA_PLATFORM="offscreen",
                   SWALE_NO_FIRST_RUN="1", SWALE_NO_AUTOUPDATE="1")
        r = py(script, env, cwd=tree)
        assert r.returncode == 0 and r.stdout.strip().endswith("OK"), (r.stdout[-600:], r.stderr[-1800:])
        # and the built-in config already offers it (no network needed): the shipped config names 0.7.0
        assert json.loads((ROOT / "swale/remote_default.json").read_text())["addons"]["tts"]["version"] == "0.7.0"
        return "0.6.0 → 0.7.0, 1 backup"

    # ================================================================ AI Images
    from swale.addons.official.images import generate, getmodels as gm, gpu, workflows as wf
    from swale.addons.official.base import OfficialAddon, PipProgress

    @check("model lists are filtered by type and role (never empty); Show all files lists everything")
    def _():
        ck = ["sdxl_base.safetensors", "anima-preview.safetensors", "flux1-dev-fp8.safetensors", "ponyV6.safetensors"]
        assert wf.filter_files(ck, "checkpoint", "model") == ["sdxl_base.safetensors", "ponyV6.safetensors"]
        assert wf.filter_files(["anima-x.safetensors", "krea2.safetensors"], "anima", "model") == ["anima-x.safetensors"]
        te = ["qwen3vl_4b_fp8_scaled.safetensors", "clip_l.safetensors", "t5xxl_fp8.safetensors", "qwen_3_06b_base.safetensors"]
        assert wf.filter_files(te, "diffusion", "clip", "krea2") == ["qwen3vl_4b_fp8_scaled.safetensors"]
        assert wf.filter_files(te, "diffusion", "clip", "flux") == ["clip_l.safetensors", "t5xxl_fp8.safetensors"]
        assert wf.filter_files(te, "anima", "clip") == ["qwen_3_06b_base.safetensors"]
        assert wf.filter_files(["odd.safetensors"], "anima", "model") == ["odd.safetensors"]     # never empty
        assert wf.filter_files(None, "checkpoint", "model") is None
        return "ok"

    def graph(t, p_extra):
        s = wf.normalize({"type": t})
        s["per_type"][t].update(p_extra)
        return wf.build_graph(s, 1)

    @check("Prediction: eps / v-prediction / zsnr add ModelSamplingDiscrete; Auto reads the file name")
    def _():
        g = graph("checkpoint", {"model": "sdxl.safetensors", "prediction": "auto"})
        assert "sampling" not in g
        g = graph("checkpoint", {"model": "noobai-vpred-1.0.safetensors", "prediction": "auto"})
        assert g["sampling"]["class_type"] == "ModelSamplingDiscrete" and g["sampling"]["inputs"]["zsnr"] is False
        g = graph("checkpoint", {"model": "x.safetensors", "prediction": "v_prediction_zsnr"})
        assert g["sampling"]["inputs"] == {"model": ["ckpt", 0], "sampling": "v_prediction", "zsnr": True}
        users = [n for n in g.values() if ["sampling", 0] in n["inputs"].values()]
        assert users, "nothing uses the sampling node"
        assert wf.prediction_for({"model": "y-vpred-zsnr.safetensors"}) == "v_prediction_zsnr"
        assert wf.prediction_for({"model": "y.safetensors", "prediction": "eps"}) == "eps"
        return "ok"

    @check(".gguf models load with UnetLoaderGGUF (diffusion + Anima); listed when ComfyUI-GGUF is there")
    def _():
        g = graph("diffusion", {"model": "flux1-schnell-Q4_K_S.gguf", "clip": "t5.safetensors", "clip_type": "flux",
                                "vae": "ae.safetensors"})
        loaders = [n for n in g.values() if n["class_type"] == "UnetLoaderGGUF"]
        assert loaders and loaders[0]["inputs"]["unet_name"] == "flux1-schnell-Q4_K_S.gguf", g
        assert not [n for n in g.values() if n["class_type"] == "UNETLoader"]
        g = graph("anima", {"model": "anima-q8.gguf"})
        assert [n for n in g.values() if n["class_type"] == "UnetLoaderGGUF"]
        info = {"UNETLoader": {"input": {"required": {"unet_name": [["a.safetensors"]]}}},
                "UnetLoaderGGUF": {"input": {"required": {"unet_name": [["b.gguf"]]}}}}
        assert wf.diffusion_files(info) == ["a.safetensors", "b.gguf"], wf.diffusion_files(info)
        return "ok"

    @check("live preview: ComfyUI's binary preview frames decode (event 1 and 4); other frames ignored")
    def _():
        jpg = b"\xff\xd8\xff\xe0" + b"x" * 20
        png = b"\x89PNG\r\n\x1a\n" + b"y" * 20
        assert generate.parse_preview(struct.pack(">II", 1, 1) + jpg) == jpg
        meta = json.dumps({"node_id": "9"}).encode()
        assert generate.parse_preview(struct.pack(">II", 4, len(meta)) + meta + png) == png
        assert generate.parse_preview(struct.pack(">II", 3, 1) + jpg) is None
        assert generate.parse_preview(b"\x00") is None and generate.parse_preview("text") is None
        from swale.addons.official.images import engine
        import inspect
        assert "--preview-method" in inspect.getsource(engine)
        return "ok"

    @check("viewer shows the picture's real pixel size")
    def _():
        from PySide6.QtGui import QImage
        from swale.addons.official.images import viewer
        p = TMP / "pic.png"
        img = QImage(64, 48, QImage.Format_RGB32)
        img.fill(0)
        img.save(str(p))
        assert viewer.image_size(str(p)) == (64, 48)
        txt = viewer.describe({"file": str(p), "path": str(p), "settings": {"width": 1024, "height": 1024}})
        assert "64 × 48" in txt, txt
        return txt.replace("\n", " | ")[:120]

    @check("Get models: Civitai / civitai.red / Hugging Face / direct links, folders, companions, starter tiers")
    def _():
        L = gm.parse_link
        assert L("https://civitai.com/models/4384/dreamshaper") == {"site": "civitai", "host": "civitai.com",
                                                                   "model_id": "4384", "version_id": ""}
        assert L("civitai.red/models/1/x?modelVersionId=22")["version_id"] == "22"
        assert L("https://civitai.com/api/download/models/128713")["version_id"] == "128713"
        assert L("https://huggingface.co/city96/FLUX.1-schnell-gguf/blob/main/flux1-schnell-Q4_K_S.gguf") == \
            {"site": "hf", "repo": "city96/FLUX.1-schnell-gguf", "rev": "main", "path": "flux1-schnell-Q4_K_S.gguf"}
        assert L("https://huggingface.co/a/b/tree/main/split_files")["dir"] == "split_files"
        assert L("https://huggingface.co/datasets/a/b")["site"] == ""
        assert L("https://example.org/m.safetensors")["site"] == "direct" and L("https://example.org/")["site"] == ""
        assert gm.folder_for("flux1-schnell-Q4_K_S.gguf") == "diffusion_models"
        assert gm.folder_for("x.safetensors", "lora") == "loras" and gm.folder_for("ae.safetensors") == "vae"
        assert gm.folder_for("qwen_3_06b_base.safetensors") == "text_encoders"
        assert gm.folder_for("x.safetensors", "checkpoint", "Flux.1 D") == "diffusion_models"
        assert gm.folder_for("x.safetensors", "checkpoint", "SDXL 1.0") == "checkpoints"
        assert {c["name"] for c in gm.companions_for("krea2_turbo_fp8.safetensors")} >= {"qwen3vl_4b_fp8_scaled.safetensors"}
        t8, t12, t16 = (gm.starters_for(t) for t in (8, 12, 16))
        n12 = " ".join(m["name"] for m in t12)
        assert t8 and t16 and "Krea 2" in n12 and "GGUF" in n12 and "Flux" in n12, n12
        assert all(m.get("files") and all(f.get("url", "").startswith("https://") and f.get("size") for f in m["files"])
                   for m in t8 + t12 + t16)
        return f"{len(t8)}/{len(t12)}/{len(t16)} starter models"

    @check("Get models keys: stored only locally (0600), sent only to their own site, dropped on redirects elsewhere")
    def _():
        gm.save_keys("civ-KEY", "hf-KEY")
        p = gm.keys_path()
        if sys.platform != "win32":
            assert (p.stat().st_mode & 0o777) == 0o600, oct(p.stat().st_mode)
        assert gm.load_keys() == {"civitai": "civ-KEY", "hf": "hf-KEY"}
        assert gm.auth_headers("https://civitai.red/api/download/models/1") == {"Authorization": "Bearer civ-KEY"}
        assert gm.auth_headers("https://huggingface.co/a/b/resolve/main/x") == {"Authorization": "Bearer hf-KEY"}
        assert gm.auth_headers("https://example.org/x") == {}
        s = _Server({"/start": (302, {"Location": "http://localhost:PORT/cdn"}, b""),
                     "/cdn": (200, {}, b"file")})
        try:
            with gm.open_url(f"http://127.0.0.1:{s.port}/start", {"Authorization": "Bearer secret"}) as r:
                assert r.read() == b"file"
            first, cdn = s.seen[0][1], s.seen[-1][1]
            assert first.get("Authorization") == "Bearer secret"
            assert "Authorization" not in cdn, cdn
        finally:
            s.close()
        gm.save_keys("", "")
        assert not p.exists()
        return "ok"

    @check("AMD on Windows: AMD's own PyTorch picked by card; newest torch + matching torchvision; offline fallback")
    def _():
        tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
        pages = {
            "torch": "".join(f'<a href="x">torch-{v}%2Brocm10.2.0-{tag}-{tag}-win_amd64.whl</a>\n'
                             for v in ("2.13.0", "2.14.0", "2.15.0")),
            "torchvision": "".join(f'<a>torchvision-{v}%2Brocm10.2.0-{tag}-{tag}-win_amd64.whl</a>\n'
                                   for v in ("0.28.0", "0.29.0")),
        }

        class R:
            def __init__(self, b):
                self.b = b

            def read(self):
                return self.b.encode()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(u, timeout=0):
            return R(pages[u.rstrip("/").rsplit("/", 1)[-1]])
        c = gpu.choose_torch(gpu.GpuInfo("amd", "AMD Radeon RX 9070 XT"), "win32")
        assert c.flavor == "rocm-win" and c.gfx == "gfx1201", c
        assert gpu.amd_windows_pins(c, opener) == ["torch[device-gfx1201]==2.14.0+rocm10.2.0",
                                                   "torchvision==0.29.0+rocm10.2.0"]

        def offline(u, timeout=0):
            raise OSError("offline")
        assert gpu.amd_windows_pins(c, offline) == ["torch[device-gfx1201]", "torchvision"]
        p = gpu.choose_torch(gpu.GpuInfo("amd", "AMD Radeon 780M Graphics"), "win32")
        assert p.flavor == "rocm-win" and "preview" in p.note
        return "pins + fallback"

    @check("Linux built-in AMD graphics: gfx from the ROCm driver, HSA override, graphics test + CPU fallback wording")
    def _():
        assert gpu.gfx_from_version(110003) == "gfx1103" and gpu.gfx_from_version(90012) == "gfx90c"
        assert gpu.gfx_from_version(110001) == "gfx1101"
        kfd = TMP / "kfd"
        (kfd / "0").mkdir(parents=True)
        (kfd / "0/properties").write_text("cpu_cores_count 16\nsimd_count 0\ngfx_target_version 0\n")
        (kfd / "1").mkdir()
        (kfd / "1/properties").write_text("simd_count 24\ngfx_target_version 110003\nlocal_mem_size 536870912\n")
        got = gpu.linux_amd_gfx(kfd)
        assert got and got[0][0] == "gfx1103", got
        c = gpu.choose_torch(gpu.GpuInfo("amd", "AMD Radeon 780M Graphics", None, 0, "gfx1103", True), "linux")
        assert c.flavor.startswith("rocm") and c.env.get("HSA_OVERRIDE_GFX_VERSION") == "11.0.0", c
        assert "processor" in c.note and "test" in c.note
        assert gpu.vram_tier(gpu.GpuInfo("amd", "780M", None, 0, "gfx1103", True)) == 8
        assert gpu.vram_tier(gpu.GpuInfo("nvidia", "RTX 4070", (12, 4), 12 * 2 ** 30)) == 12
        assert gpu.vram_tier(gpu.GpuInfo("nvidia", "RTX 4090", (12, 4), 24 * 2 ** 30)) == 16
        from swale.addons.official.images import private
        import inspect
        src = inspect.getsource(private)
        assert "cpu_fallback" in src and "gpu_test" in src
        return "ok"

    @check("PyTorch install: live pip progress; pip's temp + cache inside Swale's folder; free-space check")
    def _():
        seen = []
        pp = PipProgress(lambda f, t: seen.append((f, t)))
        assert pp.feed("Collecting torch") is False
        assert pp.feed("  Downloading torch-2.9.0-cp314-cp314-manylinux_2_28_x86_64.whl (2.5 GB)") is False
        assert pp.feed("Progress 1048576 of 2500000000") is True
        assert pp.feed("Progress 2500000000 of 2500000000") is True
        fr = [f for f, _t in seen]
        assert fr == sorted(fr) and fr[-1] > 0 and "torch" in seen[-1][1] and "%" in seen[-1][1], seen
        env = OfficialAddon.pip_env()
        for k in ("TMPDIR", "TEMP", "TMP", "PIP_CACHE_DIR"):
            assert env[k].startswith(str(data_dir())), (k, env[k])
        a = OfficialAddon.__new__(OfficialAddon)
        a.name = "Test"
        a.pip_need_bytes = 1
        type(a).runtime_dir = property(lambda self: TMP / "rt")
        try:
            a.check_free_space()
            try:
                a.check_free_space(10 ** 18)
                raise AssertionError("no space error")
            except RuntimeError as e:
                assert "Not enough free space" in str(e)
        finally:
            del type(a).runtime_dir
        import inspect
        from swale.addons.official import base
        assert "--progress-bar" in inspect.getsource(base)
        return seen[-1][1]

    # ================================================================ UI fixes
    @check("Downloader: Paste / Download right under the links; 'Browser cookies' label beside its dropdown")
    def _():
        from swale.settings import Settings
        from swale.ui.downloader_tab import DownloaderTab
        t = DownloaderTab(Settings(TMP / "dlt.json"), QStatusBar())
        t.resize(1100, 900)
        t.show()
        pump(app, 0.5)
        urls_y = t.urls.mapTo(t, t.urls.rect().bottomLeft()).y()
        paste_y = t.btn_paste.mapTo(t, t.btn_paste.rect().topLeft()).y()
        go_y = t.go.mapTo(t, t.go.rect().topLeft()).y()
        audio_y = t.rb_audio.mapTo(t, t.rb_audio.rect().topLeft()).y()
        assert urls_y <= paste_y < audio_y and abs(go_y - paste_y) < 4, (urls_y, paste_y, go_y, audio_y)
        lab = t.cookies_label
        assert lab.text() == "Browser cookies" and lab.buddy() is t.cookies
        from PySide6.QtWidgets import QHBoxLayout
        rows = [ly for ly in t.findChildren(QHBoxLayout) if ly.indexOf(lab) >= 0]
        assert rows and rows[0].indexOf(t.cookies) == rows[0].indexOf(lab) + 1, "label not beside its dropdown"
        t.hide()
        if hasattr(t, "shutdown"):
            t.shutdown()
        return "ok"

    @check("no button loses an '&' to a keyboard shortcut (update dialog 'Download && install')")
    def _():
        from swale.core import app_update as au
        from swale.ui.update_dialog import UpdateDialog
        info = au.UpdateInfo("update", "Swale 9.9.9 is available.", latest="9.9.9", method="appimage",
                             core_asset={"name": "swale-core-9.9.9-rt2.zip", "size": 900_000},
                             assets=[{"name": "Swale-9.9.9-x86_64.AppImage", "size": 120_000_000}])
        d = UpdateDialog(checker=lambda: info)
        d.method = "appimage"
        pump(app, 3, until=lambda: d.info is not None)
        import re as _re
        bad = [b.text() for b in d.findChildren(QAbstractButton) if _re.search(r"(?<!&)&(?!&)\s", b.text())]
        assert not bad, bad
        assert any(b.text().startswith("Download && install") for b in d.findChildren(QAbstractButton))
        d.close()
        src = "".join(p.read_text() for p in (ROOT / "swale").rglob("*.py"))
        assert not _re.search(r'QPushButton\(f?"[^"]*[^&]& [^"]*"', src)
        return "ok"

    @check("AppImage: 'Add Swale to app menu' / 'Remove from app menu' write and remove the launcher entry")
    def _():
        from swale.platform import shortcuts
        from swale.settings import Settings
        from swale.ui.settings_tab import SettingsTab
        fake = TMP / "Swale-0.7.0-x86_64.AppImage"
        fake.write_text("#!/bin/sh\n")
        fake.chmod(0o755)
        os.environ["APPIMAGE"] = str(fake)
        try:
            st = SettingsTab(Settings(TMP / "st.json"), QStatusBar(), desktop=TMP / "Desktop", components=[],
                             synchronous=True)
            st.app_menu(False)
            st.refresh_app_menu()
            assert not shortcuts.appimage_launcher_registered() and st.btn_menu_add.isEnabled()
            st.app_menu(True)
            st.refresh_app_menu()
            entry = shortcuts.appimage_entry_path()
            assert shortcuts.appimage_launcher_registered() and str(fake) in entry.read_text()
            assert not st.btn_menu_add.isEnabled() and st.btn_menu_remove.isEnabled()
            st.app_menu(False)
            st.refresh_app_menu()
            assert not entry.exists() and "Not in the app menu" in st.menu_state.text()
            st.shutdown()
        finally:
            os.environ.pop("APPIMAGE", None)
        return "add / remove"

    @check("Settings → Online fixes & tips: switches saved, overrides folder made with a README")
    def _():
        from swale.settings import Settings
        from swale.ui.settings_tab import SettingsTab
        s = Settings(TMP / "st2.json")
        st = SettingsTab(s, QStatusBar(), desktop=TMP / "Desktop", components=[], synchronous=True)
        assert st.chk_remote.isChecked() and st.chk_hotfix.isChecked() and st.chk_yt_auto.isChecked()
        st.chk_remote.setChecked(False)
        assert s.get("remote_config") is False
        st.chk_remote.setChecked(True)
        opened = []
        import swale.ui.settings_tab as stm
        old = getattr(stm, "open_path", None)
        stm.open_path = lambda p: opened.append(p)
        try:
            st.open_overrides()
        finally:
            if old is not None:
                stm.open_path = old
        assert (overrides_dir() / "README.txt").exists() and "snippets.json" in (overrides_dir() / "README.txt").read_text()
        st.shutdown()
        return "ok"

    @check("Windows taskbar: shortcuts carry Swale's AppUserModelID (launcher --set-aumid, installer calls it)")
    def _():
        c = (ROOT / "packaging/windows/launcher.c").read_text()
        assert "--set-aumid" in c and "PKEY_AppUserModel_ID" in c and "SetCurrentProcessExplicitAppUserModelID" in c
        nsi = next((ROOT / "packaging/windows").glob("*.nsi")).read_text()
        assert nsi.count("--set-aumid") >= 3, nsi.count("--set-aumid")
        sh = (ROOT / "packaging/windows/build-windows.sh").read_text()
        assert "-lole32" in sh and "-luuid" in sh
        return "ok"

    @check("yt-dlp weekly auto-update: due after a week, only Swale's own copy, switchable")
    def _():
        from swale.core import autoupdate
        from swale.settings import Settings
        s = Settings(TMP / "au.json")
        now = time.time()
        assert autoupdate.ytdlp_due(s, now)
        s.set("ytdlp_auto_checked", now - 3600)
        assert not autoupdate.ytdlp_due(s, now)
        s.set("ytdlp_auto_checked", now - 8 * 86400)
        assert autoupdate.ytdlp_due(s, now)
        s.set("ytdlp_source", "system")
        assert not autoupdate.ytdlp_due(s, now)
        s.set("ytdlp_source", "auto")
        s.set("ytdlp_auto_update", False)
        assert not autoupdate.ytdlp_due(s, now)
        return "ok"

    @check("your own manual pages in the overrides folder replace or add to Swale's")
    def _():
        from swale.core import manual
        d = overrides_dir() / "notes"
        d.mkdir(parents=True, exist_ok=True)
        (d / "20-downloader.md").write_text("---\ntitle: My downloader\norder: 20\n---\n# My downloader {#mine}\n\nhello\n")
        (d / "95-extra.md").write_text("---\ntitle: Extra\n---\n# Extra page {#extra}\n\nmore\n")
        try:
            titles = [t.title for t in manual.topics("linux", addon_dirs=[])]
            assert "My downloader" in titles and "Extra" in titles and "Downloader" not in titles, titles
        finally:
            shutil.rmtree(d)
        titles = [t.title for t in manual.topics("linux", addon_dirs=[])]
        assert "My downloader" not in titles
        return ", ".join(titles)

    @check("notes describe 0.7.0: what's new, online fixes, separate add-ons, Get models, AMD")
    def _():
        from swale.ui.notes_tab import notes_html
        w, lx = notes_html("win32"), notes_html("linux")
        for s in ("new in 0.7.0", 'id="online-fixes"', "not part of the Swale download", "Get models",
                  "Hot-fixes", "Overrides folder", "v-prediction", "Live preview"):
            assert s in lx, s
        assert "%LOCALAPPDATA%" in w and "AppImage" not in w and "pacman" not in w
        assert "HSA_OVERRIDE_GFX_VERSION" in lx
        return "ok"

    @check("repo is generic: zero personal names / project-specific strings")
    def _():
        import re
        bad = re.compile("|".join(["ly" + "ri", "wr" + "en", "/home/s" + "il", r"\bs" + r"il\b", "cachyos-" + "vector",
                                   "swale-signing" + "-key"]), re.I)
        hits = []
        n = 0
        for p in ROOT.rglob("*"):
            if p.is_dir() or any(x in p.parts for x in (".venv", "__pycache__", ".git")) or p.suffix in (".png", ".ico"):
                continue
            try:
                txt = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            n += 1
            for i, line in enumerate(txt.splitlines(), 1):
                if bad.search(line):
                    hits.append(f"{p.relative_to(ROOT)}:{i}")
        assert not hits, hits[:10]
        return f"0 hits in {n} files"

    print(f"Swale {V} 0.7 feature tests (Python {sys.version.split()[0]})")
    ok = sum(1 for _n, good, _i in results if good)
    print(f"{ok}/{len(results)} passed")
    for name, good, info in results:
        if not good:
            print(f"FAILED: {name}\n{info}")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
