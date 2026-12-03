"""The image engine: the ComfyUI process Swale starts and stops (or a ComfyUI you already run).

* Nothing starts by itself. The tab's one button starts / stops it; Generate starts it when it's
  stopped (the button and status line show that) - the same as the TTS engine.
* A ComfyUI Swale started is ALWAYS stopped when Swale closes: on a normal close (on_close), at
  interpreter exit (atexit), and when Swale crashes or is killed - on Linux the process gets
  PR_SET_PDEATHSIG (the kernel stops it with Swale), on Windows it sits in a job object that
  Windows closes with Swale. A leftover from an earlier run is recognised and stopped at the
  next start.
* A ComfyUI you started yourself (outside Swale) is never stopped: Swale can use it, and "Stop"
  then only disconnects.
"""
from __future__ import annotations

import atexit
import collections
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from swale.platform.base import console_python, kill_tree, popen_flags

from . import config
from .api import ComfyClient, ComfyError, free_port, port_in_use

START_TIMEOUT = 300.0


class EngineError(RuntimeError):
    pass


# ---- crash-safe spawning ------------------------------------------------------------------------
# PR_SET_PDEATHSIG fires when the *thread* that forked the child exits, so every start goes through
# one long-lived thread instead of the short-lived worker that pressed the button.
class _Spawner:
    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.t: threading.Thread | None = None
        self.lock = threading.Lock()

    def _loop(self):
        while True:
            fn, box, ev = self.q.get()
            try:
                box["result"] = fn()
            except BaseException as e:  # noqa: BLE001
                box["error"] = e
            ev.set()

    def run(self, fn):
        with self.lock:
            if self.t is None or not self.t.is_alive():
                self.t = threading.Thread(target=self._loop, name="swale-image-engine-spawner", daemon=True)
                self.t.start()
        box: dict = {}
        ev = threading.Event()
        self.q.put((fn, box, ev))
        ev.wait()
        if "error" in box:
            raise box["error"]
        return box.get("result")


_SPAWNER = _Spawner()


def _linux_preexec():  # pragma: no cover - runs in the child
    try:
        import ctypes
        import signal
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)          # PR_SET_PDEATHSIG
    except Exception:  # noqa: BLE001
        pass


class _WinJob:
    """A Windows job object that kills its processes when Swale's handle closes (crash included)."""
    handle = None

    @classmethod
    def assign(cls, proc: subprocess.Popen) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            if cls.handle is None:
                k32.CreateJobObjectW.restype = wintypes.HANDLE
                h = k32.CreateJobObjectW(None, None)

                class BASIC(ctypes.Structure):
                    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                                ("SchedulingClass", wintypes.DWORD)]

                class IOC(ctypes.Structure):
                    _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

                class EXT(ctypes.Structure):
                    _fields_ = [("Basic", BASIC), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                                ("PeakJobMemoryUsed", ctypes.c_size_t)]
                info = EXT()
                info.Basic.LimitFlags = 0x2000                 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                k32.SetInformationJobObject(wintypes.HANDLE(h), 9, ctypes.byref(info), ctypes.sizeof(info))
                cls.handle = h
            k32.AssignProcessToJobObject(wintypes.HANDLE(cls.handle), wintypes.HANDLE(int(proc._handle)))
        except Exception:  # noqa: BLE001 - atexit + on_close still stop it
            pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return False                  # the job object already took care of it
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


