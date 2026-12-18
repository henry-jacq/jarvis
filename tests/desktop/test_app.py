"""The composition root wires every layer together."""

from pathlib import Path

import pytest

from jarvis.desktop.app import Holodesk, _config_dir, parse_args


def test_cli_flags() -> None:
    args = parse_args(["--theme", "holodesk-ember", "--on-top", "--benchmark", "5"])
    assert (args.theme, args.on_top, args.benchmark, args.mic) == ("holodesk-ember", True, 5.0, False)
    with pytest.raises(SystemExit):
        parse_args(["--theme", "not-a-theme"])


def test_config_dir_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOLODESK_CONFIG_DIR", str(tmp_path / "env"))
    assert _config_dir(parse_args([])) == tmp_path / "env"
    assert _config_dir(parse_args(["--config-dir", str(tmp_path / "cli")])) == tmp_path / "cli"


async def test_build_wires_the_layers(qapp, tmp_path: Path) -> None:  # noqa: ANN001
    app = Holodesk(qapp, parse_args(["--config-dir", str(tmp_path), "--theme", "holodesk-ember", "--opaque"]))
    app._build()
    try:
        assert app.window.property("orbCenterX") > 0
        assert app.theme.theme_id == "holodesk-ember"
        assert app.hud.property("opaque") is True
        assert app.audio.source == "fake"  # the microphone stays closed unless asked for
        app.hud.quitRequested.emit()
        assert app._quit.is_set()
    finally:
        app._fps_timer.stop()
        app.engine.deleteLater()
