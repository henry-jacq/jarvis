"""Shared test helpers."""

from __future__ import annotations

import shutil
import tempfile
from functools import cache
from pathlib import Path

from sqlalchemy import Engine


@cache
def _template() -> Path:
    """One database with every migration applied, made once per test process."""
    from jarvis.engine.bootstrap import prepare_database
    from jarvis.kernel.db import make_engine

    path = Path(tempfile.mkdtemp(prefix="jarvis-test-db-")) / "template.db"
    engine = make_engine("sqlite:///" + path.as_posix())
    prepare_database(engine)
    engine.dispose()
    return path


def fresh_database(path: Path) -> Engine:
    """An engine on a new, fully migrated SQLite file at `path` (a copy: migrating each time is slow).

    `tests/engine/test_migrations.py` covers the migrations themselves.
    """
    from jarvis.kernel.db import make_engine

    shutil.copyfile(_template(), path)
    return make_engine("sqlite:///" + path.as_posix())