def explain_failure(log: str) -> str:
    """The last lines ComfyUI printed before it stopped -> one plain sentence."""
    t = log or ""
    if re.search(r"No module named 'torch'", t):
        return ("This ComfyUI's Python has no PyTorch installed. Start it once the way you normally do (so "
                "it finishes installing), or let Swale download its own ComfyUI.")
    m = re.search(r"No module named '([\w.]+)'", t)
    if m:
        return (f"This ComfyUI is missing the Python package '{m.group(1)}'. Update ComfyUI's requirements "
                "(pip install -r requirements.txt in its folder) or reinstall AI Images.")
    if re.search(r"Torch not compiled with CUDA|Found no NVIDIA driver|CUDA driver version is insufficient", t):
        return ("PyTorch can't use your NVIDIA card (driver missing or too old). Update the NVIDIA driver, or "
                "add --cpu to the extra launch options to run on the processor.")
    if re.search(r"HIP error|hipErrorNoBinaryForGpu|ROCm", t):
        return ("PyTorch's ROCm build doesn't support this AMD card. Try HSA_OVERRIDE_GFX_VERSION, or add "
                "--cpu to the extra launch options.")
    if re.search(r"address already in use|error while attempting to bind|10048", t, re.I):
        return "The network port is taken by another program. Change the port in the engine settings."
    if re.search(r"out of memory", t, re.I):
        return "ComfyUI ran out of memory while starting."
    lines = [l for l in t.strip().splitlines() if l.strip()]
    return ("ComfyUI stopped: " + lines[-1][-300:]) if lines else "ComfyUI stopped before it was ready."


