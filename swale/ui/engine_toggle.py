"""One-button Start / Stop for a heavy engine an add-on runs (Kokoro TTS now, ComfyUI later).

    toggle = EngineToggle("TTS engine (Kokoro)", start=load_fn, stop=unload_fn,
                          is_running=lambda: Engine.loaded(), status=lambda: Engine.status_text())

* One button whose label always says what it does: "Start TTS engine (Kokoro)" while it is
  stopped, "Stop TTS engine (Kokoro)" while it runs ("Starting…" / "Stopping…" in between).
* A status line beside it: "Running · using 1.2 GB" or "Stopped" (from ``status()``).
* ``start`` / ``stop`` run off the UI thread; nothing ever starts on its own - the add-on
  decides (Make audio may start the engine when it's needed). Closing Swale calls
  ``shutdown()``, which always stops the engine so nothing keeps running in the background.
"""
from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class _Bridge(QObject):
    finished = Signal(str, str)        # (action, error text or "")


class EngineToggle(QWidget):
    changed = Signal(bool)             # running?

    def __init__(self, label: str, start: Callable[[], object], stop: Callable[[], object],
                 is_running: Callable[[], bool], status: Callable[[], str] | None = None,
                 synchronous: bool = False, parent=None):
        super().__init__(parent)
        self.label = label
        self._start, self._stop, self._is_running = start, stop, is_running
        self._status = status or (lambda: "Running" if is_running() else "Stopped")
        self.synchronous = synchronous     # tests: run start/stop on the calling thread
        self.busy = ""
        self.error = ""
        self._b = _Bridge()
        self._b.finished.connect(self._finished)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.button = QPushButton()
        self.button.setMinimumWidth(240)
        self.state = QLabel()
        self.state.setObjectName("muted")
        lay.addWidget(self.button)
        lay.addWidget(self.state, 1)
        self.button.clicked.connect(self.toggle)
        self.refresh()

    # ---- state -------------------------------------------------------------------------
    def running(self) -> bool:
        try:
            return bool(self._is_running())
        except Exception:  # noqa: BLE001
            return False

    def refresh(self) -> None:
        if self.busy:
            self.button.setText("Starting…" if self.busy == "start" else "Stopping…")
            self.button.setEnabled(False)
            self.state.setText(f"{'Starting' if self.busy == 'start' else 'Stopping'} the {self.label}…")
            return
        on = self.running()
        self.button.setEnabled(True)
        self.button.setText(f"{'Stop' if on else 'Start'} {self.label}")
        self.button.setObjectName("engineOn" if on else "")
        self.button.style().unpolish(self.button)
        self.button.style().polish(self.button)
        try:
            text = self._status()
        except Exception:  # noqa: BLE001
            text = "Running" if on else "Stopped"
        self.state.setText(("⚠ " + self.error + " · " if self.error else "") + text)

    # ---- actions ------------------------------------------------------------------------
    def toggle(self) -> None:
        if self.busy:
            return
        self.stop() if self.running() else self.start()

    def start(self) -> None:
        self._run("start", self._start)

    def stop(self) -> None:
        self._run("stop", self._stop)

    def _run(self, action: str, fn) -> None:
        self.busy, self.error = action, ""
        self.refresh()

        def work():
            err = ""
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                err = f"Couldn't {action} the {self.label}: {e}"
            self._b.finished.emit(action, err)
        if self.synchronous:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def _finished(self, action: str, err: str) -> None:
        self.busy = ""
        self.error = err
        self.refresh()
        self.changed.emit(self.running())

    def shutdown(self) -> None:
        """Swale is closing: always stop the engine."""
        try:
            if self.running():
                self._stop()
        except Exception:  # noqa: BLE001
            pass
