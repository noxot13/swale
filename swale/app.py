"""Swale main window."""
from __future__ import annotations

import argparse
import os
import sys
import threading
import traceback

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPushButton, QScrollArea, QStackedWidget,
                               QStatusBar, QVBoxLayout, QWidget)

from swale import APP_ID, APP_NAME, __version__
from swale.addons import AddonContext, discover_addons
from swale.addons.official import OfficialAddon
from swale.paths import assets_dir
from swale.platform import shortcuts
from swale.platform.pkg import install_hint
from swale.settings import Settings
from swale.theme import apply_theme
from swale.ui.addons_tab import AddonsTab
from swale.ui.converter_tab import ConverterTab
from swale.ui.downloader_tab import DownloaderTab
from swale.ui.notes_tab import NotesTab
from swale.ui.recorder_tab import RecorderTab
from swale.ui.settings_tab import SettingsTab

SIDEBAR_GLYPHS = {"Downloader": "⤓", "Recorder": "●", "Converter": "⇄", "TTS & Ambience": "✎",
                  "AI Images": "✦", "Add-ons": "✚", "Settings": "⚙", "Notes": "ℹ"}


def app_icon() -> QIcon:
    for name in ("swale.svg", "swale.png"):
        p = assets_dir() / name
        if p.exists():
            return QIcon(str(p))
    return QIcon.fromTheme("multimedia-audio-player")


class _Page:
    def __init__(self, title: str, widget: QWidget, scroll: QScrollArea, item: QListWidgetItem):
        self.title, self.widget, self.scroll, self.item = title, widget, scroll, item


