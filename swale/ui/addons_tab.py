"""Add-ons tab: install / remove official add-ons, open the custom add-ons folder."""
from __future__ import annotations

import re
import threading

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

from swale.addons.official import OfficialAddon, official_addons
from swale.addons.official.base import InstallCancelled
from swale.paths import addons_dir
from swale.ui.cards import Card, CardArea, TabHeader, help_label
from swale.ui.widgets import RawLog, muted, open_folder, primary


def _vk(v) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def update_offer(aid: str, installed: str | None) -> dict | None:
    """{"version", ...} when the signed online config (or Swale's built-in copy of it) lists a newer,
    usable version of official add-on ``aid`` than ``installed``. No network: the config is already
    on disk. None when up to date, unknown, withdrawn or made for a newer Swale."""
    try:
        from swale import __version__
        from swale.core import remote
        info = remote.addon_info(aid)
        ver = str(info.get("version") or "")
        if not (ver and info.get("url") and installed):
            return None
        if _vk(info.get("min_swale")) > _vk(__version__) or remote.addon_blocked(aid, ver):
            return None
        return dict(info) if _vk(ver) > _vk(installed) else None
    except Exception:  # noqa: BLE001 - the badge is a courtesy, never an error
        return None


class _Job(QObject):
    progress = Signal(float, str)
    log = Signal(str)
    finished = Signal(bool, str)

    def __init__(self, addon: OfficialAddon, update: bool = False):
        super().__init__()
        self.addon = addon
        self.update = update          # fetch + check + install the newer add-on package (keeps one backup)
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        def run():
            try:
                if self.update:
                    from swale.addons.official import download_text, fetch_addon
                    man = fetch_addon(self.addon.id, progress=lambda p: self.progress.emit(
                        p, download_text(self.addon.name, p)), log=self.log.emit)
                    self.finished.emit(True, f"{self.addon.name} {man['version']} is installed - restart Swale to use it.")
                    return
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
        self.btn_update = primary("Update")
        self.btn_update.hide()
        self.offer: dict | None = None
        self.updating = False
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.hide()
        row.addStretch(1)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_update)
        row.addWidget(self.btn)
        cl.addLayout(row)
        self.btn.clicked.connect(self._clicked)
        self.btn_update.clicked.connect(self.update)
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
        if not getattr(self.addon, "available", True):
            self.ver.setText("")
            self.badge.setText("○  Not downloaded")
            self.badge.setStyleSheet("color:#98a2ad;")
            self.btn.setText("Install")
            self.btn.setObjectName("primary")
            self.btn.style().unpolish(self.btn)
            self.btn.style().polish(self.btn)
            self.btn.setEnabled(not busy)
            self.btn_cancel.setVisible(busy)
            self.btn.setToolTip("Downloads the add-on itself (a small package from Swale's GitHub release) "
                                "and then sets it up. Nothing is downloaded until you click.")
            return
        stale = not inst and getattr(self.addon, "runtime_stale", lambda: False)()
        self.badge.setText("●  Installed" if inst else
                           "○  Needs reinstall (Python was updated)" if stale else "○  Not installed")
        self.badge.setStyleSheet(f"color:{'#5cbf6e' if inst else '#98a2ad'};")
        self.btn.setText("Remove" if inst else "Install")
        self.btn.setObjectName("danger" if inst else "primary")
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)
        self.btn.setEnabled(not busy)
        self.btn_cancel.setVisible(busy and not self.updating)
        # a newer add-on version in the signed online list (0.7.0: add-ons no longer update with Swale)
        self.offer = update_offer(self.addon.id, v.get("active") or getattr(self.addon, "version", "")) if inst else None
        if self.offer:
            cur = v.get("active") or getattr(self.addon, "version", "")
            self.badge.setText(f"⬆  Update available (v{cur} → v{self.offer['version']})")
            self.badge.setStyleSheet("color:#e0a43a;")
            self.btn.setObjectName("")           # Remove stays, as a plain secondary button
            self.btn.style().unpolish(self.btn)
            self.btn.style().polish(self.btn)
            self.btn_update.setToolTip("Downloads the newer add-on (checked against its checksum), tests it and keeps "
                                       "your current version as the one backup. Restart Swale afterwards.")
        self.btn_update.setVisible(bool(self.offer) and not self.updating)
        self.btn_update.setEnabled(not busy)

    def update(self) -> None:
        """Update button: the same download + checksum + install path as Install, on a worker thread."""
        if self.job is not None or not self.offer:
            return
        self.updating = True
        self.job = _Job(self.addon, update=True)
        self.job.progress.connect(self._progress)
        self.job.log.connect(self.tab.raw.append)
        self.job.finished.connect(self._update_finished)
        self.bar.setValue(0)
        self.bar.show()
        self.state.setText("Starting the update…")
        self.state.show()
        self.refresh()
        self.job.start()

    def _update_finished(self, ok: bool, msg: str) -> None:
        self.job = None
        self.updating = False
        self.bar.hide()
        self.state.setText(("✔ " if ok else "⚠ Not updated: ") + msg + ("" if ok else " Your current version was kept."))
        self.state.show()
        if ok and self.tab.status is not None:
            self.tab.status.showMessage(msg, 15000)
        self.refresh()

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

    def swap_in_real(self) -> bool:
        """The add-on's code just arrived: replace the stand-in with the real add-on."""
        from swale.addons.official import load_addon, real_addon
        if getattr(self.addon, "available", True) or not load_addon(self.addon.id):
            return False
        try:
            real = real_addon(self.addon.id)
        except Exception as e:  # noqa: BLE001
            self.state.setText(f"⚠ The add-on didn't load: {e}")
            self.state.show()
            return False
        self.tab.replace_addon(self.addon, real)
        self.addon = real
        self.refresh()
        return True

    def install(self) -> None:
        missing = not getattr(self.addon, "available", True)
        if not missing and not self._ask_first():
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
        if ok and not getattr(self.addon, "available", True):
            # step 1 done (the add-on's code); now its own setup, which may ask first (AI Images)
            if self.swap_in_real():
                self.state.setText("✔ Add-on downloaded - setting it up…")
                if self.addon.is_installed():
                    self.bar.hide()
                    self.tab.installed.emit(self.addon)
                    self.refresh()
                else:
                    self.install()
                return
            ok, msg = False, "The add-on was downloaded but didn't load - see the log below."
        if not ok and "Install add-on package" not in msg and not getattr(self.addon, "available", True):
            msg += " (Offline? Get swale-addon-….zip from the release page and use Install add-on package….)"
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
        c.add(help_label("The official add-ons aren't part of the Swale download - Install on a card fetches "
                         "one (checked against the release's checksums). Offline, or got a newer one as a file "
                         "(swale-addon-…zip)? Install it here - Swale checks it and keeps the old version as a "
                         "backup (one copy, removed once the new one has worked a while). "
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
        self._told: set = set()
        self.check_updates()                                  # cheap: reads the config already on disk
        # look again whenever a newer online list arrives (start-up fetch, the 12-hourly check,
        # Settings → Check now) - it used to be one look 45 s after start-up only
        self._seen_gen = self._remote_gen()
        self._gen_timer = QTimer(self)
        self._gen_timer.setInterval(10_000)
        self._gen_timer.timeout.connect(self._maybe_recheck)
        self._gen_timer.start()

    @staticmethod
    def _remote_gen() -> int:
        try:
            from swale.core import remote
            return remote.generation()
        except Exception:  # noqa: BLE001
            return -1

    def _maybe_recheck(self) -> None:
        g = self._remote_gen()
        if g != self._seen_gen:
            self._seen_gen = g
            self.check_updates()

    def check_updates(self) -> list[str]:
        """Refresh every card's update badge from the (possibly just fetched) signed config and say
        so once in the status bar. Returns the ids with an update."""
        found = []
        for aid, c in self.cards.items():
            if c.job is None:
                c.refresh()
            if c.offer:
                found.append(aid)
        new = [a for a in found if a not in self._told]
        if new and self.status is not None:
            self._told.update(new)
            names = ", ".join(self.cards[a].addon.name for a in new)
            self.status.showMessage(f"Add-on update available: {names} - see the Add-ons tab.", 15000)
        return found

    def replace_addon(self, old, new) -> None:
        self.addons = [new if a is old else a for a in self.addons]

    def sync_loaded(self) -> list:
        """Add-ons whose code arrived in the background (restore after an update): swap them in.
        Returns the ones that are ready to use (the window adds their tabs)."""
        ready = []
        for c in self.cards.values():
            if not getattr(c.addon, "available", True) and c.job is None and c.swap_in_real():
                if c.addon.is_installed():
                    ready.append(c.addon)
        self.check_updates()
        return ready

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
        card = self.cards.get(man.get("id"))
        if card is not None and not getattr(card.addon, "available", True) and card.swap_in_real():
            msg = f"{man.get('name', man['id'])} {man['version']} is ready - click Install on its card to set it up."
            if card.addon.is_installed():
                self.installed.emit(card.addon)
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
