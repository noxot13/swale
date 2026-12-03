"""Swale 0.8.0 bug-fix tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_v08

One check (or more) per finding of the 0.7.0 review: queue worker errors, queue.json saves,
container-change hangs, helper processes counted as starts, hot-fix notes / removal / retry,
settings persistence, one Swale at a time, core-update confirmation, checksums, the update
dialog and Components panel, add-on install locking, recorder stalls, AI Images poller and the
"416" model-download retry. Everything is local - no network; signed files use a throw-away key.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-v08-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1",
                  SWALE_NO_AUTOUPDATE="1", SWALE_NO_REMOTE="1")
for k in ("APPIMAGE", "APPDIR", "SWALE_BIN", "SWALE_EXE", "SWALE_NO_CORE_UPDATE", "SWALE_REMOTE_URL", "SWALE_CHILD",
          "SWALE_ALLOW_MULTIPLE"):
    os.environ.pop(k, None)
sys.path.insert(0, str(ROOT))
(HOME / ".config").mkdir(parents=True)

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


def py(code: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300,
                          cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(ROOT), **(env or {})))


def fake_ytdlp() -> Path:
    src = (ROOT / "tests/test_v05.py").read_text(encoding="utf-8")
    body = re.search(r"FAKE_YTDLP = r'''(.*?)'''", src, re.S).group(1)
    p = TMP / "yt-dlp"
    p.write_text(body.replace("#!PYTHON", "#!" + sys.executable))
    p.chmod(0o755)
    return p


class _Server:
    """routes = {path: (status, headers, body)}; headers are sent as given (Content-Length too)."""

    def __init__(self, routes):
        self.routes = routes
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                st, hd, b = outer.routes.get(self.path.split("?")[0], (404, {}, b"nope"))
                self.send_response(st)
                for k, v in hd.items():
                    self.send_header(k, v)
                if "Content-Length" not in hd:
                    self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def main() -> int:  # noqa: C901
    from PySide6.QtWidgets import QApplication
    app = QApplication(["swale-test"])
    import swale
    from swale.core import trust
    V = swale.__version__

    @check("version 0.8.0 everywhere; AI Images add-on 0.8.0 (needs Swale 0.7.0), TTS add-on unchanged 0.7.0")
    def _():
        assert V == "0.8.0", V
        assert f'version = "{V}"' in (ROOT / "pyproject.toml").read_text()
        assert f"pkgver={V}" in (ROOT / "packaging/aur/PKGBUILD").read_text()
        assert f'#define AppVersion "{V}"' in (ROOT / "packaging/swale.iss").read_text()
        assert f"Version {V}" in (ROOT / "README.md").read_text()
        assert f"## {V}" in (ROOT / "CHANGELOG.md").read_text()
        img = json.loads((ROOT / "swale/addons/official/images/addon.json").read_text())
        tts = json.loads((ROOT / "swale/addons/official/tts/addon.json").read_text())
        assert (img["version"], img["min_swale"]) == ("0.8.0", "0.7.0"), img
        assert tts["version"] == "0.7.0", tts
        for cfgp in (ROOT / "swale/remote_default.json", ROOT / "remote/config.json"):
            cfg = json.loads(cfgp.read_text())
            e = cfg["addons"]["images"]
            assert e["version"] == "0.8.0" and e["url"].endswith("/v0.8.0/swale-addon-images-0.8.0.zip"), e
            assert e.get("sha256") and e.get("size"), e
        return V

    # ================================================================ #1 #2 #15 queue
    from swale.core import queue_manager as qm
    from swale.settings import Settings
    fake = fake_ytdlp()

    def make_qm(name="dl"):
        return qm.QueueManager(Settings(TMP / f"{name}-settings.json"), lambda: str(fake))

    @check("#1 queue: an item whose folder can't be made fails with an explanation; the queue goes on")
    def _():
        q = make_qm("q1")
        blocker = TMP / "not-a-folder"
        blocker.write_text("x")
        q.add_urls(["https://www.youtube.com/watch?v=bad1"], dict(kind="audio", quality="orig",
                                                                 out_dir=str(blocker / "sub"), subtitles=False),
                   autostart=False)
        q.add_urls(["https://www.youtube.com/watch?v=v1"], dict(kind="audio", quality="orig",
                                                               out_dir=str(TMP / "Music1"), subtitles=False),
                   autostart=False)
        pump(app, 15, until=lambda: q._expanding == 0 and len(q.items) == 2)
        q.start()
        ok = pump(app, 40, until=lambda: not q.running and all(i.status in (qm.DONE, qm.FAILED) for i in q.items))
        st = [(i.url[-4:], i.status, i.detail) for i in q.items]
        assert ok, st
        bad = next(i for i in q.items if i.url.endswith("bad1"))
        good = next(i for i in q.items if i.url.endswith("v1"))
        assert bad.status == qm.FAILED and good.status == qm.DONE, st
        assert bad.detail, st
        return f"bad folder: {bad.status} ({bad.detail!r}); other link: {good.status}"

    @check("#2 queue.json: many saves at once from several threads never fail and leave a valid file")
    def _():
        q = make_qm("q2")
        q.items = [qm.QueueItem(url=f"u{i}", title=f"t{i}") for i in range(50)]
        errs = []

        def hammer():
            try:
                for _ in range(40):
                    q.save()
            except Exception as e:  # noqa: BLE001
                errs.append(e)
        ts = [threading.Thread(target=hammer) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert not errs, errs[:2]
        qp = q.path
        if True:
            data = json.loads(Path(qp).read_text())
            assert len(data.get("items", data) if isinstance(data, dict) else data) == 50
            left = [p.name for p in Path(qp).parent.glob("queue*.tmp")]
            assert not left, left
        q.items = []          # the next queue manager reads the same queue.json
        q.save()
        return "320 concurrent saves, no error"

    @check("#15 queue: Start while the worker is still stopping doesn't block the GUI and resumes by itself")
    def _():
        q = make_qm("q3")
        q.add_urls(["https://www.youtube.com/watch?v=slow1"], dict(kind="audio", quality="orig",
                                                                  out_dir=str(TMP / "Music3"), subtitles=False))
        pump(app, 15, until=lambda: q.items and q.items[0].status == qm.DOWNLOADING)
        q.pause()
        t0 = time.time()
        q.start()
        took = time.time() - t0
        assert took < 1.0, f"start() blocked {took:.1f}s"
        ok = pump(app, 20, until=lambda: q.running)
        q.clear_all()
        t0 = time.time()
        pump(app, 5, until=lambda: not q.running)
        return f"start() returned in {took * 1000:.0f} ms; running again: {ok}; cleared"

    # ================================================================ #3 container change
    @check("#3 container change: ffmpeg's flood of messages can't fill the pipe and hang")
    def _():
        from swale.core import containers
        script = TMP / "chatty.py"
        script.write_text("import sys\nfor i in range(40000): sys.stderr.write('frame=%d fps=30 q=28.0 size=1kB\\n' % i)\n")
        t0 = time.time()
        res = {}
        th = threading.Thread(target=lambda: res.update(r=containers._run([sys.executable, str(script)])), daemon=True)
        th.start()
        th.join(30)
        assert not th.is_alive(), "hung"
        ok, err = res["r"]
        assert ok, err[-200:]
        src = (ROOT / "swale/core/containers.py").read_text()
        assert '"-nostdin"' in src and '"-loglevel", "error"' in src
        return f"1.5 MB of messages in {time.time() - t0:.1f}s"

    # ================================================================ #4 #5 #6 hot-fixes
    from swale.core import hotfix

    def make_hotfix(hid, rel="swale/core/markdown.py", extra=b"\nHOTFIX_MARK = 8\n"):
        d = TMP / f"hf{hid}-{time.time_ns()}"
        d.mkdir()
        z = d / f"swale-hotfix-{V}-{hid}.zip"
        code = (ROOT / rel).read_bytes() + extra
        man = {"swale": V, "id": hid, "about": "test fix", "files": {rel: trust.sha256(code)},
               "check": [rel[:-3].replace("/", ".")]}
        raw = json.dumps(man).encode()
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("hotfix.json", raw)
            zf.writestr("hotfix.json.sig", sig_of(raw))
            zf.writestr("files/" + rel, code)
        return z

    code = "import swale, swale.core.markdown as m; print(swale.HOTFIX, swale.HOTFIX_FAILED, getattr(m, 'HOTFIX_MARK', 0))"

    @check("#4 Swale's own helper processes (SWALE_CHILD=1) don't count as starts of a hot-fix on trial")
    def _():
        man = hotfix.install(make_hotfix(1))     # its own self-check ran as a helper too
        st = json.loads((Path(hotfix.active()["dir"]) / "state.json").read_text())
        assert st.get("starts", 0) == 0, st
        for _ in range(5):
            r = py(code, {"SWALE_CHILD": "1"})
            assert r.stdout.strip() == "1 0 8", r.stdout + r.stderr[-300:]
        st = json.loads((Path(hotfix.active()["dir"]) / "state.json").read_text())
        assert st.get("starts", 0) == 0 and st["status"] == "trial", st
        assert py(code).stdout.strip() == "1 0 8"           # a real start still counts
        st = json.loads((Path(hotfix.active()["dir"]) / "state.json").read_text())
        assert st["starts"] == 1, st
        # every spawn site marks its child
        for rel in ("swale/core/hotfix.py", "swale/core/core_update.py", "swale/addons/official/__init__.py",
                    "swale/core/recorder.py"):
            assert 'SWALE_CHILD="1"' in (ROOT / rel).read_text(), rel
        return f"hot-fix {man['id']}: 5 helper runs, starts still 0; 1 real start counted"

    @check("known: hot-fix loader copes with a missing state.json (no silent KeyError)")
    def _():
        (Path(hotfix.active()["dir"]) / "state.json").unlink()
        r = py(code)
        assert r.stdout.strip() == "1 0 8", r.stdout + r.stderr[-300:]
        return "applied, state.json written again"

    @check("#5 the 'hot-fix switched off' note is text (it was a number that crashed showMessage)")
    def _():
        for _ in range(3):
            py(code)
        r = py(code)
        assert r.stdout.strip() == "0 1 0", r.stdout
        src = (ROOT / "swale/app.py").read_text()
        assert "was switched off because Swale didn't start cleanly" in src
        assert "showMessage(str(" in src
        return "HOTFIX_FAILED=1 -> readable note"

    @check("known + #6: Remove works for a switched-off fix, Switch on again works, removed fixes stay removed")
    def _():
        from swale.core import remote
        from swale.paths import overrides_dir
        h = hotfix.installed()[0]
        assert h["status"] == "bad" and hotfix.active() is None
        msg = hotfix.retry()
        assert "switched on again" in msg and hotfix.active()["id"] == 1
        assert py(code).stdout.strip() == "1 0 8"
        assert "removed" in hotfix.remove()
        assert not hotfix.installed() and 1 in hotfix.removed_ids()
        # the online list still lists it: not offered again
        overrides_dir().mkdir(parents=True, exist_ok=True)
        (overrides_dir() / "config.json").write_text(json.dumps({"hotfixes": [
            {"swale": V, "id": 1, "url": "https://example.invalid/fix1.zip", "sha256": "0" * 64}]}))
        remote.config(refresh=True)
        assert hotfix.pending_from_remote() is None
        # a newer one is still offered; installing a removed one by file is allowed again
        (overrides_dir() / "config.json").write_text(json.dumps({"hotfixes": [
            {"swale": V, "id": 2, "url": "https://example.invalid/fix2.zip", "sha256": "0" * 64}]}))
        remote.config(refresh=True)
        assert (hotfix.pending_from_remote() or {}).get("id") == 2
        hotfix.install(make_hotfix(1))
        assert 1 not in hotfix.removed_ids()
        hotfix.remove()
        (overrides_dir() / "config.json").unlink()
        remote.config(refresh=True)
        return "retry -> trial; removed id 1 not re-offered; id 2 offered"

    @check("known: the Settings card enables Remove for a switched-off fix and shows Switch on again")
    def _():
        from swale.ui.settings_tab import SettingsTab
        hotfix.install(make_hotfix(3))
        d = Path(hotfix.installed()[0]["dir"])
        st = json.loads((d / "state.json").read_text())
        st["status"] = "bad"
        (d / "state.json").write_text(json.dumps(st))
        try:
            tab = SettingsTab(Settings(TMP / "st-settings.json"))
        except TypeError:
            tab = SettingsTab(Settings(TMP / "st-settings.json"), None)
        tab.refresh_online()
        assert tab.btn_hotfix_remove.isEnabled()
        assert not tab.btn_hotfix_retry.isHidden()
        assert "switched off" in tab.online_state.text()
        tab.retry_hotfix()
        assert tab.btn_hotfix_retry.isHidden() and hotfix.active()["id"] == 3
        tab.remove_hotfix()
        assert not hotfix.installed()
        tab.deleteLater()
        return "Remove enabled, retry button shown and working"

    # ================================================================ #7 settings
    @check("#7 settings: identical saves skipped, .bak kept, damaged file -> last good copy, odd files don't crash")
    def _():
        p = TMP / "s7" / "settings.json"
        p.parent.mkdir()
        s = Settings(p)
        s.set("downloader_quality", "720p")
        assert s.save() is True and s.save() is False
        s.set("downloader_quality", "1080p")
        assert s.save() is True
        assert json.loads((p.parent / "settings.json.bak").read_text())["downloader_quality"] == "720p"
        p.write_text('{"downloader_quality": "10')            # half-written
        s2 = Settings(p)
        assert s2.get("downloader_quality") == "720p", s2.get("downloader_quality")
        assert "damaged" in s2.load_note and list(p.parent.glob("settings.damaged-*.json"))
        p.write_text("[1, 2, 3]")
        Settings(p)                                            # a list: defaults, no crash
        p.write_text(json.dumps({"settings_version": "abc", "downloader_quality": "480p"}))
        s3 = Settings(p)
        assert s3.get("downloader_quality") == "480p"
        return s2.load_note

    @check("#7 settings: the window saves every few seconds, on aboutToQuit and on SIGTERM - not only on close")
    def _():
        src = (ROOT / "swale/app.py").read_text()
        assert "aboutToQuit.connect(w.final_save)" in src and "_autosave_timer" in src
        assert "signal.SIGTERM" in src or "SIGTERM" in src
        # a real Swale killed with SIGTERM still writes its settings
        cfg = TMP / "sigterm-cfg"
        env = dict(os.environ, XDG_CONFIG_HOME=str(cfg), XDG_DATA_HOME=str(TMP / "sigterm-data"),
                   PYTHONPATH=str(ROOT), SWALE_ALLOW_MULTIPLE="1")
        p = subprocess.Popen([sys.executable, "-m", "swale"], cwd=str(ROOT), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        f = cfg / "swale" / "settings.json"
        t0 = time.time()
        time.sleep(6)
        p.terminate()
        rc = p.wait(30)
        assert f.exists(), f"no settings.json after SIGTERM (rc {rc})"
        assert json.loads(f.read_text()).get("window_geometry"), "geometry not saved"
        return f"exit {rc} after {time.time() - t0:.0f}s, settings.json written"

    # ================================================================ #8 single instance
    @check("#8 one Swale at a time: a second start brings the first to the front (and its tab) and quits")
    def _():
        from swale.platform.instance import SingleInstance
        inst = SingleInstance()
        assert inst.acquire()
        assert inst.listen()
        got = []
        inst.message.connect(got.append)
        p = subprocess.Popen([sys.executable, "-c",
                              "from PySide6.QtCore import QCoreApplication; a = QCoreApplication([]);\n"
                              "from swale.platform.instance import SingleInstance, tell_running\n"
                              "print(SingleInstance().acquire(), tell_running('tab:Notes'))"],
                             cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(ROOT)), stdout=subprocess.PIPE, text=True)
        pump(app, 20, until=lambda: p.poll() is not None and got)
        out = p.stdout.read().strip()
        assert out == "False True", out
        assert got == ["tab:Notes"], got
        inst.release()
        r = py("from PySide6.QtCore import QCoreApplication; a = QCoreApplication([]);\n"
               "from swale.platform.instance import SingleInstance; print(SingleInstance().acquire())")
        assert r.stdout.strip() == "True", r.stdout + r.stderr[-300:]
        for rel in ("swale/core/core_update.py", "swale/core/app_update.py"):
            assert '"--restarted"' in (ROOT / rel).read_text(), rel
        return "second start: lock refused, message delivered; free again after release"

    # ================================================================ #9 core update confirmation
    @check("#9 closing an older core never confirms a newer core that was installed meanwhile")
    def _():
        from swale.core import core_update
        root = core_update.core_root("appimage") if "m" in core_update.core_root.__code__.co_varnames else None
        old = (swale.CORE_OVERLAY, os.environ.get("APPIMAGE"))
        try:
            os.environ["APPIMAGE"] = str(TMP / "Swale.AppImage")
            root = core_update.core_root()
            (root / "swale").mkdir(parents=True, exist_ok=True)
            (root / "swale" / "__init__.py").write_text("")
            (root / "core.json").write_text(json.dumps({"version": "0.8.1", "runtime": swale.RUNTIME}))
            (root / "state.json").write_text(json.dumps({"version": "0.8.1", "status": "trial", "starts": 0}))
            swale.CORE_OVERLAY = str(root)            # pretend this process runs core 0.8.0 from there
            assert core_update.mark_good() is False
            st = json.loads((root / "state.json").read_text())
            assert st["status"] == "trial", st
        finally:
            swale.CORE_OVERLAY = old[0]
            if old[1] is None:
                os.environ.pop("APPIMAGE", None)
            shutil.rmtree(core_update.core_root(), ignore_errors=True)
        src = (ROOT / "swale/core/core_update.py").read_text()
        assert "_repoint_running" in src
        return "new core stays on trial"

    # ================================================================ #10 checksums
    @check("#10 full updates need a matching checksum; a bare checksum line only counts in <file>.sha256")
    def _():
        from swale.core import app_update as au
        h = "a" * 64
        assert au.parse_sha_list(f"{h}\n", "x.AppImage") is None
        assert au.parse_sha_list(f"{h}\n", "x.AppImage", single_ok=True) == h
        assert au.parse_sha_list(f"{h}  other.zip\n{'b' * 64} *x.AppImage\n", "x.AppImage") == "b" * 64
        body = b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\0" * 2000
        srv = _Server({"/Swale-9.9.9-x86_64.AppImage": (200, {}, body),
                       "/SHA256SUMS": (200, {}, (h + "\n").encode())})
        cur = TMP / "upd" / "Swale.AppImage"
        cur.parent.mkdir()
        cur.write_bytes(b"old")
        info = au.UpdateInfo("update", "", latest="9.9.9", method="appimage", assets=[
            {"name": "Swale-9.9.9-x86_64.AppImage", "browser_download_url": srv.base + "/Swale-9.9.9-x86_64.AppImage",
             "size": len(body)}])
        try:
            au.update_appimage(info, current=str(cur))
            raise AssertionError("installed without a checksum")
        except RuntimeError as e:
            assert "no checksum" in str(e), e
        info.assets.append({"name": "SHA256SUMS", "browser_download_url": srv.base + "/SHA256SUMS"})
        try:
            au.update_appimage(info, current=str(cur))     # single-field line in SHA256SUMS: not accepted
            raise AssertionError("bare line in SHA256SUMS accepted")
        except RuntimeError as e:
            assert "no checksum" in str(e), e
        assert cur.read_bytes() == b"old" and not list(cur.parent.glob(".swale-update-*"))
        import hashlib
        srv.routes["/SHA256SUMS"] = (200, {}, f"{hashlib.sha256(body).hexdigest()}  Swale-9.9.9-x86_64.AppImage\n".encode())
        au.update_appimage(info, current=str(cur))
        assert cur.read_bytes() == body
        srv.close()
        return "refused x2, installed with a matching SHA256SUMS line"

    @check("#10 add-on downloads always need a checksum; yt-dlp/deno/ffmpeg are checked when upstream publishes one")
    def _():
        from swale.addons import official as o
        from swale.core import components as comp
        from swale.core import remote
        from swale.paths import overrides_dir
        overrides_dir().mkdir(parents=True, exist_ok=True)
        (overrides_dir() / "config.json").write_text(json.dumps({"addons": {"images": {
            "version": "9.0.0", "min_swale": "0.1.0", "url": "https://example.invalid/x.zip"}}}))
        remote.config(refresh=True)
        try:
            pick = o.pick_download("images", fetch_json=lambda u: {"assets": []})
            raise AssertionError(f"unchecked entry used: {pick}")
        except o.PackageError:
            pass
        finally:
            (overrides_dir() / "config.json").unlink()
            remote.config(refresh=True)
        import hashlib
        data = b"#!/bin/sh\necho 2099.01.01\n"
        srv = _Server({"/yt-dlp": (200, {}, data),
                       "/SHA2-256SUMS": (200, {}, f"{hashlib.sha256(b'other').hexdigest()}  yt-dlp\n".encode())})
        c = comp.YtdlpComponent()
        assets = [{"name": "yt-dlp", "browser_download_url": srv.base + "/yt-dlp"},
                  {"name": "SHA2-256SUMS", "browser_download_url": srv.base + "/SHA2-256SUMS"}]
        assert c.find_checksum(assets, "yt-dlp").endswith("/SHA2-256SUMS")
        res = comp.CheckResult("2099.01.01", len(data), srv.base + "/yt-dlp", "update", "", {"sha_url": srv.base + "/SHA2-256SUMS"})
        wd = TMP / "ytwd"
        wd.mkdir()
        try:
            c.fetch_checked(res, wd / "yt-dlp", None)
            raise AssertionError("damaged download accepted")
        except comp.UpdateError as e:
            assert "checksum" in str(e)
        srv.routes["/SHA2-256SUMS"] = (200, {}, f"{hashlib.sha256(data).hexdigest()}  yt-dlp\n".encode())
        c.fetch_checked(res, wd / "yt-dlp", None)
        srv.close()
        return "entry without sha256 refused; yt-dlp mismatch refused, match accepted"

    # ================================================================ #11 #12
    @check("#11 the update dialog shows an error when the check itself raises (no endless 'Checking…')")
    def _():
        from swale.ui.update_dialog import UpdateDialog

        def boom():
            raise AttributeError("'list' object has no attribute 'get'")
        d = UpdateDialog(checker=boom)
        ok = pump(app, 10, until=lambda: "failed" in " ".join(l.text() for l in d.findChildren(type(d.findChild(
            __import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel)))).lower())
        d.deleteLater()
        from swale.core import app_update as au
        info = au.check_for_update("x/y", fetch=lambda u: ["not", "a", "dict"])
        assert info.status == "error", info
        assert ok
        return "error shown; non-dict answer -> error"

    @check("#12 the Components panel becomes usable again after a job raises")
    def _():
        from swale.core import components as comp
        from swale.ui.components_panel import ComponentsPanel

        class Bad(comp.Component):
            id, name = "bad", "Bad"

            def check(self):
                return comp.CheckResult(status="current")

            def has_backup(self):
                return True

            def rollback_hint(self):
                raise RuntimeError("hint broke")

            def rollback(self):
                raise RuntimeError("x")
        p = ComponentsPanel([Bad()], synchronous=True)
        p.rollback_items(["missing-id"])
        pump(app, 1)
        assert not p.busy
        return "busy cleared"

    # ================================================================ #13 add-ons
    @check("#13 add-on installs: one at a time per add-on; the same version isn't downloaded twice; progress text")
    def _():
        from swale.addons import official as o
        from swale.paths import addon_code_dir
        assert o._fetch_lock("images") is o._fetch_lock("images")
        d = addon_code_dir() / "images"
        d.mkdir(parents=True, exist_ok=True)
        (d / "addon.json").write_text(json.dumps({"id": "images", "version": "9.9.9", "min_swale": "0.1.0"}))
        real = o.pick_download
        calls = []
        o.pick_download = lambda aid, fj=None: {"version": "9.9.9", "url": "http://x/y.zip", "sha256": "a" * 64, "size": 1}
        try:
            man = o.fetch_addon("images", fetcher=lambda *a: calls.append(a))
        finally:
            o.pick_download = real
            shutil.rmtree(d, ignore_errors=True)
            o.LOAD_ERRORS.clear()
        assert man["version"] == "9.9.9" and not calls
        assert "test-starting" in o.download_text("AI Images", 100) and "42%" in o.download_text("AI Images", 42)
        return "no second download; 100% -> 'Checking and test-starting…'"

    @check("known: the Add-ons tab looks again whenever a newer online list arrives")
    def _():
        from swale.core import remote
        from swale.paths import overrides_dir
        g0 = remote.generation()
        assert remote.generation() == g0
        overrides_dir().mkdir(parents=True, exist_ok=True)
        (overrides_dir() / "config.json").write_text(json.dumps({"tips": ["x"]}))
        remote.config(refresh=True)
        assert remote.generation() > g0
        (overrides_dir() / "config.json").unlink()
        remote.config(refresh=True)
        assert "_maybe_recheck" in (ROOT / "swale/ui/addons_tab.py").read_text()
        return "generation counter moves"

    # ================================================================ #14 recorder
    @check("#14 recorder: a chatty capture program doesn't stall it; Record while saving gives a note")
    def _():
        from swale.core.recorder import Recorder, RecorderConfig
        cap = TMP / "chatty_cap.py"
        cap.write_text("import sys\nfor i in range(20000): sys.stderr.write('warning: underrun %d\\n' % i)\n"
                       "sys.stderr.flush()\nimport math, struct\n"
                       "buf = b''.join(struct.pack('<hh', int(8000*math.sin(i/10)), int(8000*math.sin(i/10))) for i in range(48000*2))\n"
                       "sys.stdout.buffer.write(buf)\n")
        r = Recorder()
        hints = []
        r.hint.connect(hints.append)
        out = TMP / "rec"
        r.start(RecorderConfig(out_dir=str(out), split_mode="silence", silence_db=-50, silence_sec=1.0,
                               mpris_names=False, min_track_sec=1), cmd_override=[sys.executable, str(cap)])
        r.wait(30)
        app.processEvents()
        assert not r.running, "stalled"
        files = list(out.glob("*.mp3"))
        assert files, list(out.iterdir()) if out.exists() else "no folder"
        # Record while the last one is still being saved
        r._thread = threading.Thread(target=time.sleep, args=(1,))
        r._thread.start()
        r._stop.set()
        r.start(RecorderConfig(out_dir=str(out)), cmd_override=["true"])
        app.processEvents()
        assert hints and "Still saving" in hints[-1], hints
        r._thread.join()
        return f"{len(files)} file(s) after 600 KB of messages; note shown"

    # ================================================================ #16 #17 AI Images
    @check("#16 AI Images: every start gets its own stats poller (a quick Stop -> Start keeps stats)")
    def _():
        from swale.addons.official.images import engine
        E = engine.ImageEngine
        g0 = E._poll_gen
        E._start_poller()
        E._start_poller()
        assert E._poll_gen == g0 + 2
        time.sleep(0.2)
        src = (ROOT / "swale/addons/official/images/widget.py").read_text()
        assert "while self.gal.count() > GALLERY_MAX" in src
        return "generation counter per start"

    @check("#17 model downloads: '416' with a complete .part finishes; a .part that doesn't fit starts again")
    def _():
        from swale.addons.official.images import models
        body = b"M" * 5000
        state = {"n": 0}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                state["n"] += 1
                rng = self.headers.get("Range")
                have = int(rng.split("=")[1].rstrip("-")) if rng else 0
                if have >= len(body):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206 if have else 200)
                self.send_header("Content-Length", str(len(body) - have))
                self.end_headers()
                self.wfile.write(body[have:])

            def log_message(self, *a):
                pass
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_address[1]}/m.safetensors"
        dest = TMP / "models" / "m.safetensors"
        dest.parent.mkdir()
        part = dest.with_name(dest.name + ".part")
        part.write_bytes(body)                         # finished, never moved into place
        models.Download(url, dest).run()
        assert dest.read_bytes() == body and not part.exists()
        dest.unlink()
        part.write_bytes(body + b"extra")               # longer than the file: start over
        models.Download(url, dest).run()
        assert dest.read_bytes() == body
        # the shared (TTS) downloader too
        from swale.addons.official.base import ModelFile, OfficialAddon, range_total
        assert range_total(type("E", (), {"headers": {"Content-Range": "bytes */77"}})()) == 77
        dest2 = TMP / "models" / "k.bin"
        Path(str(dest2) + ".part").write_bytes(body)
        mf = ModelFile(url=url, path=dest2, approx_bytes=len(body), min_bytes=10)
        OfficialAddon._download(mf, lambda n: None, threading.Event(), lambda m: None)
        assert dest2.read_bytes() == body
        httpd.shutdown()
        return f"{state['n']} requests, both cases done"

    print(f"Swale {V} 0.8 bug-fix tests (Python {sys.version.split()[0]})")
    ok = sum(1 for _n, good, _i in results if good)
    print(f"{ok}/{len(results)} passed")
    for name, good, info in results:
        if not good:
            print(f"FAILED: {name}\n{info}")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
