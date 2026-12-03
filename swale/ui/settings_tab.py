"""Settings tab: app-wide options only (per-tab folders stay on their own tabs)."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from swale import APP_NAME, __version__
from swale.core.updater import resolve_ytdlp, update_ytdlp
from swale.platform import playerctl_bundle, shortcuts
from swale.ui.cards import Card, CardArea, TabHeader, help_label
from swale.ui.widgets import muted

YTDLP_SRC = [("Auto (newest)", "auto"), ("System copy", "system"), ("Swale's own copy", "managed")]


class _TTSModels:
    """The TTS add-on's model helpers, only once that add-on is on this computer (0.7: add-ons
    aren't part of the download any more)."""

    def ok(self) -> bool:
        try:
            from swale.addons.official import available, load_addon
            return available("tts") and load_addon("tts")
        except Exception:  # noqa: BLE001
            return False

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        import importlib
        from swale.addons.official import load_addon
        load_addon("tts")
        return getattr(importlib.import_module("swale.addons.official.tts.models"), name)


models = _TTSModels()


def _mb(n: int) -> str:
    return f"{n / 1e6:.0f} MB"


class SettingsTab(QWidget):
    title = "Settings"
    icon = "preferences-system"
    request_update = Signal()          # -> main window opens the update dialog
    ytdlp_changed = Signal()           # yt-dlp source or version changed
    model_dir_changed = Signal(str)
    _ytdlp_done = Signal(str)
    _online_done = Signal(str)

    def __init__(self, settings, status=None, parent=None, desktop: Path | None = None,
                 components: list | None = None, synchronous: bool = False, appimage: bool | None = None):
        super().__init__(parent)
        import os
        self.s = settings
        self.component_list = components     # tests pass fakes; None = the real list
        self.synchronous = synchronous
        self.is_appimage = bool(os.environ.get("APPIMAGE")) if appimage is None else appimage
        self.status = status
        self.desktop = desktop             # tests point this at a temp folder
        # Confirmation hook (tests replace it); returns True for "Yes".
        self.confirm = self._confirm_dialog
        if models.ok():
            models.bind_settings(settings)
        self._build()
        self._wire()
        self.refresh()

    # ---- UI ---------------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        self.area = CardArea("settings", self.s)
        self.header = TabHeader("Settings", "App-wide options. Each tab keeps its own save folder on that tab.",
                                [self.area])
        root.addWidget(self.header)
        root.addWidget(self.area, 1)

        # Desktop shortcut
        c = Card("shortcut", "Desktop shortcut")
        self.sc_state = muted("")
        c.add(self.sc_state)
        row = QHBoxLayout()
        self.btn_sc_create = QPushButton("Create desktop shortcut")
        self.btn_sc_remove = QPushButton("Remove desktop shortcut")
        row.addWidget(self.btn_sc_create)
        row.addWidget(self.btn_sc_remove)
        row.addStretch(1)
        c.add_layout(row)
        self.area.add_card(c, 0, 10)

        # Download history (playlist resume)
        c = Card("history", "Download history")
        self.history_state = muted("")
        c.add(self.history_state)
        hrow = QHBoxLayout()
        self.btn_forget = QPushButton("Forget download history")
        hrow.addWidget(self.btn_forget)
        hrow.addStretch(1)
        c.add_layout(hrow)
        c.add(help_label("Swale only uses this list to resume playlists (it skips videos a playlist already "
                         "downloaded). Links you add one by one always download again. Forgetting the "
                         "history never deletes any files."))
        self.area.add_card(c, 0, 20)

        # Updates
        c = Card("updates", "Updates")
        urow = QHBoxLayout()
        self.btn_app_update = QPushButton("Check for updates")
        urow.addWidget(QLabel(f"{APP_NAME} {__version__}"))
        urow.addSpacing(12)
        urow.addWidget(self.btn_app_update)
        urow.addStretch(1)
        c.field(APP_NAME, urow)
        yrow = QHBoxLayout()
        self.yt_src = QComboBox()
        for label, key in YTDLP_SRC:
            self.yt_src.addItem(label, key)
        self.yt_src.setCurrentIndex(max(0, self.yt_src.findData(self.s.get("ytdlp_source", "auto"))))
        self.btn_ytdlp = QPushButton("Update yt-dlp")
        yrow.addWidget(self.yt_src)
        yrow.addWidget(self.btn_ytdlp)
        yrow.addStretch(1)
        self.yt_ver = muted("…")
        c.field("yt-dlp", yrow, self.yt_ver)
        self.chk_yt_auto = QCheckBox("Keep Swale's yt-dlp up to date by itself (checks once a week)")
        self.chk_yt_auto.setChecked(bool(self.s.get("ytdlp_auto_update", True)))
        self.chk_yt_auto.setToolTip("Only Swale's own copy is updated. A yt-dlp from your system / package manager "
                                    "is never touched, and with “System copy” picked nothing is changed.")
        c.add(self.chk_yt_auto)
        c.add(help_label("Updating yt-dlp fixes most YouTube download hiccups."))
        self.area.add_card(c, 0, 30)

        # Online fixes & tips (0.7): the signed online config, hot-fixes, site plug-ins, overrides
        c = Card("online", "Online fixes & tips")
        self.chk_remote = QCheckBox("Use Swale's online list (starter models, graphics cards, tips, fixes)")
        self.chk_remote.setChecked(bool(self.s.get("remote_config", True)))
        self.chk_hotfix = QCheckBox("Install small signed fixes by themselves (hot-fixes, site plug-ins)")
        self.chk_hotfix.setChecked(bool(self.s.get("auto_hotfix", True)))
        c.add(self.chk_remote)
        c.add(self.chk_hotfix)
        self.online_state = muted("")
        self.online_state.setWordWrap(True)
        c.add(self.online_state)
        self.tip = QLabel("")
        self.tip.setWordWrap(True)
        self.tip.setOpenExternalLinks(True)
        c.add(self.tip)
        orow = QHBoxLayout()
        self.btn_online_check = QPushButton("Check now")
        self.btn_hotfix_file = QPushButton("Install fix file…")
        self.btn_hotfix_file.setToolTip("A swale-hotfix-….zip or a site plug-in zip - Swale checks its signature first.")
        self.btn_hotfix_remove = QPushButton("Remove hot-fix")
        self.btn_hotfix_retry = QPushButton("Switch hot-fix on again")
        self.btn_hotfix_retry.setToolTip("Gives a hot-fix that was switched off (Swale didn't start cleanly with it) "
                                         "another try on the next start.")
        self.btn_hotfix_retry.hide()
        self.btn_overrides = QPushButton("Open overrides folder")
        self.btn_overrides.setToolTip("Your own config.json (changes on top of the online list), snippets.json "
                                      "(prompt snippets) and notes/*.md (manual pages). Never overwritten by updates.")
        for b in (self.btn_online_check, self.btn_hotfix_file, self.btn_hotfix_remove, self.btn_hotfix_retry,
                  self.btn_overrides):
            orow.addWidget(b)
        orow.addStretch(1)
        c.add_layout(orow)
        c.add(help_label("Everything here is signed by Swale's key and checked before use; a fix that doesn't "
                         "start cleanly is removed by itself. Nothing personal is sent - Swale only downloads."))
        self.area.add_card(c, 1, 45)

        # Layout
        c = Card("layout", "Layout")
        lrow = QHBoxLayout()
        self.btn_reset_layouts = QPushButton("Reset all tab layouts")
        lrow.addWidget(self.btn_reset_layouts)
        lrow.addStretch(1)
        c.add_layout(lrow)
        c.add(help_label("Every tab's cards back in their original places and sizes. Drag a card by its ⠿ "
                         "handle to move it, drag its bottom edge to make it taller, right-click the handle "
                         "for more."))
        self.area.add_card(c, 0, 40)

        # Components & updates (one place for everything Swale uses)
        c = Card("components", "Components & updates", grow=True)
        c.add(help_label("Swale, yt-dlp, deno, ffmpeg and add-ons - check them all at once, see what each "
                         "download weighs, update one or all, and roll back if something misbehaves."))
        from swale.ui.components_panel import ComponentsPanel
        self.components = ComponentsPanel(self.component_list, synchronous=self.synchronous)
        c.add(self.components, 1)
        self.area.add_card(c, 1, 50)

        # AppImage extras (only shown when running as an AppImage)
        c = Card("appimage", "AppImage")
        self.appimage_card = c
        self.chk_launcher = QCheckBox(f"Show \u201c{shortcuts.APPIMAGE_NAME}\u201d in the app launcher / start menu")
        self.chk_launcher.setChecked(bool(self.s.get("appimage_launcher", True)))
        c.add(self.chk_launcher)
        mrow = QHBoxLayout()
        self.btn_menu_add = QPushButton("Add Swale to app menu")
        self.btn_menu_add.setToolTip("Puts “Swale (AppImage)” in your app launcher / start menu, pointing at "
                                     "this AppImage.")
        self.btn_menu_remove = QPushButton("Remove from app menu")
        self.menu_state = muted("")
        mrow.addWidget(self.btn_menu_add)
        mrow.addWidget(self.btn_menu_remove)
        mrow.addWidget(self.menu_state, 1)
        c.add_layout(mrow)
        c.add(help_label("Swale adds its own launcher entry the first time the AppImage runs and keeps it "
                         "pointing at the AppImage if you move it. Remove it here (or untick) and it stays away."))
        self.chk_playerctl = QCheckBox("Install the bundled playerctl (track names for recordings)")
        self.chk_playerctl.setChecked(bool(self.s.get("playerctl_bundled", False)))
        c.add(self.chk_playerctl)
        self.playerctl_state = muted("")
        c.add(self.playerctl_state)
        self.area.add_card(c, 1, 60)
        c.setVisible(self.is_appimage)

        # Kokoro model
        c = Card("kokoro", "Kokoro TTS model")
        c.head_widget(muted("TTS & Ambience add-on"))
        self.model_path = QLabel("")
        self.model_path.setWordWrap(True)
        self.model_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c.add(self.model_path)
        self.model_state = muted("")
        c.add(self.model_state)
        mrow = QHBoxLayout()
        self.btn_model_browse = QPushButton("Browse…")
        self.btn_model_detect = QPushButton("Auto-detect")
        self.btn_model_delete = QPushButton("Delete local duplicate…")
        self.btn_model_delete.setObjectName("danger")
        for b in (self.btn_model_browse, self.btn_model_detect, self.btn_model_delete):
            mrow.addWidget(b)
        mrow.addStretch(1)
        c.add_layout(mrow)
        c.add(help_label("Swale reuses Kokoro files already on this computer (kokoro-v1.0.onnx + "
                         "voices-v1.0.bin) instead of downloading ~335 MB again."))
        self.area.add_card(c, 0, 70)

    def reset_all_layouts(self) -> int:
        from swale.ui.cards import reset_all_layouts
        n = reset_all_layouts(self.s)
        self._msg("Every tab layout is back to the original.")
        return n

    def _wire(self) -> None:
        self.btn_sc_create.clicked.connect(self.create_shortcut)
        self.btn_sc_remove.clicked.connect(self.remove_shortcut)
        self.btn_reset_layouts.clicked.connect(lambda: self.reset_all_layouts())
        self.btn_forget.clicked.connect(lambda: self.forget_history())
        self.btn_app_update.clicked.connect(self.request_update)
        self.yt_src.currentIndexChanged.connect(self._yt_src_changed)
        self.btn_ytdlp.clicked.connect(self.update_ytdlp)
        self._ytdlp_done.connect(self._on_ytdlp_done)
        self.btn_model_browse.clicked.connect(lambda: self.browse_model_dir())
        self.btn_model_detect.clicked.connect(self.auto_detect_model)
        self.btn_model_delete.clicked.connect(lambda: self.delete_local_duplicate())
        self.components.changed.connect(self._component_changed)
        self.chk_launcher.toggled.connect(self.set_appimage_launcher)
        self.btn_menu_add.clicked.connect(lambda: self.app_menu(True))
        self.chk_yt_auto.toggled.connect(lambda on: (self.s.set("ytdlp_auto_update", bool(on)), self.s.save()))
        self.chk_remote.toggled.connect(self.set_remote)
        self.chk_hotfix.toggled.connect(lambda on: (self.s.set("auto_hotfix", bool(on)), self.s.save()))
        self.btn_online_check.clicked.connect(lambda: self.check_online())
        self.btn_hotfix_file.clicked.connect(lambda: self.install_fix_file())
        self.btn_hotfix_remove.clicked.connect(self.remove_hotfix)
        self.btn_hotfix_retry.clicked.connect(self.retry_hotfix)
        self.btn_overrides.clicked.connect(self.open_overrides)
        self._online_done.connect(self._on_online_done)
        self.btn_menu_remove.clicked.connect(lambda: self.app_menu(False))
        self.chk_playerctl.toggled.connect(self.set_playerctl_bundled)

    def _msg(self, text: str) -> None:
        if self.status is not None:
            self.status.showMessage(text, 8000)

    def refresh(self) -> None:
        self.refresh_online()
        if self.is_appimage:
            self.refresh_app_menu()
        self.refresh_shortcut()
        self.refresh_history()
        self.refresh_model()
        self.refresh_ytdlp_label()

    # ---- download history ---------------------------------------------------------
    def refresh_history(self) -> None:
        from swale.core.queue_manager import history_count
        n = history_count()
        self.history_state.setText(f"{n} download{'s' if n != 1 else ''} remembered for playlist resume."
                                   if n else "Nothing remembered yet.")
        self.btn_forget.setEnabled(n > 0)

    def forget_history(self) -> int:
        """Ask, then delete the playlist-resume history (never any files). Returns entries forgotten."""
        from swale.core.queue_manager import forget_history, history_count
        n = history_count()
        if not n:
            self.refresh_history()
            return 0
        if not self.confirm("Forget download history",
                            f"Forget the {n} remembered download{'s' if n != 1 else ''}?\n\n"
                            "Playlists will download every video again next time. "
                            "No downloaded files are deleted."):
            return 0
        gone = forget_history()
        self.refresh_history()
        self._msg(f"Download history forgotten ({gone} entr{'ies' if gone != 1 else 'y'}).")
        return gone

    # ---- shortcut -------------------------------------------------------------------
    def refresh_shortcut(self) -> None:
        exists = shortcuts.shortcut_exists(self.desktop)
        self.sc_state.setText(f"On your desktop: {shortcuts.shortcut_path(self.desktop)}" if exists
                              else "No Swale shortcut on your desktop.")
        self.btn_sc_remove.setEnabled(exists)
        self.btn_sc_create.setText("Re-create desktop shortcut" if exists else "Create desktop shortcut")

    def create_shortcut(self) -> Path | None:
        try:
            path = shortcuts.create_desktop_shortcut(self.desktop)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"Couldn't create the desktop shortcut:\n{e}")
            return None
        self._msg(f"Desktop shortcut created: {path}")
        self.refresh_shortcut()
        return path

    def remove_shortcut(self) -> bool:
        try:
            ok = shortcuts.remove_desktop_shortcut(self.desktop)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Couldn't remove the desktop shortcut:\n{e}")
            return False
        self._msg("Desktop shortcut removed." if ok else "There was no desktop shortcut.")
        self.refresh_shortcut()
        return ok

    # ---- components / AppImage extras -------------------------------------------------
    def _component_changed(self, cid: str) -> None:
        if cid in ("yt-dlp", "deno", "ffmpeg"):
            from swale.platform.base import setup_tool_path
            setup_tool_path()
            self.ytdlp_changed.emit()
            self.refresh_ytdlp_label()
        if cid == "kokoro-model":
            self.refresh_model()

    def set_appimage_launcher(self, on: bool) -> None:
        self.s.set("appimage_launcher", bool(on))
        self.s.save()
        try:
            if on:
                path = shortcuts.register_appimage_launcher()
                self._msg(f"Launcher entry added: {path}" if path else "The launcher entry is in place.")
            else:
                shortcuts.unregister_appimage_launcher()
                self._msg("Launcher entry removed.")
        except OSError as e:
            self._msg(f"Couldn't change the launcher entry: {e}")
        self.refresh_app_menu()

    # ---- online fixes & tips -------------------------------------------------------------------
    def refresh_online(self) -> None:
        import time as _t
        from swale import HOTFIX
        from swale.core import hotfix, remote
        try:
            st = remote.status()
        except Exception as e:  # noqa: BLE001
            st = {"source": f"error: {e}"}
        when = st.get("fetched") or 0
        lines = [f"List in use: {st.get('source', 'built-in')}"
                 + (f", issued {str(st.get('issued'))[:10]}" if st.get("issued") else "")
                 + (f" · last checked {_t.strftime('%Y-%m-%d %H:%M', _t.localtime(when))}" if when else "")]
        if st.get("error"):
            lines.append(f"Last check: {st['error']}")
        try:   # the one in use, else the newest installed - also one that was switched off
            h = hotfix.active() or next(iter(hotfix.installed()), None)
        except Exception:  # noqa: BLE001
            h = None
        if h:
            bad = h.get("status") == "bad"
            state = {"good": "working", "trial": "on trial",
                     "bad": "switched off - Swale didn't start cleanly with it"}.get(h.get("status"), h.get("status"))
            lines.append(f"Hot-fix {h.get('id')}: {h.get('about', '')} ({state})"
                         + ("" if HOTFIX or bad else " - active after a restart"))
        else:
            lines.append("No hot-fix installed.")
        try:
            from swale.core import site_plugins
            upd = [f"{n} {v}" for n, v in site_plugins.versions().items() if "shipped" not in v]
        except Exception:  # noqa: BLE001
            upd = []
        if upd:
            lines.append("Updated site plug-ins: " + ", ".join(upd))
        self.online_state.setText("\n".join(lines))
        self.btn_hotfix_remove.setEnabled(bool(h))
        self.btn_hotfix_retry.setVisible(bool(h) and h.get("status") == "bad")
        tips = remote.tips() if hasattr(remote, "tips") else []
        if tips:
            import random
            t = random.choice(tips)
            self.tip.setText("Tip: " + (t.get("text", "") if isinstance(t, dict) else str(t)))
        else:
            self.tip.setText("")

    def set_remote(self, on: bool) -> None:
        from swale.core import remote
        self.s.set("remote_config", bool(on))
        self.s.save()
        remote.set_enabled(bool(on))
        self.refresh_online()

    def check_online(self, wait: bool = False) -> None:
        """Fetch the online list now (+ install listed fixes when allowed)."""
        self.btn_online_check.setEnabled(False)
        self.online_state.setText("Checking…")

        def work():
            from swale.core import autoupdate, remote
            try:
                msg = remote.fetch()
                remote.config(refresh=True)
                for m in autoupdate.hotfixes_and_plugins(self.s):
                    msg += "\n" + m
            except Exception as e:  # noqa: BLE001
                msg = f"Couldn't check: {e}"
            self._online_done.emit(msg)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        if wait:
            t.join(60)

    def _on_online_done(self, msg: str) -> None:
        self.btn_online_check.setEnabled(True)
        self.refresh_online()
        self._msg(msg.splitlines()[0] if msg else "")
        self.online_state.setText(self.online_state.text() + ("\n" + msg if msg else ""))

    def install_fix_file(self, path: str | None = None) -> str:
        from swale.core import hotfix, site_plugins
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Install a fix", "", "Swale fixes (*.zip)")
            if not path:
                return ""
        try:
            if Path(path).name.startswith("swale-hotfix-"):
                man = hotfix.install(path)
                msg = f"Hot-fix {man['id']} installed - restart Swale to use it."
            else:
                man = site_plugins.install(path)
                msg = f"Site plug-in {man.get('name')} {man.get('version')} installed."
        except Exception as e:  # noqa: BLE001
            msg = f"Not installed: {e}"
        self._msg(msg)
        self.refresh_online()
        self.online_state.setText(self.online_state.text() + "\n" + msg)
        return msg

    def remove_hotfix(self) -> None:
        from swale.core import hotfix
        try:
            self._msg(hotfix.remove())
        except Exception as e:  # noqa: BLE001
            self._msg(str(e))
        self.refresh_online()

    def retry_hotfix(self) -> None:
        from swale.core import hotfix
        try:
            self._msg(hotfix.retry())
        except Exception as e:  # noqa: BLE001
            self._msg(str(e))
        self.refresh_online()

    def open_overrides(self) -> None:
        from swale.paths import overrides_dir
        from swale.ui.widgets import open_folder
        d = overrides_dir()
        d.mkdir(parents=True, exist_ok=True)
        readme = d / "README.txt"
        if not readme.exists():
            readme.write_text(
                "Swale overrides - your own settings that updates never overwrite.\n\n"
                "config.json   - changes on top of Swale's online list, e.g.\n"
                '                {"tips": [], "features": {"site:suno": false}}\n'
                "snippets.json - your own prompt snippets for AI Images:\n"
                '                [{"name": "My look", "kind": "prompt", "text": ", soft light"}]\n'
                "notes/*.md    - your own manual pages (a file named like one of Swale's pages,\n"
                "                e.g. 20-downloader.md, replaces it).\n",
                encoding="utf-8")
        open_folder(str(d))

    def app_menu(self, add: bool) -> None:
        """AppImage only: the Add / Remove app-menu buttons (same as the checkbox)."""
        if self.chk_launcher.isChecked() == add:
            self.set_appimage_launcher(add)          # e.g. entry deleted by hand: write it again
        else:
            self.chk_launcher.setChecked(add)        # -> set_appimage_launcher

    def refresh_app_menu(self) -> None:
        on = shortcuts.appimage_launcher_registered()
        self.menu_state.setText(f"In the app menu ({shortcuts.appimage_entry_path()})" if on else "Not in the app menu.")
        self.btn_menu_add.setEnabled(not on)
        self.btn_menu_remove.setEnabled(on)

    def set_playerctl_bundled(self, on: bool) -> None:
        self.s.set("playerctl_bundled", bool(on))
        try:
            msg = playerctl_bundle.sync(bool(on))
        except Exception as e:  # noqa: BLE001
            msg = f"playerctl: {e}"
        if msg:
            self.playerctl_state.setText(msg)
            self._msg(msg)
        from swale.platform.base import setup_tool_path
        setup_tool_path()

    # ---- yt-dlp ---------------------------------------------------------------------
    def refresh_ytdlp_label(self) -> None:
        src = self.s.get("ytdlp_source", "auto")

        def work():
            try:
                ch = resolve_ytdlp(src)
                txt = (f"Using {ch.origin} {ch.version}" if ch.version else "yt-dlp not found") + \
                      f"  (system: {ch.system_version or '—'}, Swale: {ch.managed_version or '—'})"
            except Exception as e:  # noqa: BLE001
                txt = f"yt-dlp check failed: {e}"
            self._ytdlp_done.emit("label:" + txt)
        threading.Thread(target=work, daemon=True).start()

    def _yt_src_changed(self) -> None:
        self.s.set("ytdlp_source", self.yt_src.currentData())
        self.ytdlp_changed.emit()
        self.refresh_ytdlp_label()

    def update_ytdlp(self) -> None:
        self.btn_ytdlp.setEnabled(False)
        self.yt_ver.setText("Checking for a newer yt-dlp…")
        src = self.s.get("ytdlp_source", "auto")

        def work():
            try:
                msg = update_ytdlp(src)
            except Exception as e:  # noqa: BLE001
                msg = f"Update failed: {e}"
            self._ytdlp_done.emit(msg)
        threading.Thread(target=work, daemon=True).start()

    def _on_ytdlp_done(self, msg: str) -> None:
        if msg.startswith("label:"):
            self.yt_ver.setText(msg[6:])
            return
        self.btn_ytdlp.setEnabled(True)
        self._msg(msg)
        self.ytdlp_changed.emit()
        self.refresh_ytdlp_label()

    # ---- Kokoro model ------------------------------------------------------------------
    def refresh_model(self) -> None:
        if not models.ok():
            self.model_path.setText("Model folder: -")
            self.model_state.setText("Install TTS & Ambience from the Add-ons tab first - existing model files on "
                                     "this computer are found and reused automatically.")
            self.dup = None
            for b in (self.btn_model_browse, self.btn_model_detect, self.btn_model_delete):
                b.setEnabled(False)
            return
        models.bind_settings(self.s)
        self.btn_model_browse.setEnabled(True)
        self.btn_model_detect.setEnabled(True)
        d = models.active_dir()
        ready = models.is_valid_dir(d)
        own = models.same_dir(d, models.local_dir())
        if ready:
            self.model_path.setText(f"Model folder: {d}")
            self.model_state.setText("Swale's own downloaded copy." if own else
                                     "Reusing an existing copy - nothing extra downloaded.")
        else:
            self.model_path.setText("Model folder: not set up yet")
            self.model_state.setText("Install TTS & Ambience from the Add-ons tab - existing model files on "
                                     "this computer are found and reused automatically.")
        self.dup = models.duplicate_info()
        self.btn_model_delete.setEnabled(self.dup is not None)
        self.btn_model_delete.setToolTip(
            f"Delete Swale's own copy ({_mb(self.dup.size)}) and keep using {self.dup.other}" if self.dup else
            "Only available when Swale's own copy duplicates another copy on this computer.")

    def set_model_dir(self, path: str | Path) -> bool:
        if not models.is_valid_dir(path):
            QMessageBox.warning(self, APP_NAME, f"That folder doesn't contain both {models.MODEL_NAME} and "
                                                f"{models.VOICES_NAME}.")
            return False
        models.set_configured_dir(path)
        self._model_changed()
        self._msg(f"Kokoro model folder set to {path}")
        return True

    def browse_model_dir(self, path: str | None = None) -> bool:
        if not path:
            path = QFileDialog.getExistingDirectory(self, "Folder with kokoro-v1.0.onnx and voices-v1.0.bin",
                                                    str(models.active_dir()))
        return bool(path) and self.set_model_dir(path)

    def auto_detect_model(self) -> Path | None:
        models.clear_cache()
        found = models.find_existing(include_local=True)
        if not found:
            self._msg("No Kokoro model files found on this computer.")
            self.refresh_model()
            return None
        # Prefer a copy outside Swale's own folder.
        ext = [f for f in found if not models.same_dir(f, models.local_dir())]
        pick = (ext or found)[0]
        models.set_configured_dir(pick)
        self._model_changed()
        self._msg(f"Using Kokoro model files in {pick}")
        return pick

    def _model_changed(self) -> None:
        try:
            from swale.addons.official.tts.engine import KokoroEngine
            KokoroEngine.reset()
        except Exception:  # noqa: BLE001
            pass
        self.refresh_model()
        self.model_dir_changed.emit(str(models.active_dir()))

    def duplicate_message(self, dup: models.DuplicateInfo) -> str:
        files = "\n".join(f"  {p}" for p in dup.files)
        return (f"Delete Swale's local copy of the Kokoro model?\n\nFolder: {dup.local}\n{files}\n\n"
                f"This frees {_mb(dup.size)} (about {models.SIZE_TEXT}). Only these files are deleted - "
                f"TTS & Ambience stays installed and keeps using the copy in:\n  {dup.other}")

    def _confirm_dialog(self, title: str, text: str) -> bool:
        box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def delete_local_duplicate(self) -> int:
        """Ask (Yes/No), then delete only Swale's own model files. Returns bytes freed."""
        dup = models.duplicate_info() if models.ok() else None
        if dup is None:
            self.refresh_model()
            return 0
        if not self.confirm("Delete local model copy", self.duplicate_message(dup)):
            self._msg("Kept Swale's local model copy.")
            return 0
        try:
            freed = models.delete_local_copy(dup)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, str(e))
            return 0
        self._model_changed()
        self._msg(f"Deleted Swale's local model copy - {_mb(freed)} freed. Using {dup.other}.")
        return freed

    def shutdown(self) -> None:
        pass
