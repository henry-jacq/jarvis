"""The `jarvis` command dispatches to each part without importing the others."""

import pytest

from jarvis import __version__
from jarvis.cli import _parser, main


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"jarvis {__version__}"


def test_commands_parse() -> None:
    args = _parser().parse_args(["serve", "--port", "9000", "--reload"])
    assert (args.command, args.port, args.reload, args.host) == ("serve", 9000, True, None)
    assert _parser().parse_args(["db", "seed"]).db_command == "seed"
    with pytest.raises(SystemExit):
        _parser().parse_args(["launch-rockets"])


def test_pass_through_commands_get_their_own_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, list[str]] = {}
    monkeypatch.setattr("jarvis.desktop.app.main", lambda argv: seen.setdefault("desktop", argv) and 0)
    monkeypatch.setattr("jarvis.engine.jobs.worker.main", lambda argv: seen.setdefault("worker", argv))
    monkeypatch.setattr("jarvis.cli.admin.main", lambda argv: seen.setdefault("admin", argv))

    main(["desktop", "--theme", "jarvis-ember", "--help"])
    main(["worker", "--worker-id", "w1"])
    main(["admin", "status"])

    assert seen == {
        "desktop": ["--theme", "jarvis-ember", "--help"],
        "worker": ["--worker-id", "w1"],
        "admin": ["status"],
    }


def test_db_commands_call_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr("jarvis.engine.bootstrap.init_db", lambda: calls.append("init"))
    monkeypatch.setattr("jarvis.engine.demo_seed.seed_demo_data", lambda: calls.append("seed"))
    assert main(["db", "init"]) == 0
    assert main(["db", "seed"]) == 0
    assert calls == ["init", "seed"]


def test_db_upgrade_and_secrets(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path) -> None:  # noqa: ANN001
    import io

    from jarvis.kernel import secrets
    from tests.conftest import TEST_KEYRING

    monkeypatch.setattr("jarvis.engine.bootstrap.prepare_database", lambda: "stamped")
    assert main(["db", "upgrade"]) == 0
    assert "adopted" in capsys.readouterr().out

    TEST_KEYRING.store.clear()
    monkeypatch.setattr("sys.stdin", io.StringIO("sk-test\n"))
    assert main(["secrets", "set", "GEMINI_API_KEY"]) == 0
    assert secrets.get_secret("GEMINI_API_KEY") == "sk-test"

    monkeypatch.setattr(secrets, "ENV_FILE", tmp_path / ".env")
    assert main(["secrets", "list"]) == 0
    listing = capsys.readouterr().out
    assert "GEMINI_API_KEY" in listing and "keyring" in listing and "sk-test" not in listing
    assert "GOOGLE_CLIENT_ID " in listing and "GOOGLE_CLIENT_SECRET " in listing

    env_file = tmp_path / "other.env"
    env_file.write_text("GROQ_API_KEY=gk\nPORT=1\n", encoding="utf-8")
    assert main(["secrets", "import", "--env-file", str(env_file)]) == 0
    assert secrets.get_secret("GROQ_API_KEY") == "gk"
    assert env_file.read_text(encoding="utf-8") == "PORT=1\n"
    assert main(["secrets", "delete", "GROQ_API_KEY"]) == 0


def test_serve_refuses_a_second_instance(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path) -> None:  # noqa: ANN001
    import uvicorn

    from jarvis.service.lock import ServiceLock

    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("must not start"))
    with ServiceLock(tmp_path) as held:
        assert held.acquire("127.0.0.1", 8000)
        assert main(["serve"]) == 1
    assert "already running" in capsys.readouterr().err


def test_status_and_token(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("jarvis.client.default_base_url", lambda: "http://127.0.0.1:9")
    assert main(["status"]) == 1
    assert "not running" in capsys.readouterr().out

    monkeypatch.setenv("JARVIS_SERVICE_TOKEN", "abc123")
    assert main(["token"]) == 0
    assert capsys.readouterr().out.strip() == "abc123"
