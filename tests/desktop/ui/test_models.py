import pytest
from PySide6.QtCore import QModelIndex

from jarvis.desktop.ui.models import KeyedListModel


def make(**kw: object) -> KeyedListModel:
    return KeyedListModel(["id", "title", "state"], "id", **kw)  # type: ignore[arg-type]


def test_roles_and_data(qapp: object) -> None:
    model = make()
    model.upsert({"id": "a", "title": "Alpha", "state": "running"})
    roles = {bytes(v.data()).decode(): k for k, v in model.roleNames().items()}
    assert set(roles) == {"id", "title", "state"}
    assert model.data(model.index(0), roles["title"]) == "Alpha"
    assert model.data(model.index(5), roles["title"]) is None
    assert model.rowCount(model.index(0)) == 0  # flat list


def test_upsert_updates_in_place_without_new_rows(qapp: object) -> None:
    model = make()
    inserted: list[int] = []
    changed: list[int] = []
    model.rowsInserted.connect(lambda _p, first, _l: inserted.append(first))
    model.dataChanged.connect(lambda tl, _br, _r=None: changed.append(tl.row()))

    model.upsert({"id": "a", "title": "Alpha", "state": "queued"})
    model.upsert({"id": "b", "title": "Beta", "state": "queued"})
    model.upsert({"id": "a", "state": "done"})

    assert inserted == [0, 1]
    assert changed == [0]
    assert model.rows()[0] == {"id": "a", "title": "Alpha", "state": "done"}
    assert model.count == 2


def test_newest_first_with_a_limit_drops_the_oldest(qapp: object) -> None:
    model = make(newest_first=True, limit=2)
    for key in ("a", "b", "c"):
        model.upsert({"id": key, "title": key, "state": ""})
    assert [r["id"] for r in model.rows()] == ["c", "b"]
    assert model.rowCount(QModelIndex()) == 2


def test_key_must_be_a_role(qapp: object) -> None:
    with pytest.raises(ValueError):
        KeyedListModel(["title"], "id")
