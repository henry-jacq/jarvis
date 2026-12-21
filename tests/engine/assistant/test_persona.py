"""The persona file: loads and validates, can be overridden, reloads on change, and no text is in code."""

from __future__ import annotations

import os
import string
from pathlib import Path

import pytest

from jarvis.engine.assistant import persona as persona_module
from jarvis.engine.assistant.persona import BUILTIN_FILE, TEMPLATE_FIELDS, get_persona, load_persona

PACKAGE = Path(persona_module.__file__).parent


@pytest.fixture
def override(monkeypatch, tmp_path) -> Path:
    monkeypatch.setattr(persona_module, "override_file", lambda: tmp_path / "persona.toml")
    monkeypatch.setattr(persona_module, "_cache", None)
    return tmp_path / "persona.toml"


def _touch_later(path: Path) -> None:
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))


def test_builtin_persona_loads_with_the_owner_choices(override) -> None:
    persona = load_persona(BUILTIN_FILE, override)
    assert persona.address == "sir" and persona.speak_replies and persona.show_replies
    assert set(persona.templates) == set(TEMPLATE_FIELDS)
    assert persona.line("failed", reason="no agent").endswith("no agent")
    assert any("one line" in rule for rule in persona.style_rules())


def test_override_merges_over_the_builtin(override) -> None:
    override.write_text('address = "boss"\n[templates]\ndone = "Sorted, {address}."\n', encoding="utf-8")
    persona = get_persona()
    assert persona.address == "boss" and persona.line("done") == "Sorted, boss."
    assert persona.line("offline") == load_persona(BUILTIN_FILE, Path("missing.toml")).line("offline").replace("sir", "boss")


def test_hot_reload_and_bad_edits_keep_the_last_good_persona(override) -> None:
    assert get_persona().address == "sir"
    override.write_text('address = "ma\'am"\n', encoding="utf-8")
    assert get_persona().address == "ma'am"
    override.write_text('[templates]\ndone = "Done, {colour}."\n', encoding="utf-8")  # unknown placeholder
    _touch_later(override)
    assert get_persona().address == "ma'am"
    override.unlink()
    assert get_persona().address == "sir"


@pytest.mark.parametrize("bad", [
    '[templates]\ndone = "Done, {colour}."\n',
    '[templates]\nsurprise = "Hello."\n',
    'address = ""\n',
    'style = []\n',
    'unknown_key = 1\n',
])
def test_invalid_persona_files_are_rejected(tmp_path, bad) -> None:
    path = tmp_path / "persona.toml"
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError):
        load_persona(BUILTIN_FILE, path)


def test_no_persona_text_is_hard_coded_in_the_assistant_package() -> None:
    persona = load_persona(BUILTIN_FILE, Path("missing.toml"))
    fragments = {persona.address, *persona.style}
    for template in persona.templates.values():
        fragments.update(text.strip(" ,.:;") for text, *_ in string.Formatter().parse(template))
    fragments = {f for f in fragments if len(f) >= 8}
    assert len(fragments) > 20
    code = "\n".join(p.read_text(encoding="utf-8") for p in PACKAGE.glob("*.py"))
    found = sorted(f for f in fragments if f in code)
    assert not found, f"persona text in code: {found}"
