from pathlib import Path

from sqlalchemy import text

from jarvis.kernel.db import make_engine


def test_sqlite_files_get_safe_pragmas(tmp_path: Path) -> None:
    engine = make_engine("sqlite:///" + (tmp_path / "nested" / "jarvis.db").as_posix())
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 30000
    engine.dispose()
    assert (tmp_path / "nested" / "jarvis.db").exists()  # the folder was created


def test_in_memory_sqlite_still_works() -> None:
    engine = make_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        assert conn.execute(text("select 1")).scalar() == 1
