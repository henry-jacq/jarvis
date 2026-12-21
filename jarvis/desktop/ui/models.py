"""List models for QML: rows keyed by id, updated in place so delegates are not rebuilt."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import (
    Property,
    QAbstractListModel,
    QByteArray,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
    Signal,
)

_ROLE_BASE = int(Qt.ItemDataRole.UserRole) + 1


class KeyedListModel(QAbstractListModel):
    countChanged = Signal()

    def __init__(
        self,
        roles: Sequence[str],
        key: str,
        *,
        newest_first: bool = False,
        limit: int | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if key not in roles:
            raise ValueError(f"key {key!r} must be one of the roles")
        self._roles = {_ROLE_BASE + i: name for i, name in enumerate(roles)}
        self._key = key
        self._newest_first = newest_first
        self._limit = limit
        self._rows: list[dict[str, Any]] = []

    def roleNames(self) -> dict[int, QByteArray]:
        return {role: QByteArray(name.encode()) for role, name in self._roles.items()}

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        name = self._roles.get(int(role))
        return self._rows[index.row()].get(name) if name else None

    def upsert(self, row: Mapping[str, Any]) -> None:
        key = row[self._key]
        for i, existing in enumerate(self._rows):
            if existing[self._key] == key:
                self._rows[i] = {**existing, **row}
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)
                return
        pos = 0 if self._newest_first else len(self._rows)
        self.beginInsertRows(QModelIndex(), pos, pos)
        self._rows.insert(pos, dict(row))
        self.endInsertRows()
        if self._limit is not None and len(self._rows) > self._limit:
            drop = len(self._rows) - 1 if self._newest_first else 0
            self.beginRemoveRows(QModelIndex(), drop, drop)
            del self._rows[drop]
            self.endRemoveRows()
        self.countChanged.emit()

    def clear(self) -> None:
        if not self._rows:
            return
        self.beginResetModel()
        self._rows.clear()
        self.endResetModel()
        self.countChanged.emit()

    def find(self, key: Any) -> dict[str, Any] | None:
        return next((dict(r) for r in self._rows if r[self._key] == key), None)

    def rows(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows]

    def _count(self) -> int:
        return len(self._rows)

    count = Property(int, _count, notify=countChanged)
