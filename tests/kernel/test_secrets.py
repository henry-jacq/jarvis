from pathlib import Path

import pytest

from jarvis.kernel import secrets
from tests.conftest import TEST_KEYRING


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    TEST_KEYRING.store.clear()
    env_file = tmp_path / ".env"
    monkeypatch.setattr(secrets, "ENV_FILE", env_file)
    for name in ("DEMO_API_KEY", "OTHER_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return env_file


def test_keyring_comes_first(monkeypatch: pytest.MonkeyPatch, clean: Path) -> None:
    clean.write_text("DEMO_API_KEY=from-dotenv\n", encoding="utf-8")
    monkeypatch.setenv("DEMO_API_KEY", "from-env")
    secrets.set_secret("DEMO_API_KEY", "from-keyring")
    assert secrets.get_secret("DEMO_API_KEY") == "from-keyring"
    assert secrets.delete_secret("DEMO_API_KEY")
    assert not secrets.delete_secret("DEMO_API_KEY")
    assert secrets.get_secret("DEMO_API_KEY") == "from-env"


def test_dotenv_is_a_last_resort_with_a_warning(clean: Path, caplog: pytest.LogCaptureFixture) -> None:
    clean.write_text("DEMO_API_KEY=from-dotenv\n", encoding="utf-8")
    secrets._warned.discard("DEMO_API_KEY")
    assert secrets.get_secret("DEMO_API_KEY") == "from-dotenv"
    assert "jarvis secrets import" in caplog.text
    assert "from-dotenv" not in caplog.text  # values are never logged
    assert secrets.get_secret("MISSING_API_KEY") is None
    assert secrets.get_secret(None) is None


def test_status_reports_sources_without_values(monkeypatch: pytest.MonkeyPatch, clean: Path) -> None:
    clean.write_text("OTHER_TOKEN=abc\n", encoding="utf-8")
    secrets.set_secret("DEMO_API_KEY", "k")
    monkeypatch.setenv("PLAIN_API_KEY", "e")
    status = {s.name: s.source for s in secrets.secret_status(["DEMO_API_KEY", "OTHER_TOKEN", "PLAIN_API_KEY", "NONE_API_KEY"])}
    assert status == {"DEMO_API_KEY": "keyring", "OTHER_TOKEN": ".env", "PLAIN_API_KEY": "environment", "NONE_API_KEY": "missing"}


def test_import_moves_only_secrets_out_of_dotenv(clean: Path) -> None:
    clean.write_text(
        "# settings\nPORT=8000\nDEMO_API_KEY=sk-123\nexport OTHER_TOKEN=tok\nEMPTY_API_KEY=\nLOG_LEVEL=INFO\n",
        encoding="utf-8",
    )
    moved = secrets.import_from_dotenv(clean)
    assert moved == ["DEMO_API_KEY", "OTHER_TOKEN"]
    assert secrets.get_secret("DEMO_API_KEY") == "sk-123"
    assert clean.read_text(encoding="utf-8") == "# settings\nPORT=8000\nEMPTY_API_KEY=\nLOG_LEVEL=INFO\n"
    assert secrets.import_from_dotenv(clean) == []
