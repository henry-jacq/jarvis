"""The migrations reproduce the models exactly, and adopt databases created before them."""

from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text

from jarvis.engine.bootstrap import BASELINE_REVISION, prepare_database
from jarvis.kernel.db import Base, make_engine


def _engine(tmp_path: Path, name: str = "jarvis.db"):
    return make_engine("sqlite:///" + (tmp_path / name).as_posix())


def _revision(engine) -> str:
    with engine.connect() as conn:
        return conn.execute(text("select version_num from alembic_version")).scalar()


def test_fresh_database_matches_the_models(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    assert prepare_database(engine) == "upgraded"
    assert set(Base.metadata.tables) <= set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], "models changed without a migration: run `jarvis db revision -m ...`"
    assert prepare_database(engine) == "upgraded"  # idempotent
    engine.dispose()


def test_database_from_before_migrations_is_stamped_not_rebuilt(tmp_path: Path) -> None:
    engine = _engine(tmp_path, "old.db")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text(
            "insert into app_settings (id, key, value, category, data_type, is_secret) "
            "values ('s1', 'k', 'v', 'general', 'string', 0)"
        ))
    assert prepare_database(engine) == "stamped"
    assert _revision(engine) >= BASELINE_REVISION
    with engine.connect() as conn:
        assert conn.execute(text("select count(*) from app_settings")).scalar() == 1  # data kept
    engine.dispose()
