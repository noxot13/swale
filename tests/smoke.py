"""Headless smoke test: python -m tests.smoke  (or: swale-smoke)

Uses throw-away config/data dirs, makes no network requests and plays no sound.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="swale-smoke-"))
os.environ["XDG_CONFIG_HOME"] = str(TMP / "config")
os.environ["XDG_DATA_HOME"] = str(TMP / "data")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["SWALE_NO_FIRST_RUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

results: list[tuple[str, bool, str]] = []


def check(name, fn):
    try:
        info = fn()
        results.append((name, True, str(info or "")))
    except Exception as e:  # noqa: BLE001
        import traceback
        results.append((name, False, f"{e}\n{traceback.format_exc(limit=3)}"))


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_name,sample_rate,channels,bit_rate:format=duration", "-of", "json",
                        str(path)], capture_output=True, text=True)
    return json.loads(r.stdout)


def main() -> int:
    from PySide6.QtWidgets import QApplication
    app = QApplication(["swale-smoke"])

    import swale
    from swale.app import MainWindow
    from swale.core.tools import detect_tools

    rep = None

    def tools():
        nonlocal rep
        rep = detect_tools("auto")
        return " | ".join(rep.summary_lines())
    check("tool detection", tools)

    win = {}

    def window():
        # Drop a sample add-on to prove discovery works.
        ad = TMP / "config" / "swale" / "addons"
        ad.mkdir(parents=True, exist_ok=True)
        (ad / "hello.py").write_text(
            "from swale.addons import SwaleAddon\nfrom PySide6.QtWidgets import QLabel\n"
            "class Hello(SwaleAddon):\n    name='Hello'\n    def create_widget(self, ctx):\n"
            "        return QLabel('hi')\n")
        (ad / "broken.py").write_text("raise RuntimeError('boom')\n")
        w = MainWindow()
        w.show()
        app.processEvents()
        titles = [getattr(t, "title", "?") for t in w.tabs]
        assert titles[:3] == ["Downloader", "Recorder", "Converter"] and titles[-1] == "Notes", titles
        assert "Hello" in titles, "sample add-on not loaded"
        assert any("broken.py" in e for e in w.addon_errors), "broken add-on not reported"
        for i in range(0, w.sidebar.count()):
            w.sidebar.setCurrentRow(i)
            app.processEvents()
        win["w"] = w
        return f"tabs={titles}; broken add-on skipped safely"
    check("main window + 4 tabs + add-on loader", window)

    def parser():
        from swale.core.error_parser import parse_error
        cases = {
            "rate_limit": "ERROR: [youtube] abc: Sign in to confirm you're not a bot.",
            "player_changed": "WARNING: [youtube] n challenge solving failed\nERROR: [youtube] x: Requested format is not available",
            "drm": "ERROR: [generic] The requested site is known to use DRM protection.",
            "network": "ERROR: Unable to download webpage: <urlopen error [Errno -3] Temporary failure in name resolution>",
            "private": "ERROR: [youtube] x: Private video. Sign in if you've been granted access",
            "age": "ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate for some users.",
            "unavailable": "ERROR: [youtube] x: Video unavailable. This video has been removed by the uploader",
        }
        bad = {k: parse_error(v).category for k, v in cases.items() if parse_error(v).category != k}
        assert not bad, bad
        return f"{len(cases)} error types classified correctly"
    check("error parser", parser)

    def queue():
        from swale.core import queue_manager as qm
        from swale.settings import Settings
        s = Settings()
        q = qm.QueueManager(s, lambda: "yt-dlp")
        it = qm.QueueItem(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", title="t", kind="audio",
                          quality="320", out_dir=str(TMP / "dl"))
        q.items.append(it)
        q.save()
        q2 = qm.QueueManager(s, lambda: "yt-dlp")
        assert q2.items and q2.items[0].id == it.id, "queue did not persist"
        cmd = qm.build_command("yt-dlp", it)
        for need in ("--download-archive", "--continue", "320K", "--embed-thumbnail", "--add-metadata",
                     "ExtractAudio:-ar 48000 -ac 2"):
            assert need in cmd, need
        v = qm.QueueItem(url="u", kind="video", quality="1080p", container="mp4", out_dir="/tmp")
        assert "--merge-output-format" in qm.build_command("yt-dlp", v)
        return "persisted to queue.json; audio cmd = 320K MP3, 48 kHz stereo, thumbnail+metadata, archive+resume"
    check("queue manager", queue)

    def converter():
        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg missing")
        from swale.core.converter import Converter, Job
        src = TMP / "tone.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3:sample_rate=44100",
                        "-ac", "1", str(src)], check=True)
        vid = TMP / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=3:r=30", "-f", "lavfi",
                        "-i", "sine=d=3", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                        str(vid)], check=True)
        c = Converter()
        done, failed = [], []
        c.job_done.connect(lambda i, o: done.append(o))
        c.job_failed.connect(lambda i, m: failed.append(m))
        c.start([Job(str(src), "mp3", "320", str(TMP / "out")), Job(str(vid), "shrink", "small", str(TMP / "out"))])
        c.wait(120)
        app.processEvents()
        assert not failed and len(done) == 2, (done, failed)
        a = probe(done[0])["streams"][0]
        assert a["codec_name"] == "mp3" and a["sample_rate"] == "48000" and a["channels"] == 2, a
        v = probe(done[1])
        venc = ", ".join(c.used_encoders)
        return f"MP3 {int(a['bit_rate'])//1000}k {a['sample_rate']}Hz {a['channels']}ch; shrink OK via {venc}"
    check("converter (tone -> MP3, video shrink)", converter)

    def recorder_logic():
        from swale.core.recorder import Recorder, RecorderConfig
        # Fake capture: 2s tone, 2s silence, 2s tone -> should give 2 files.
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
               "sine=f=330:d=2:r=48000,apad=pad_dur=2[a];sine=f=550:d=2:r=48000[b];[a][b]concat=n=2:v=0:a=1",
               "-ac", "2", "-ar", "48000", "-f", "s16le", "-"]
        r = Recorder()
        saved = []
        r.track_saved.connect(saved.append)
        out = TMP / "rec"
        r.start(RecorderConfig(out_dir=str(out), split_mode="silence", silence_db=-50, silence_sec=1.0,
                               mpris_names=False, min_track_sec=1), cmd_override=cmd)
        r.wait(30)
        app.processEvents()
        files = sorted(out.glob("*.mp3"))
        assert len(files) == 2, [f.name for f in files]
        a = probe(files[0])["streams"][0]
        assert a["sample_rate"] == "48000" and a["channels"] == 2
        return f"silence split -> {[f.name for f in files]} ({int(a['bit_rate'])//1000}k/48kHz/stereo)"
    check("recorder split logic (synthetic audio)", recorder_logic)

    def capture():
        from swale.platform import get_platform
        plat = get_platform()
        srcs = plat.list_monitor_sources()
        if not plat.capture_backends():
            return "no capture backend on this machine (skipped)"
        out = []
        for be in plat.capture_backends():
            cmd = plat.capture_command(srcs[0], be)
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            t0, n = time.time(), 0
            os.set_blocking(p.stdout.fileno(), False)
            while time.time() - t0 < 1.5:
                try:
                    b = p.stdout.read(65536)
                except BlockingIOError:
                    b = None
                n += len(b or b"")
                time.sleep(0.05)
            p.kill()
            p.wait()
            out.append(f"{be}={n // 1024}KiB/1.5s")
        names = plat.now_playing_methods()
        return (f"{plat.audio_system()}; monitors={len(srcs) - 1}; capture " + ", ".join(out)
                + f"; track names via {names or 'none'}")
    check("system audio capture (silent, 1.5s per backend)", capture)

    if "w" in win:
        win["w"].close()
        app.processEvents()

    print(f"Swale {swale.__version__} smoke test")
    ok = True
    for name, passed, info in results:
        ok &= passed
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {info}")
    if rep:
        print("Missing optional tools:", ", ".join(rep.missing_optional()) or "none")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