class MainWindow(QMainWindow):
    _tools_ready = Signal(object)

    def __init__(self, settings: Settings | None = None, first_run_prompts: bool = True):
        super().__init__()
        from swale.ui import wheel
        wheel.install()          # the wheel scrolls pages; dropdowns / sliders only once clicked into
        self.s = settings or Settings()
        self.tools = None
        self.shortcut_box: QMessageBox | None = None
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1100, 780)
        self.setMinimumSize(840, 600)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.deps = QLabel("Checking tools…")
        self.deps.setObjectName("muted")
        self.status.addPermanentWidget(self.deps)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_sidebar())
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.pages: list[_Page] = []
        self._bind_tts_settings()
        self.ctx = AddonContext(settings=self.s, window=self,
                                log=lambda m: self.status.showMessage(str(m), 8000))
        self.downloader = DownloaderTab(self.s, self.status)
        self.recorder = RecorderTab(self.s, self.status)
        self.converter = ConverterTab(self.s, self.status)
        for t in (self.downloader, self.recorder, self.converter):
            self.add_tab(t, t.title)

        # Official add-ons that are installed get their tab right away.
        self.addons_tab = AddonsTab(self.s, self.status)
        self.official_tabs: dict[str, OfficialAddon] = {}
        for a in self.addons_tab.addons:
            if a.is_installed():
                self._add_official(a)
        # Third-party add-ons from ~/.config/swale/addons
        self.addons = []
        self.addon_errors: list[str] = []
        self._load_third_party()
        self.settings_tab = SettingsTab(self.s, self.status)
        # the manual includes pages from installed official add-ons and third-party add-ons
        self.notes = NotesTab(self.s, self.status,
                              addons=lambda: [*self.addons_tab.addons, *self.addons])
        self.add_tab(self.addons_tab, self.addons_tab.title)
        self.add_tab(self.settings_tab, self.settings_tab.title)
        self.add_tab(self.notes, self.notes.title)

        self.nav.currentRowChanged.connect(self._on_row)
        self.downloader.request_tab.connect(self.show_tab)
        self.addons_tab.installed.connect(self._on_addon_installed)
        self.addons_tab.removed.connect(self._on_addon_removed)
        self.settings_tab.request_update.connect(self.check_updates)
        self.settings_tab.ytdlp_changed.connect(self.downloader.invalidate_ytdlp)
        self.downloader.request_ytdlp_update.connect(self._update_ytdlp_from_downloader)
        last = self.s.get("last_tab", "Downloader")
        if not self.show_tab(str(last)):
            self.nav.setCurrentRow(0)

        geo = self.s.get("window_geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromHex(geo.encode()))

        self._tools_ready.connect(self._on_tools)
        threading.Thread(target=self._detect_tools, daemon=True).start()
        # Windows: the installer's own "Desktop shortcut" checkbox is the only offer (0.5) -
        # asking again here made a second shortcut.
        if first_run_prompts and not os.environ.get("SWALE_NO_FIRST_RUN") and sys.platform != "win32":
            QTimer.singleShot(900, self.maybe_prompt_shortcut)
        self.sync_appimage_launcher()
        self._core_housekeeping()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(10_000)
        self._autosave_timer.timeout.connect(self.autosave)
        self._autosave_timer.start()

    # ---- sidebar --------------------------------------------------------------
    def _build_sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("sidebarFrame")
        side.setFixedWidth(200)
        v = QVBoxLayout(side)
        v.setContentsMargins(6, 12, 6, 10)
        v.setSpacing(6)
        brand = QWidget()
        brand.setObjectName("brand")   # plain header: no hover, not clickable
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(10, 4, 6, 8)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(28, 28))
        name = QLabel(APP_NAME)
        name.setObjectName("brandName")
        bl.addWidget(logo)
        bl.addWidget(name, 1)
        v.addWidget(brand)
        self.brand = brand
        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setIconSize(QSize(20, 20))
        v.addWidget(self.nav, 1)
        ver = QLabel(f"v{__version__}")
        ver.setObjectName("muted")
        ver.setAlignment(Qt.AlignCenter)
        v.addWidget(ver)
        # backwards-compatible alias used by older tests/add-ons
        self.sidebar = self.nav
        return side

    # ---- tabs -------------------------------------------------------------------
    @property
    def tabs(self) -> list[QWidget]:
        return [p.widget for p in self.pages]

    def tab_titles(self) -> list[str]:
        return [p.title for p in self.pages]

    def add_tab(self, widget: QWidget, title: str, icon: str = "", before: str | None = None) -> None:
        glyph = SIDEBAR_GLYPHS.get(title, "◆")
        item = QListWidgetItem(f"  {glyph}   {title}")
        item.setSizeHint(QSize(180, 42))
        scroll = QScrollArea()  # keeps layouts readable on small screens
        scroll.setObjectName("tabscroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(widget)
        if not hasattr(widget, "title"):
            widget.title = title  # type: ignore[attr-defined]
        idx = len(self.pages)
        if before:
            idx = next((i for i, p in enumerate(self.pages) if p.title == before), idx)
        self.nav.insertItem(idx, item)
        self.stack.insertWidget(idx, scroll)
        self.pages.insert(idx, _Page(title, widget, scroll, item))

    def remove_tab(self, title: str) -> bool:
        for i, p in enumerate(self.pages):
            if p.title == title:
                was_current = self.nav.currentRow() == i
                fn = getattr(p.widget, "shutdown", None)
                if fn:
                    try:
                        fn()
                    except Exception:  # noqa: BLE001
                        pass
                self.nav.takeItem(i)
                self.stack.removeWidget(p.scroll)
                p.scroll.deleteLater()
                del self.pages[i]
                if was_current:
                    self.show_tab("Add-ons")
                return True
        return False

    def show_tab(self, title: str) -> bool:
        for i, p in enumerate(self.pages):
            if p.title.lower() == title.lower():
                self.nav.setCurrentRow(i)
                return True
        return False

    def _on_row(self, row: int) -> None:
        if 0 <= row < len(self.pages):
            self.stack.setCurrentIndex(row)
            self.s.set("last_tab", self.pages[row].title)

    # ---- add-ons -----------------------------------------------------------------
    def _add_official(self, addon: OfficialAddon) -> None:
        try:
            addon.activate()
            w = addon.create_widget(self.ctx)
            before = "Add-ons" if any(p.title == "Add-ons" for p in self.pages) else None
            self.add_tab(w, addon.name, addon.icon, before=before)
            self.official_tabs[addon.id] = addon
        except Exception:  # noqa: BLE001
            msg = traceback.format_exc(limit=2).strip().splitlines()[-1]
            self.status.showMessage(f"{addon.name} couldn't start: {msg}", 12000)

    def _bind_tts_settings(self) -> None:
        """TTS keeps its model folder in Swale's settings; only once that add-on is here."""
        try:
            from swale.addons.official import available, load_addon
            if available("tts") and load_addon("tts"):
                from swale.addons.official.tts import models as tts_models
                tts_models.bind_settings(self.s)
        except Exception:  # noqa: BLE001
            pass

    def _on_addon_installed(self, addon: OfficialAddon) -> None:
        if addon.id == "tts":
            self._bind_tts_settings()
            try:
                self.settings_tab.refresh_model()
            except Exception:  # noqa: BLE001
                pass
        if addon.id not in self.official_tabs:
            self._add_official(addon)
        self.status.showMessage(f"{addon.name} installed - it's in the sidebar now.", 8000)
        self.show_tab(addon.name)

    def _on_addon_removed(self, addon: OfficialAddon) -> None:
        self.remove_tab(addon.name)
        self.official_tabs.pop(addon.id, None)
        self.status.showMessage(f"{addon.name} removed.", 8000)

    def _load_third_party(self) -> None:
        res = discover_addons()
        from swale.addons.official import LOAD_ERRORS
        self.addon_errors = list(LOAD_ERRORS) + res.errors
        for a in res.addons:
            try:
                w = a.create_widget(self.ctx)
                self.add_tab(w, a.name, a.icon)
                self.addons.append(a)
            except Exception:  # noqa: BLE001
                self.addon_errors.append(f"{a.name}: {traceback.format_exc(limit=2).splitlines()[-1]}")
        for e in self.addon_errors:
            self.downloader.raw.append("[add-on] " + e)
        self.addons_tab.set_third_party([a.name for a in self.addons], self.addon_errors)

    # ---- desktop shortcut / updates -------------------------------------------------
    def maybe_prompt_shortcut(self) -> None:
        if self.s.get("shortcut_prompted"):
            return
        self.s.set("shortcut_prompted", True)
        self.s.save()
        if shortcuts.shortcut_exists():
            return
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIconPixmap(app_icon().pixmap(48, 48))
        box.setText("Add a Swale shortcut to your desktop?")
        box.setInformativeText("You can add or remove it any time in Settings.")
        yes = box.addButton("Yes, add it", QMessageBox.AcceptRole)
        box.addButton("Not now", QMessageBox.RejectRole)
        box.setDefaultButton(yes)
        box.finished.connect(lambda _r: box.clickedButton() is yes and self.create_shortcut())
        self.shortcut_box = box
        box.open()  # window-modal sheet, doesn't block the app

    _bg_note = Signal(str)

    def _core_housekeeping(self) -> None:
        """Small core updates: confirm this start worked, tidy up, report a skipped update."""
        try:   # backups of add-on / Kokoro updates that have worked for a while
            from swale.core.components import prune_proven_backups
            threading.Thread(target=prune_proven_backups, daemon=True).start()
        except Exception:  # noqa: BLE001
            pass
        notes: list[str] = []
        if getattr(self.s, "load_note", ""):
            notes.append(self.s.load_note)
        try:   # add-on copies: outdated / withdrawn ones, extra backups
            from swale.addons.official import housekeeping as addon_housekeeping
            notes += addon_housekeeping()
        except Exception:  # noqa: BLE001
            pass
        try:   # hot-fix: drop other versions' fixes; a start that worked confirms the running one
            from swale import HOTFIX, HOTFIX_FAILED
            from swale.core import hotfix
            hotfix.housekeeping()
            if HOTFIX_FAILED:
                notes.append(f"Hot-fix {HOTFIX_FAILED} was switched off because Swale didn't start cleanly with "
                             "it. Settings → Online fixes & tips can switch it on again or remove it.")
            if HOTFIX:   # the window opened and stayed up: this start worked (also confirmed on close)
                from swale.core.core_update import GOOD_AFTER_SEC
                QTimer.singleShot(GOOD_AFTER_SEC * 1000, hotfix.mark_good)
        except Exception:  # noqa: BLE001
            pass
        try:
            from swale.core import remote
            remote.set_enabled(bool(self.s.get("remote_config", True)))
            msg = remote.update_message()
            if msg:
                notes.append(msg["text"] + (f"  {msg['url']}" if msg.get("url") else ""))
        except Exception:  # noqa: BLE001
            pass
        self._bg_note.connect(self._on_bg_note)
        if not (os.environ.get("SWALE_NO_AUTOUPDATE") or os.environ.get("SWALE_NO_FIRST_RUN")):
            from swale.core import autoupdate
            QTimer.singleShot(4000, lambda: autoupdate.start(self.s, self._bg_note.emit))
        for i, n in enumerate(notes):
            QTimer.singleShot(2500 + 9000 * i, lambda n=n: self.status.showMessage(str(n), 15000))
        try:
            from swale.core import core_update
            note = core_update.housekeeping()
            if core_update.running_overlay():
                QTimer.singleShot(core_update.GOOD_AFTER_SEC * 1000, core_update.mark_good)
        except Exception:  # noqa: BLE001 - never block start-up
            return
        if note:
            QTimer.singleShot(1500, lambda: self.status.showMessage(note, 20000))

    def bring_to_front(self, msg: str = "show") -> None:
        """A second Swale was started: show this one instead (and the tab it asked for)."""
        if msg.startswith("tab:"):
            self.show_tab(msg[4:])
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_bg_note(self, msg: str) -> None:
        """A message from the background updates (yt-dlp, hot-fix, add-on restored)."""
        self.status.showMessage(msg, 15000)
        try:
            self.downloader.raw.append("[updates] " + msg)
        except Exception:  # noqa: BLE001
            pass
        if msg.startswith("yt-dlp"):
            self.downloader.invalidate_ytdlp()
            self.settings_tab.refresh_ytdlp_label()
        for a in self.addons_tab.sync_loaded():
            self._on_addon_installed(a)

    def sync_appimage_launcher(self):
        """AppImage: keep 'Swale (AppImage)' in the app launcher, with the current path."""
        if not os.environ.get("APPIMAGE"):
            return None
        if self.s.get("playerctl_bundled", False):
            try:   # refresh the copied-out playerctl (the AppImage may have been updated)
                from swale.platform import playerctl_bundle
                playerctl_bundle.sync(True)
            except Exception:  # noqa: BLE001
                pass
        if not self.s.get("appimage_launcher", True):
            return None
        try:
            return shortcuts.register_appimage_launcher()
        except Exception:  # noqa: BLE001 - never block start-up
            return None

    def create_shortcut(self) -> None:
        self.settings_tab.create_shortcut()

    def _update_ytdlp_from_downloader(self) -> None:
        self.show_tab("Settings")
        self.settings_tab.update_ytdlp()

    def check_updates(self) -> None:
        from swale.ui.update_dialog import UpdateDialog
        self._update_dialog = UpdateDialog(self)
        self._update_dialog.open()

    # ---- tool detection -----------------------------------------------------------
    def _detect_tools(self) -> None:
        from swale.core.tools import detect_tools
        try:
            rep = detect_tools(self.s.get("ytdlp_source", "auto"))
        except Exception as e:  # noqa: BLE001
            rep = e
        self._tools_ready.emit(rep)

    def _on_tools(self, rep) -> None:
        if isinstance(rep, Exception):
            self.deps.setText(f"Tool check failed: {rep}")
            return
        self.tools = rep
        self.ctx.tools = rep
        gpu = rep.gpu_label if rep.hw_encoders else "CPU encode"
        bits = [f"yt-dlp {rep.ytdlp_version}" if rep.ytdlp_version else "⚠ yt-dlp missing",
                "ffmpeg ✓" if rep.ffmpeg else "⚠ ffmpeg missing", gpu, rep.audio_system or "audio ?"]
        self.deps.setText("   ·   ".join(bits))
        self.deps.setToolTip("\n".join(rep.summary_lines()))
        if not rep.ffmpeg:
            QMessageBox.warning(self, APP_NAME, "ffmpeg was not found. Install it to convert and record "
                                                f"({install_hint('ffmpeg')}).")

    # ---- lifecycle ------------------------------------------------------------------
    def closeEvent(self, e) -> None:
        self.final_save()
        super().closeEvent(e)

    def autosave(self) -> bool:
        """Every few seconds and when Swale quits in any way: pull each tab's current choices into
        the settings and write settings.json when something changed (a crash, a kill or a power cut
        used to lose everything changed since Swale was opened). Returns True when it wrote."""
        widgets = []
        for p in self.pages:
            widgets.append(p.widget)
            try:   # sections inside a tab (e.g. the Converter's GIF and picture parts)
                widgets += [w for w in p.widget.findChildren(QWidget) if hasattr(w, "store_settings")]
            except RuntimeError:
                pass
        for w in widgets:
            fn = getattr(w, "store_settings", None)
            if fn:
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
        try:
            self.s.set("window_geometry", bytes(self.saveGeometry().toHex()).decode())
        except Exception:  # noqa: BLE001
            pass
        try:
            return self.s.save_if_changed()
        except OSError:
            return False

    def final_save(self) -> None:
        """Closing (window closed, app quit, logout / SIGTERM): confirm this start, stop the tabs'
        work, save. Runs once."""
        if getattr(self, "_final_saved", False):
            return
        self._final_saved = True
        try:   # a core update / hot-fix that got as far as a normal close has proven it starts
            from swale.core import core_update, hotfix
            if core_update.running_overlay():
                core_update.mark_good()
            hotfix.mark_good()
        except Exception:  # noqa: BLE001
            pass
        for p in self.pages:
            fn = getattr(p.widget, "shutdown", None)
            if fn:
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
        for a in [*self.official_tabs.values(), *self.addons]:   # e.g. TTS: unload Kokoro
            try:
                a.on_close()
            except Exception:  # noqa: BLE001
                pass
        self.s.set("window_geometry", bytes(self.saveGeometry().toHex()).decode())
        try:
            self.s.save()
        except OSError:
            pass


def _print_check() -> int:
    from swale.addons.official import official_addons
    from swale.core.tools import detect_tools
    rep = detect_tools(Settings().get("ytdlp_source", "auto"))
    print(f"{APP_NAME} {__version__}")
    for line in rep.summary_lines():
        print("  " + line)
    for a in official_addons():
        print(f"  Add-on {a.name}: {'installed' if a.is_installed() else 'not installed'}")
    miss = rep.missing_optional()
    print("  Missing: " + (", ".join(miss) if miss else "nothing"))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=APP_ID, description="Swale media toolkit")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    ap.add_argument("--check", action="store_true", help="print detected tools and exit")
    ap.add_argument("--tab", help="open on a tab (Downloader, Recorder, Converter, TTS & Ambience, AI Images, Add-ons, Settings, Notes)")
    ap.add_argument("--create-desktop-shortcut", action="store_true", help="create the desktop shortcut and exit")
    ap.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)  # after an update: wait for the old one
    args, qt_args = ap.parse_known_args(argv if argv is not None else sys.argv[1:])
    if sys.platform == "win32":
        from swale.platform.windows import prepare_process
        prepare_process()   # bundled bin/ on PATH, taskbar identity, log file under pythonw
    from swale.platform.base import setup_tool_path
    setup_tool_path()       # Swale's updated ffmpeg / deno / playerctl copies come first
    if args.check:
        return _print_check()
    if args.create_desktop_shortcut:
        print(shortcuts.create_desktop_shortcut())
        return 0
    QApplication.setApplicationName(APP_NAME)
    QApplication.setDesktopFileName(APP_ID)  # matches swale.desktop -> correct Wayland icon
    app = QApplication([sys.argv[0], *qt_args])
    from swale.platform.instance import SingleInstance, tell_running
    inst = SingleInstance()
    if not inst.acquire(20_000 if args.restarted else 0):
        if tell_running(f"tab:{args.tab}" if args.tab else "show"):
            return 0                                   # the open Swale came to the front
        if not inst.acquire(3000):                     # it is just closing / not answering
            QMessageBox.information(None, APP_NAME, "Swale is already open.")
            return 0
    inst.listen()
    apply_theme(app)
    app.setWindowIcon(app_icon())
    w = MainWindow()
    inst.message.connect(w.bring_to_front)
    app.aboutToQuit.connect(w.final_save)              # logout / SIGTERM / quit(): still saved
    _quit_on_signals(app)
    if args.tab:
        w.show_tab(args.tab)
    w.show()
    try:
        return app.exec()
    finally:
        inst.release()


def _quit_on_signals(app) -> None:
    """SIGTERM / SIGINT (logout, shutdown, kill) close Swale normally, so settings, the queue and the
    hot-fix / core-update confirmation are saved. Python only sees signals while it runs some code,
    so a light timer lets it look every half second."""
    import signal
    for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None),
                getattr(signal, "SIGHUP", None)):
        if sig is None:
            continue
        try:
            signal.signal(sig, lambda *_: app.quit())
        except (ValueError, OSError):
            pass
    t = QTimer(app)
    t.timeout.connect(lambda: None)
    t.start(500)
    app._signal_timer = t
