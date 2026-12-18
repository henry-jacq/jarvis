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

    main(["desktop", "--theme", "holodesk-ember", "--help"])
    main(["worker", "--worker-id", "w1"])
    main(["admin", "status"])

    assert seen == {
        "desktop": ["--theme", "holodesk-ember", "--help"],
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
