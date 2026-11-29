"""Add-ons tab: install / remove official add-ons, open the custom add-ons folder."""
from __future__ import annotations

import threading

from PySide6.QtCore import QEventLoop, QObject, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

from swale.addons.official import OfficialAddon, official_addons
from swale.addons.official.base import InstallCancelled
from swale.paths import addons_dir
from swale.ui.cards import Card, CardArea, TabHeader, help_label
from swale.ui.widgets import RawLog, muted, open_folder, primary


class _Job(QObject):
    progress = Signal(float, str)
    log = Signal(str)
    finished = Signal(bool, str)

    def __init__(self, addon: OfficialAddon):
        super().__init__()
        self.addon = addon
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        def run():
            try:
                self.addon.install(lambda p, t: self.progress.emit(p, t), self.log.emit, self.cancel)
                self.finished.emit(True, "Installed")
            except InstallCancelled:
                self.finished.emit(False, "Cancelled - you can resume the download later.")
            except Exception as e:  # noqa: BLE001
                self.finished.emit(False, str(e))
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()


class _PkgJob(QObject):
    """Checks and installs an add-on package (zip) on a worker thread."""
    done = Signal(object, str)          # manifest | None, error text

    def __init__(self, path: str):
        super().__init__()
        self.path = path
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        def run():
            from swale.addons.official import PackageError, install_addon_package
            try:
                self.done.emit(install_addon_package(self.path), "")
            except (PackageError, OSError) as e:
                self.done.emit(None, str(e))
            except Exception as e:  # noqa: BLE001
                self.done.emit(None, str(e) or type(e).__name__)
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()


class AddonCard(Card):
    def __init__(self, addon: OfficialAddon, tab: "AddonsTab"):
        super().__init__(f"addon-{addon.id}", addon.name)
        self.addon = addon
        self.tab = tab
        self.job: _Job | None = None
        self.card = c = self
        cl = c.lay
        self.ver = muted("")
        self.badge = QLabel()
        size = QLabel(addon.size_text)
        size.setObjectName("muted")
        c.head.insertWidget(2, self.ver)
        c.head.insertWidget(3, self.badge)
        c.head_widget(size)
        cl.addWidget(muted(addon.description))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        self.state = muted("")
        self.state.hide()
        cl.addWidget(self.bar)
        cl.addWidget(self.state)
        row = QHBoxLayout()
        self.btn = primary("Install")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.hide()
        row.addStretch(1)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn)
        cl.addLayout(row)
        self.btn.clicked.connect(self._clicked)
        self.btn_cancel.clicked.connect(lambda: self.job and self.job.cancel.set())
        self.refresh()

    def refresh(self) -> None:
        from swale.addons.official import addon_versions
        v = addon_versions().get(self.addon.id, {})
        txt = f"v{v.get('running') or getattr(self.addon, 'version', '')}"
        if v.get("restart_needed"):
            txt += f" → v{v.get('active')} after restart"
        self.ver.setText(txt)
        inst = self.addon.is_installed()
        busy = self.job is not None
        stale = not inst and getattr(self.addon, "runtime_stale", lambda: False)()
        self.badge.setText("●  Installed" if inst else
                           "○  Needs reinstall (Python was updated)" if stale else "○  Not installed")
        self.badge.setStyleSheet(f"color:{'#5cbf6e' if inst else '#98a2ad'};")
        self.btn.setText("Remove" if inst else "Install")
        self.btn.setObjectName("danger" if inst else "primary")
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)
        self.btn.setEnabled(not busy)
        self.btn_cancel.setVisible(busy)

    def _clicked(self) -> None:
        if self.addon.is_installed():
            if self.tab.confirm_remove(self.addon):
                self.tab.remove(self.addon)
                self.state.setText("Removed")
                self.state.show()
                self.refresh()
            return
        self.install()

    def _ask_first(self) -> bool:
        """Add-ons that need a choice before installing (AI Images: which ComfyUI) ask it here."""
        ask = getattr(self.addon, "prepare_install", None)
        if ask is None or getattr(self.addon, "_pending", None):
            return True
        return bool(ask(self))

    def install(self) -> None:
        if not self._ask_first():
            return
        self.job = _Job(self.addon)
        self.job.progress.connect(self._progress)
        self.job.log.connect(self.tab.raw.append)
        self.job.finished.connect(self._finished)
        self.bar.setValue(0)
        self.bar.show()
        self.state.setText("Starting…")
        self.state.show()
        self.refresh()
        self.job.start()

    def _progress(self, pct: float, text: str) -> None:
        self.bar.setValue(int(pct * 10))
        self.state.setText(text)

    def _finished(self, ok: bool, msg: str) -> None:
        self.job = None
        self.state.setText(("✔ " if ok else "⚠ ") + msg)
        if ok:
            self.bar.hide()
            self.tab.installed.emit(self.addon)
        self.refresh()


