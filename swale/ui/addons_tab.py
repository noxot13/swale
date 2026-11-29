"""Add-ons tab: install / remove official add-ons, open the custom add-ons folder."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout,
                               QWidget)

from swale.addons.official import OfficialAddon, official_addons
from swale.addons.official.base import InstallCancelled
from swale.paths import addons_dir
from swale.ui.widgets import RawLog, card, h1, muted, open_folder, primary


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


class AddonCard(QWidget):
    def __init__(self, addon: OfficialAddon, tab: "AddonsTab"):
        super().__init__()
        self.addon = addon
        self.tab = tab
        self.job: _Job | None = None
        c, cl = card()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(c)
        top = QHBoxLayout()
        name = QLabel(addon.name)
        name.setStyleSheet("font-weight:600; font-size:12pt;")
        self.ver = muted("")
        self.badge = QLabel()
        size = QLabel(addon.size_text)
        size.setObjectName("muted")
        top.addWidget(name)
        top.addWidget(self.ver)
        top.addWidget(self.badge)
        top.addStretch(1)
        top.addWidget(size)
        cl.addLayout(top)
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
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        root.addWidget(h1("Add-ons"))
        root.addWidget(muted("Optional extras. Each one adds its own tab and can be removed again at any time."))
        for a in self.addons:
            cardw = AddonCard(a, self)
            self.cards[a.id] = cardw
            root.addWidget(cardw)

        c, cl = card()
        t = QLabel("Add-on updates")
        t.setStyleSheet("font-weight:600;")
        cl.addWidget(t)
        cl.addWidget(muted("Got a newer official add-on as a file (swale-addon-…zip)? Install it here - Swale "
                           "checks it, keeps the old version as a backup and switches after a restart. "
                           "Roll back in Settings → Components & updates."))
        self.pkg_state = muted("")
        cl.addWidget(self.pkg_state)
        row = QHBoxLayout()
        self.btn_pkg = QPushButton("Install add-on package…")
        self.btn_pkg.clicked.connect(lambda: self.install_package())
        row.addStretch(1)
        row.addWidget(self.btn_pkg)
        cl.addLayout(row)
        root.addWidget(c)

        c, cl = card()
        t = QLabel("Your own add-ons")
        t.setStyleSheet("font-weight:600;")
        cl.addWidget(t)
        cl.addWidget(muted(f"Drop a Python add-on into {addons_dir()} and restart Swale to get a new tab."))
        self.third_label = muted("")
        cl.addWidget(self.third_label)
        row = QHBoxLayout()
        b = QPushButton("Open add-ons folder")
        b.clicked.connect(lambda: open_folder(str(addons_dir())))
        row.addStretch(1)
        row.addWidget(b)
        cl.addLayout(row)
        root.addWidget(c)
        self.set_third_party(third_party or [], errors or [])
        self.raw = RawLog()
        root.addWidget(self.raw)
        root.addStretch(1)

    def set_third_party(self, names: list[str], errors: list[str]) -> None:
        txt = ("Loaded: " + ", ".join(names)) if names else "None loaded."
        if errors:
            txt += "\nSkipped (errors): " + "; ".join(errors)
        self.third_label.setText(txt)

    def install_package(self, path: str | None = None) -> dict | None:
        """Install an official add-on package (.zip); takes effect after a restart."""
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Install add-on package", "",
                                                  "Swale add-on package (swale-addon-*.zip);;Zip files (*.zip)")
            if not path:
                return None
        from swale.addons.official import PackageError, install_addon_package
        try:
            man = install_addon_package(path)
        except (PackageError, OSError) as e:
            self.pkg_state.setText(f"Not installed: {e}")
            return None
        msg = f"{man.get('name', man['id'])} {man['version']} installed - restart Swale to use it."
        self.pkg_state.setText(msg)
        if self.status is not None:
            self.status.showMessage(msg, 12000)
        for c in self.cards.values():
            c.refresh()
        return man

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
