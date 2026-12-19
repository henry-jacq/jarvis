"""The composition root wires every layer together."""

from pathlib import Path

import pytest

from jarvis.desktop.app import DesktopApp, _config_dir, parse_args


def test_cli_flags() -> None:
    args = parse_args(["--theme", "jarvis-ember", "--on-top", "--benchmark", "5"])
    assert (args.theme, args.on_top, args.benchmark, args.mic) == ("jarvis-ember", True, 5.0, False)
    with pytest.raises(SystemExit):
        parse_args(["--theme", "not-a-theme"])


def test_config_dir_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path / "env"))
    assert _config_dir(parse_args([])) == tmp_path / "env"
    assert _config_dir(parse_args(["--config-dir", str(tmp_path / "cli")])) == tmp_path / "cli"


async def test_build_wires_the_layers(qapp, tmp_path: Path) -> None:  # noqa: ANN001
    app = DesktopApp(qapp, parse_args(["--config-dir", str(tmp_path), "--theme", "jarvis-ember", "--opaque"]))
    app._build()
    try:
        assert app.window.property("orbCenterX") > 0
        assert app.theme.theme_id == "jarvis-ember"
        assert app.hud.property("opaque") is True
        assert app.audio.source == "fake"  # the microphone stays closed unless asked for
        # Live by default: follows the engine service (started in run(), not here).
        assert app.live and app.mock is None and app.service is not None
        assert app.hud.property("live") is True
        app.hud.quitRequested.emit()
        assert app._quit.is_set()
    finally:
        app._fps_timer.stop()
        app.engine.deleteLater()


def test_version_says_jarvis(capsys: pytest.CaptureFixture[str]) -> None:
    from jarvis import __version__

    with pytest.raises(SystemExit):
        parse_args(["--version"])
    assert capsys.readouterr().out.strip() == f"jarvis {__version__}"


def test_settings_from_before_the_rename_are_adopted_once(tmp_path: Path) -> None:
    from jarvis.desktop.app import _adopt_legacy_settings

    legacy = tmp_path / "Holodesk" / "settings.json"
    legacy.parent.mkdir()
    legacy.write_text('{"always_on_top": true}', encoding="utf-8")
    new = tmp_path / "Jarvis" / "desktop.json"

    _adopt_legacy_settings(new)
    assert new.read_text(encoding="utf-8") == '{"always_on_top": true}'

    new.write_text('{"always_on_top": false}', encoding="utf-8")
    _adopt_legacy_settings(new)  # never overwrites newer settings
    assert new.read_text(encoding="utf-8") == '{"always_on_top": false}'
    assert legacy.exists()  # copied, not moved


async def test_demo_and_benchmark_stay_offline(qapp, tmp_path: Path) -> None:  # noqa: ANN001
    for flags in (["--demo"], ["--benchmark", "1"]):
        app = DesktopApp(qapp, parse_args(["--config-dir", str(tmp_path), *flags]))
        app._build()
        try:
            assert not app.live and app.service is None and app.mock is not None
            assert app.hud.property("serviceLabel") == "DEMO"
        finally:
            app._fps_timer.stop()
            app.engine.deleteLater()
