"""The assistant's persona: form of address, style rules and one-line templates.

The text lives in `jarvis/config/persona/jarvis.toml` (package data), never in code. A
`JARVIS_HOME/persona.toml` overrides any of it (tables are merged key by key). Both files
are re-read when they change: `get_persona()` checks their modification times on each
call, so an edit applies to the next reply without a restart.
"""

from __future__ import annotations

import logging
import string
import threading
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jarvis.kernel.config import jarvis_home

logger = logging.getLogger(__name__)

BUILTIN_FILE = Path(__file__).resolve().parents[2] / "config" / "persona" / "jarvis.toml"
OVERRIDE_NAME = "persona.toml"

#: The placeholders each template may use, besides {address}.
TEMPLATE_FIELDS: dict[str, frozenset[str]] = {
    name: frozenset(fields)
    for name, fields in {
        "confirm": (),
        "done": (),
        "failed": ("reason",),
        "offline": (),
        "connector_not_set_up": ("connector",),
        "connector_sign_in": ("connector",),
        "connector_private": (),
        "hand_off_filled": ("service", "what"),
        "hand_off_empty": ("service", "what"),
        "outcome_unknown": ("reason",),
        "fallback": (),
        "cap_reached": (),
        "missing": ("what",),
        "panel_shown": ("panel",),
        "panel_unknown": ("panel",),
        "jobs_none": (),
        "jobs_listed": ("count", "summary"),
        "job_status": ("title", "state"),
        "job_not_found": (),
        "job_cancelled": ("title",),
        "task_done": ("result",),
        "task_queued": (),
        "task_waiting": (),
        "routine_created": ("name", "when"),
        "routine_unparsed": (),
        "remembered": (),
        "forgotten": (),
        "memory_not_found": ("key",),
        "approvals_none": (),
        "approvals_listed": ("count", "summary"),
        "status": ("agents", "jobs", "pending", "approvals", "routines"),
        "media_playing": ("track", "app"),
        "media_paused": ("track", "app"),
        "media_untitled": ("app",),
        "media_nothing": (),
        "media_playlist_open": (),
        "volume_level": ("level",),
        "volume_muted": ("level",),
        "opening": ("name",),
        "files_found": ("count",),
        "files_none": (),
        "files_unfinished": ("count",),
        "files_which": ("count",),
        "email_none": (),
        "email_listed": ("count", "sender", "subject"),
        "email_shown": ("sender", "subject"),
        "email_sent": ("recipients",),
        "calendar_listed": ("events", "when", "summary"),
        "calendar_none": ("when",),
        "calendar_free": ("when", "summary"),
        "calendar_full": ("length", "when"),
        "calendar_added": ("title", "when"),
    }.items()
}


def _fields(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name is not None}


class Persona(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    address: str = Field(min_length=1)
    show_replies: bool = True
    speak_replies: bool = True
    style: list[str] = Field(min_length=1)
    templates: dict[str, str]

    @field_validator("templates")
    @classmethod
    def _check_templates(cls, templates: dict[str, str]) -> dict[str, str]:
        missing = sorted(set(TEMPLATE_FIELDS) - set(templates))
        if missing:
            raise ValueError(f"missing templates: {', '.join(missing)}")
        unknown = sorted(set(templates) - set(TEMPLATE_FIELDS))
        if unknown:
            raise ValueError(f"unknown templates: {', '.join(unknown)}")
        for name, text in templates.items():
            if not text.strip() or "\n" in text.strip():
                raise ValueError(f"template '{name}' must be one non-empty line")
            bad = _fields(text) - TEMPLATE_FIELDS[name] - {"address"}
            if bad:
                raise ValueError(f"template '{name}' uses unknown placeholders: {', '.join(sorted(bad))}")
        return templates

    @model_validator(mode="after")
    def _check_style(self) -> Persona:
        for rule in self.style:
            if _fields(rule) - {"address", "name"}:
                raise ValueError(f"style rule uses unknown placeholders: {rule!r}")
        return self

    def line(self, template: str, /, **values: Any) -> str:
        """One persona line, e.g. `line("failed", reason="no agent")`."""
        return self.templates[template].format(address=self.address, **values).strip()

    def style_rules(self) -> list[str]:
        return [rule.format(address=self.address, name=self.name) for rule in self.style]


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def override_file() -> Path:
    return jarvis_home() / OVERRIDE_NAME


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def load_persona(builtin: Path = BUILTIN_FILE, override: Path | None = None) -> Persona:
    """Read and validate the persona, applying the override file if there is one."""
    data = tomllib.loads(builtin.read_text(encoding="utf-8"))
    override = override_file() if override is None else override
    if override.is_file():
        data = _merge(data, tomllib.loads(override.read_text(encoding="utf-8")))
    return Persona.model_validate(data)


_lock = threading.Lock()
_cache: tuple[tuple[str, float | None, float | None], Persona] | None = None


def get_persona() -> Persona:
    """The current persona, re-read when either file changes.

    A broken edit keeps the last good persona (logged); a broken file at first load raises.
    """
    global _cache
    override = override_file()
    key = (str(override), _mtime(BUILTIN_FILE), _mtime(override))
    with _lock:
        if _cache is not None and _cache[0] == key:
            return _cache[1]
        try:
            persona = load_persona(BUILTIN_FILE, override)
        except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
            if _cache is None:
                raise
            logger.warning("Persona file is invalid (%s); keeping the previous persona.", exc)
            return _cache[1]
        _cache = (key, persona)
        return persona
