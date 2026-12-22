from pathlib import Path

import pytest

from jarvis.desktop.config.theme import (
    DEFAULT_THEME,
    THEMES_DIR,
    Theme,
    ThemeError,
    available_themes,
    load_theme,
    theme_path,
)


def test_default_theme_is_blue_and_ships() -> None:
    assert DEFAULT_THEME == "jarvis-blue"
    assert DEFAULT_THEME in available_themes()


@pytest.mark.parametrize("theme_id", available_themes(THEMES_DIR))
def test_every_shipped_theme_is_valid(theme_id: str) -> None:
    theme = load_theme(theme_path(theme_id))
    tokens = theme.tokens()
    assert set(tokens) >= {"color", "opacity", "radius", "glow", "motion", "font", "size"}
    assert tokens["color"]["accent"].startswith("#")


def test_shipped_themes_define_the_same_tokens() -> None:
    shapes = {tid: {g: set(v) for g, v in load_theme(theme_path(tid)).tokens().items() if isinstance(v, dict)}
              for tid in available_themes()}
    first = next(iter(shapes.values()))
    assert all(shape == first for shape in shapes.values())


def test_blue_theme_has_a_blue_accent() -> None:
    accent = load_theme(theme_path("jarvis-blue")).color.accent
    r, g, b = (int(accent[i:i + 2], 16) for i in (1, 3, 5))
    assert b > r and b > g


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "custom.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _blue_text() -> str:
    return theme_path("jarvis-blue").read_text(encoding="utf-8")


def test_bad_colour_is_reported_with_its_location(tmp_path: Path) -> None:
    path = _write(tmp_path, _blue_text().replace('accent       = "#3AA0FF"', 'accent       = "blue"'))
    with pytest.raises(ThemeError, match=r"color\.accent"):
        load_theme(path)


def test_unknown_tokens_are_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, _blue_text() + '\n[extra]\nsparkle = 1\n')
    with pytest.raises(ThemeError, match="extra"):
        load_theme(path)


def test_out_of_range_values_are_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, _blue_text().replace("panel     = 0.74", "panel     = 3.0"))
    with pytest.raises(ThemeError, match=r"opacity\.panel"):
        load_theme(path)


def test_broken_toml_and_missing_files(tmp_path: Path) -> None:
    with pytest.raises(ThemeError, match="not valid TOML"):
        load_theme(_write(tmp_path, "name = "))
    with pytest.raises(ThemeError, match="not found"):
        load_theme(tmp_path / "nope.toml")


def test_tokens_are_plain_data() -> None:
    tokens = load_theme(theme_path(DEFAULT_THEME)).tokens()
    assert Theme.model_validate(tokens).tokens() == tokens


def _luminance(colour: str) -> float:
    def linear(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(int(colour[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("theme_id", available_themes(THEMES_DIR))
def test_qr_codes_are_dark_on_light_in_every_theme(theme_id: str) -> None:
    color = load_theme(theme_path(theme_id)).color
    dark, light = _luminance(color.qr_dark), _luminance(color.qr_light)
    assert (light + 0.05) / (dark + 0.05) >= 12  # phones want strong contrast, and not inverted
