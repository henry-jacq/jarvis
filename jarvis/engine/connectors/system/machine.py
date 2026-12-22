"""What the System connector needs from the computer. Tests pass a fake; the real one is in `windows`."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Volume:
    #: 0 to 100, as Windows shows it.
    level: int
    muted: bool


@dataclass(frozen=True)
class App:
    """An entry in the Start menu."""

    name: str
    #: Windows' own id for the entry, which is what gets opened.
    id: str


class Machine(Protocol):
    """Every method raises `ConnectorError` when Windows refuses."""

    def volume(self) -> Volume: ...

    def set_level(self, level: int) -> None: ...

    def set_muted(self, muted: bool) -> None: ...

    def apps(self) -> list[App]: ...

    def open_app(self, app: App) -> None: ...

    def folders(self) -> list[Path]:
        """Where Documents, Downloads and Desktop really are."""
        ...

    def open_file(self, path: Path) -> None: ...
