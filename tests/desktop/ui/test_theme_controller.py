from collections.abc import Awaitable, Callable
from pathlib import Path

from jarvis.desktop.ui.theme import ThemeController


def test_exposes_token_groups_to_qml(qapp: object, themes_dir: Path) -> None:
    theme = ThemeController("holodesk-blue", themes_dir)
    assert theme.property("color")["accent"] == "#3AA0FF"
    assert theme.property("size")["panel_width"] == 980
    assert theme.property("name") == "Holodesk Blue"
    assert theme.property("themes") == ["holodesk-blue", "holodesk-ember"]
    assert theme.property("error") == ""


def test_unknown_theme_falls_back_to_default(qapp: object, themes_dir: Path) -> None:
    assert ThemeController("no-such-theme", themes_dir).theme_id == "holodesk-blue"


def test_reload_picks_up_edits(qapp: object, themes_dir: Path) -> None:
    theme = ThemeController("holodesk-blue", themes_dir)
    changed: list[bool] = []
    theme.changed.connect(lambda: changed.append(True))
    path = themes_dir / "holodesk-blue.toml"
    path.write_text(path.read_text(encoding="utf-8").replace('"#3AA0FF"', '"#00FF88"'), encoding="utf-8")

    assert theme.reload()
    assert theme.property("color")["accent"] == "#00FF88"
    assert changed


def test_a_broken_edit_keeps_the_last_good_theme(qapp: object, themes_dir: Path) -> None:
    theme = ThemeController("holodesk-blue", themes_dir)
    reasons: list[str] = []
    theme.loadFailed.connect(reasons.append)
    path = themes_dir / "holodesk-blue.toml"
    path.write_text(path.read_text(encoding="utf-8").replace('"#3AA0FF"', '"bluish"'), encoding="utf-8")

    assert not theme.reload()
    assert theme.property("color")["accent"] == "#3AA0FF"
    assert "color." in theme.property("error")  # names the bad token
    assert reasons

    path.write_text(path.read_text(encoding="utf-8").replace('"bluish"', '"#3AA0FF"'), encoding="utf-8")
    assert theme.reload()
    assert theme.property("error") == ""


async def test_file_watcher_reloads_on_save(
    qapp: object, themes_dir: Path, pump: Callable[[float], Awaitable[None]]
) -> None:
    theme = ThemeController("holodesk-blue", themes_dir)
    path = themes_dir / "holodesk-blue.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("panel   = 22", "panel   = 6"), encoding="utf-8")
    for _ in range(40):
        await pump(0.05)
        if theme.property("radius")["panel"] == 6:
            break
    assert theme.property("radius")["panel"] == 6


def test_use_and_cycle(qapp: object, themes_dir: Path) -> None:
    theme = ThemeController("holodesk-blue", themes_dir)
    assert theme.use("holodesk-ember")
    assert theme.property("name") == "Holodesk Ember"
    assert not theme.use("missing")
    assert theme.cycle() == "holodesk-blue"
    assert theme.cycle() == "holodesk-ember"


def test_cycle_skips_a_broken_theme(qapp: object, themes_dir: Path) -> None:
    (themes_dir / "holodesk-ember.toml").write_text("name = 'broken'", encoding="utf-8")
    theme = ThemeController("holodesk-blue", themes_dir)
    assert theme.cycle() == "holodesk-blue"
    assert theme.property("name") == "Holodesk Blue"
