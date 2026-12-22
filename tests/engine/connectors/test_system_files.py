"""Which files a search finds and which ones may be opened, on real files in a temporary folder."""

from __future__ import annotations

import os
import sys
from itertools import count
from pathlib import Path

import pytest

from jarvis.engine.connectors.base import ConnectorError
from jarvis.engine.connectors.system.files import SEARCH_SECONDS, file_to_open, search_files

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows file names and junctions")


@pytest.fixture
def documents(tmp_path) -> Path:
    folder = tmp_path / "Documents"
    folder.mkdir()
    return folder


@pytest.fixture
def outside(tmp_path) -> Path:
    folder = tmp_path / "Private"
    folder.mkdir()
    (folder / "secret.pdf").write_text("x", encoding="utf-8")
    return folder


def write(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    return path


def names(folders: list[Path], wanted: str) -> list[str]:
    return sorted(file.path.name for file in search_files(folders, wanted).files)


# ── searching ────────────────────────────────────────────────────────────

def test_every_word_must_match_in_any_order_and_any_folder(documents, tmp_path) -> None:
    desktop = tmp_path / "Desktop"
    write(documents / "2026" / "April" / "electricity_bill-April.PDF")
    write(desktop / "bill of electricity.txt")
    write(desktop / "water bill.txt")
    assert names([documents, desktop], "electricity BILL") == ["bill of electricity.txt", "electricity_bill-April.PDF"]
    assert names([documents, desktop], "bill.pdf") == ["electricity_bill-April.PDF"]


@pytest.mark.parametrize("wanted", ["", "...", "*", "unicorn"])
def test_no_words_or_no_match_finds_nothing(documents, wanted) -> None:
    write(documents / "a.txt")
    search = search_files([documents], wanted)
    assert search.files == [] and search.finished


def test_a_folder_inside_another_is_read_once(documents) -> None:
    write(documents / "Downloads" / "a.txt")
    assert names([documents, documents / "Downloads"], "a") == ["a.txt"]


def test_a_missing_folder_does_not_stop_the_others(documents, tmp_path) -> None:
    write(documents / "a.txt")
    assert names([tmp_path / "gone", documents], "a") == ["a.txt"]


def test_hidden_places_are_skipped(documents) -> None:
    write(documents / ".git" / "note.txt")
    assert names([documents], "note") == []


def test_running_out_of_time_keeps_what_was_found(documents) -> None:
    for name in ("note 1.txt", "note 2.txt", "note 3.txt"):
        write(documents / name)
    ticks = count(step=SEARCH_SECONDS / 2)  # the start, then one tick per entry: the third is too late
    search = search_files([documents], "note", clock=lambda: next(ticks))
    assert len(search.files) == 2 and not search.finished


def test_shallow_files_come_before_deep_ones(documents) -> None:
    write(documents / "a" / "note.txt")
    write(documents / "z" / "b" / "note deep.txt")
    ticks = count(step=SEARCH_SECONDS / 4)  # time for four entries of five: a, z, a's note and z's b
    search = search_files([documents], "note", clock=lambda: next(ticks))
    assert [file.path.name for file in search.files] == ["note.txt"] and not search.finished


# ── opening ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["report.pdf", "REPORT.PDF", "report.exe.pdf", "photo.jpeg", "song.mp3"])
def test_ordinary_files_open(documents, name) -> None:
    file = write(documents / "sub" / name)
    assert file_to_open(file, [documents]) == file.resolve()


@pytest.mark.parametrize("name", [
    "setup.exe", "report.pdf.exe", "report.pdf .exe", "report.pdf.lnk", "run.bat", "run.ps1", "run.py", "page.html",
    "drawing.svg", "macro.docm", "old.doc", "site.url", "help.chm", "disk.iso", "app.appref-ms", "photo.scr",
    "saver.unknown", "no extension"])
def test_anything_that_might_run_is_refused(documents, name) -> None:
    file = write(documents / name)
    with pytest.raises(ConnectorError, match="ordinary documents"):
        file_to_open(file, [documents])


def test_a_folder_named_like_a_file_is_refused(documents) -> None:
    (documents / "folder.pdf").mkdir()
    with pytest.raises(ConnectorError, match="ordinary documents"):
        file_to_open(documents / "folder.pdf", [documents])


@windows_only
@pytest.mark.parametrize("ending", [".", " ", "...", ". .", "::$DATA"])
def test_endings_windows_ignores_do_not_hide_a_program(documents, ending) -> None:
    write(documents / "tool.exe")
    with pytest.raises(ConnectorError):
        file_to_open(Path(f"{documents / 'tool.exe'}{ending}"), [documents])


@windows_only
@pytest.mark.parametrize("name", ["tool.exe:notes.pdf", "notes.pdf:tool.exe", "notes.pdf:more.pdf"])
def test_a_hidden_stream_is_refused(documents, name) -> None:
    write(documents / name.split(":")[0])
    write(documents / name)
    with pytest.raises(ConnectorError, match="ordinary documents"):
        file_to_open(documents / name, [documents])


def test_files_elsewhere_are_refused(documents, outside) -> None:
    for path in (outside / "secret.pdf", documents / ".." / "Private" / "secret.pdf"):
        with pytest.raises(ConnectorError, match="only open files in"):
            file_to_open(path, [documents])


def test_a_folder_with_a_similar_name_is_still_elsewhere(documents, tmp_path) -> None:
    file = write(tmp_path / "Documents backup" / "a.pdf")
    with pytest.raises(ConnectorError, match="only open files in"):
        file_to_open(file, [documents])


def test_without_folders_nothing_opens(documents) -> None:
    file = write(documents / "a.pdf")
    with pytest.raises(ConnectorError, match="only open files in"):
        file_to_open(file, [])


@pytest.mark.parametrize("name", ["gone.pdf", "bad\0name.pdf"])
def test_a_missing_file_is_refused_without_its_name(documents, name) -> None:
    with pytest.raises(ConnectorError) as refused:
        file_to_open(documents / name, [documents])
    assert "name.pdf" not in str(refused.value) and "gone.pdf" not in str(refused.value)


@pytest.mark.parametrize(("target", "reason"), [
    ("Documents/tool.exe", "ordinary documents"), ("Private/secret.pdf", "only open files in")])
def test_a_link_is_judged_by_where_it_leads(documents, outside, monkeypatch, target, reason) -> None:
    """The check itself, for accounts that can't create symlinks: only `resolve` is faked."""
    link, real = write(documents / "holiday.pdf"), write(documents.parent / target)
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: resolve(real if self == link else self, strict))
    with pytest.raises(ConnectorError, match=reason):
        file_to_open(link, [documents])


def test_a_symlink_out_of_the_folder_leads_nowhere(documents, outside) -> None:
    link = documents / "holiday.pdf"
    try:
        os.symlink(outside / "secret.pdf", link)
    except OSError:
        pytest.skip("this Windows account may not create symlinks")
    assert names([documents], "holiday") == []
    with pytest.raises(ConnectorError, match="only open files in"):
        file_to_open(link, [documents])


@windows_only
def test_a_junction_out_of_the_folder_leads_nowhere(documents, outside) -> None:
    import _winapi

    _winapi.CreateJunction(str(outside), str(documents / "Holiday"))
    assert names([documents], "secret") == []
    with pytest.raises(ConnectorError, match="only open files in"):
        file_to_open(documents / "Holiday" / "secret.pdf", [documents])


@windows_only
def test_a_folder_that_is_itself_moved_still_works(tmp_path, outside) -> None:
    import _winapi

    moved = tmp_path / "Moved"
    _winapi.CreateJunction(str(outside), str(moved))
    [found] = search_files([moved], "secret").files
    assert file_to_open(found.path, [moved]) == (outside / "secret.pdf").resolve()
