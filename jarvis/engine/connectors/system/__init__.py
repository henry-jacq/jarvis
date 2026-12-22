"""This computer: its volume, the apps in the Start menu, and files in Documents, Downloads and Desktop.

Nothing here deletes, moves, renames or closes anything. File names are private.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field

from jarvis.engine.connectors.base import (
    ActionResult,
    ActionSpec,
    Args,
    Connector,
    ConnectorError,
    Manifest,
    NeedsDetail,
    Say,
    Status,
)
from jarvis.engine.connectors.system.apps import find_apps
from jarvis.engine.connectors.system.files import FoundFile, file_to_open, search_files
from jarvis.engine.connectors.system.machine import Machine
from jarvis.kernel.events import ConnectorState, ResultItem

#: How far "turn it down a bit" goes, in points.
VOLUME_STEP = 10
#: The most files a list shows.
MAX_ROWS = 20
#: The most apps named when asking which one was meant.
MAX_CHOICES = 5


class VolumeArgs(Args):
    level: int | None = Field(default=None, description="The level to set, 0 to 100")
    direction: Literal["up", "down"] | None = Field(default=None, description="To change the level instead")
    amount: int = Field(default=VOLUME_STEP, ge=1, le=100, description="How far to go up or down, in points")
    mute: bool | None = Field(default=None, description="true to mute, false to unmute")


class OpenAppArgs(Args):
    name: str = Field(min_length=1, max_length=200, description="The app's name in the Start menu")


class FindFileArgs(Args):
    name: str = Field(min_length=1, max_length=200, description="Words from the file's name")


class OpenFileArgs(Args):
    name: str | None = Field(default=None, max_length=200, description="Words from the file's name")
    row: int | None = Field(default=None, ge=1, description="Its place in the list just shown: 2 for the second")


class SystemConnector(Connector):
    manifest = Manifest(
        id="system",
        name="System",
        description="This computer's volume, apps and files.",
        tier="local",
        actions=(
            ActionSpec(
                "volume", "Volume", "Set or change this computer's volume, mute or unmute it, or say how loud it is.",
                VolumeArgs, intent="system.volume",
                guide="Change this computer's volume, or say how loud it is. entities, one of: {level: the number "
                      "they ask for, 0 to 100, so 'set it to 25' is level 25}; {direction: up|down for louder or "
                      "quieter, amount?: points, only if they give a number}; {mute: true to mute, false to unmute}. "
                      "Leave entities empty only when they ask how loud it is."),
            ActionSpec(
                "open_app", "Open an app", "Open an installed app from the Start menu.",
                OpenAppArgs, intent="system.open_app",
                guide="Open an app installed on this computer (not one of the HUD's own panels). entities: {name: the "
                      "app's full name as the Start menu shows it, e.g. 'Visual Studio Code' for 'VS Code'}"),
            ActionSpec(
                "find_file", "Find files", "Find files by name in Documents, Downloads and Desktop.",
                FindFileArgs, private=True, kind="search", intent="system.find_file",
                guide="Find files on this computer by name, without reading them. entities: {name: only the words "
                      "likely to be in the file's name, plus the extension if the user names a type}"),
            ActionSpec(
                "open_file", "Open a file", "Open a document, picture, song or video from Documents, Downloads or "
                "Desktop.", OpenFileArgs, private=True, intent="system.open_file",
                guide="Open a file on screen for the user, by name or from the list just shown. entities: {name?: "
                      "words from the file's name, row?: its place in that list, e.g. 2 for 'the second one'}"),
        ),
    )

    def status(self) -> Status:
        if self.ctx.machine is None:
            return Status(ConnectorState.UNAVAILABLE, "Needs Windows.")
        return Status(ConnectorState.CONNECTED)

    def prepare(self, action: ActionSpec, args: Args) -> Args:
        if isinstance(args, VolumeArgs) and args.level is not None and not 0 <= args.level <= 100:
            raise NeedsDetail("a level from 0 to 100")
        if isinstance(args, OpenFileArgs) and args.row is None and not args.name:
            raise NeedsDetail("the file's name")
        return args

    def search(self, action: ActionSpec, args: Args) -> ActionResult:
        if isinstance(args, FindFileArgs):
            return self._find_file(args.name)
        return super().search(action, args)

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        if isinstance(args, VolumeArgs):
            return self._change_volume(args)
        if isinstance(args, OpenAppArgs):
            return self._open_app(args.name)
        if isinstance(args, OpenFileArgs):
            return self._open_row(args.row) if args.row is not None else self._open_named(args.name or "")
        return super().act(action, args)

    def _machine(self) -> Machine:
        if self.ctx.machine is None:
            raise ConnectorError("this needs Windows.")
        return self.ctx.machine

    # ── volume ───────────────────────────────────────────────────────────

    def _change_volume(self, args: VolumeArgs) -> ActionResult:
        machine = self._machine()
        before = machine.volume()
        level = _level_after(args, before.level)
        muted = _muted_after(args, before.muted)
        if level != before.level:
            machine.set_level(level)
        if muted != before.muted:
            machine.set_muted(muted)
        after = machine.volume()
        return ActionResult(Say("volume_muted" if after.muted else "volume_level", {"level": after.level}))

    # ── apps ─────────────────────────────────────────────────────────────

    def _open_app(self, name: str) -> ActionResult:
        machine = self._machine()
        apps = find_apps(name, machine.apps())
        if not apps:
            raise ConnectorError(f"there's no app called {name} in the Start menu.")
        if len(apps) > 1:
            raise NeedsDetail(f"to know which one ({_choices([app.name for app in apps])})")
        machine.open_app(apps[0])
        return ActionResult(Say("opening", {"name": apps[0].name}))

    # ── files ────────────────────────────────────────────────────────────

    def _find_file(self, name: str) -> ActionResult:
        search = search_files(self._machine().folders(), name)
        count = {"count": len(search.files)}
        if not search.finished:
            return ActionResult(Say("files_unfinished", count), items=_rows(search.files))
        if not search.files:
            return ActionResult(Say("files_none"))
        return ActionResult(Say("files_found", count), items=_rows(search.files))

    def _open_named(self, name: str) -> ActionResult:
        """Open the one file that fits, or list them so that "the second one" works next."""
        found = search_files(self._machine().folders(), name).files
        files = [file for file in found if _is_called(file.path, name)] or found
        if not files:
            raise ConnectorError("I couldn't find that file in Documents, Downloads or Desktop.")
        if len(files) > 1:
            return ActionResult(Say("files_which", {"count": len(files)}), items=_rows(files))
        return self._open(files[0].path)

    def _open_row(self, row: int) -> ActionResult:
        shown = self.ctx.recent
        if not shown:
            raise NeedsDetail("the file's name")
        if row > len(shown):
            raise ConnectorError(f"the last list stops at {len(shown)}.")
        return self._open(Path(shown[row - 1].ref))

    def _open(self, path: Path) -> ActionResult:
        machine = self._machine()
        real = file_to_open(path, machine.folders())
        machine.open_file(real)
        return ActionResult(Say("opening", {"name": real.name}))


def _level_after(args: VolumeArgs, now: int) -> int:
    if args.level is not None:
        return args.level
    if args.direction == "up":
        return min(100, now + args.amount)
    if args.direction == "down":
        return max(0, now - args.amount)
    return now


def _muted_after(args: VolumeArgs, now: bool) -> bool:
    """Asking for a level, or for more, means wanting to hear it. Asking for less doesn't."""
    if args.mute is not None:
        return args.mute
    if args.level is not None or args.direction == "up":
        return False
    return now


def _choices(names: list[str]) -> str:
    more = len(names) - MAX_CHOICES
    listed = ", ".join(names[:MAX_CHOICES])
    return f"{listed} and {more} more" if more > 0 else listed


def _is_called(path: Path, name: str) -> bool:
    return name.casefold() in (path.name.casefold(), path.stem.casefold())


def _rows(files: list[FoundFile]) -> list[ResultItem]:
    return [ResultItem(title=file.path.name, subtitle=str(file.path.parent), when=file.modified, ref=str(file.path))
            for file in files[:MAX_ROWS]]
