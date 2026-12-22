"""Theme tokens: every colour, radius, glow and timing the HUD uses.

A theme is one TOML file in ``config/themes``. QML reads tokens only through
the theme singleton, so swapping the file restyles everything.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

THEMES_DIR = Path(__file__).parent / "themes"
DEFAULT_THEME = "jarvis-blue"

Color = Annotated[str, StringConstraints(pattern=r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")]
Unit = Annotated[float, Field(ge=0.0, le=1.0)]
Px = Annotated[float, Field(ge=0.0, le=4096.0)]
Ms = Annotated[int, Field(ge=0, le=10_000)]


class _Group(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Colors(_Group):
    background: Color
    panel: Color
    panel_border: Color
    accent: Color
    accent_glow: Color
    accent_soft: Color
    orb_core: Color
    text: Color
    text_dim: Color
    success: Color
    warning: Color
    danger: Color
    scanline: Color
    particle: Color
    #: QR codes: dark modules on a light ground in every theme, or phones can't scan them.
    qr_dark: Color
    qr_light: Color


class Opacity(_Group):
    panel: Unit
    card: Unit
    scanline: Unit
    particle: Unit
    highlight: Unit


class Radius(_Group):
    panel: Px
    card: Px
    control: Px


class Glow(_Group):
    intensity: Unit
    size: Px
    margin: Px


class Motion(_Group):
    fast: Ms
    normal: Ms
    slow: Ms
    scanline_speed: Px
    line_spacing: Annotated[float, Field(ge=1.0, le=64.0)]
    particle_rate: Annotated[int, Field(ge=0, le=500)]


class Font(_Group):
    family: str
    mono: str
    size: Annotated[int, Field(ge=6, le=48)]


class Size(_Group):
    orb: Annotated[int, Field(ge=48, le=512)]
    panel_width: Annotated[int, Field(ge=480, le=4096)]
    panel_height: Annotated[int, Field(ge=320, le=4096)]
    spacing: Px


class Theme(_Group):
    name: str
    color: Colors
    opacity: Opacity
    radius: Radius
    glow: Glow
    motion: Motion
    font: Font
    size: Size

    def tokens(self) -> dict[str, Any]:
        """Token groups as plain dicts, ready to hand to QML."""
        return self.model_dump()


class ThemeError(ValueError):
    pass


def theme_path(theme_id: str, themes_dir: Path = THEMES_DIR) -> Path:
    return themes_dir / f"{theme_id}.toml"


def available_themes(themes_dir: Path = THEMES_DIR) -> list[str]:
    return sorted(p.stem for p in themes_dir.glob("*.toml"))


def load_theme(path: Path) -> Theme:
    """Read and validate a theme file; raises ThemeError with a readable reason."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ThemeError(f"Theme file not found: {path.name}") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ThemeError(f"{path.name} is not valid TOML: {exc}") from exc
    try:
        return Theme.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise ThemeError(f"{path.name}: {where}: {first['msg']}") from exc
