"""Settings tab: app-wide options only (per-tab folders stay on their own tabs)."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from swale import APP_NAME, __version__
from swale.addons.official.tts import models
from swale.core.updater import resolve_ytdlp, update_ytdlp
from swale.platform import playerctl_bundle, shortcuts
from swale.ui.cards import Card, CardArea, TabHeader, help_label
from swale.ui.widgets import muted

YTDLP_SRC = [("Auto (newest)", "auto"), ("System copy", "system"), ("Swale's own copy", "managed")]


def _mb(n: int) -> str:
    return f"{n / 1e6:.0f} MB"


class SettingsTab(QWidget):
    title = "Settings"
    icon = "preferences-system"
    request_update = Signal()          # -> main window opens the update dialog
    ytdlp_changed = Signal()           # yt-dlp source or version changed
    model_dir_changed = Signal(str)
    _ytdlp_done = Signal(str)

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
        c.add(help_label("Updating yt-dlp fixes most YouTube download hiccups."))
        self.area.add_card(c, 0, 30)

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
        c.add(help_label("Swale adds its own launcher entry the first time the AppImage runs and keeps it "
                         "pointing at the AppImage if you move it. Untick to remove the entry."))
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
                         f"voices-v1.0.bin) instead of downloading {models.SIZE_TEXT} again."))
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
        self.chk_playerctl.toggled.connect(self.set_playerctl_bundled)

    def _msg(self, text: str) -> None:
        if self.status is not None:
            self.status.showMessage(text, 8000)

    def refresh(self) -> None:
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
        try:
            if on:
                path = shortcuts.register_appimage_launcher()
                self._msg(f"Launcher entry added: {path}" if path else "The launcher entry is in place.")
            else:
                shortcuts.unregister_appimage_launcher()
                self._msg("Launcher entry removed.")
        except OSError as e:
            self._msg(f"Couldn't change the launcher entry: {e}")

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
        dup = models.duplicate_info()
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
