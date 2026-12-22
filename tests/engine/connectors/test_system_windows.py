"""The Windows side of the System connector, with COM, audio and the shell all faked."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis.engine.connectors.base import ConnectorError
from jarvis.engine.connectors.system import windows
from jarvis.engine.connectors.system.machine import App, Volume
from jarvis.engine.connectors.system.windows import WindowsMachine

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def com(monkeypatch) -> list[tuple[str, int]]:
    """COM's set-up and release, each with the thread it happened on."""
    calls: list[tuple[str, int]] = []
    monkeypatch.setitem(sys.modules, "comtypes", SimpleNamespace(
        CoInitialize=lambda: calls.append(("start", threading.get_ident())),
        CoUninitialize=lambda: calls.append(("stop", threading.get_ident()))))
    return calls


class Speakers:
    def __init__(self, scalar: float, muted: int) -> None:
        self.scalar, self.muted = scalar, muted

    def GetMasterVolumeLevelScalar(self) -> float:
        return self.scalar

    def SetMasterVolumeLevelScalar(self, scalar: float, _context: None) -> None:
        self.scalar = scalar

    def GetMute(self) -> int:
        return self.muted

    def SetMute(self, muted: bool, _context: None) -> None:
        self.muted = int(muted)


def test_the_volume_is_read_and_set_in_percent(monkeypatch, com) -> None:
    speakers = Speakers(0.2949, 1)
    monkeypatch.setattr(windows, "_speakers", lambda: speakers)
    machine = WindowsMachine()
    assert machine.volume() == Volume(29, True)
    machine.set_level(100)
    machine.set_muted(False)
    assert machine.volume() == Volume(100, False) and speakers.scalar == 1.0


def test_com_starts_and_stops_on_a_thread_of_its_own(monkeypatch, com) -> None:
    used: list[int] = []

    def speakers() -> Speakers:
        used.append(threading.get_ident())
        return Speakers(0.5, 0)

    monkeypatch.setattr(windows, "_speakers", speakers)
    WindowsMachine().volume()
    assert com == [("start", used[0]), ("stop", used[0])] and used[0] != threading.get_ident()


def test_a_failure_lets_go_of_com_objects_before_com_stops(monkeypatch, com, caplog) -> None:
    class ComObject:
        def __del__(self) -> None:
            com.append(("released", threading.get_ident()))

    def speakers() -> Speakers:
        held = ComObject()
        raise OSError(f"no device for {held} at C:\\private.pdf")

    monkeypatch.setattr(windows, "_speakers", speakers)
    with pytest.raises(ConnectorError, match="sound output") as failed:
        WindowsMachine().volume()
    assert [what for what, _ in com] == ["start", "released", "stop"]
    assert failed.value.__context__ is None and "private" not in caplog.text


def test_apps_open_by_id_and_files_by_path(monkeypatch, com, tmp_path) -> None:
    opened: list[object] = []
    monkeypatch.setattr(os, "startfile", opened.append)
    WindowsMachine().open_app(App("Calculator", "Some.Calculator!App"))
    WindowsMachine().open_file(tmp_path / "a.pdf")
    assert opened == ["shell:AppsFolder\\Some.Calculator!App", tmp_path / "a.pdf"]


def test_windows_refusing_to_open_is_explained(monkeypatch, com, tmp_path) -> None:
    def refuse(_path: object) -> None:
        raise OSError(1155, "No application is associated", str(tmp_path))

    monkeypatch.setattr(os, "startfile", refuse)
    with pytest.raises(ConnectorError, match="^Windows couldn't open that file.$"):
        WindowsMachine().open_file(tmp_path / "a.pdf")


def test_the_start_menu_is_read_through_the_shell(monkeypatch, com) -> None:
    entries = [SimpleNamespace(Name="Paint", Path="Some.Paint!App"), SimpleNamespace(Name="Word", Path="Word")]
    items = SimpleNamespace(Count=2, Item=entries.__getitem__)
    shell = SimpleNamespace(NameSpace=lambda name: {"shell:AppsFolder": SimpleNamespace(Items=lambda: items)}[name])
    monkeypatch.setitem(sys.modules, "comtypes.client", SimpleNamespace(CreateObject=lambda _id, dynamic: shell))
    assert WindowsMachine().apps() == [App("Paint", "Some.Paint!App"), App("Word", "Word")]


def test_known_folders_come_from_windows() -> None:
    windows_folder, nonsense = "F38BF404-1D43-42F2-9305-67DE0B28FC23", "00000000-0000-0000-0000-000000000001"
    assert windows._known_folder(windows_folder) == Path(os.environ["SystemRoot"])
    assert windows._known_folder(nonsense) is None
