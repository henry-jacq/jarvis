from pathlib import Path

from jarvis.desktop.config.settings import SettingsStore, UiSettings


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    settings = SettingsStore(tmp_path / "settings.json").load()
    assert settings == UiSettings()
    assert settings.audio_source == "fake"  # the microphone is opt-in


def test_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "sub" / "settings.json")
    store.save(UiSettings(theme="holodesk-ember", always_on_top=True, orb_x=10, orb_y=20))
    loaded = store.load()
    assert (loaded.theme, loaded.always_on_top, loaded.orb_x, loaded.orb_y) == ("holodesk-ember", True, 10, 20)
    assert not list(tmp_path.glob("**/*.tmp"))


def test_corrupt_file_falls_back_to_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert SettingsStore(path).load() == UiSettings()
    path.write_text('{"audio_source": "satellite"}', encoding="utf-8")
    assert SettingsStore(path).load() == UiSettings()


def test_unknown_keys_from_newer_versions_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"theme": "holodesk-ember", "future": 1}', encoding="utf-8")
    assert SettingsStore(path).load().theme == "holodesk-ember"


def test_persist_off_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    SettingsStore(path, persist=False).save(UiSettings(show_fps=True))
    SettingsStore(None).save(UiSettings())
    assert not path.exists()
