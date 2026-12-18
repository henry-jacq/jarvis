"""Database setup: create the MySQL database if needed, and keep the schema current with Alembic."""

from pathlib import Path
from urllib.parse import urlparse

import pymysql
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

import jarvis.engine.models  # noqa: F401  (registers every table on Base.metadata)
from jarvis.kernel.config import settings
from jarvis.kernel.db import Base, engine as default_engine

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
BASELINE_REVISION = "0001"


def alembic_config(url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    # ConfigParser interpolation: a literal % in a password must be doubled.
    cfg.set_main_option("sqlalchemy.url", (url or settings.DATABASE_URL).replace("%", "%%"))
    return cfg


def ensure_mysql_database_exists():
    url = settings.DATABASE_URL
    if url.startswith("mysql"):
        parsed = urlparse(url)
        db_name = parsed.path.lstrip("/")
        user = parsed.username or "root"
        password = parsed.password or ""
        host = parsed.hostname or "localhost"
        port = parsed.port or 3306

        print(f"Ensuring MySQL database '{db_name}' exists on {host}:{port}...")
        try:
            conn = pymysql.connect(
                host=host,
                port=port,
                user=user,
                password=password
            )
            with conn.cursor() as cursor:
                cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{db_name}` DEFAULT CHARACTER SET utf8mb4;")
            conn.commit()
            conn.close()
            print(f"Database '{db_name}' verified/created.")
        except Exception as e:
            print(f"Notice: Could not automatically create MySQL database '{db_name}': {e}")


def prepare_database(engine: Engine | None = None) -> str:
    """Bring the schema to the latest migration. Safe to run on every start.

    Databases created before migrations existed (by `create_all`) have the tables but no
    `alembic_version`: missing tables are created the old way, then the database is
    stamped at the baseline, so no existing data is touched. Returns what happened.
    """
    engine = engine or default_engine
    existing = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        cfg = alembic_config(str(engine.url.render_as_string(hide_password=False)))
        cfg.attributes["connection"] = connection
        if "alembic_version" not in existing and existing & set(Base.metadata.tables):
            Base.metadata.create_all(bind=connection)
            command.stamp(cfg, BASELINE_REVISION)
            command.upgrade(cfg, "head")
            return "stamped"
        command.upgrade(cfg, "head")
    return "upgraded"


def init_db():
    ensure_mysql_database_exists()
    print("Bringing the database schema up to date...")
    outcome = prepare_database()
    print("Existing database adopted by migrations." if outcome == "stamped" else "Database is up to date.")