class ImageEngine:
    """One per Swale process (class-level state, like the TTS engine)."""
    _lock = threading.RLock()
    proc: subprocess.Popen | None = None
    owned = False                   # True = Swale started it (and will stop it)
    attached = False                # True = using a ComfyUI the user started
    host = "127.0.0.1"
    port = 0
    log: collections.deque = collections.deque(maxlen=400)
    listeners: list = []            # callables(line) for the raw log panel
    stats: dict = {}
    exit_note = ""
    _object_info: dict | None = None
    _folder_paths: dict | None = None
    _reader: threading.Thread | None = None
    _poller: threading.Thread | None = None
    _poll_gen = 0                       # each session's poller; an older one ends by itself

    # ---- state ------------------------------------------------------------------------------
    @classmethod
    def running(cls) -> bool:
        if cls.attached:
            return True
        return cls.proc is not None and cls.proc.poll() is None and cls.port > 0 and bool(cls.stats.get("ok"))

    @classmethod
    def client(cls) -> ComfyClient:
        if not (cls.attached or (cls.proc and cls.proc.poll() is None)):
            raise EngineError("The image engine isn't running.")
        return ComfyClient(cls.host, cls.port)

    @classmethod
    def address(cls) -> str:
        return f"http://{cls.host}:{cls.port}" if cls.port else ""

    @classmethod
    def status_text(cls) -> str:
        if not cls.running():
            return "Stopped" + (f" · {cls.exit_note}" if cls.exit_note else "")
        mem = cls.memory_text()
        if cls.attached:
            return f"Using your own ComfyUI at {cls.host}:{cls.port}" + (f" · {mem}" if mem else "") + \
                " · Swale won't close it"
        return "Running" + (f" · {mem}" if mem else "") + f" · port {cls.port}"

    @classmethod
    def memory_text(cls) -> str:
        st = cls.stats.get("data") or {}
        devs = st.get("devices") or []
        d = devs[0] if devs else {}
        if d and d.get("type") not in (None, "cpu") and d.get("vram_total"):
            used = (d["vram_total"] - d.get("vram_free", 0)) / 1e9
            return f"graphics memory in use {used:.1f} of {d['vram_total'] / 1e9:.1f} GB"
        sysd = st.get("system") or {}
        if sysd.get("ram_total"):
            used = (sysd["ram_total"] - sysd.get("ram_free", 0)) / 1e9
            return f"on the processor · memory in use {used:.1f} of {sysd['ram_total'] / 1e9:.1f} GB"
        return ""

    @classmethod
    def _emit(cls, line: str) -> None:
        cls.log.append(line)
        for fn in list(cls.listeners):
            try:
                fn(line)
            except Exception:  # noqa: BLE001
                pass

    # ---- find a ComfyUI that's already running ----------------------------------------------
    @staticmethod
    def find_running(port: int | None = None) -> int:
        """Port of a ComfyUI already answering on this computer (not started by this Swale), or 0."""
        port = int(port or config.load().get("port") or config.DEFAULT_PORT)
        if ImageEngine.proc is not None and ImageEngine.proc.poll() is None and ImageEngine.port == port:
            return 0
        if port_in_use(port) and ComfyClient("127.0.0.1", port).alive(2.0):
            return port
        return 0

    # ---- start ------------------------------------------------------------------------------
    @classmethod
    def command(cls, port: int) -> tuple[list[str], dict, str]:
        """(argv, env, cwd) for the configured ComfyUI."""
        cfg = config.load()
        inst = config.install()
        why = config.problem()
        if why:
            raise EngineError(why)
        root = Path(inst.root)
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "QT_QPA_PLATFORM", "VIRTUAL_ENV"):
            env.pop(k, None)
        args = ["main.py", "--listen", "127.0.0.1", "--port", str(port), "--disable-auto-launch"]
        if inst.kind == "private":
            py = console_python()
            env["PYTHONPATH"] = str(config.private_pylib())
            env["PYTHONNOUSERSITE"] = "1"
            data = config.private_data()
            for sub in ("models", "output", "input", "user", "custom_nodes", "temp"):
                (data / sub).mkdir(parents=True, exist_ok=True)
            args += ["--base-directory", str(data)]
            if cfg.get("torch") == "cpu" or cfg.get("cpu_fallback"):
                args.append("--cpu")
            argv = [py, "-s", "-u", *args]
        else:
            argv = [inst.python, "-u", *args, *inst.args]
            venv = Path(inst.python).parent.parent
            if (venv / "pyvenv.cfg").exists():
                env["VIRTUAL_ENV"] = str(venv)
        for k, v in (cfg.get("env") or {}).items():       # e.g. HSA_OVERRIDE_GFX_VERSION for built-in Radeon
            if v and k not in os.environ:                  # your own setting always wins
                env[str(k)] = str(v)
        if cfg.get("live_preview", True) and "--preview-method" not in str(cfg.get("extra_args") or "") \
                and "--preview-method" not in inst.args:
            argv += ["--preview-method", "auto"]          # small preview pictures while it works
        extra_yaml = cls.extra_models_yaml()
        if extra_yaml:
            argv += ["--extra-model-paths-config", str(extra_yaml)]
        user = str(cfg.get("extra_args") or "").strip()
        if user:
            import shlex
            argv += shlex.split(user, posix=sys.platform != "win32")
        return argv, env, str(root)

    @staticmethod
    def extra_models_yaml() -> Path | None:
        """An extra models folder (e.g. a Stability Matrix 'Models' folder) -> a small
        extra_model_paths file for ComfyUI. Both ComfyUI's and Stability Matrix's folder names work."""
        folder = str(config.load().get("extra_models") or "").strip()
        if not folder or not Path(folder).is_dir():
            return None
        base = Path(folder)
        names = {"checkpoints": ["checkpoints", "StableDiffusion", "Stable-diffusion"],
                 "diffusion_models": ["diffusion_models", "unet", "DiffusionModels"],
                 "text_encoders": ["text_encoders", "clip", "TextEncoders", "CLIP"],
                 "vae": ["vae", "VAE"], "loras": ["loras", "Lora", "LoRA"],
                 "upscale_models": ["upscale_models", "ESRGAN"], "embeddings": ["embeddings", "TextualInversion"]}
        lines = ["swale_extra:", f"    base_path: {_yq(str(base))}"]
        for key, opts in names.items():
            found = [o for o in opts if (base / o).is_dir()]
            if found:
                lines.append(f"    {key}: |")
                lines += [f"        {o}" for o in found]
        out = config.runtime_dir() / "extra_model_paths.yaml"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out

    @classmethod
    def start(cls, use_existing: int = 0, timeout: float = START_TIMEOUT) -> None:
        """Start ComfyUI (blocking until it answers), or attach to ``use_existing`` (a port)."""
        with cls._lock:
            if cls.running():
                return
            cls.exit_note = ""
            cls._object_info = cls._folder_paths = None
            if use_existing:
                cls.attached, cls.owned, cls.port, cls.proc = True, False, int(use_existing), None
                try:
                    cls.stats = {"ok": True, "data": ComfyClient(cls.host, cls.port).system_stats(4)}
                except ComfyError:
                    cls.stats = {"ok": True}
                cls._start_poller()
                cls._emit(f"[Swale] Using the ComfyUI that's already running at 127.0.0.1:{use_existing}.")
                return
            cls.stop_leftover()
            want = int(config.load().get("port") or config.DEFAULT_PORT)
            port = want if not port_in_use(want) else free_port(want + 1)
            argv, env, cwd = cls.command(port)
            cls._emit("[Swale] $ " + " ".join(argv))
            kw = dict(cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                      text=True, encoding="utf-8", errors="replace", bufsize=1, **popen_flags())
            if sys.platform != "win32":
                kw["start_new_session"] = True
                if sys.platform.startswith("linux"):
                    kw["preexec_fn"] = _linux_preexec
            try:
                proc = _SPAWNER.run(lambda: subprocess.Popen(argv, **kw))
            except OSError as e:
                raise EngineError(f"Couldn't start ComfyUI ({e}).") from e
            _WinJob.assign(proc)
            cls.proc, cls.owned, cls.attached, cls.port, cls.stats = proc, True, False, port, {}
            cls._write_pidfile()
            cls._reader = threading.Thread(target=cls._read_output, args=(proc,), daemon=True)
            cls._reader.start()
        c = ComfyClient(cls.host, port)
        end = time.time() + timeout
        while time.time() < end:
            if cls.proc is not proc:           # stopped while starting
                raise EngineError("Stopped while starting.")
            if proc.poll() is not None:
                cls._reader.join(2)
                note = explain_failure("\n".join(list(cls.log)[-40:]))
                cls._cleanup()
                raise EngineError(note)
            if c.alive(1.5):
                try:
                    cls.stats = {"ok": True, "data": c.system_stats(4)}
                except ComfyError:
                    cls.stats = {"ok": True}
                cls._start_poller()
                return
            time.sleep(0.5)
        cls.stop()
        raise EngineError("ComfyUI didn't answer within %d seconds - see the raw log." % int(timeout))

    @classmethod
    def _read_output(cls, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                cls._emit(line.rstrip())
        except (OSError, ValueError):
            pass

    @classmethod
    def _start_poller(cls) -> None:
        # always a fresh poller for this session: the old one could be just ending (quick
        # Stop -> Start) and the new session then had no stats at all
        cls._poll_gen += 1
        gen, own = cls._poll_gen, cls.proc

        def poll():
            fails = 0
            while gen == cls._poll_gen and (cls.attached or (own is not None and own.poll() is None)):
                try:
                    cls.stats = {"ok": True, "data": ComfyClient(cls.host, cls.port).system_stats(4)}
                    fails = 0
                except ComfyError:
                    fails += 1
                    if cls.attached and fails >= 3:      # the user's ComfyUI went away
                        cls.attached, cls.port, cls.stats = False, 0, {}
                        cls.exit_note = "your own ComfyUI stopped"
                        cls._emit("[Swale] The ComfyUI Swale was using stopped answering.")
                        break
                time.sleep(3)
            with cls._lock:
                p = cls.proc
                if p is not None and p is own and p.poll() is not None and cls.owned:   # it quit on its own
                    cls._emit(f"[Swale] ComfyUI quit by itself (exit code {p.returncode}).")
                    cls.exit_note = "ComfyUI quit unexpectedly - see the raw log"
                    cls._cleanup()
        cls._poller = threading.Thread(target=poll, daemon=True)
        cls._poller.start()

    # ---- stop -------------------------------------------------------------------------------
    @classmethod
    def stop(cls, timeout: float = 15.0) -> None:
        """Stop the ComfyUI Swale started; for one you started yourself, only disconnect."""
        with cls._lock:
            if cls.attached:
                cls.attached, cls.port, cls.stats = False, 0, {}
                cls._emit("[Swale] Disconnected from your own ComfyUI (it keeps running).")
                return
            proc = cls.proc
            if proc is None:
                return
            if proc.poll() is None:
                _terminate(proc, timeout)
            cls._emit("[Swale] ComfyUI stopped.")
            cls._cleanup()
            cls.exit_note = ""

    @classmethod
    def _cleanup(cls) -> None:
        cls.proc, cls.owned, cls.stats = None, False, {}
        cls.port = 0 if not cls.attached else cls.port
        cls._object_info = cls._folder_paths = None
        try:
            _pidfile().unlink()
        except OSError:
            pass

    @classmethod
    def shutdown(cls) -> None:
        """Swale is closing: stop what Swale started, leave the user's own ComfyUI alone."""
        try:
            if cls.attached:
                cls.attached = False
                return
            if cls.proc is not None:
                cls.stop(timeout=8.0)
        except Exception:  # noqa: BLE001
            p = cls.proc
            if p is not None and p.poll() is None:
                p.kill()

    @classmethod
    def _write_pidfile(cls) -> None:
        try:
            _pidfile().parent.mkdir(parents=True, exist_ok=True)
            _pidfile().write_text(f"{cls.proc.pid} {cls.port}")
        except OSError:
            pass

    @classmethod
    def stop_leftover(cls) -> bool:
        """A ComfyUI that an earlier Swale started and couldn't stop (e.g. a power cut while the
        kernel couldn't deliver the signal): stop it now. Only ever a process that is ComfyUI's
        main.py on the port Swale gave it."""
        try:
            pid, port = (int(x) for x in _pidfile().read_text().split()[:2])
        except (OSError, ValueError):
            return False
        try:
            _pidfile().unlink()
        except OSError:
            pass
        if cls.proc is not None and cls.proc.pid == pid:
            return False
        if not _pid_alive(pid):
            return False
        cmd = _cmdline(pid)
        if "main.py" not in cmd or f"--port {port}" not in cmd:
            return False
        try:
            import signal
            os.kill(pid, signal.SIGTERM)
            for _ in range(50):
                if not _pid_alive(pid):
                    break
                time.sleep(0.1)
            cls._emit(f"[Swale] Stopped a ComfyUI left over from an earlier Swale run (pid {pid}).")
            return True
        except OSError:
            return False

    # ---- cached lists --------------------------------------------------------------------------
    @classmethod
    def object_info(cls, refresh: bool = False) -> dict:
        if cls._object_info is None or refresh:
            cls._object_info = cls.client().object_info()
        return cls._object_info

    @classmethod
    def folder_paths(cls, refresh: bool = False) -> dict:
        if cls._folder_paths is None or refresh:
            fp = cls.client().folder_paths()
            if not fp:      # older ComfyUI: guess from the install
                inst = config.install()
                base = config.private_data() if inst and inst.kind == "private" else Path(inst.root) if inst else None
                if base:
                    fp = {k: [str(base / "models" / k)] for k in
                          ("checkpoints", "diffusion_models", "unet", "text_encoders", "clip", "vae", "loras")}
            cls._folder_paths = fp
        return cls._folder_paths

    @classmethod
    def reset(cls) -> None:
        cls.shutdown()
        cls.exit_note = ""


def _pidfile() -> Path:
    return config.runtime_dir() / "engine.pid"


def _terminate(proc: subprocess.Popen, timeout: float) -> None:
    """Stop ComfyUI and anything it started (its own process group / process tree)."""
    try:
        kill_tree(proc)
        proc.wait(timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc, force=True)
        try:
            proc.kill()
            proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    except OSError:
        pass


def _yq(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


atexit.register(ImageEngine.shutdown)
