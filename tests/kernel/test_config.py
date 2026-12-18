from pathlib import Path

import pytest

from jarvis.kernel.config import Settings, jarvis_home


def test_home_follows_jarvis_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    assert jarvis_home() == tmp_path
    assert Settings(_env_file=None).home == tmp_path


def test_default_home_is_local_app_data_on_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert jarvis_home() == tmp_path / "Jarvis"


def test_database_defaults_to_sqlite_in_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.DATABASE_URL == "sqlite:///" + (tmp_path / "jarvis.db").as_posix()


def test_sources_in_priority_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    for name in ("MAX_NODES", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "jarvis.toml").write_text('PORT = 9100\nMAX_NODES = 7\nDATABASE_URL = "mysql+pymysql://u:p@db/jarvis"\n', encoding="utf-8")
    monkeypatch.setenv("PORT", "9200")
    settings = Settings(_env_file=None)
    assert settings.MAX_NODES == 7  # from jarvis.toml
    assert settings.PORT == 9200  # environment beats jarvis.toml
    assert settings.DATABASE_URL.startswith("mysql")  # MySQL stays opt-in