class AddonsTab(QWidget):
    title = "Add-ons"
    icon = "application-x-addon"
    installed = Signal(object)   # OfficialAddon
    removed = Signal(object)

    def __init__(self, settings=None, status=None, parent=None, third_party: list | None = None,
                 errors: list[str] | None = None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.addons = official_addons()
        self.cards: dict[str, AddonCard] = {}
        self._pkg_job: _PkgJob | None = None
        self._pkg_result: dict | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        self.area = CardArea("addons", settings)
        self.header = TabHeader("Add-ons", "Optional extras. Each one adds its own tab and can be removed again "
                                "at any time.", [self.area])
        root.addWidget(self.header)
        root.addWidget(self.area, 1)
        for n, a in enumerate(self.addons):
            cardw = AddonCard(a, self)
            self.cards[a.id] = cardw
            self.area.add_card(cardw.card, n % 2, 10 + n)

        c = Card("addon-updates", "Add-on updates")
        c.add(help_label("Got a newer official add-on as a file (swale-addon-…zip)? Install it here - Swale "
                         "checks it, keeps the old version as a backup and switches after a restart. "
                         "Roll back in Settings → Components & updates."))
        self.pkg_state = muted("")
        c.add(self.pkg_state)
        self.pkg_bar = QProgressBar()
        self.pkg_bar.setRange(0, 0)               # busy: checking can take a while (TTS makes a test clip)
        self.pkg_bar.hide()
        c.add(self.pkg_bar)
        row = QHBoxLayout()
        self.btn_pkg = QPushButton("Install add-on package…")
        self.btn_pkg.clicked.connect(lambda: self.install_package())
        row.addStretch(1)
        row.addWidget(self.btn_pkg)
        c.add_layout(row)
        self.area.add_card(c, 0, 50)

        c = Card("own-addons", "Your own add-ons")
        c.add(help_label(f"Drop a Python add-on into {addons_dir()} and restart Swale to get a new tab."))
        self.third_label = muted("")
        c.add(self.third_label)
        row = QHBoxLayout()
        b = QPushButton("Open add-ons folder")
        b.clicked.connect(lambda: open_folder(str(addons_dir())))
        row.addStretch(1)
        row.addWidget(b)
        c.add_layout(row)
        self.area.add_card(c, 1, 60)
        self.set_third_party(third_party or [], errors or [])
        self.raw = RawLog()
        root.addWidget(self.raw)

    def set_third_party(self, names: list[str], errors: list[str]) -> None:
        txt = ("Loaded: " + ", ".join(names)) if names else "None loaded."
        if errors:
            txt += "\nSkipped (errors): " + "; ".join(errors)
        self.third_label.setText(txt)

    @property
    def pkg_busy(self) -> bool:
        return self._pkg_job is not None

    def install_package(self, path: str | None = None, wait: bool | None = None) -> dict | None:
        """Install an official add-on package (.zip); takes effect after a restart.

        The check, copy and self-test run on a worker thread, so the window keeps responding.
        With ``wait`` (the default when a path is passed in) this returns the manifest (None on
        failure) once done; otherwise it returns None right away and the card shows the outcome."""
        if self._pkg_job is not None:
            return None
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Install add-on package", "",
                                                  "Swale add-on package (swale-addon-*.zip);;Zip files (*.zip)")
            if not path:
                return None
            wait = bool(wait)
        elif wait is None:
            wait = True
        from pathlib import Path as _P
        self.pkg_state.setText(f"Checking {_P(path).name}… (Swale keeps working meanwhile)")
        self.pkg_bar.show()
        self.btn_pkg.setEnabled(False)
        self._pkg_result = None
        job = _PkgJob(str(path))
        job.done.connect(self._pkg_done)
        self._pkg_job = job
        loop = QEventLoop() if wait else None
        if loop is not None:
            job.done.connect(lambda *_: loop.quit())
        job.start()
        if loop is not None:
            if self._pkg_job is not None:
                loop.exec()
            return self._pkg_result
        return None

    def _pkg_done(self, man, err: str) -> None:
        self._pkg_job = None
        self.pkg_bar.hide()
        self.btn_pkg.setEnabled(True)
        if man is None:
            self.pkg_state.setText(f"Not installed: {err}")
            self._pkg_result = None
            return
        self._pkg_result = man
        msg = f"{man.get('name', man['id'])} {man['version']} installed - restart Swale to use it."
        self.pkg_state.setText(msg)
        if self.status is not None:
            self.status.showMessage(msg, 12000)
        for c in self.cards.values():
            c.refresh()

    def confirm_remove(self, addon: OfficialAddon) -> bool:
        text = getattr(addon, "remove_text", None)
        r = QMessageBox.question(self, "Remove add-on", text() if callable(text) else
                                 f"Remove {addon.name}? Its downloaded files ({addon.size_text}) will be "
                                 "deleted. Your settings and presets are kept.")
        return r == QMessageBox.Yes

    def remove(self, addon: OfficialAddon) -> None:
        self.removed.emit(addon)   # let the window drop the tab first
        addon.remove()

    def shutdown(self) -> None:
        for c in self.cards.values():
            if c.job:
                c.job.cancel.set()
