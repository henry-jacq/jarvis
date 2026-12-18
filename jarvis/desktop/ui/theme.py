"""Theme singleton for QML, with hot reload.

QML reads every colour, radius, glow and timing from here (``Theme.color.accent``,
``Theme.radius.panel`` ...). Editing the active theme file restyles the HUD
within a moment; a broken edit keeps the last good theme and reports why.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, QFileSystemWatcher, QObject, QTimer, Signal

from jarvis.desktop.config.theme import (
    DEFAULT_THEME,
    THEMES_DIR,
    Theme,
    ThemeError,
    available_themes,
    load_theme,
    theme_path,
)

log = logging.getLogger(__name__)


class ThemeController(QObject):
    changed = Signal()
    errorChanged = Signal()
    #: Emitted with a readable reason when a theme file fails to load.
    loadFailed = Signal(str)

    def __init__(self, theme_id: str = DEFAULT_THEME, themes_dir: Path = THEMES_DIR, parent: QObject | None = None):
        super().__init__(parent)
        self._dir = themes_dir
        self._error = ""
        self._id = theme_id if theme_id in available_themes(themes_dir) else DEFAULT_THEME
        try:
            self._theme = load_theme(theme_path(self._id, themes_dir))
        except ThemeError as exc:
            log.warning("%s; falling back to %s", exc, DEFAULT_THEME)
            self._error = str(exc)
            self._id = DEFAULT_THEME
            self._theme = load_theme(theme_path(DEFAULT_THEME, themes_dir))
        self._tokens = self._theme.tokens()

        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._schedule_reload)
        self._watcher.directoryChanged.connect(self._schedule_reload)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self.reload)
        self._watch()

    # --- Python API ---------------------------------------------------------

    @property
    def theme(self) -> Theme:
        return self._theme

    @property
    def theme_id(self) -> str:
        return self._id

    def reload(self) -> bool:
        """Re-read the active theme file. Keeps the last good theme on error."""
        try:
            theme = load_theme(theme_path(self._id, self._dir))
        except ThemeError as exc:
            self._set_error(str(exc))
            self.loadFailed.emit(str(exc))
            self._watch()
            return False
        self._theme = theme
        self._tokens = theme.tokens()
        self._set_error("")
        self._watch()
        self.changed.emit()
        return True

    def use(self, theme_id: str) -> bool:
        if theme_id not in available_themes(self._dir):
            return False
        previous = self._id
        self._id = theme_id
        if not self.reload():
            self._id = previous
            self._watch()
            return False
        return True

    def cycle(self) -> str:
        ids = available_themes(self._dir)
        start = ids.index(self._id) if self._id in ids else -1
        for offset in range(1, len(ids) + 1):
            if self.use(ids[(start + offset) % len(ids)]):
                break
        return self._id

    # --- internals ----------------------------------------------------------

    def _watch(self) -> None:
        # Editors often save by replacing the file, which drops it from the
        # watcher, so re-add the file (and watch the folder) after every change.
        current = self._watcher.files() + self._watcher.directories()
        if current:
            self._watcher.removePaths(current)
        path = theme_path(self._id, self._dir)
        targets = [str(self._dir)] + ([str(path)] if path.exists() else [])
        self._watcher.addPaths(targets)

    def _schedule_reload(self, _path: str = "") -> None:
        self._debounce.start()

    def _set_error(self, error: str) -> None:
        if error != self._error:
            self._error = error
            self.errorChanged.emit()
        if error:
            log.warning("Theme: %s", error)

    def _group(self, name: str) -> dict[str, Any]:
        return self._tokens[name]

    # --- QML properties -----------------------------------------------------

    color = Property("QVariantMap", lambda self: self._group("color"), notify=changed)
    opacity = Property("QVariantMap", lambda self: self._group("opacity"), notify=changed)
    radius = Property("QVariantMap", lambda self: self._group("radius"), notify=changed)
    glow = Property("QVariantMap", lambda self: self._group("glow"), notify=changed)
    motion = Property("QVariantMap", lambda self: self._group("motion"), notify=changed)
    font = Property("QVariantMap", lambda self: self._group("font"), notify=changed)
    size = Property("QVariantMap", lambda self: self._group("size"), notify=changed)
    name = Property(str, lambda self: self._theme.name, notify=changed)
    themeId = Property(str, lambda self: self._id, notify=changed)
    themes = Property(list, lambda self: available_themes(self._dir), notify=changed)
    error = Property(str, lambda self: self._error, notify=errorChanged)
