"""The System connector, through the facade, on a pretend computer."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from jarvis.engine.connectors import runtime
from jarvis.engine.connectors.base import ConnectorError
from jarvis.engine.connectors.service import RECENT
from jarvis.engine.connectors.system import MAX_ROWS, VOLUME_STEP, files
from jarvis.engine.connectors.system.apps import find_apps
from jarvis.engine.connectors.system.machine import App, Volume
from jarvis.engine.models.executions import Execution
from jarvis.engine.models.security import AuditEvent

SECRET = "ZEBRA-7731"


@dataclass
class FakeMachine:
    places: list[Path]
    level: int = 40
    muted: bool = False
    installed: list[App] = field(default_factory=list)
    broken: bool = False
    #: Every change, in order.
    done: list[tuple[str, object]] = field(default_factory=list)

    def volume(self) -> Volume:
        if self.broken:
            raise ConnectorError("I couldn't reach a sound output.")
        return Volume(self.level, self.muted)

    def set_level(self, level: int) -> None:
        self.level = level
        self.done.append(("level", level))

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        self.done.append(("muted", muted))

    def apps(self) -> list[App]:
        return self.installed

    def open_app(self, app: App) -> None:
        self.done.append(("app", app.id))

    def folders(self) -> list[Path]:
        return self.places

    def open_file(self, path: Path) -> None:
        if self.broken:
            raise ConnectorError("Windows couldn't open that file.")
        self.done.append(("file", path))


@pytest.fixture
def documents(tmp_path) -> Path:
    folder = tmp_path / "Documents"
    folder.mkdir()
    return folder


@pytest.fixture
def machine(monkeypatch, documents) -> FakeMachine:
    fake = FakeMachine([documents])
    monkeypatch.setattr(runtime, "current", replace(runtime.current, machine=fake))
    RECENT.forget()
    return fake


def write(folder: Path, name: str, age: int = 0) -> Path:
    """A file last changed `age` days before a fixed date."""
    path = folder / name
    path.write_text("x", encoding="utf-8")
    changed = 1_790_000_000 - age * 86_400
    os.utime(path, (changed, changed))
    return path


def run(jarvis, action: str, **args):
    return jarvis.run_connector_action(f"system_{action}", args, source="assistant", conversation_id="c1")


# ── volume ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("start", "args", "level"), [
    (40, {"level": 0}, 0),
    (40, {"level": 100}, 100),
    (40, {"direction": "down"}, 40 - VOLUME_STEP),
    (40, {"direction": "up", "amount": 25}, 65),
    (95, {"direction": "up"}, 100),
    (5, {"direction": "down"}, 0),
    (0, {"direction": "down"}, 0),
    (40, {"level": 70, "direction": "up"}, 70),
    (40, {}, 40),
])
def test_the_volume_is_set_changed_and_said(jarvis, machine, start, args, level) -> None:
    machine.level = start
    done = run(jarvis, "volume", **args)
    assert done.status == "done" and f"{level}%" in done.text
    assert machine.done == ([("level", level)] if level != start else [])


@pytest.mark.parametrize("args", [
    {"level": -1}, {"level": 101}, {"level": "loud"}, {"direction": "sideways"}, {"direction": "up", "amount": 0}])
def test_an_impossible_volume_changes_nothing(jarvis, machine, args) -> None:
    refused = run(jarvis, "volume", **args)
    assert refused.status == "failed" and machine.done == []


def test_out_of_range_says_what_the_range_is(jarvis, machine) -> None:
    assert "0 to 100" in run(jarvis, "volume", level=150).text


def test_muting_keeps_the_level(jarvis, machine) -> None:
    muted = run(jarvis, "volume", mute=True)
    assert machine.done == [("muted", True)] and "Muted" in muted.text and "40%" in muted.text
    assert "Muted" not in run(jarvis, "volume", mute=False).text
    assert machine.done == [("muted", True), ("muted", False)]


@pytest.mark.parametrize(("args", "still_muted"), [
    ({"level": 30}, False), ({"direction": "up"}, False), ({"direction": "down"}, True), ({}, True)])
def test_only_asking_for_sound_unmutes(jarvis, machine, args, still_muted) -> None:
    machine.muted = True
    text = run(jarvis, "volume", **args).text
    assert machine.muted is still_muted and ("Muted" in text) is still_muted


def test_no_sound_output_is_explained(jarvis, machine) -> None:
    machine.broken = True
    assert "sound output" in run(jarvis, "volume", level=10).text


def test_without_windows_it_says_so(jarvis, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "current", replace(runtime.current, machine=None))
    assert "Windows" in run(jarvis, "volume", level=10).text
    [info] = [c for c in jarvis.connectors() if c.id == "system"]
    assert (info.state, info.detail) == ("unavailable", "Needs Windows.")


# ── apps ─────────────────────────────────────────────────────────────────

START_MENU = [App(name, name.lower()) for name in (
    "Notepad++", "Notepad", "Google Chrome", "Chrome Remote Desktop", "Word", "WordPad", "PowerPoint",
    "Calculator", "Uninstall Winamp")] + [App("Winamp on the web", "https://example.com")]


@pytest.mark.parametrize(("wanted", "found"), [
    ("notepad", ["Notepad"]),
    ("Notepad++", ["Notepad++"]),
    ("google chrome", ["Google Chrome"]),
    ("chrome", ["Google Chrome", "Chrome Remote Desktop"]),
    ("Microsoft Word", ["Word"]),
    ("power point", ["PowerPoint"]),
    ("calc", ["Calculator"]),
    ("winamp", []),
    ("photoshop", []),
    ("...", []),
    ("", []),
])
def test_apps_are_matched_by_name(wanted, found) -> None:
    assert [app.name for app in find_apps(wanted, START_MENU)] == found


def test_one_match_opens_by_its_own_id(jarvis, machine) -> None:
    machine.installed = START_MENU
    done = run(jarvis, "open_app", name="calc")
    assert done.status == "done" and "Calculator" in done.text and machine.done == [("app", "calculator")]


def test_several_matches_ask_which(jarvis, machine) -> None:
    machine.installed = START_MENU
    asked = run(jarvis, "open_app", name="chrome")
    assert asked.status == "failed" and "Google Chrome, Chrome Remote Desktop" in asked.text
    assert asked.error == "more detail needed" and machine.done == []


def test_a_long_choice_is_cut_short(jarvis, machine) -> None:
    machine.installed = [App(f"Tool {n}", str(n)) for n in range(8)]
    assert "Tool 4 and 3 more" in run(jarvis, "open_app", name="tool").text


def test_the_same_app_listed_twice_is_one_app(jarvis, machine) -> None:
    machine.installed = [App("Paint", "mine"), App("Paint", "everyone's")]
    assert run(jarvis, "open_app", name="paint").status == "done" and machine.done == [("app", "mine")]


@pytest.mark.parametrize("name", ["cmd.exe /c calc", r"C:\Windows\System32\cmd.exe", "nothing like it"])
def test_what_is_not_in_the_start_menu_never_runs(jarvis, machine, name) -> None:
    machine.installed = START_MENU
    assert run(jarvis, "open_app", name=name).status == "failed" and machine.done == []


def test_an_app_takes_no_arguments(jarvis, machine) -> None:
    machine.installed = START_MENU
    refused = jarvis.run_connector_action("system_open_app", {"name": "Word", "arguments": "/x"}, source="cli")
    assert refused.status == "failed" and machine.done == []


# ── files ────────────────────────────────────────────────────────────────

def test_files_are_found_newest_first(jarvis, machine, documents) -> None:
    old, new = write(documents, "Tax 2024.pdf", age=400), write(documents, "tax-2026.pdf", age=1)
    write(documents, "holiday.jpg")
    found = run(jarvis, "find_file", name="TAX pdf")
    assert found.private and "2 found" in found.text
    assert [item.title for item in found.items] == [new.name, old.name]
    assert found.items[0].when is not None and found.items[0].when.tzinfo is not None


def test_nothing_found_is_said_plainly(jarvis, machine) -> None:
    nothing = run(jarvis, "find_file", name="unicorn")
    assert nothing.status == "done" and nothing.items == [] and "Nothing" in nothing.text


def test_a_long_list_is_cut_but_counted(jarvis, machine, documents) -> None:
    for n in range(MAX_ROWS + 5):
        write(documents, f"scan {n}.png", age=n)
    found = run(jarvis, "find_file", name="scan")
    assert len(found.items) == MAX_ROWS and f"{MAX_ROWS + 5} found" in found.text


def test_an_unfinished_search_says_so(jarvis, machine, documents, monkeypatch) -> None:
    write(documents, "note.txt")
    monkeypatch.setattr(files, "SEARCH_SECONDS", -1.0)
    unfinished = run(jarvis, "find_file", name="note")
    assert unfinished.status == "done" and "0 so far" in unfinished.text
    assert run(jarvis, "open_file", name="note").status == "failed" and machine.done == []


def test_the_second_one_opens_from_the_list(jarvis, machine, documents) -> None:
    write(documents, "note a.txt", age=1)
    second = write(documents, "note b.txt", age=2)
    run(jarvis, "find_file", name="note")
    run(jarvis, "volume", level=10)  # something else in between
    assert run(jarvis, "open_file", row=2).status == "done"
    assert machine.done[-1] == ("file", second.resolve())


def test_a_row_needs_a_list_that_long(jarvis, machine, documents) -> None:
    assert "the file's name" in run(jarvis, "open_file", row=2).text
    write(documents, "note.txt")
    run(jarvis, "find_file", name="note")
    assert "stops at 1" in run(jarvis, "open_file", row=2).text
    other = jarvis.run_connector_action("system_open_file", {"row": 1}, source="assistant", conversation_id="c2")
    assert other.status == "failed" and machine.done == []


def test_a_listed_file_that_has_gone_is_explained(jarvis, machine, documents) -> None:
    write(documents, "note.txt")
    run(jarvis, "find_file", name="note")
    (documents / "note.txt").unlink()
    assert "isn't there any more" in run(jarvis, "open_file", row=1).text and machine.done == []


@pytest.mark.parametrize("name", ["budget", "budget.xlsx"])
def test_the_exact_name_wins(jarvis, machine, documents, name) -> None:
    exact = write(documents, "Budget.xlsx", age=9)
    write(documents, "old budget.xlsx")
    assert "Budget.xlsx" in run(jarvis, "open_file", name=name).text
    assert machine.done == [("file", exact.resolve())]


def test_several_files_are_listed_to_choose_from(jarvis, machine, documents) -> None:
    write(documents, "report a.pdf", age=1)
    chosen = write(documents, "report b.pdf", age=2)
    asked = run(jarvis, "open_file", name="report")
    assert "2 files" in asked.text and len(asked.items) == 2 and machine.done == []
    run(jarvis, "open_file", row=2)
    assert machine.done == [("file", chosen.resolve())]


@pytest.mark.parametrize("args", [{}, {"name": ""}, {"row": 0}, {"name": "unicorn"}])
def test_opening_nothing_in_particular_is_refused(jarvis, machine, args) -> None:
    assert run(jarvis, "open_file", **args).status == "failed" and machine.done == []


def test_a_program_is_found_but_not_opened(jarvis, machine, documents) -> None:
    write(documents, "report.pdf.exe")
    assert len(run(jarvis, "find_file", name="report").items) == 1
    for args in ({"row": 1}, {"name": "report.pdf.exe"}):
        assert "ordinary documents" in run(jarvis, "open_file", **args).text
    assert machine.done == []


def test_file_names_stay_out_of_everything_stored(jarvis, machine, documents) -> None:
    write(documents, f"{SECRET} a.pdf")
    write(documents, f"{SECRET} b.exe")
    responses = [
        run(jarvis, "find_file", name=SECRET),
        run(jarvis, "open_file", name=SECRET),
        run(jarvis, "open_file", name=f"{SECRET} a"),
        run(jarvis, "open_file", name=f"{SECRET} b"),
        run(jarvis, "open_file", name=f"{SECRET} missing"),
    ]
    machine.broken = True
    responses.append(run(jarvis, "open_file", name=f"{SECRET} a"))
    assert [r.status for r in responses] == ["done", "done", "done", "failed", "failed", "failed"]
    assert all(r.private and SECRET not in (r.error or "") for r in responses)
    assert not [r for r in responses if r.status == "failed" and SECRET in r.text]

    rows = [{c.name: getattr(row, c.name) for c in model.__table__.columns}
            for model in (AuditEvent, Execution) for row in jarvis.db.query(model)]
    assert len(rows) == len(responses) and SECRET not in json.dumps(rows, default=str)


@pytest.mark.parametrize("source", ["agent", "mcp"])
def test_a_model_never_gets_file_names(jarvis, machine, documents, source) -> None:
    write(documents, f"{SECRET}.pdf")
    for action, args in (("find_file", {"name": SECRET}), ("open_file", {"name": SECRET})):
        refused = jarvis.run_connector_action(f"system_{action}", args, source=source)
        assert refused.status == "failed" and refused.items == [] and SECRET not in refused.text
    assert machine.done == []
